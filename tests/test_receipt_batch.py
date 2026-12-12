"""连续签收调度和材料归属回归，全部使用合成清单。"""
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import order_receipt as receipt
from order_list import Order, Page
from receipt_batch import match_batch_plan
from receipt_materials import ReceiptStopped
from test_order_receipt import PRODUCT, OTHER, SUPPLIER, OTHER_SUPPLIER, synthetic_manifest


def entry(number, page=1, position=1):
    return Order(('签收入口','单据抬头'), ('签收',f'合成单号{number}'), '', True, page, position)


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.path,self.report=synthetic_manifest(temp.name,suppliers=(SUPPLIER,SUPPLIER))

    def test_unknown_name_or_blank_supplier_cannot_match(self):
        self.report['records'][0]['supplier'] = ''
        self.assertIsNone(match_batch_plan(self.path, self.report, '', [PRODUCT])[0])
        self.report['records'][1]['product'] = '未识别商品'
        self.assertIsNone(match_batch_plan(self.path, self.report, SUPPLIER, ['未识别商品'])[0])

    def test_all_used_stops_before_scanning_unrelated_bills(self):
        browser = Mock()
        browser.inspect_details.return_value = SUPPLIER, (PRODUCT, OTHER)
        browser.next_entry.side_effect = [entry(1), AssertionError('批次已全部处理，不应再扫描')]
        with redirect_stdout(StringIO()):
            self.assertEqual(receipt.run_receipt(browser, self.path, self.report), 1)
        browser.return_to_list.assert_called_once()
        browser.finish.assert_called_once()

    def test_only_current_bill_products_are_selected(self):
        plan,indices,reason=match_batch_plan(self.path,self.report,SUPPLIER,[OTHER])
        self.assertEqual(indices,(1,))
        self.assertEqual([p.product for p in plan.products],[OTHER])
        self.assertEqual(plan.web_products,(OTHER,))
        self.assertEqual(reason,'')

    def test_partial_foreign_wrong_supplier_or_missing_details_are_skipped(self):
        for supplier,products in ((OTHER_SUPPLIER,[PRODUCT]),(SUPPLIER,[PRODUCT,'无关商品']),
                                  (SUPPLIER,['合成']), (SUPPLIER,[])):
            with self.subTest(supplier=supplier,products=products):
                plan,indices,reason=match_batch_plan(self.path,self.report,supplier,products)
                self.assertIsNone(plan);self.assertEqual(indices,());self.assertTrue(reason)

    def test_same_named_records_require_all_occurrences_in_current_bill(self):
        path,report=synthetic_manifest(self.path.parent,second=PRODUCT,suppliers=(SUPPLIER,SUPPLIER))
        self.assertIsNone(match_batch_plan(path,report,SUPPLIER,[PRODUCT])[0])
        plan,indices,_=match_batch_plan(path,report,SUPPLIER,[PRODUCT,PRODUCT])
        self.assertEqual(indices,(0,1));self.assertEqual(len(plan.products),2)
        self.assertIsNone(match_batch_plan(path,report,SUPPLIER,[PRODUCT,PRODUCT],used={0})[0])

    def test_used_records_are_not_reused_and_missing_files_stop(self):
        self.assertIsNone(match_batch_plan(self.path,self.report,SUPPLIER,[PRODUCT],used={0})[0])
        self.report['records'][0]['missing']=['发票']
        with self.assertRaisesRegex(ReceiptStopped,'缺失'):
            match_batch_plan(self.path,self.report,SUPPLIER,[PRODUCT])

    def test_skips_foreign_bill_and_signs_two_same_supplier_bills_after_rescan(self):
        a,b,c=entry(1),entry(2),entry(3,page=2)
        browser=Mock()
        browser.next_entry.side_effect=[a,b,replace(c,page=1,position=2),None]
        browser.inspect_details.side_effect=[(OTHER_SUPPLIER,('无关商品',)),(SUPPLIER,(PRODUCT,)),(SUPPLIER,(OTHER,))]
        browser.finish.return_value=True
        with redirect_stdout(StringIO()),patch('builtins.input',side_effect=AssertionError('不再人工确认')):
            count=receipt.run_receipt(browser,self.path,self.report)
        self.assertEqual(count,2)
        self.assertEqual([call.args[0] for call in browser.open_receipt.call_args_list],
                         [a,b,replace(c,page=1,position=2)])
        self.assertEqual(browser.return_to_list.call_count,3)
        self.assertEqual([call.args[0].web_products for call in browser.upload.call_args_list],[(PRODUCT,),(OTHER,)])
        self.assertEqual(browser.finish.call_count,2)

    def test_successful_entry_is_not_reclicked_if_stale_list_still_shows_it(self):
        a=entry(1);browser=Mock()
        browser.next_entry.side_effect=[a,None]
        browser.inspect_details.return_value=(SUPPLIER,(PRODUCT,))
        with redirect_stdout(StringIO()):
            self.assertEqual(receipt.run_receipt(browser,self.path,self.report),1)
        browser.finish.assert_called_once();browser.upload.assert_called_once()

    def test_unknown_result_stops_without_navigating_or_retrying(self):
        browser=Mock();browser.next_entry.return_value=entry(1)
        browser.inspect_details.return_value=(SUPPLIER,(PRODUCT,))
        browser.finish.side_effect=ReceiptStopped('未看到明确的签收成功提示')
        with redirect_stdout(StringIO()),self.assertRaisesRegex(ReceiptStopped,'未看到明确'):
            receipt.run_receipt(browser,self.path,self.report)
        browser.return_to_list.assert_not_called();browser.finish.assert_called_once()

    def test_repeated_entry_from_scheduler_is_not_reopened(self):
        browser=Mock();browser.next_entry.side_effect=[entry(1),entry(1)]
        browser.inspect_details.return_value=(OTHER_SUPPLIER,('无关商品',))
        with redirect_stdout(StringIO()),self.assertRaisesRegex(ReceiptStopped,'重复选中'):
            receipt.run_receipt(browser,self.path,self.report)
        browser.open_receipt.assert_called_once()
        browser.upload.assert_not_called()

    def test_empty_scan_exits_without_business_actions(self):
        browser=Mock();browser.next_entry.return_value=None
        with redirect_stdout(StringIO()):
            self.assertEqual(receipt.run_receipt(browser,self.path,self.report),0)
        browser.open_receipt.assert_not_called();browser.upload.assert_not_called();browser.finish.assert_not_called()

    def test_return_to_list_discards_old_snapshot_and_reloads_next_bill_state(self):
        browser=receipt.ReceiptBrowser.__new__(receipt.ReceiptBrowser)
        browser.driver=Mock();browser.list_url='https://member.casmart.com.cn/supplier/offline/bill/list'
        browser.guard_receipt=Mock()
        browser.scope=('old-widget-ids',);browser.open_url='detail';browser.image_uploads=[('old',)]
        def stable_new_page():
            self.assertIsNone(browser.scope)
            self.assertEqual(browser.image_uploads,[])
            browser.scope=('new-widget-ids',)
        browser.page=Mock(side_effect=stable_new_page)
        receipt.ReceiptBrowser.return_to_list(browser)
        browser.driver.get.assert_called_once_with(browser.list_url);browser.page.assert_called_once()
        self.assertEqual(browser.scope,('new-widget-ids',))
        self.assertIsNone(browser.open_url)

    def test_return_navigation_failure_still_stops_before_loading_next_order(self):
        browser=receipt.ReceiptBrowser.__new__(receipt.ReceiptBrowser)
        browser.driver=Mock();browser.list_url='https://member.casmart.com.cn/supplier/offline/bill/list'
        browser.guard_receipt=Mock(side_effect=ReceiptStopped('已离开 Casmart'))
        browser.page=Mock()
        with self.assertRaisesRegex(ReceiptStopped,'已离开 Casmart'):
            receipt.ReceiptBrowser.return_to_list(browser)
        browser.driver.get.assert_not_called();browser.page.assert_not_called()


class PaginationTests(unittest.TestCase):
    def page(self,number,has_entry=False):
        return Page(((entry(number),object()),) if has_entry else (),object(),str(number),())

    def test_two_consecutive_empty_pages_stop_before_later_orders(self):
        browser=Mock();first=self.page(1);second=self.page(2)
        browser.first_page.return_value=first
        browser.move.side_effect=[second,self.page(3,True)]
        self.assertEqual(receipt.ReceiptBrowser.scan(browser),())
        self.assertEqual(browser.move.call_count,1)

    def test_nonempty_page_resets_empty_count_and_later_match_is_found(self):
        pages=[self.page(1),self.page(2,True),self.page(3),self.page(4,True)]
        browser=Mock();browser.first_page.return_value=pages[0];browser.move.side_effect=pages[1:]+[None]
        rows=receipt.ReceiptBrowser.scan(browser)
        self.assertEqual([row.page for row in rows],[2,4])
        self.assertEqual(browser.move.call_count,4)

    def test_end_of_pagination_exits_without_waiting_for_missing_second_page(self):
        browser=Mock();browser.first_page.return_value=self.page(1);browser.move.return_value=None
        self.assertEqual(receipt.ReceiptBrowser.scan(browser),())
        browser.move.assert_called_once()


class CurrentPageTests(unittest.TestCase):
    def page(self, number, rows=()):
        return Page(tuple((row,object()) for row in rows),object(),str(number),())

    def test_current_page_entry_is_returned_before_any_next_page_read(self):
        browser=Mock();row=entry(1)
        browser.first_page.return_value=self.page(1,[row,entry(2)])
        browser.move.side_effect=AssertionError('尚未处理本页，不应翻页')
        with redirect_stdout(StringIO()):
            selected=receipt.ReceiptBrowser.next_entry(browser,set())
        self.assertEqual(selected,row)
        browser.move.assert_not_called()

    def test_only_after_current_page_entries_visited_can_next_page_be_read(self):
        browser=Mock();old,new=entry(1),entry(2)
        browser.first_page.return_value=self.page(1,[old])
        browser.move.side_effect=[self.page(2,[new])]
        with redirect_stdout(StringIO()):
            selected=receipt.ReceiptBrowser.next_entry(browser,{old.fingerprint})
        self.assertEqual(selected.page,2);self.assertEqual(selected.fingerprint,new.fingerprint)
        browser.move.assert_called_once()

    def test_visited_nonempty_pages_do_not_hide_later_unvisited_entries(self):
        browser=Mock();a,b,c=entry(1),entry(2),entry(3)
        browser.first_page.return_value=self.page(1,[a])
        browser.move.side_effect=[self.page(2,[b]),self.page(3,[c])]
        with redirect_stdout(StringIO()):
            selected=receipt.ReceiptBrowser.next_entry(browser,{a.fingerprint,b.fingerprint})
        self.assertEqual(selected.page,3);self.assertEqual(selected.fingerprint,c.fingerprint)
        self.assertEqual(browser.move.call_count,2)

    def test_two_empty_pages_stop_finder_before_third_page(self):
        browser=Mock();browser.first_page.return_value=self.page(1)
        browser.move.side_effect=[self.page(2),self.page(3,[entry(3)])]
        with redirect_stdout(StringIO()):
            self.assertIsNone(receipt.ReceiptBrowser.next_entry(browser,set()))
        browser.move.assert_called_once()

    def test_duplicate_entries_on_current_page_stop_before_next_page_or_click(self):
        browser=Mock();browser.first_page.return_value=self.page(1,[entry(1),entry(1)])
        with self.assertRaisesRegex(ReceiptStopped,'重复签收入口'):
            receipt.ReceiptBrowser.next_entry(browser,set())
        browser.move.assert_not_called()


if __name__=='__main__':
    unittest.main()
