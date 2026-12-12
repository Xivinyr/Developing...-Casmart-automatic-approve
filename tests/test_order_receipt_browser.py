"""使用断网 Edge 的 data: 页面，真实驱动上传合成文件及签收按钮。"""
import base64
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from attachments.core import Cell, Sheet
from attachments.suppliers import with_suppliers

from selenium import webdriver
from selenium.webdriver.edge.service import Service

import order_receipt as receipt
from receipt_materials import ReceiptStopped, build_supplier_plan, load_manifest
from test_order_receipt import OTHER, OTHER_SUPPLIER, PRODUCT, SUPPLIER, synthetic_manifest


FIXTURE = r"""<!doctype html><meta charset="utf-8">
<main></main>
<script>
window.events = [];
const categories = ['订单截图','支付记录','发票','开箱实物图'];
const first = '合成供应商甲';
const second = '合成供应商乙';
const button = supplier => '<button onclick="openReceipt(\'' + supplier + '\')">签收</button>';
const rows = mode === 'split' ?
    '<tr><td rowspan="2">' + first + '</td><td>合成商品</td><td rowspan="2">' + button(first) + '</td></tr>' +
    '<tr><td>另一个商品</td></tr><tr><td>' + second + '</td><td>合成商品</td><td>' + button(second) + '</td></tr>' :
    '<tr><td>' + first + '</td><td>' + button(first) + '</td></tr>' +
    '<tr><td>' + second + '</td><td>' + button(second) + '</td></tr>';
document.querySelector('main').innerHTML =
    '<table><thead><tr><th>供应商名称</th>' + (mode === 'split' ? '<th>商品名称</th>' : '') +
    '<th>操作</th></tr></thead><tbody>' + rows + '</tbody></table>';
if (mode === 'merged-grid') {
    document.querySelector('main').innerHTML =
        '<table><thead><tr><th>供应商名称</th><th>商品名称</th><th>金额</th><th>备注</th><th>操作</th></tr></thead>' +
        '<tbody><tr><td colspan="5">分组抬头<table><tbody><tr><td>组内说明</td></tr></tbody></table></td></tr>' +
        '<tr><td rowspan="0">' + first + '</td><td>合成商品</td><td colspan="2">合计</td>' +
        '<td rowspan="5">' + button(first) + '</td></tr>' +
        '<tr><td style="display:none"></td><td>另一个商品</td><td colspan="2">合计</td></tr></tbody>' +
        '<tbody><tr><td>' + second + '</td><td>合成商品</td><td colspan="2">合计</td><td>' +
        button(second) + '</td></tr></tbody></table>';
}
if (mode === 'ambiguous-grid') {
    document.querySelector('main tbody').insertAdjacentHTML(
        'afterbegin', '<tr><td colspan="2">混合内容' + button(first) + '</td></tr>');
}
if (['order-sections', 'mixed-headers', 'section-action'].includes(mode)) {
    const select = mode === 'mixed-headers' ? '<td>全选</td>' : '<th>商品信息</th>';
    const section = '<tr><td colspan="6">线下单号：合成示例　日期：合成日期　待签收</td></tr>';
    document.querySelector('main').innerHTML =
        '<table style="width:100%"><thead><tr>' + select + '<th>订单金额</th><th>订单归属</th>' +
        '<th>供应商</th><th>操作</th></tr></thead>' +
        '<tbody>' + section +
        '<tr><td>合成商品<br>另一个商品</td><td>合成金额</td><td>合成课题组</td><td>' + first +
        '</td><td>' + button(first) + '<a>查看详情</a></td></tr></tbody>' +
        '<tbody>' + section +
        '<tr><td>合成商品</td><td>合成金额</td><td>合成课题组</td><td>' + second +
        '</td><td>' + button(second) + '<a>查看详情</a></td></tr></tbody></table>';
    if (mode === 'section-action') {
        document.querySelector('tbody tr td').insertAdjacentHTML('beforeend', button(first));
    }
}
if (mode === 'screenshot-merged-rows') {
    document.querySelector('main').innerHTML =
        '<table style="width:100%"><thead><tr><td>全选</td><th>商品信息</th><th>订单金额</th>' +
        '<th>订单归属</th><th>供应商</th><th>操作</th></tr></thead><tbody>' +
        '<tr><td colspan="7">线下单号：合成示例　日期：合成日期　待签收</td></tr>' +
        '<tr><td><input type="checkbox"></td><td><a>合成商品</a><br>货号：合成货号</td>' +
        '<td rowspan="3">合成金额</td><td rowspan="3">合成课题组</td>' +
        '<td rowspan="3">' + first + '</td><td rowspan="3"><a href="#" onclick="openReceipt(\'' +
        first + '\');return false">签收</a><br><a>查看详情</a></td></tr>' +
        '<tr><td></td><td><a>另一个商品</a><br>品牌：合成品牌</td></tr>' +
        '<tr><td></td><td><a>第三商品</a><br>规格：合成规格</td></tr></tbody></table>';
}
if (mode === 'button-only' || mode === 'supplier-only' || mode === 'delayed') {
    document.querySelector('main').innerHTML = '<div><button disabled>签收</button>' +
        (mode === 'delayed' ? '' : button(first)) + '</div>';
    if (mode === 'delayed') {
        setTimeout(() => document.querySelector('main div').insertAdjacentHTML('beforeend', button(first)), 500);
    }
}
if (mode === 'next-page') {
    document.querySelector('main').innerHTML =
        '<div id="entries"></div><div class="el-pagination"><button class="btn-prev">上一页</button>' +
        '<ul class="el-pager"><li class="active">1</li></ul><button class="btn-next">下一页</button></div>';
    const showPage = page => {
        document.querySelector('#entries').innerHTML = page === 1 ?
            '<table><tbody><tr><td colspan="6">已签收</td></tr></tbody></table>' : button(first);
        document.querySelector('.active').textContent = page;
        document.querySelector('.btn-prev').disabled = page === 1;
        document.querySelector('.btn-next').disabled = page === 2;
    };
    document.querySelector('.btn-prev').onclick = () => showPage(1);
    document.querySelector('.btn-next').onclick = () => showPage(2);
    showPage(1);
}

if (mode === 'async-filter-bootstrap' || mode === 'async-receipt-frame') {
    document.querySelector('main').innerHTML = '<section id="filters"></section><section id="entries"></section>';
    window.bootstrap = () => {
        document.querySelector('#filters').innerHTML = '<input id="supplier-filter" value=""><select id="group-filter"><option value="all">全部</option></select>';
        if (mode === 'async-receipt-frame') {
            const frame = document.createElement('iframe');
            frame.srcdoc = '<button onclick="parent.openReceipt(\'' + first + '\')">签收</button>';
            document.querySelector('#entries').append(frame);
        } else {
            document.querySelector('#entries').innerHTML = button(first);
        }
    };
    setTimeout(() => window.bootstrap(), 700);
}
if (mode === 'async-filter-default') {
    const filter = document.createElement('input');
    filter.id = 'supplier-filter';
    document.querySelector('main').prepend(filter);
    setTimeout(() => filter.value = '合成默认筛选', 600);
}
function openReceipt(supplier) {
    events.push(['open', supplier]);
    const box = document.createElement('div');
    box.className = 'el-dialog';
    const vendor = mode === 'wrong-supplier' ? second : supplier;
    const item = mode === 'unmatched' ? '无材料商品' : '另一个商品';
    let info = mode === 'split' ?
        '<div class="el-table"><table><thead><tr><th>供应商</th><th>商品名称</th></tr></thead></table>' +
        '<table><tbody><tr><td rowspan="2">' + vendor + '</td><td>合成商品</td></tr>' +
        '<tr><td>' + item + '</td></tr></tbody></table></div>' :
        '<p>供应商：' + vendor + '</p><table><thead><tr><th>商品名称</th></tr></thead>' +
        '<tbody><tr><td>合成商品</td></tr><tr><td>' + item + '</td></tr></tbody></table>';
    if (mode === 'merged-grid') {
        info = '<p>供应商：' + vendor + '</p><table><thead><tr><th>商品名称</th><th>金额</th><th>备注</th></tr></thead>' +
            '<tbody><tr><td>合成商品</td><td colspan="2">合计</td></tr>' +
            '<tr><td>' + item + '</td><td colspan="2">合计</td></tr></tbody></table>';
    }
    if (mode === 'ambiguous-detail-grid') {
        info = '<table><thead><tr><th>商品名称</th><th>备注</th></tr></thead>' +
            '<tbody><tr><td colspan="2">合成商品</td></tr></tbody></table>';
    }
    if (mode === 'supplier-only') info = '<p>供应商名称：' + vendor + '</p>';
    if (mode === 'multiple-suppliers') info = '<p>供应商：' + first + '</p><p>供应商：' + second + '</p>';
    box.innerHTML = '<h2>单据签收</h2>' + info +
        '<div class="fields"></div><ul class="files"></ul><button class="final" disabled>签收</button>';
    if (mode === 'paginated') box.insertAdjacentHTML('beforeend', '<div class="el-pagination">下一页</div>');
    const list = box.querySelector('.files');
    function addStatus(name, status) {
        const row = document.createElement('li');
        row.className = 'el-upload-list__item';
        row.dataset.uploadStatus = status;
        const label = document.createElement('span');
        label.className = 'el-upload-list__item-name';
        label.textContent = name;
        row.append(label);
        list.append(row);
        return row;
    }
    if (mode === 'existing') addStatus('synthetic-existing.png', 'success');
    const slots = mode === 'split' ? categories : [''];
    const final = box.querySelector('.final');
    slots.forEach((category, index) => {
        const input = document.createElement('input');
        input.id = 'upload-' + index;
        input.type = 'file';
        input.style.display = 'none';
        input.multiple = category !== '发票';
        input.accept = category === '发票' ? 'application/pdf' : category ? 'image/*' : 'image/*,application/pdf';
        const label = document.createElement('label');
        label.htmlFor = input.id;
        label.textContent = category || '上传附件';
        input.onchange = () => {
            const files = [...input.files].map(file => file.name);
            events.push(['upload', category, files]);
            files.forEach(name => {
                const row = addStatus(name, 'uploading');
                setTimeout(() => {
                    row.dataset.uploadStatus = mode === 'failed' ? 'error' : 'success';
                    final.disabled = list.querySelectorAll('[data-upload-status="success"]').length !== 7;
                }, 140);
            });
        };
        box.querySelector('.fields').append(label, input);
    });
    final.onclick = () => {
        events.push(['finish', supplier]);
        box.remove();
        const message = document.createElement('div');
        message.setAttribute('role', 'status');
        message.textContent = mode === 'uncertain' ? '操作已提交' : '签收成功';
        document.body.append(message);
    };
    document.body.append(box);
}
</script>"""


class FixtureBrowser(receipt.ReceiptBrowser):
    def guard(self):
        self.guard_receipt()

    def enter(self, path):
        self.driver.switch_to.default_content()
        for index in path:
            frames = self.driver.find_elements("css selector", "iframe,frame")
            self.driver.switch_to.frame(frames[index])
            assert self.driver.execute_script("return location.origin") == "null"

    def guard_receipt(self):
        assert self.driver.current_url.startswith("data:text/html;")
        assert self.driver.window_handles == [self.window]
        self.driver.switch_to.default_content()


@unittest.skipUnless(os.environ.get("CASMART_RECEIPT_BROWSER_TEST") == "1", "需显式开启本机 Edge 合成签收测试")
class ReceiptBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        options = webdriver.EdgeOptions()
        options.add_argument("--headless=new")
        options.add_argument("--no-first-run")
        options.add_argument("--disable-background-networking")
        cls.driver = webdriver.Edge(service=Service(os.environ["CASMART_TEST_EDGEDRIVER"]), options=options)
        cls.addClassCleanup(cls.driver.quit)
        cls.driver.execute_cdp_cmd("Network.enable", {})
        cls.driver.execute_cdp_cmd("Network.emulateNetworkConditions",
            {"offline": True, "latency": 0, "downloadThroughput": 0, "uploadThroughput": 0})

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path, report = synthetic_manifest(temp.name, suppliers=(SUPPLIER, SUPPLIER))
        self.manifest, self.report = path, report
        self.plan = build_supplier_plan(path, report, SUPPLIER, [PRODUCT, OTHER])

    def start(self, mode):
        html = "<script>const mode=" + json.dumps(mode) + ";</script>" + FIXTURE
        url = "data:text/html;charset=utf-8;base64," + base64.b64encode(html.encode()).decode("ascii")
        self.driver.get(url)
        return FixtureBrowser(self.driver, timeout=5, supplier_names={SUPPLIER, OTHER_SUPPLIER})

    def events(self):
        return self.driver.execute_script("return window.events")

    def execute(self, browser):
        entry = browser.first_entry()
        with patch.object(browser, "next_entry", side_effect=[entry, None]), patch.object(browser, "return_to_list"):
            return receipt.run_receipt(browser, self.manifest, self.report)

    def test_upload_all_and_confirm_same_order_for_single_and_split_forms(self):
        for mode in ("single", "split"):
            with self.subTest(mode=mode), redirect_stdout(StringIO()) as output:
                browser = self.start(mode)
                self.execute(browser)
                events = self.events()
                self.assertEqual(events[0], ["open", SUPPLIER])
                self.assertEqual(events[-1], ["finish", SUPPLIER])
                sent = [item for item in events if item[0] == "upload"]
                self.assertCountEqual([name for _, _, names in sent for name in names], self.plan.names)
                if mode == "split":
                    self.assertCountEqual([label for _, label, _ in sent], {file.category for file in self.plan.files})
                    for _, label, names in sent:
                        self.assertEqual(names, [file.path.name for file in self.plan.files if file.category == label])
                self.assertIn("签收成功", output.getvalue())

    def test_merged_grid_with_supplier_enriched_legacy_manifest(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path, _report = synthetic_manifest(temp.name)
        self.manifest, self.report = load_manifest(path)
        sheet = Sheet("原采购表", {(1, 1): Cell("*商品名称"), (1, 11): Cell("*供应商名称"),
            (2, 1): Cell(PRODUCT), (2, 11): Cell(SUPPLIER), (3, 1): Cell(OTHER), (3, 11): Cell(SUPPLIER)})
        self.report, matched = with_suppliers(self.report, [sheet])
        self.assertEqual(matched, 2)
        with redirect_stdout(StringIO()):
            browser = self.start("merged-grid")
            self.execute(browser)
        self.assertEqual([event[0] for event in self.events()], ["open", "upload", "finish"])
        self.assertEqual(self.events()[-1], ["finish", SUPPLIER])

    def test_button_can_open_without_list_headers(self):
        with redirect_stdout(StringIO()):
            browser = self.start("button-only")
            with patch.object(browser, "table_rows", side_effect=AssertionError("不应解析列表列数")):
                self.execute(browser)
        self.assertEqual(self.events()[-1], ["finish", SUPPLIER])

    def test_order_sections_may_span_more_columns_than_header(self):
        for mode in ('order-sections', 'mixed-headers'):
            with self.subTest(mode=mode), redirect_stdout(StringIO()):
                browser = self.start(mode)
                self.execute(browser)
                self.assertEqual(self.events()[0], ["open", SUPPLIER])
                self.assertEqual(self.events()[-1], ["finish", SUPPLIER])
                uploaded = [name for event in self.events() if event[0] == "upload" for name in event[2]]
                self.assertCountEqual(uploaded, self.plan.names)

    def test_screenshot_style_merged_rows_open_visible_receipt_link(self):
        browser = self.start("screenshot-merged-rows")
        with redirect_stdout(StringIO()), patch.object(
                browser, "table_rows", side_effect=AssertionError("无需解析合并行的商品列")):
            self.execute(browser)
        self.assertEqual([event[0] for event in self.events()], ["open", "upload", "finish"])

    def test_initial_scope_can_finish_async_filter_controls_and_defaults(self):
        for mode in ("async-filter-bootstrap", "async-filter-default"):
            with self.subTest(mode=mode), redirect_stdout(StringIO()):
                browser = self.start(mode)
                self.execute(browser)
                self.assertEqual([event[0] for event in self.events()], ["open", "upload", "finish"])

    def test_initially_blank_page_can_load_receipt_iframe(self):
        browser = self.start("async-receipt-frame")
        with redirect_stdout(StringIO()):
            self.execute(browser)
        self.assertEqual([event[0] for event in self.events()], ["open", "upload", "finish"])

    def test_changed_filter_with_same_verified_entry_does_not_block_click(self):
        browser = self.start("async-filter-bootstrap")
        entry = browser.first_entry()
        self.driver.execute_script("document.querySelector('#supplier-filter').value = '另一个筛选'")
        browser.open_receipt(entry)
        self.assertEqual(self.events(), [["open", SUPPLIER]])

    def test_unrelated_frame_does_not_change_root_receipt_scope(self):
        browser = self.start("single")
        entry = browser.first_entry()
        self.driver.execute_script("const f=document.createElement('iframe'); f.srcdoc='<p>合成辅助区域</p>'; document.body.append(f)")
        browser.open_receipt(entry)
        self.assertEqual(self.events(), [["open", SUPPLIER]])

    def test_supplier_only_form_is_skipped_without_complete_product_details(self):
        with redirect_stdout(StringIO()):
            browser = self.start("supplier-only")
            self.execute(browser)
        self.assertEqual(self.events(), [["open", SUPPLIER]])

    def test_unsafe_detail_stops_before_upload(self):
        for mode, reason in (("existing", "已经有附件"), ("multiple-suppliers", "多个供应商")):
            with self.subTest(mode=mode), redirect_stdout(StringIO()):
                browser = self.start(mode)
                with self.assertRaisesRegex(ReceiptStopped, reason):
                    self.execute(browser)
                self.assertEqual(self.events(), [["open", SUPPLIER]])

    def test_supplier_heading_and_detail_table_must_agree(self):
        browser = self.start("split")
        browser.open_receipt(browser.first_entry())
        self.driver.execute_script("""
            document.querySelector('.el-dialog').insertAdjacentHTML('afterbegin',
                '<p>供应商：合成供应商乙</p>');
        """)
        with self.assertRaisesRegex(ReceiptStopped, "多个供应商"):
            browser.inspect_details()
        self.assertEqual(self.events(), [["open", SUPPLIER]])

    def test_supplier_changed_after_upload_is_not_signed(self):
        browser = self.start("single")
        original = browser.upload

        def upload(plan):
            original(plan)
            self.driver.execute_script("document.querySelector('.el-dialog p').textContent = '供应商：合成供应商乙'")

        with patch.object(browser, "upload", side_effect=upload), redirect_stdout(StringIO()), \
                self.assertRaisesRegex(ReceiptStopped, "供应商.*变化"):
            self.execute(browser)
        self.assertEqual([event[0] for event in self.events()], ["open", "upload"])

    def test_late_button_is_waited_for_before_exiting(self):
        with redirect_stdout(StringIO()):
            browser = self.start("delayed")
            self.execute(browser)
        self.assertEqual(self.events()[-1], ["finish", SUPPLIER])

    def test_first_available_button_can_be_on_later_page(self):
        with redirect_stdout(StringIO()):
            browser = self.start("next-page")
            self.execute(browser)
        self.assertEqual(self.events()[-1], ["finish", SUPPLIER])

    def test_upload_error_does_not_reach_final_confirmation(self):
        browser = self.start("failed")
        with redirect_stdout(StringIO()):
            with self.assertRaisesRegex(ReceiptStopped, "上传失败"):
                self.execute(browser)
        self.assertEqual([event[0] for event in self.events()], ["open", "upload"])

    def test_ambiguous_completion_causes_no_retry(self):
        browser = self.start("uncertain")
        with redirect_stdout(StringIO()):
            with self.assertRaisesRegex(ReceiptStopped, "未看到明确"):
                self.execute(browser)
        self.assertEqual([event[0] for event in self.events()], ["open", "upload", "finish"])


if __name__ == "__main__":
    unittest.main()
