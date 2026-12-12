"""签收匹配仅使用分类器生成的合成材料和商品。"""
import base64
import os
import subprocess
import sys
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from attachments.core import Asset, Cell, Sheet, classify
from order_list import Order, Page
import order_receipt as receipt
from receipt_materials import ReceiptStopped, accepts_file, build_plan, build_supplier_plan, load_manifest


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRAAAAABJRU5ErkJggg==")
PDF = b"%PDF-1.4\nSynthetic fixture\n%%EOF\n"
PRODUCT = "合成商品"
OTHER = "另一个商品"
SUPPLIER = "合成供应商甲"
OTHER_SUPPLIER = "合成供应商乙"


def synthetic_manifest(folder, second=OTHER, suppliers=(), *, merges=()):
    cells = {}
    for row, name in ((2, PRODUCT), (3, second)):
        for col in (20, 21, 22, 23):
            # 两种商品共用发票，其余材料由各商品分别提供。
            data = PDF if col == 22 else PNG + bytes([row])
            cells[row, col] = Cell(name + ".pdf" if col == 22 else "",
                [Asset("fixture", data)])
    if suppliers:
        cells[1, 5] = Cell("供应商名称")
        for row, supplier in enumerate(suppliers, start=2):
            cells[row, 5] = Cell(supplier)
    root, report = classify([Sheet("合成工作表", cells, list(merges))], Path(folder))
    return root / "manifest.json", report


def web_row(supplier, actionable=True):
    return Order(("供应商", "操作"), (supplier, "签收" if actionable else "查看"), "", actionable, 1, 1, supplier)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path, self.report = synthetic_manifest(self.root)
        self.plan = build_plan(self.path, self.report, PRODUCT)

    def test_exact_name_maps_to_only_its_real_record_folder(self):
        path, report = load_manifest(self.path.parent)
        plan = build_plan(path, report, "  合成商品\n")
        self.assertEqual(plan.product, PRODUCT)
        self.assertEqual(plan.folder.name, "row-000002-合成商品")
        self.assertEqual({f.category for f in plan.files}, {"订单截图", "支付记录", "发票", "开箱实物图"})
        self.assertTrue(all(f.path.parent == plan.folder for f in plan.files))
        with self.assertRaisesRegex(ReceiptStopped, "没有同名"):
            build_plan(path, report, "合成")

    def test_folder_and_manifest_name_must_agree(self):
        report = deepcopy(self.report)
        report["records"][0]["product"] = "错误的文件夹名"
        with self.assertRaisesRegex(ReceiptStopped, "附件路径"):
            build_plan(self.path, report, "错误的文件夹名")

    def test_supplier_plan_collects_every_record_and_keeps_other_suppliers_out(self):
        path, report = synthetic_manifest(self.root, suppliers=(SUPPLIER, OTHER_SUPPLIER))
        plan = build_supplier_plan(path, report, SUPPLIER)
        self.assertEqual([item.product for item in plan.products], [PRODUCT])
        self.assertTrue(all(item.supplier == SUPPLIER for item in plan.products))
        report["records"][1]["supplier"] = SUPPLIER
        plan = build_supplier_plan(path, report, SUPPLIER)
        self.assertEqual([item.product for item in plan.products], [PRODUCT, OTHER])

    def test_untagged_duplicate_products_are_refused(self):
        path, report = synthetic_manifest(self.root, second=PRODUCT)
        report["records"][1]["missing"] = ["发票"]
        with self.assertRaisesRegex(ReceiptStopped, "商品「合成商品」.*同名"):
            build_supplier_plan(path, report, SUPPLIER, [PRODUCT])

    def test_supplier_column_distinguishes_same_named_products(self):
        path, report = synthetic_manifest(self.root, second=PRODUCT, suppliers=(SUPPLIER, OTHER_SUPPLIER))
        self.assertEqual([item["supplier"] for item in report["records"]], [SUPPLIER, OTHER_SUPPLIER])
        plan = build_supplier_plan(path, report, OTHER_SUPPLIER, [PRODUCT])
        self.assertEqual(plan.products[0].folder.name, "row-000003-合成商品")
        self.assertEqual(plan.products[0].supplier, OTHER_SUPPLIER)
        report["records"][1].pop("supplier")
        with self.assertRaisesRegex(ReceiptStopped, "属于其他供应商"):
            build_supplier_plan(path, report, "第三家供应商", [PRODUCT])

    def test_merged_supplier_column_keeps_each_product_folder(self):
        path, report = synthetic_manifest(self.root, suppliers=(SUPPLIER,), merges=((2, 5, 3, 5),))
        plan = build_supplier_plan(path, report, SUPPLIER, [PRODUCT, OTHER])
        self.assertEqual([item.supplier for item in plan.products], [SUPPLIER, SUPPLIER])
        self.assertEqual([item.folder.name for item in plan.products], ["row-000002-合成商品", "row-000003-另一个商品"])

    def test_complete_supplier_group_uploads_shared_invoice_once(self):
        plan = build_supplier_plan(self.path, self.report, SUPPLIER, [PRODUCT, OTHER])
        self.assertEqual([item.product for item in plan.products], [PRODUCT, OTHER])
        self.assertEqual(len(plan.files), 7)
        self.assertEqual(sum(file.category == "发票" for file in plan.files), 1)
        self.assertTrue(all(not item.supplier for item in plan.products))
        self.report["records"][1]["missing"] = ["支付记录"]
        with self.assertRaisesRegex(ReceiptStopped, "商品「另一个商品」.*缺失"):
            build_supplier_plan(self.path, self.report, SUPPLIER, [PRODUCT, OTHER])
        with self.assertRaisesRegex(ReceiptStopped, "签收页有同名商品"):
            build_supplier_plan(self.path, self.report, SUPPLIER, [PRODUCT, PRODUCT])

    def test_missing_attachments_or_selected_record_error_is_rejected(self):
        self.report["errors"] = [{"sheet_index": 1, "row": 3, "code": "fixture"}]
        self.assertEqual(build_plan(self.path, self.report, PRODUCT), self.plan)
        self.report["errors"][0]["row"] = 2
        with self.assertRaisesRegex(ReceiptStopped, "错误"):
            build_plan(self.path, self.report, PRODUCT)
        self.report["errors"].clear()
        self.report["records"][0]["missing"] = ["发票"]
        with self.assertRaisesRegex(ReceiptStopped, "缺失"):
            build_plan(self.path, self.report, PRODUCT)

    def test_another_products_file_and_traversal_are_rejected(self):
        for ref in (self.report["records"][1]["files"][0]["path"], r"..\outside.png", r"C:\outside.png"):
            with self.subTest(ref=ref):
                report = deepcopy(self.report)
                report["records"][0]["files"][0]["path"] = ref
                with self.assertRaisesRegex(ReceiptStopped, "附件路径"):
                    build_plan(self.path, report, PRODUCT)

    def test_recheck_detects_replacement_even_if_extension_and_size_match(self):
        asset = self.plan.files[0]
        content = asset.path.read_bytes()
        asset.path.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
        with self.assertRaisesRegex(ReceiptStopped, "内容"):
            asset.verify()

    def test_upload_fields_match_categories_and_actual_types(self):
        invoice = next(file for file in self.plan.files if file.category == "发票")
        self.assertFalse(accepts_file("image/*", invoice))
        self.assertTrue(accepts_file("image/png, application/pdf", invoice))
        slots = [dict(category=f.category, accept=".pdf" if f.category == "发票" else "image/*",
                      multiple=False, targetOK=True) for f in reversed(self.plan.files)]
        groups = receipt.upload_groups(slots, self.plan.files)
        self.assertTrue(all(slot["category"] == files[0].category for slot, files in groups))
        slots[0]["category"] = "未标明上传类型"
        with self.assertRaisesRegex(ReceiptStopped, "分类不明确"):
            receipt.upload_groups(slots, self.plan.files)

    def test_image_area_limits_and_types_are_checked_before_upload(self):
        slot=dict(category="验货照片",accept="image/png,image/jpeg",multiple=True,targetOK=True,
                  max_files=30,max_bytes=10*1024*1024)
        with self.assertRaisesRegex(ReceiptStopped,"文件类型"):
            receipt.upload_groups([slot],self.plan.files)  # 合成清单含 PDF，图片区域不能接收。
        images=tuple(file for file in self.plan.files if file.category!="发票")
        self.assertEqual(receipt.upload_groups([slot],images)[0][1],images)
        with self.assertRaisesRegex(ReceiptStopped,"最多接收"):
            receipt.upload_groups([dict(slot,max_files=1)],images)
        with self.assertRaisesRegex(ReceiptStopped,"10 MB"):
            receipt.upload_groups([dict(slot,max_bytes=1)],images)

    def test_layout_preflight_failure_stops_before_upload_or_confirmation(self):
        browser=Mock()
        browser.next_entry.side_effect=[web_row(SUPPLIER),None]
        browser.inspect_details.return_value=(SUPPLIER,(PRODUCT,OTHER))
        for record in self.report["records"]:
            record["supplier"]=SUPPLIER
        browser.upload.side_effect = lambda plan: receipt.ReceiptBrowser.upload(browser, plan)
        browser.preflight_upload.side_effect=ReceiptStopped("上传控件不匹配")
        with redirect_stdout(StringIO()),self.assertRaisesRegex(ReceiptStopped,"上传控件"):
            receipt.run_receipt(browser,self.path,self.report)
        browser.preflight_upload.assert_called_once()
        browser.upload_images.assert_not_called()
        browser.checked_form.assert_not_called()
        browser.finish.assert_not_called()

    def test_form_reads_supplier_without_product_table(self):
        for text in (f"签收\n供应商：{SUPPLIER}\n上传附件", f"供应商名称\n{SUPPLIER}"):
            self.assertEqual(receipt.form_supplier(dict(suppliers=[], text=text)), SUPPLIER)
        self.assertEqual(receipt.form_supplier(dict(suppliers=[], text="上传附件")), "")
        form = dict(suppliers=[SUPPLIER, OTHER_SUPPLIER], text="")
        with self.assertRaisesRegex(ReceiptStopped, "多个供应商"):
            receipt.form_supplier(form)
        form = dict(suppliers=[], text=f"签收单：{SUPPLIER}\n上传附件")
        self.assertEqual(receipt.form_supplier(form, known_suppliers=[SUPPLIER, OTHER_SUPPLIER]), SUPPLIER)

    def test_upload_feedback_requires_each_exact_filename_and_success_status(self):
        done = [dict(name=name, status="success") for name in self.plan.names]
        self.assertFalse(receipt.uploads_complete(done[:-1], self.plan.names))
        self.assertTrue(receipt.uploads_complete(done, self.plan.names))
        done[-1]["status"] = "uploading"
        self.assertFalse(receipt.uploads_complete(done, self.plan.names))
        done[-1]["status"] = "error"
        with self.assertRaisesRegex(ReceiptStopped, "上传失败"):
            receipt.uploads_complete(done, self.plan.names)

    def test_supplier_group_requires_explicit_supplier_metadata(self):
        with self.assertRaisesRegex(ReceiptStopped, "补齐供应商"):
            build_supplier_plan(self.path, self.report, SUPPLIER)
        path, report = synthetic_manifest(self.root, second=PRODUCT, suppliers=(SUPPLIER, SUPPLIER))
        self.assertEqual(len(build_supplier_plan(path, report, SUPPLIER).products), 2)

    def test_uploads_and_signs_matching_order_without_terminal_confirmation(self):
        browser=Mock()
        browser.next_entry.side_effect=[web_row(SUPPLIER),None]
        browser.inspect_details.return_value=(SUPPLIER,(PRODUCT,OTHER))
        for record in self.report["records"]:
            record["supplier"]=SUPPLIER
        with redirect_stdout(StringIO()), patch("builtins.input",side_effect=AssertionError("不得再次询问")):
            receipt.run_receipt(browser,self.path,self.report)
        browser.upload.assert_called_once()
        browser.finish.assert_called_once()
        browser.return_to_list.assert_called_once()

    def test_unexpected_cli_error_has_location_without_private_message(self):
        self.path, self.report = synthetic_manifest(self.root, suppliers=(SUPPLIER, SUPPLIER))
        def failed_browser(*_args, **_kwargs):
            raise AttributeError("private-document-url-and-account", name="missing_receipt_option")
        with patch.object(receipt.shared, "load_school_login_url", return_value="https://login.invalid"), \
             patch.object(receipt.shared, "ask_credentials", return_value={}), \
             patch.object(receipt.shared, "init_driver", return_value=Mock()), \
             patch.object(receipt.shared, "auto_login_if_needed", return_value=True), \
             patch.object(receipt.shared, "ensure_target_page", return_value=True), \
             patch.object(receipt, "ReceiptBrowser", side_effect=failed_browser), redirect_stdout(StringIO()) as output:
            code = receipt.main(["--folder", str(self.path.parent), "--execute"])
        self.assertEqual(code, 2)
        self.assertRegex(output.getvalue(), r"test_order_receipt\.py 第 \d+ 行")
        self.assertIn("属性 missing_receipt_option", output.getvalue())
        self.assertNotIn("private-document-url-and-account", output.getvalue())

    def test_missing_supplier_stops_execute_before_login(self):
        with patch.object(receipt.shared, "ask_credentials") as ask, redirect_stdout(StringIO()) as output:
            self.assertEqual(receipt.main(["--folder", str(self.path), "--execute"]), 2)
        ask.assert_not_called()
        self.assertIn("没有供应商信息", output.getvalue())

    def test_standalone_preflight_without_site_packages_or_browser_handles_duplicates(self):
        path, _ = synthetic_manifest(self.root, second=PRODUCT, suppliers=(SUPPLIER, SUPPLIER))
        before = path.read_bytes()
        result = self.local_check(path)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("2 条同名记录", result.stdout)
        self.assertIn("文件通过 2/2", result.stdout)
        self.assertIn("验货照片", result.stdout)
        self.assertEqual(before, path.read_bytes())

    def test_standalone_preflight_reports_missing_supplier_and_corruption(self):
        self.plan.files[0].path.write_bytes(PNG + b"changed")
        result = self.local_check(self.path)
        self.assertEqual(result.returncode, 2)
        self.assertIn("原表行 2", result.stdout)
        self.assertIn("附件内容与分类清单不一致", result.stdout)
        self.assertIn("缺供应商 2 条", result.stdout)
        self.assertIn("文件通过 1/2", result.stdout)

    def local_check(self, path):
        project = Path(__file__).resolve().parents[1]
        return subprocess.run([sys.executable, "-S", "-B", "receipt_materials.py", "--folder", str(path.parent)],
                              cwd=project, capture_output=True, encoding="utf-8", timeout=10,
                              env={**os.environ, "PYTHONUTF8": "1"})

    def test_cli_preflight_accepts_folder_and_does_not_start_browser(self):
        with patch.object(receipt.shared, "init_driver") as launch, redirect_stdout(StringIO()):
            code = receipt.main(["--folder", str(self.path.parent)])
        self.assertEqual(code, 0)
        launch.assert_not_called()


class ReceiptPageWaitTests(unittest.TestCase):
    """直接覆盖签收页面初始无按钮的路径，不依赖被默认跳过的浏览器测试。"""

    def page(self, read):
        browser = receipt.ReceiptBrowser.__new__(receipt.ReceiptBrowser)
        browser.scope = None
        self.browser = browser
        clock = [0.0]
        browser.read_page_once = lambda: read(clock[0])

        def poll(check, _reason):
            for tick in range(31):
                clock[0] = tick / 4
                result = check()
                if result:
                    return result
            self.fail("签收页面在模拟等待期限内未稳定")

        browser.wait = poll
        with patch.object(receipt.time, "monotonic", side_effect=lambda: clock[0]):
            result = browser.page()
        return result, clock[0]

    def test_initial_empty_list_waits_for_late_receipt_button(self):
        empty = Page((), None, "", ())
        ready = Page(((web_row(SUPPLIER), object()),), None, "", ("rendered-row",))
        result, elapsed = self.page(lambda now: empty if now < 0.5 else ready)
        self.assertIs(result, ready)
        self.assertGreaterEqual(elapsed, 1.5)

    def test_initial_scope_change_restarts_stability_before_locking(self):
        rows = ((web_row(SUPPLIER), object()),)
        initial = receipt.ReceiptPage(rows, None, "", ("row",), (("initial-filter",), ()))
        ready = receipt.ReceiptPage(rows, None, "", ("row",), (("ready-filter",), ()))
        result, elapsed = self.page(lambda now: initial if now < 0.75 else ready)
        self.assertIs(result, ready)
        self.assertGreaterEqual(elapsed, 1.75)
        self.assertEqual(self.browser.scope, ready.scope)

    def test_stable_empty_receipt_page_can_continue_to_later_pages(self):
        empty = Page((), None, "", ())
        result, elapsed = self.page(lambda _now: empty)
        self.assertIs(result, empty)
        self.assertGreaterEqual(elapsed, 3.0)



if __name__ == "__main__":
    unittest.main()
