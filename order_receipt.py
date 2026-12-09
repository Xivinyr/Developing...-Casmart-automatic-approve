"""逐单核对本批次供应商和商品，自动上传签收，直至没有匹配的待签收单。"""
import argparse
from pathlib import Path
from dataclasses import dataclass, replace
import re
import sys
import time
import tkinter as tk
import traceback
from tkinter import filedialog
from urllib.parse import urlsplit

from selenium.common.exceptions import NoSuchFrameException, StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

import songshen as shared
from order_list import (MAX_SCAN_PAGES, LOADING, PAGERS, Order, Page, OrderListBrowser,
                        OrderListStopped, PROJECT, PRODUCT_COLUMNS, SUPPLIER_HEADERS, product_key)
from attachments.suppliers import enrich_manifest
from receipt_uploads import READ_CASMART_IMAGE_FORM, image_gallery, image_receipts_match
from receipt_workflow import READ_WORKFLOW
from receipt_batch import READ_ENTRY, READ_DETAIL_TABLES, READ_RECEIPT_SCOPE, match_batch_plan
from receipt_materials import (REQUIRED, ReceiptStopped, accepts_file, build_plan,
                              catalog, load_manifest, record_supplier)


ROW_LABELS = frozenset({"签收", "签收单据", "订单签收"})
FINAL_LABELS = ("签收", "确认签收", "提交签收")
UPLOAD_WAIT = 90
# 签收独立等待列表异步渲染，不依赖自动送审模块的空页处理参数。
RECEIPT_LIST_STABLE_SECONDS = 1.0
RECEIPT_EMPTY_RECHECK_SECONDS = 3.0

# 仅从有明确签收操作的可见表单读取上传状态。file input 本身可以由上传组件隐藏。
READ_RECEIPT_FORM = r"""
const [labels, fullPage, supplierLabels] = arguments;
const visible = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
const buttonSelector = 'button,a,[role="button"],.el-button,.ant-btn,.layui-btn,[onclick]';
const dialogSelector = 'dialog,[role="dialog"],.el-dialog,.ant-modal,.layui-layer-dialog,.layui-layer-page';
if (document.readyState !== 'complete') return [];
const roots = new Set([...document.querySelectorAll('input[type="file"]')].map(field =>
    field.closest(dialogSelector) || field.closest('form,.el-form') ||
    (fullPage && (field.closest('main') || document.body))).filter(root => root && visible(root)));
const forms = [];
for (const root of roots) {
    if ([...root.querySelectorAll('.el-loading-mask,.ant-spin-spinning,[aria-busy="true"]')].some(visible)) continue;
    const buttons = [...root.querySelectorAll(buttonSelector)].filter(e =>
        visible(e) && labels.includes((e.innerText || e.title || e.getAttribute('aria-label') || '').replace(/\s/g, '')) &&
        !e.parentElement.closest('button,a,[role="button"],.el-button,.ant-btn,.layui-btn'));
    if (!buttons.length) continue;
    const files = [...root.querySelectorAll('.el-upload-list__item,.ant-upload-list-item,[data-upload-name]')]
        .filter(visible).map(item => {
            const label = item.querySelector('.el-upload-list__item-name,.el-upload-list__item-file-name,.ant-upload-list-item-name');
            const name = item.dataset.uploadName || (label && (label.title || label.innerText)) || '';
            let status = item.dataset.uploadStatus || item.dataset.status || '';
            if (item.matches('.is-success,.ant-upload-list-item-done')) status = 'success';
            if (item.matches('.is-fail,.is-error,.ant-upload-list-item-error')) status = 'error';
            return {name: name.trim(), status};
        });
    const inputs = [...root.querySelectorAll('input[type="file"]')].map(input => {
        const field = input.closest('.el-form-item,.ant-form-item,.layui-form-item,[data-upload-category]');
        const label = input.labels?.[0] || field?.querySelector('.el-form-item__label,.ant-form-item-label,label');
        const category = field?.dataset.uploadCategory || label?.innerText || '';
        return {input, accept: input.accept, multiple: input.multiple, selected: input.files.length,
            category: category.trim().replace(/[：:]$/, '').trim(),
            // 表单显式指向站外时，不把材料交给该控件。
            targetOK: !input.form || new URL(input.form.action, location.href).origin === location.origin};
    });
    const isHeader = (label, titles) => titles.includes(label.replace(/[\s：:]/g, ''));
    const suppliers = [];
    // 读取明确标注的供应商字段。商品表的列数和合并方式不参与附件归属判断。
    for (const label of root.querySelectorAll('label,td,th,dt,span,.el-form-item__label,.ant-form-item-label')) {
        if (!visible(label) || label.closest('thead') || !isHeader(label.innerText, supplierLabels)) continue;
        const field = label.closest('.el-form-item,.ant-form-item,.layui-form-item');
        const content = field?.querySelector('.el-form-item__content,.ant-form-item-control,.layui-input-block');
        const value = label.control || content || label.nextElementSibling;
        if (value && visible(value)) suppliers.push(value.value || value.innerText || '');
    }
    forms.push({root, text: root.innerText, suppliers, buttons, inputs, files});
}
return forms;
"""


def labelled_names(text, labels, *, require_colon=False):
    pattern = r"(?:^|\n)[ \t]*(?:" + "|".join(map(re.escape, sorted(labels, key=len, reverse=True)))
    separator = r"[:：][ \t]*" if require_colon else r"(?:[:：][ \t]*|\n[ \t]*|\t)"
    pattern += r")[ \t]*" + separator + r"([^\n\t]+)"
    return re.findall(pattern, text)


def form_supplier(form, supplier_labels=SUPPLIER_HEADERS, known_suppliers=()):
    values = form["suppliers"] or labelled_names(form["text"], supplier_labels, require_colon=True)
    if not values and known_suppliers:
        text = product_key(form["text"])
        values = [name for name in known_suppliers if product_key(name) in text]
    if not values:
        values = labelled_names(form["text"], supplier_labels)
    shown = {product_key(value) for value in values if value.strip()}
    if len(shown) > 1:
        raise ReceiptStopped("签收表单出现多个供应商名称，请先核对。")
    return next(iter(shown), "")


def uploads_complete(rows, names):
    actual = [row["name"] for row in rows]
    if any(row["status"].lower() in {"error", "fail", "failed"} for row in rows):
        raise ReceiptStopped("页面报告附件上传失败，请在网页核对。")
    named = [name for name in actual if name]
    if len(set(named)) != len(named) or set(named).difference(names):
        raise ReceiptStopped("页面出现无法对应的附件或重名文件，请人工核对。")
    return set(actual) == set(names) and all(row["status"].lower() in {"success", "done"} for row in rows)


def upload_groups(slots, files):
    """单个附件区接收全部材料，分开的栏位必须逐类标明名称。"""
    if len(slots) == 1:
        groups = [(slots[0], files)]
    else:
        by_category = {slot["category"]: slot for slot in slots}
        if len(by_category) != len(slots) or set(by_category) != set(REQUIRED):
            raise ReceiptStopped("多个上传区的分类不明确，需要先核对真实网页布局。")
        groups = [(by_category[category], tuple(file for file in files if file.category == category))
                  for category in REQUIRED]
    for slot, group in groups:
        if not slot["targetOK"]:
            raise ReceiptStopped("无法确认上传控件属于 Casmart。")
        if len(group) > 1 and not slot["multiple"]:
            raise ReceiptStopped("该上传区不能一次接收对应分类的多个文件。")
        if any(not accepts_file(slot["accept"], file) for file in group):
            raise ReceiptStopped("网页上传区不接受清单中的文件类型，请核对 PDF 或图片要求。")
        if slot.get("max_files") is not None and len(group) > slot["max_files"]:
            raise ReceiptStopped(f"网页图片区最多接收 {slot['max_files']} 张，本次有 {len(group)} 张。")
        if slot.get("max_bytes") is not None and any(file.size > slot["max_bytes"] for file in group):
            raise ReceiptStopped("网页验货照片要求每张不超过 10 MB，请先处理过大的图片。")
    return groups


@dataclass(frozen=True)
class ReceiptPage(Page):
    # 将本次读取的范围与页面内容一起等待稳定，避免提前锁住未完成初始化的控件。
    scope: tuple = ()


class ReceiptBrowser(OrderListBrowser):
    """直接定位签收入口，进入表单后读取供应商。"""
    row_labels = ROW_LABELS
    operation = "签收"
    require_supplier = False

    def __init__(self, driver, product_column=None, timeout=shared.WAIT_TIME, *, supplier_column=None, supplier_names=()):
        super().__init__(driver, product_column, timeout, supplier_column=supplier_column)
        self.list_url = driver.current_url
        self.open_url = None
        self.image_uploads = []
        self.failed_messages = set()
        self.supplier_names = tuple(supplier_names)

    def read_page_once(self):
        self.guard()
        scopes, candidates = [], []
        for path in self.contexts():
            driver = self.driver
            if (driver.execute_script("return document.readyState") != "complete"
                    or shared.find_visible_elements(driver, By.CSS_SELECTOR, LOADING)):
                return None
            scopes.append((path, driver.execute_script(READ_RECEIPT_SCOPE)))
            buttons = self.actions(driver.find_element(By.TAG_NAME, "body"), self.row_labels)
            pagers = shared.find_visible_elements(driver, By.CSS_SELECTOR, PAGERS)
            if len(pagers) > 1:
                raise ReceiptStopped("存在多个分页控件，请先核对采购列表。")
            if not buttons and not pagers:
                continue
            rows = []
            for button in buttons:
                # 只保存按钮周围的可见内容以核对刷新，无需展开表格的任何列。
                identity = driver.execute_script(READ_ENTRY, button)
                order = Order(("签收入口", "单据抬头", "入口地址", "入口操作", "入口标识"), tuple(identity), "", True)
                rows.append((order, button))
            pager = pagers[0] if pagers else None
            marker = "|".join(element.text for element in pager.find_elements(By.CSS_SELECTOR,
                ".el-pager .active,.el-pager .is-active,.ant-pagination-item-active,.layui-laypage-curr")) if pager else ""
            rendered = tuple((row.id, row.text) for row in driver.find_elements(By.CSS_SELECTOR, "tbody tr,[role=row]")
                             if row.is_displayed())
            candidates.append((path, Page(tuple(rows), pager, marker, rendered)))
        if len(candidates) > 1:
            raise ReceiptStopped("多个页面区域都有签收入口或分页，请先核对。")
        path, page = candidates[0] if candidates else ((), Page((), None, "", ()))
        # 只核对签收列表及其祖先页面；无关辅助 iframe 的出现不改变签收范围。
        relevant = tuple((context, state) for context, state in scopes
                         if path[:len(context)] == context)
        scope = relevant, path
        if self.scope is not None and scope != self.scope:
            raise ReceiptStopped("筛选或分页范围发生变化，请重新运行签收。")
        self.enter(path)
        if not page.pager and self.driver.execute_script(r"""
            return [...document.querySelectorAll('button,a,[role=button]')].some(element =>
                element.getClientRects().length &&
                ['上一页','下一页','上页','下页'].includes(element.innerText.replace(/\s/g, '')));
        """):
            raise ReceiptStopped("分页控件无法识别，请先核对列表。")
        # 相邻空页没有行可比较；稳定的新页码也是空页翻页完成的依据。
        rendered = page.rendered + (("empty-page", page.marker),) if not page.rows and page.marker else page.rendered
        return ReceiptPage(page.rows, page.pager, page.marker, rendered, scope)

    def page(self, changed=None):
        previous, since = None, None

        def stable():
            nonlocal previous, since
            current = self.read_page_once()
            if current is None or changed is not None and not changed(current):
                previous, since = None, None
                return False
            scope = getattr(current, "scope", None)
            key = scope, current.content, current.marker, current.rendered
            now = time.monotonic()
            if key != previous:
                previous, since = key, now
            seconds = RECEIPT_LIST_STABLE_SECONDS if current.rows else RECEIPT_EMPTY_RECHECK_SECONDS
            if now - since < seconds:
                return False
            # 初始加载允许控件、默认值和列表所在 iframe 完成渲染；稳定后才锁定范围。
            if scope is not None:
                self.scope = scope
            return current

        return self.wait(stable, "签收入口或分页未稳定，请核对页面加载状态。")

    def scan(self):
        """支持翻页；无签收入口时再查一页，连续两页为空即结束。"""
        self.guard()
        self.require_no_dialog()
        page = self.first_page()
        rows, seen, empty_pages = [], set(), 0
        for number in range(1, MAX_SCAN_PAGES + 1):
            key = ("marker", page.marker) if page.marker else ("content", page.content)
            if key in seen:
                raise ReceiptStopped("签收分页内容重复，无法确认完整范围。")
            seen.add(key)
            rows.extend(replace(order, page=number, position=position)
                        for position, (order, _button) in enumerate(page.rows, 1))
            empty_pages = 0 if page.rows else empty_pages + 1
            if empty_pages >= 2:
                return tuple(rows)
            next_page = self.move("next", page)
            if next_page is None:
                return tuple(rows)
            page = next_page
        raise ReceiptStopped("超过扫描页数，未确认全部签收入口。")

    def next_entry(self, visited):
        """发现当前页首个未核对入口就返回，只有本页检查完才访问下一页。"""
        self.guard()
        self.require_no_dialog()
        page = self.first_page()
        seen, empty_pages = set(), 0
        for number in range(1, MAX_SCAN_PAGES + 1):
            key = ("marker", page.marker) if page.marker else ("content", page.content)
            if key in seen:
                raise ReceiptStopped("签收分页内容重复，无法确认完整范围。")
            seen.add(key)
            fingerprints = [order.fingerprint for order, _button in page.rows]
            if len(set(fingerprints)) != len(fingerprints):
                raise ReceiptStopped("有无法区分的重复签收入口，请先核对列表。")
            for position, (order, _button) in enumerate(page.rows, 1):
                if order.fingerprint not in visited:
                    print(f"第 {number} 页发现待核对的签收条目，先处理当前页。", flush=True)
                    return replace(order, page=number, position=position)
            empty_pages = 0 if page.rows else empty_pages + 1
            if empty_pages >= 2:
                return None
            # 有入口但已逐一跳过/签收的页面也须继续查后页，不重新打开旧入口。
            next_page = self.move("next", page)
            if next_page is None:
                return None
            print(f"第 {number} 页已检查完，继续检查下一页。", flush=True)
            page = next_page
        raise ReceiptStopped("超过扫描页数，未确认其余签收入口。")

    def first_entry(self):
        return self.next_entry(set())

    def guard_receipt(self):
        d = self.driver
        if self.alert() is not None:
            raise ReceiptStopped("网页出现需人工处理的确认弹窗，请检查当前单据。")
        if d.current_window_handle != self.window or d.window_handles != [self.window]:
            raise ReceiptStopped("签收打开了其他窗口，暂停以供人工核对。")
        d.switch_to.default_content()
        url = urlsplit(d.current_url)
        if (url.scheme != "https" or url.hostname != "member.casmart.com.cn"
                or url.port not in (None, 443) or url.username is not None):
            raise ReceiptStopped("已离开 Casmart 会员中心，停止签收。")

    def read_form(self, supplier=None):
        self.guard_receipt()
        forms = []
        suppliers = SUPPLIER_HEADERS | ({self.supplier_column} if self.supplier_column else set())
        for path in self.contexts():
            # 完整页面只有在行按钮引起页面跳转后才允许作为签收区域。
            full_page = self.driver.execute_script("return location.href") != self.open_url
            native = self.driver.execute_script(READ_CASMART_IMAGE_FORM, FINAL_LABELS, full_page, sorted(suppliers))
            found = native or self.driver.execute_script(READ_RECEIPT_FORM, FINAL_LABELS, full_page, sorted(suppliers))
            for form in found:
                forms.append((path, form))
        if len(forms) > 1:
            raise ReceiptStopped("页面上有多个可能的签收表单，无法唯一定位。")
        if not forms:
            return None
        path, form = forms[0]
        self.enter(path)
        details = self.driver.execute_script(READ_DETAIL_TABLES, form["root"],
            sorted(PRODUCT_COLUMNS | {"商品信息"}), sorted(suppliers))
        if not form["suppliers"]:
            form["suppliers"] = details["suppliers"]
        form["supplier_name"] = form_supplier(form, suppliers)
        form["products"] = tuple(map(product_key, details["products"]))
        if not form["supplier_name"]:
            return None
        if supplier is not None and form["supplier_name"] != product_key(supplier):
            raise ReceiptStopped("签收表单上的供应商在核对后发生变化。")
        if len(form["buttons"]) != 1:
            raise ReceiptStopped("签收表单的最终签收按钮不唯一，请先核对页面。")
        # 原生上传可以对隐藏 input 工作，因此也确认没有其他弹窗挡在表单上面。
        blockers = self.modals()
        self.enter(path)
        if len(blockers) > 1 or blockers and (
                blockers[0][0] != path or not self.driver.execute_script(
                    "return arguments[0].contains(arguments[1])", blockers[0][1], form["root"])):
            raise ReceiptStopped("网页另有活动弹窗，暂停上传或签收。")
        return path, form

    def wait(self, read, reason, timeout=None):
        try:
            return WebDriverWait(self.driver, self.timeout if timeout is None else timeout, poll_frequency=0.25,
                ignored_exceptions=(StaleElementReferenceException, NoSuchFrameException)).until(lambda _: read())
        except TimeoutException as exc:
            raise ReceiptStopped(reason) from exc

    def open_receipt(self, order):
        button, _page = self.row_action(order)
        self.open_url = self.driver.execute_script("return location.href")
        self.click_once(button)

    def inspect_supplier(self):
        previous = None

        def stable():
            nonlocal previous
            state = self.read_form()
            supplier = state[1]["supplier_name"] if state else None
            if supplier and supplier == previous:
                return supplier
            previous = supplier
            return False

        return self.wait(stable, "未读到签收表单的供应商名称，请检查页面。")

    def inspect_details(self):
        previous, since = None, None

        def stable():
            nonlocal previous, since
            state = self.read_form()
            if not state:
                previous, since = None, None
                return False
            form = state[1]
            details = form["supplier_name"], form["products"]
            now = time.monotonic()
            if details != previous:
                previous, since = details, now
            seconds = RECEIPT_LIST_STABLE_SECONDS if details[1] else RECEIPT_EMPTY_RECHECK_SECONDS
            return details if now - since >= seconds else False

        return self.wait(stable, "签收表单的供应商及商品明细尚未稳定。")

    def return_to_list(self):
        """每单结束后重新读取列表，不复用签收前的分页位置和按钮。"""
        self.guard_receipt()
        self.driver.get(self.list_url)
        self.open_url = None
        self.image_uploads = []
        self.failed_messages = set()
        # 沿用初始筛选范围，跳转后的真实筛选变化仍须停止。
        self.page()

    def checked_form(self, plan):
        state = self.read_form(plan.supplier)
        if state and plan.web_products and state[1]["products"] != plan.web_products:
            raise ReceiptStopped("签收表单上的商品明细在核对后发生变化。")
        return state

    def preflight_upload(self, plan):
        """先核对真实上传区、文件和单据归属；上传前还会重复核对。"""
        _path, form = self.wait(lambda: self.checked_form(plan), "无法再次核对该供应商的签收表单。")
        if form["files"] or any(slot["selected"] for slot in form["inputs"]):
            raise ReceiptStopped("签收表单已经有附件，请先在网页核对，避免重复上传。")
        groups = upload_groups(form["inputs"], plan.files)
        if not all(slot["input"].is_enabled() for slot, _files in groups):
            raise ReceiptStopped("签收页有上传区尚不可用。")
        for product in plan.products:
            for file in product.files:
                file.verify()
        return form, groups

    def upload(self, plan):
        form, groups = self.preflight_upload(plan)
        if form.get("layout") == "casmart-inspection-images":
            return self.upload_images(plan)
        sent = ()
        for index, (original, files) in enumerate(groups):
            # 上传一组后页面可能重绘，下一组重新核对商品及控件。
            state = self.checked_form(plan)
            if not state:
                raise ReceiptStopped("上传前签收页面发生变化。")
            current = upload_groups(state[1]["inputs"], plan.files)
            if len(current) != len(groups) or current[index][0]["category"] != original["category"]:
                raise ReceiptStopped("上传区在处理中发生变化，请人工核对。")
            slot = current[index][0]
            if slot["selected"] or not slot["input"].is_enabled() or not uploads_complete(state[1]["files"], sent):
                raise ReceiptStopped("上传区或已上传文件在处理中发生变化，请人工核对。")
            for file in files:
                file.verify()
            # 每组只上传一次。不确定时保留页面，避免重复发送。
            slot["input"].send_keys("\n".join(str(file.path) for file in files))
            sent += tuple(file.path.name for file in files)
            self.wait(lambda: self.verified_upload(plan, sent),
                "未能逐个确认附件上传成功，请检查网页。程序尚未点击最终签收。", timeout=UPLOAD_WAIT)

    def upload_images(self, plan):
        """真实网页的图库不保留文件名，逐张上传并等待唯一的新成功图片。"""
        self.image_uploads = []
        for number, file in enumerate(plan.files, 1):
            state = self.checked_form(plan)
            if not state or state[1].get("layout") != "casmart-inspection-images":
                raise ReceiptStopped("验货图片区在上传期间发生变化。")
            path, form = state
            if not image_receipts_match(form["files"], self.image_uploads):
                raise ReceiptStopped("验货图片区在上传期间出现额外或被替换的图片。")
            slot = upload_groups(form["inputs"], plan.files)[0][0]
            if not slot["input"].is_enabled():
                raise ReceiptStopped("验货图片上传控件不可用。")
            # 清除本程序上一次已确认的本地文件选择，不影响已上传的图库图片。
            if slot["selected"] and not self.driver.execute_script(
                    "arguments[0].value='';return arguments[0].files.length===0", slot["input"]):
                raise ReceiptStopped("无法清除上一次已确认的本地文件选择。")
            file.verify()
            old_messages = self.messages()
            self.enter(path)
            slot["input"].send_keys(str(file.path))

            def received():
                messages = self.messages()
                new_messages = [value for key, value in messages.items() if old_messages.get(key) != value]
                if any("上传失败" in value or "上传文件失败" in value for value in new_messages):
                    raise ReceiptStopped("网页报告验货照片上传失败，请检查当前图片。")
                current = self.checked_form(plan)
                if not current or current[1].get("layout") != "casmart-inspection-images":
                    raise ReceiptStopped("上传后无法核对验货图片区。")
                rows = image_gallery(current[1]["files"])
                known = {key: source for _name, key, source in self.image_uploads}
                if any(rows.get(key) != source for key, source in known.items()) or len(rows) > len(known) + 1:
                    raise ReceiptStopped("验货图库出现额外图片或已确认图片发生变化。")
                added = [(key, source) for key, source in rows.items() if key not in known]
                return added[0] if len(added) == 1 else False

            key, source = self.wait(received, "未确认当前图片上传成功；尚未点击最终签收，请核对网页。", timeout=UPLOAD_WAIT)
            self.image_uploads.append((file.path.name, key, source))
            print(f"已确认图片 {number}/{len(plan.files)}：{file.path.name}", flush=True)

    def verified_upload(self, plan, names=None):
        state = self.checked_form(plan)
        if state is None:
            return False
        _path, form = state
        expected = plan.names if names is None else names
        if form.get("layout") == "casmart-inspection-images":
            return state if tuple(item[0] for item in self.image_uploads) == tuple(expected) and image_receipts_match(
                form["files"], self.image_uploads) else False
        return state if uploads_complete(form["files"], expected) else False

    def messages(self):
        self.guard_receipt()
        found = {}
        self.failed_messages = set()
        for _path in self.contexts():
            for element in shared.find_visible_elements(self.driver, By.CSS_SELECTOR,
                    ".el-message,.el-notification,.ant-message-notice,[role='status'],[role='alert'],"
                    ".layui-layer-content,.layer-content-message,.layui-layer-title"):
                value = shared.compact_text(element.text).strip("！!。")
                # 保存网页使用 successMsg 的笑脸图标回报“操作成功”，失败图标不能作为成功。
                if value in {"操作成功", "保存成功"} and not self.driver.execute_script(
                        "return !!arguments[0].closest('.layui-layer')?.querySelector('.layui-layer-ico1,.layui-layer-ico6')", element):
                    continue
                found[element.id] = value
                if self.driver.execute_script(
                        "return !!arguments[0].closest('.layui-layer')?.querySelector('.layui-layer-ico2,.layui-layer-ico5')", element):
                    self.failed_messages.add(element.id)
        return found

    def workflow_confirmation(self):
        """等待唯一的原生审批流弹窗稳定，保留多选流程或额外材料由本人处理。"""
        previous = None

        def stable():
            nonlocal previous
            self.guard_receipt()
            panels = []
            for path in self.contexts():
                panels.extend((path, panel) for panel in self.driver.execute_script(READ_WORKFLOW))
            if len(panels) > 1:
                raise ReceiptStopped("存在多个审批流确认弹窗，请在当前网页核对。")
            if not panels or not panels[0][1].get("ready") and not panels[0][1].get("blocked"):
                previous = None
                return False
            path, panel = panels[0]
            reasons = {
                "multiple": "有多个审批流可选，请在当前网页选择并确定。",
                "unselected": "审批流尚未选择，请在当前网页选择并确定。",
                "extra": "该审批流还要求附件或合同等信息，请在当前网页补齐后确定。",
            }
            if panel.get("blocked"):
                raise ReceiptStopped(reasons[panel["blocked"]])
            blockers = self.modals()
            if len(blockers) != 1 or blockers[0][0] != path or blockers[0][1].id != panel["root"].id:
                raise ReceiptStopped("审批流弹窗旁还有其他活动窗口，请在当前网页核对。")
            self.enter(path)
            button = panel["button"]
            if not button.is_enabled() or shared.is_disabled(button):
                previous = None
                return False
            key = (path, panel["root"].id, button.id, panel["flow_id"], panel["name"])
            ready = key == previous
            previous = key
            return (path, panel) if ready else False

        return self.wait(stable, "审批流确认弹窗未稳定，请在当前网页完成最后确认。")

    def finish(self, plan):
        old_messages = self.messages()
        state = self.verified_upload(plan)
        if not state:
            raise ReceiptStopped("最终确认前附件或表单已变化，请人工核对。")
        _path, form = state
        success_labels = {"签收成功", "签收完成"}
        if form.get("layout") == "casmart-inspection-images":
            success_labels.add("操作成功")
        submit = form["buttons"][0]
        if not submit.is_enabled() or shared.is_disabled(submit):
            raise ReceiptStopped("最终签收按钮当前不可用，请检查页面。")
        print("正在点击最终签收，等待页面给出具体结果……", flush=True)
        self.click_once(submit)
        workflow_sent = False
        receipt_url = self.driver.current_url

        def completed():
            nonlocal workflow_sent, old_messages
            messages = self.messages()
            changed = {key for key, text in messages.items() if old_messages.get(key) != text}
            new = [messages[key] for key in changed]
            if self.failed_messages.intersection(changed):
                raise ReceiptStopped("网页报告签收或审批流确认失败，请查看当前网页提示；程序不会重复提交。")
            if any("签收失败" in text or "签收未完成" in text for text in new):
                raise ReceiptStopped("网页报告签收失败，请人工检查。")
            if not workflow_sent and any("审批流类型选择" in text for text in new):
                if form.get("layout") != "casmart-inspection-images":
                    raise ReceiptStopped("网页出现审批流选择，请在当前页面完成最后确认。")
                if self.driver.current_url != receipt_url:
                    raise ReceiptStopped("签收页面在审批流确认前发生变化，请在当前网页核对。")
                path, panel = self.workflow_confirmation()
                old_messages = self.messages()
                self.enter(path)
                # 只点一次原生“确定”；即使回执丢失，也不重点击签收或审批流确定。
                workflow_sent = True
                success_labels.update({"保存成功", "签收并送审成功"})
                print("继续确认审批流：" + panel["name"], flush=True)
                self.click_once(panel["button"])
                return False
            return any(text in success_labels for text in new)

        self.wait(completed, "未看到明确的签收成功提示。可能已受理，请人工核对单据状态，勿直接重试。")
        return workflow_sent


def choose_source():
    root = tk.Tk()
    root.withdraw()
    try:
        return filedialog.askdirectory(parent=root, title="选择包含 manifest.json 的分类批次文件夹",
                                       initialdir=PROJECT / "outputs", mustexist=True)
    finally:
        root.destroy()


def show_plan(plan):
    vendor = f"（{plan.supplier}）" if plan.supplier else "（清单未记录供应商）"
    print(f"\n商品「{plan.product}」{vendor}。文件夹 {plan.folder.name}")
    for file in plan.files:
        print(f"  {file.category}  {file.path.name}  ({file.size} 字节)")


def run_receipt(browser, manifest, report):
    """每次先处理当前页的一张单据，当前页查完才寻找后续分页。"""
    visited, used = set(), set()
    completed, skipped = 0, 0
    while True:
        entry = browser.next_entry(visited)
        if entry is None:
            print(f"本次检查结束：签收成功 {completed} 单，跳过 {skipped} 单，没有其余匹配的待签收条目。")
            return completed
        if entry.fingerprint in visited:
            raise ReceiptStopped("签收入口在检查后仍被重复选中，停止以免重复上传。")
        visited.add(entry.fingerprint)
        browser.open_receipt(entry)
        supplier, products = browser.inspect_details()
        plan, indices, reason = match_batch_plan(manifest, report, supplier, products, used)
        if plan is None:
            skipped += 1
            print(f"[跳过] 供应商「{supplier}」：{reason}。商品：{'、'.join(products) or '未识别'}")
        else:
            print(f"\n签收页供应商「{plan.supplier}」，{len(products)} 条商品明细与本批次对应。")
            for item in plan.products:
                show_plan(item)
            warnings = plan.products[0].warnings
            if warnings:
                print(f"分类批次有 {warnings} 条格式警告，请查阅原清单。")
            browser.preflight_upload(plan)
            print(f"本次上传 {len(plan.files)} 个文件，单据及控件已核对；同类同内容文件合并上传。")
            browser.upload(plan)
            print(f"页面已确认 {len(plan.files)} 个文件上传成功，继续自动签收。")
            workflow = browser.finish(plan)
            used.update(indices)
            completed += 1
            result = "签收及审批流已提交" if workflow is True else "签收成功"
            print(f"供应商「{plan.supplier}」{result}，已看到网页成功提示。")
        print("正在返回列表，继续检查其余待签收条目……", flush=True)
        browser.return_to_list()


def main(argv=None):
    parser = argparse.ArgumentParser(description="逐单核对本批次商品，自动上传并连续签收")
    parser.add_argument("--folder", "--manifest", dest="source", help="分类批次文件夹或其中的 manifest.json")
    parser.add_argument("--supplier-source", help="含供应商列的原采购表 XLSX，用于补齐清单")
    parser.add_argument("--supplier-column", help="签收页的供应商字段名，默认识别常用名称")
    parser.add_argument("--product-column", help=argparse.SUPPRESS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-list", action="store_true", help="登录，只读预览可用签收按钮")
    mode.add_argument("--execute", action="store_true", help="核对供应商及完整商品明细，自动上传并连续签收匹配的单据")
    parser.add_argument("--via-casmart", action="store_true", help="从商城入口登录")
    parser.add_argument("--wait-on-exit", action="store_true", help="保留任务窗口，回车关闭")
    args = parser.parse_args(argv)
    try:
        source = args.source if args.source is not None else choose_source()
        if not source:
            return 0
        manifest, report = load_manifest(source)
        supplier_source = args.supplier_source
        if supplier_source:
            try:
                report, count = enrich_manifest(manifest, supplier_source)
            except (OSError, ValueError) as exc:
                raise ReceiptStopped(f"补齐清单供应商失败。{exc}") from exc
            print(f"已将 {count} 条供应商信息写入清单，补齐前版本保存在同目录。")
        missing_suppliers = sum(not record_supplier(record) for record in report["records"])
        if missing_suppliers:
            print(f"另有 {missing_suppliers} 条商品尚未确认供应商，请核对原采购表。")
        groups = catalog(report)
        if not groups:
            raise ReceiptStopped("分类批次没有可按名称匹配的商品。")
        if not (args.check_list or args.execute):
            checked = 0
            for name, records in groups.items():
                for supplier in sorted({record_supplier(record) for record in records}):
                    try:
                        show_plan(build_plan(manifest, report, name, groups, supplier=supplier))
                        checked += 1
                    except ReceiptStopped as exc:
                        print(f"[跳过] {name} {supplier}：{exc}")
            print(f"本地预检完成，共 {checked} 个商品的材料通过。")
            return 0 if checked else 2

        start = shared.TARGET_URL if args.via_casmart else shared.load_school_login_url()
        accounts = shared.ask_credentials(login_only=True, direct=not args.via_casmart)
        if accounts is None:
            return 0
        driver = shared.init_driver()
        driver.get(start)
        if not shared.auto_login_if_needed(driver, accounts) or not shared.ensure_target_page(driver):
            raise ReceiptStopped("未完成登录或进入采购单据列表。")
        browser = ReceiptBrowser(driver, supplier_column=args.supplier_column,
                                 supplier_names={record_supplier(record) for record in report["records"] if record_supplier(record)})
        print("正在查找可用的签收按钮。")
        if args.execute:
            run_receipt(browser, manifest, report)
        else:
            ready = browser.scan()
            for index, row in enumerate(ready, 1):
                print(f"{index}. 第 {row.page} 页第 {row.position} 个签收入口")
            print(f"共找到 {len(ready)} 个可用签收入口。")
        return 0
    except (ReceiptStopped, OrderListStopped) as exc:
        print(f"签收任务停止：{exc}")
        return 2
    except (Exception, KeyboardInterrupt) as exc:
        # 仅输出源码文件、行号和安全的属性名，不输出 URL、页面正文或原始异常消息。
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        details = f"{type(exc).__name__}，{Path(frame.filename).name} 第 {frame.lineno} 行"
        attribute = getattr(exc, "name", None)
        if isinstance(exc, AttributeError) and isinstance(attribute, str) and re.fullmatch(r"[A-Za-z_]\w{0,63}", attribute):
            details += f"，属性 {attribute}"
        print(f"签收任务停止（{details}）。请核对页面和已上传附件，勿重复提交。")
        return 2
    finally:
        if args.wait_on_exit:
            try:
                input("按回车关闭任务窗口。")
            except (EOFError, KeyboardInterrupt):
                pass


if __name__ == "__main__":
    sys.exit(main())
