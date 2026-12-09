"""断网 Edge 回放：逐单匹配、上传签收、列表变化及分页，不访问业务网站。"""
import base64
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from selenium import webdriver
from selenium.webdriver.edge.service import Service
import order_receipt as receipt
from receipt_materials import ReceiptStopped, load_manifest
from order_list import READ_SCOPE, OrderListStopped
from test_order_receipt_browser import FixtureBrowser
from test_casmart_uploads import HOOK, NATIVE_HTML, SUPPLIER, image_plan


BATCH_HTML = r"""<!doctype html><meta charset="utf-8"><input id="batch-filter" value=""><main></main><script>
window.events=[];window.page=1;
function renderList(page=1) {
    location.hash='list';window.page=page;events.push(['list-page',page]);
    const pending=bills.filter(b=>!b.signed);
    const pages=window.emptyMode ? 3 : Math.max(1,Math.ceil(pending.length/2));
    const shown=window.emptyMode && page<3 ? [] : pending.slice((page-1)*2,page*2);
    const rows=shown.map(b=>'<tr><td colspan="5">线下单号：'+b.id+'</td></tr><tr><td>'+b.supplier+
        '</td><td><a onclick="openBill(\''+b.id+'\')">签收</a></td></tr>').join('');
    document.querySelector('main').innerHTML='<table><tbody>'+rows+'</tbody></table>'+
        '<div class="layui-laypage"><button class="layui-laypage-prev" '+(page===1?'disabled':'')+
        ' onclick="renderList(page-1)">上一页</button><span class="layui-laypage-curr">'+page+
        '</span><button class="layui-laypage-next" '+(page===pages?'disabled':'')+
        ' onclick="renderList(page+1)">下一页</button>'+
        '<span class="layui-laypage-skip">到第<input id="page-jump" type="text" value="'+page+'">页</span>'+
        '<span class="layui-laypage-limits"><select id="batch-page-size"><option value="20">20条/页</option>'+
        '<option value="40">40条/页</option></select></span></div>';
}
function openBill(id) {
    window.currentBill=bills.find(b=>b.id===id);events.push(['open-bill',id]);
    location.hash='detail-'+id;
    document.querySelector('main').innerHTML=nativeHtml;
    document.querySelector('.body-right form span').textContent=currentBill.supplier;
    document.querySelector('#detailForm').insertAdjacentHTML('afterbegin',
        '<table><thead><tr><th>商品信息</th></tr></thead><tbody id="productHtml">'+
        currentBill.products.map(name=>'<tr><td><p class="productNameLink">'+name+'</p></td></tr>').join('')+
        '</tbody></table>');
}
renderList();
</script>"""


class BatchBrowser(FixtureBrowser):
    def open_receipt(self,order):
        super().open_receipt(order)
        # data: 页面不能真实导航；用独立列表标记模拟原生完整签收页面跳转。
        self.open_url="https://member.casmart.com.cn/synthetic-list"
        self.driver.execute_script(HOOK.replace('window.events=[]; window.serial=0;', 'window.serial=0;'),'workflow')
        self.driver.execute_script("""
        const button=document.querySelector('#btnSave'), finish=button.onclick;
        button.onclick=()=>{
            events.push(['bill-final',currentBill.id]);finish();
            const confirm=document.querySelector('.layui-layer-btn1'),send=confirm.onclick;
            confirm.onclick=()=>{events.push(['bill-confirm',currentBill.id]);send();currentBill.signed=true;};
        };
        """)

    def return_to_list(self):
        # data: 无法做线上导航，仅替换 driver.get 的页面载入动作；执行真实返回流程。
        def load_list(url):
            assert url == self.list_url
            self.driver.execute_script("""
                document.querySelectorAll('.layui-layer').forEach(e=>e.remove());
                renderList(1);
                if(window.reloadWidgets){
                    const old=document.querySelector('#batch-filter') || document.querySelector('[data-refreshed-filter]');
                    old.outerHTML='<input data-refreshed-filter id="filter-'+(++window.reloadWidgets)+'" value="初始化">';
                    setTimeout(()=>document.querySelector('[data-refreshed-filter]').value='网页回填默认值',300);
                }
            """)
        with patch.object(self.driver,'get',side_effect=load_list):
            super().return_to_list()


@unittest.skipUnless(os.environ.get('CASMART_RECEIPT_BROWSER_TEST')=='1','需显式开启本机断网 Edge 批量签收回归')
class BatchBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        options=webdriver.EdgeOptions()
        options.add_argument('--headless=new');options.add_argument('--no-first-run')
        options.add_argument('--disable-background-networking')
        cls.driver=webdriver.Edge(service=Service(os.environ['CASMART_TEST_EDGEDRIVER']),options=options)
        cls.addClassCleanup(cls.driver.quit)
        cls.driver.execute_cdp_cmd('Network.enable',{})
        cls.driver.execute_cdp_cmd('Network.emulateNetworkConditions',
            {'offline':True,'latency':0,'downloadThroughput':0,'uploadThroughput':0})

    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        plan=image_plan(temp.name,count=2)
        self.manifest,self.report=load_manifest(plan.products[0].folder.parent.parent)
        self.products=[p.product for p in plan.products]

    def bill(self,id,products,supplier=SUPPLIER):
        return dict(id=id,products=products,supplier=supplier,signed=False)

    def start(self,bills,empty=False):
        config='<script>const bills='+json.dumps(bills,ensure_ascii=False)+';const nativeHtml='+json.dumps(NATIVE_HTML,ensure_ascii=False)+';</script>'
        html=config+BATCH_HTML
        self.driver.get('data:text/html;charset=utf-8;base64,'+base64.b64encode(html.encode()).decode())
        browser=BatchBrowser(self.driver,timeout=5,supplier_names={SUPPLIER})
        if empty:
            self.driver.execute_script('window.emptyMode=true;renderList(1)')
        return browser

    def run_batch(self,browser):
        with redirect_stdout(StringIO()),patch('builtins.input',side_effect=AssertionError('不得人工确认')):
            return receipt.run_receipt(browser,self.manifest,self.report)

    def events(self,kind):
        return self.driver.execute_script('return events.filter(event=>event[0]===arguments[0])',kind)

    def test_two_bills_same_supplier_skip_foreign_and_handle_shrinking_pages(self):
        browser=self.start([self.bill('foreign',['无关商品']),self.bill('A',[self.products[0]]),
                            self.bill('B',[self.products[1]])])
        self.assertEqual(self.run_batch(browser),2)
        self.assertEqual([e[1] for e in self.events('open-bill')],['foreign','A','B'])
        self.assertEqual([e[1] for e in self.events('bill-confirm')],['A','B'])
        self.assertEqual(len(self.events('image-upload')),8)
        names=[e[1][0] for e in self.events('image-upload')]
        expected=[Path(f['path']).name for row in self.report['records'] for f in row['files']]
        self.assertCountEqual(names,expected)
        trace=self.driver.execute_script('return events')
        first_open=next(i for i,event in enumerate(trace) if event[0]=='open-bill')
        self.assertFalse(any(event==['list-page',2] for event in trace[:first_open]))

    def test_later_bill_cannot_reuse_completed_product_materials(self):
        browser=self.start([self.bill('A',[self.products[0]]),self.bill('duplicate',[self.products[0]])])
        self.assertEqual(self.run_batch(browser),1)
        self.assertEqual([e[1] for e in self.events('open-bill')],['A','duplicate'])
        self.assertEqual([e[1] for e in self.events('bill-final')],['A'])
        self.assertEqual(len(self.events('image-upload')),4)

    def test_mixed_unrelated_product_does_not_upload_partial_bill(self):
        browser=self.start([self.bill('mixed',[self.products[0],'无关商品'])])
        self.assertEqual(self.run_batch(browser),0)
        self.assertEqual(self.events('image-upload'),[]);self.assertEqual(self.events('bill-final'),[])

    def test_product_changes_after_upload_stops_before_final_click(self):
        browser=self.start([self.bill('A',[self.products[0]])])
        original=browser.upload
        def changed(plan):
            original(plan)
            self.driver.execute_script("document.querySelector('.productNameLink').textContent='另一个商品'")
        with patch.object(browser,'upload',side_effect=changed),self.assertRaisesRegex(ReceiptStopped,'商品明细.*变化'):
            self.run_batch(browser)
        self.assertEqual(len(self.events('image-upload')),4)
        self.assertEqual(self.events('bill-final'),[])

    def test_two_empty_pages_stop_before_third_page(self):
        browser=self.start([self.bill(str(i),[self.products[0]]) for i in range(5)],empty=True)
        self.assertEqual(self.run_batch(browser),0)
        self.assertEqual(self.events('open-bill'),[])
        self.assertEqual(self.driver.execute_script('return window.page'),2)

    def test_current_page_checked_before_layui_jump_updates_on_next_page(self):
        browser=self.start([self.bill('foreign1',['无关商品1']),self.bill('foreign2',['无关商品2']),
                            self.bill('A',[self.products[0]]),self.bill('B',[self.products[1]])])
        self.assertEqual(self.run_batch(browser),2)
        self.assertEqual([e[1] for e in self.events('open-bill')],['foreign1','foreign2','A','B'])
        self.assertEqual([e[1] for e in self.events('bill-final')],['A','B'])
        trace=self.driver.execute_script('return events')
        next_index=trace.index(['list-page',2])
        self.assertLess(trace.index(['open-bill','foreign1']),next_index)
        self.assertLess(trace.index(['open-bill','foreign2']),next_index)

    def test_layui_jump_input_changes_are_not_filter_changes(self):
        browser=self.start([self.bill('A',[self.products[0]])])
        initial=browser.page()
        old_scope=self.driver.execute_script(READ_SCOPE)
        self.driver.execute_script("document.querySelector('#page-jump').value='2'")
        self.assertNotEqual(old_scope,self.driver.execute_script(READ_SCOPE))
        self.assertEqual(browser.page().scope,initial.scope)
        entry=browser.next_entry(set())
        browser.open_receipt(entry)
        self.assertEqual([e[1] for e in self.events('open-bill')],['A'])

    def test_filter_and_page_size_changes_with_same_entry_are_rechecked(self):
        for selector,value in (('#batch-filter','其他供应商'),('#batch-page-size','40')):
            with self.subTest(selector=selector):
                browser=self.start([self.bill('A',[self.products[0]])])
                entry=browser.next_entry(set())
                self.driver.execute_script('document.querySelector(arguments[0]).value=arguments[1]',selector,value)
                browser.open_receipt(entry)
                self.assertEqual(self.events('open-bill'),[['open-bill','A']])
                self.assertEqual(self.events('image-upload'),[])

    def test_actual_target_row_change_still_stops_before_opening(self):
        browser=self.start([self.bill('A',[self.products[0]])])
        entry=browser.next_entry(set())
        self.driver.execute_script("bills[0].id='different-order';renderList(1)")
        with self.assertRaisesRegex(OrderListStopped,'行内容.*变化'):
            browser.open_receipt(entry)
        self.assertEqual(self.events('open-bill'),[])
        self.assertEqual(self.events('image-upload'),[])

    def test_production_return_reinitializes_widgets_and_continues_signing(self):
        browser=self.start([self.bill('A',[self.products[0]]),self.bill('B',[self.products[1]])])
        self.driver.execute_script('window.reloadWidgets=1')
        self.assertEqual(self.run_batch(browser),2)
        self.assertEqual([e[1] for e in self.events('bill-confirm')],['A','B'])
        self.assertEqual(len(self.events('image-upload')),8)
        self.assertEqual(self.driver.execute_script('return window.reloadWidgets'),3)
        self.assertEqual(self.driver.execute_script("return document.querySelector('[data-refreshed-filter]').value"),'网页回填默认值')


if __name__=='__main__':
    unittest.main()
