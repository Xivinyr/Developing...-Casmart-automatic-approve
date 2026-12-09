import argparse
from dataclasses import dataclass
import os
import sys
import time
import tkinter as tk
from tkinter import messagebox
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from credential_store import delete_credentials, load_credentials, save_credentials

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    InvalidElementStateException,
    NoSuchElementException,
    NoSuchFrameException,
    NoSuchWindowException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.edge.service import Service
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


# --- 配置区域 ---
# Edge 浏览器程序路径。这个是 msedge.exe，不是驱动。
EDGE_BINARY_PATH = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

# Edge WebDriver 路径。这里必须是 msedgedriver.exe；留空则让 Selenium 自动查找。
EDGE_DRIVER_PATH = ""

# Casmart 采购管理 -> 线下采购单据列表页。
TARGET_PATH = "/supplier/offline/bill/list"
TARGET_URL = f"https://member.casmart.com.cn{TARGET_PATH}"
# 只在这些 HTTPS 网站填写各自的凭证；不硬编码截图中的个人账号或回跳参数。
CASMART_LOGIN_HOSTS = {"member.casmart.com.cn", "www.casmart.com.cn", "institutes.casmart.com.cn"}
SMU_LOGIN_HOST = "uis.smu.edu.cn"
SMU_LOGIN_PATH = "/login.jsp"
SMU_CASMART_CALLBACK = "https://member.casmart.com.cn/api/v2/sso_smu/login"
SMU_LOGIN_FILE = Path(__file__).resolve().parent / ".local" / "smu-login-url.txt"

# 如果需要保持登录态，可以填 Edge 用户数据目录，例如：
# r"C:\Users\你的用户名\AppData\Local\Microsoft\Edge\User Data"
EDGE_USER_DATA_DIR = ""

WAIT_TIME = 15
LOGIN_WAIT_SECONDS = 600  # 留出验证码、微信或其他学校验证的人工操作时间。
LOGIN_POLL_SECONDS = 0.2  # 仅在条件未达到时短暂等待。
AFTER_SUBMIT_CLICK_SECONDS = 0.3
APPROVAL_LIST_WAIT_SECONDS = 30  # 包括整页暂时没有送审按钮的情况。
APPROVAL_LIST_STABLE_SECONDS = 1.0
APPROVAL_LIST_POLL_SECONDS = 0.25
APPROVAL_EMPTY_RECHECK_SECONDS = 3.0  # 判定本页无单可送审前，再确认一次。
MAX_PAGES = 0  # 0 表示不限制页数
SUBMIT_KEYWORDS = ("送审", "提交审核", "提交审批")
CONFIRM_KEYWORDS = ("确定", "确认", "提交", "送审")
CANCEL_KEYWORDS = ("取消", "关闭", "返回", "暂不")
# ------------------


def ask_credentials(login_only=False, direct=False):
    """直登只显示学校账号，仍兼容之前的两站保存格式。"""
    result = {"accounts": None}
    services = (("smu", "学校统一认证"),) if direct else (("casmart", "Casmart"), ("smu", "学校统一认证"))
    root = tk.Tk()
    root.title("Casmart / 学校统一认证")
    root.resizable(False, False)
    root.attributes("-topmost", True)
    width, height = 500, 240 if direct else 340
    screen_width = root.winfo_screenwidth()
    screen_height = root.winfo_screenheight()
    x = (screen_width - width) // 2
    y = (screen_height - height) // 2
    root.geometry(f"{width}x{height}+{x}+{y}")

    try:
        saved = load_credentials()
    except (OSError, ValueError):
        saved = {}
        messagebox.showwarning("登录信息", "原保存信息无法读取，可清除后重新保存；也可本次手动填写。", parent=root)

    tip = "直接打开学校统一认证。留空可在浏览器中手动输入。" if direct else "两处账号分别填写；留空可在浏览器中手动登录。"
    tk.Label(root, text=tip).grid(
        row=0, column=0, columnspan=2, padx=18, pady=(14, 8))
    entries = {}
    for row, (service, label) in enumerate(services):
        for offset, (field, name) in enumerate((("username", "账号"), ("password", "密码"))):
            grid_row = 1 + row * 2 + offset
            tk.Label(root, text=f"{label}{name}：").grid(row=grid_row, column=0, padx=18, pady=7, sticky="e")
            entry = tk.Entry(root, width=32, show="*" if field == "password" else "")
            entry.grid(row=grid_row, column=1, padx=(0, 18), pady=7)
            entry.insert(0, saved.get(service, {}).get(field, ""))
            entries[service, field] = entry

    options_row = 1 + 2 * len(services)
    remember = tk.BooleanVar(root, value=any(service in saved for service, _ in services))
    tk.Checkbutton(root, text="记住账号密码（Windows 当前用户加密）", variable=remember).grid(
        row=options_row, column=0, columnspan=2, pady=(6, 2))
    tk.Label(root, text="验证码 / 微信 / 二次验证仍需在浏览器手动完成。", fg="#666666").grid(
        row=options_row + 1, column=0, columnspan=2, pady=4)

    def paste_to_entry(entry):
        try:
            text = root.clipboard_get()
        except tk.TclError:
            return "break"
        try:
            entry.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        entry.insert(tk.INSERT, text)
        return "break"

    context_menu = tk.Menu(root, tearoff=0)
    first_entry = entries[services[0][0], "username"]
    active_entry = {"widget": first_entry}
    context_menu.add_command(label="粘贴", command=lambda: paste_to_entry(active_entry["widget"]))

    def show_context_menu(event):
        active_entry["widget"] = event.widget
        event.widget.focus_set()
        context_menu.tk_popup(event.x_root, event.y_root)

    for entry in entries.values():
        entry.bind("<Control-v>", lambda _event, e=entry: paste_to_entry(e))
        entry.bind("<Control-V>", lambda _event, e=entry: paste_to_entry(e))
        entry.bind("<Shift-Insert>", lambda _event, e=entry: paste_to_entry(e))
        entry.bind("<Button-3>", show_context_menu)

    def submit():
        accounts = {}
        for service, _ in services:
            username = entries[service, "username"].get().strip()
            password = entries[service, "password"].get()
            if bool(username) != bool(password):
                messagebox.showwarning("提示", "每处账号与密码请同时填写，或同时留空。", parent=root)
                return
            if username:
                accounts[service] = {"username": username, "password": password}
        try:
            # 直登时保持先前单独保存的商城账号。
            updated = {name: account for name, account in saved.items() if (name, "username") not in entries}
            if remember.get():
                updated.update(accounts)
            if updated and updated != saved:
                save_credentials(updated)
            elif not updated:
                delete_credentials()
        except (OSError, ValueError):
            messagebox.showerror("保存失败", "无法更新本机保存信息。请检查目录权限，或清除旧信息后重试。", parent=root)
            return
        result["accounts"] = accounts
        root.destroy()

    def clear_saved():
        try:
            delete_credentials()
        except OSError:
            messagebox.showerror("清除失败", "无法删除本机保存信息，请检查目录权限。", parent=root)
            return
        for entry in entries.values():
            entry.delete(0, tk.END)
        saved.clear()
        remember.set(False)
        messagebox.showinfo("已清除", "本机保存的两处账号密码已删除。", parent=root)

    def cancel():
        root.destroy()

    button_frame = tk.Frame(root)
    button_frame.grid(row=options_row + 2, column=0, columnspan=2, pady=(10, 0))
    start_label = "仅验证登录" if login_only else "登录并开始"
    tk.Button(button_frame, text=start_label, width=12, command=submit).pack(side="left", padx=8)
    tk.Button(button_frame, text="清除保存", width=10, command=clear_saved).pack(side="left", padx=8)
    tk.Button(button_frame, text="取消", width=8, command=cancel).pack(side="left", padx=8)

    root.bind("<Return>", lambda _event: submit())
    root.protocol("WM_DELETE_WINDOW", cancel)
    # 按系统字体/DPI 扩展窗口，避免新增学校账号与保存按钮被截断。
    root.update_idletasks()
    width, height = max(width, root.winfo_reqwidth()), max(height, root.winfo_reqheight())
    root.geometry(f"{width}x{height}+{(screen_width - width) // 2}+{(screen_height - height) // 2}")
    first_entry.focus_set()
    root.mainloop()

    return result["accounts"]


def init_driver():
    """初始化 Edge 浏览器。"""
    options = webdriver.EdgeOptions()
    # 导航立即返回，登录流程用输入框可见、可编辑作为就绪条件。
    options.page_load_strategy = "none"
    options.add_argument("--start-maximized")

    if EDGE_BINARY_PATH and os.path.exists(EDGE_BINARY_PATH):
        options.binary_location = EDGE_BINARY_PATH

    if EDGE_USER_DATA_DIR:
        options.add_argument(f"--user-data-dir={EDGE_USER_DATA_DIR}")

    if EDGE_DRIVER_PATH and os.path.exists(EDGE_DRIVER_PATH):
        service = Service(EDGE_DRIVER_PATH)
        driver = webdriver.Edge(service=service, options=options)
    else:
        driver = webdriver.Edge(options=options)

    return driver


def wait_loading_finished(driver, timeout=WAIT_TIME):
    """等待 Element UI / 页面加载遮罩消失。"""
    try:
        WebDriverWait(driver, timeout).until(
            EC.invisibility_of_element_located(
                (
                    By.CSS_SELECTOR,
                    ".el-loading-mask, .v-modal, .el-loading-spinner",
                )
            )
        )
    except TimeoutException:
        pass


def safe_click(driver, element):
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
    time.sleep(0.4)

    click_errors = []
    for clicker in (
        lambda: element.click(),
        lambda: ActionChains(driver).move_to_element(element).pause(0.2).click().perform(),
        lambda: driver.execute_script(
            """
            const element = arguments[0];
            element.dispatchEvent(new MouseEvent('mouseover', {bubbles: true}));
            element.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}));
            element.dispatchEvent(new MouseEvent('mouseup', {bubbles: true}));
            element.click();
            """,
            element,
        ),
    ):
        try:
            clicker()
            time.sleep(0.5)
            return True
        except (StaleElementReferenceException, NoSuchFrameException):
            # 页面已换掉节点，其他点击方式也不能继续使用这个旧元素。
            raise
        except Exception as exc:
            click_errors.append(type(exc).__name__)

    print(f"点击失败，已尝试普通点击/鼠标点击/JS 点击：{', '.join(click_errors)}")
    return False


def find_visible_elements(driver, by, value):
    elements = driver.find_elements(by, value)
    return [element for element in elements if element.is_displayed()]


def compact_text(text):
    return "".join((text or "").split())


def element_text(element):
    text = element.text or ""
    if not text.strip():
        text = element.get_attribute("innerText") or ""
    if not text.strip():
        text = element.get_attribute("textContent") or ""
    if not text.strip():
        text = element.get_attribute("title") or ""
    return compact_text(text)


def clickable_ancestor(driver, element):
    return driver.execute_script(
        """
        const node = arguments[0];
        return node.closest(
            "button,a,[role='button'],.el-button,.ant-btn,.layui-btn,.login-btn,.layui-layer-btn0,.layui-layer-btn1,[onclick]"
        );
        """,
        element,
    )


def is_disabled(element):
    classes = element.get_attribute("class") or ""
    return bool(
        element.get_attribute("disabled")
        or element.get_attribute("aria-disabled") == "true"
        or "is-disabled" in classes
        or "disabled" in classes
    )


def visible_modal_containers(driver):
    modal_xpath = (
        "//*[contains(@class, 'layui-layer') or contains(@class, 'el-dialog') "
        "or contains(@class, 'el-message-box') or contains(@class, 'ant-modal') "
        "or contains(@class, 'ant-popover') or contains(@class, 'el-popover')]"
    )
    modals = find_visible_elements(driver, By.XPATH, modal_xpath)
    return [
        modal
        for modal in modals
        if "layui-layer-shade" not in (modal.get_attribute("class") or "")
    ]


def describe_element(element):
    try:
        tag_name = element.tag_name
        classes = element.get_attribute("class") or ""
        text = element_text(element)
        return f"<{tag_name} class='{classes}' text='{text}'>"
    except Exception:
        return "<unknown element>"


class ApprovalListError(RuntimeError):
    pass


@dataclass(frozen=True)
class ApprovalList:
    table: object
    rows: tuple
    row_text: tuple
    actions: tuple
    page: str
    next_button: object

    @property
    def signature(self):
        return self.table, self.rows, self.row_text, self.actions, self.page, self.next_button

    @property
    def first_action(self):
        return next(((key, button) for key, enabled, button in self.actions if enabled), None)


# readyState 只表示文档资源加载完，订单和行按钮常在随后异步插入。
# 一次读取同一层的表格和分页，返回行标识仅用于内存中的前后对照。
READ_APPROVAL_LIST = r"""
const [labels, expectedOrigin] = arguments;
const compact = text => (text || '').replace(/\s/g, '');
const visible = e => e.getClientRects().length &&
    !['hidden', 'collapse'].includes(getComputedStyle(e).visibility);
const enabled = e => !e.matches(':disabled,[aria-disabled="true"],.disabled,.is-disabled,.ant-pagination-disabled');
if (window.origin !== expectedOrigin) return {};
const loading = '.el-loading-mask,.el-loading-spinner,.v-modal,.ant-spin-spinning,' +
    '.ant-modal-mask,.layui-layer-loading,.layui-layer-shade,[aria-busy="true"]';
const dialogs = '.el-message-box,.el-dialog,.ant-modal,.layui-layer-dialog,.layui-layer-iframe,[role="dialog"]';
if (document.readyState !== 'complete' || [...document.querySelectorAll(loading + ',' + dialogs)].some(visible)) {
    return {busy: true};
}

const tableSelector = 'table,.el-table,.ant-table,.layui-table-view,[role="grid"],[role="table"]';
const actionSelector = 'button,a,[role="button"],.el-button,.ant-btn,.layui-btn,[onclick]';
const emptyLabel = /^(暂无(?:相关)?数据|无数据|暂无(?:单据|记录)|无记录)$/;
const tables = [...document.querySelectorAll(tableSelector)].filter(e =>
    visible(e) && !e.parentElement.closest(tableSelector));
const lists = [];
for (const table of tables) {
    const headers = [...table.querySelectorAll('th,[role="columnheader"]')]
        .filter(visible).map(e => compact(e.innerText));
    const idColumns = headers.map((name, i) => [name, i]).filter(([name]) =>
        /^(线下)?(单据编号|单据号|订单编号|订单号|采购单号|采购单据编号)$/.test(name));
    const rows = new Set();
    const rowText = [];
    const actions = [];
    let empty = [...table.querySelectorAll('.el-table__empty-text,.ant-empty-description,.layui-none')]
        .some(e => visible(e) && emptyLabel.test(compact(e.innerText)));
    for (const row of [...table.querySelectorAll('tbody tr,[role="row"]')].filter(visible)) {
        const cells = [...row.children].filter(e => e.matches('td,[role="cell"],[role="gridcell"]'));
        const text = cells.map(e => (e.innerText || e.textContent || '').trim());
        if (text.length === 1 && emptyLabel.test(compact(text[0]))) {
            empty = true;
            continue;
        }
        const hasHeaderMap = headers.length === cells.length;
        const id = hasHeaderMap && idColumns.length === 1 ? text[idColumns[0][1]] : '';
        const values = text.filter((value, i) => value &&
            !(hasHeaderMap && /操作|状态/.test(headers[i])) && !cells[i].querySelector('button,[role="button"]'));
        const key = id || JSON.stringify(values);
        if (!id && !values.length) continue;
        rows.add(key);
        rowText.push(text);
        for (const button of row.querySelectorAll(actionSelector)) {
            const label = compact(button.innerText || button.title || button.getAttribute('aria-label'));
            if (visible(button) && labels.includes(label) &&
                !button.parentElement.closest('button,a,[role="button"],.el-button,.ant-btn,.layui-btn')) {
                actions.push([key, enabled(button), button]);
            }
        }
    }
    const orderHeaders = headers.some(name => /单据|单号|订单/.test(name));
    if (actions.length || (orderHeaders && (rows.size || empty))) lists.push({table, rows: [...rows], rowText, actions});
}
if (lists.length !== 1) return {};
const marker = [...document.querySelectorAll('.el-pager .active,.el-pager .is-active,.ant-pagination-item-active,' +
    '.layui-laypage-curr,[class*="pagination"] [aria-current="page"]')].find(visible);
const next = new Set([...document.querySelectorAll('button.btn-next,li.next,.ant-pagination-next,.layui-laypage-next')]
    .filter(visible).map(e => [e, e.querySelector('button,a') || e])
    .filter(([wrapper, button]) => enabled(wrapper) && enabled(button)).map(([, button]) => button));
if (next.size > 1) return {};
return {...lists[0], page: marker ? compact(marker.innerText) : '', next: [...next][0] || null};
"""


def read_approval_list(driver, depth=0):
    """从当前层读取，成功时保持在单据所在的 iframe。"""
    state = driver.execute_script(READ_APPROVAL_LIST, SUBMIT_KEYWORDS, TARGET_URL.removesuffix(TARGET_PATH))
    if state.get("busy"):
        return None
    if state.get("table"):
        return ApprovalList(state["table"], tuple(state["rows"]), tuple(map(tuple, state["rowText"])),
                            tuple(map(tuple, state["actions"])), state["page"], state["next"])
    if depth < 3:
        for frame in find_visible_elements(driver, By.CSS_SELECTOR, "iframe, frame"):
            driver.switch_to.frame(frame)
            listing = read_approval_list(driver, depth + 1)
            if listing is not None:
                return listing
            driver.switch_to.parent_frame()
    return None


def wait_for_approval_list(driver, *, after_order=None, after_page=None, timeout=None, stable_seconds=None):
    """等稳定的列表。持续没有按钮时延时复查，再决定是否结束本页。"""
    timeout = APPROVAL_LIST_WAIT_SECONDS if timeout is None else timeout
    stable_seconds = APPROVAL_LIST_STABLE_SECONDS if stable_seconds is None else stable_seconds
    deadline = time.monotonic() + timeout
    last_signature, stable_since = None, None
    empty_recheck_started = None
    while True:
        driver.switch_to.default_content()
        url = driver.current_url
        current = urlsplit(url)
        if (login_service(url) != "casmart" or current.hostname != "member.casmart.com.cn"
                or current.path.rstrip("/") != TARGET_PATH):
            raise ApprovalListError("已离开线下单据列表，请检查登录和页面。")
        try:
            view = read_approval_list(driver)
        except (NoSuchElementException, NoSuchFrameException, StaleElementReferenceException):
            view = None  # 轮询中重绘，下一轮重新定位并重新计时。
        now = time.monotonic()
        if view and after_order is not None and any(key == after_order for key, _, _ in view.actions):
            view = None
        if view and after_page is not None and (view.rows == after_page.rows or
                (view.page and after_page.page and view.page == after_page.page)):
            view = None  # 页码可能先变，旧行仍在；必须观察到新的数据。
        signature = view.signature if view else None
        if signature != last_signature:
            last_signature, stable_since = signature, now
        stable = view is not None and now - stable_since >= stable_seconds
        if stable and view.first_action:
            if empty_recheck_started is not None:
                print("复查发现可用的送审按钮，继续处理本页。")
            return view
        if stable and empty_recheck_started is None and now >= deadline:
            empty_recheck_started = now
            # 给复查期间可能发生的重绘留出有上限的就绪时间。
            deadline = now + APPROVAL_EMPTY_RECHECK_SECONDS + timeout
            print(f"暂未发现可用送审按钮，等待 {APPROVAL_EMPTY_RECHECK_SECONDS:g} 秒后复查……")
        if stable and empty_recheck_started is not None:
            # 表格、按钮或分页有变动就重新计时。完成结论依据的是最新一次读取。
            if now - max(empty_recheck_started, stable_since) >= APPROVAL_EMPTY_RECHECK_SECONDS:
                return view
        if now >= deadline:
            if after_order is not None:
                reason = "确认后列表未达到稳定状态，送审结果待人工核对。"
            elif after_page is not None:
                reason = "翻页后未看到新的稳定单据数据，请检查浏览器。"
            elif empty_recheck_started is not None:
                reason = "复查期间单据列表未恢复稳定，请检查页面。"
            else:
                reason = "未等到单据列表稳定，请检查是否仍在加载。"
            raise ApprovalListError(reason)
        time.sleep(min(APPROVAL_LIST_POLL_SECONDS, deadline - now))


def collect_clickable_texts(driver, depth=0, max_depth=3):
    texts = []
    elements = driver.find_elements(
        By.XPATH,
        "//button | //a | //*[@role='button'] | "
        "//*[contains(@class, 'el-button')] | //*[contains(@class, 'ant-btn')]",
    )
    for element in elements:
        try:
            if element.is_displayed():
                text = element_text(element)
                if text and text not in texts:
                    texts.append(text)
        except StaleElementReferenceException:
            continue

    if depth >= max_depth:
        return texts

    frames = driver.find_elements(By.CSS_SELECTOR, "iframe, frame")
    for index in range(len(frames)):
        try:
            driver.switch_to.frame(index)
            for text in collect_clickable_texts(driver, depth + 1, max_depth):
                if text not in texts:
                    texts.append(text)
            driver.switch_to.parent_frame()
        except Exception:
            driver.switch_to.default_content()

    return texts


def visible_inputs(driver):
    inputs = driver.find_elements(By.CSS_SELECTOR, "input")
    return [
        element
        for element in inputs
        if element.is_displayed()
        and element.is_enabled()
        and (element.get_attribute("type") or "text").lower() not in ("hidden", "submit", "button")
    ]


def find_login_fields(driver):
    inputs = visible_inputs(driver)
    password_inputs = [
        element
        for element in inputs
        if (element.get_attribute("type") or "").lower() == "password"
    ]
    if len(password_inputs) != 1:
        return None, None

    password_input = password_inputs[0]
    password_index = inputs.index(password_input)

    username_candidates = [
        element
        for element in inputs[:password_index]
        if (element.get_attribute("type") or "text").lower() in ("text", "tel", "email", "")
    ]
    if not username_candidates:
        username_candidates = [
            element
            for element in inputs
            if element != password_input
            and (element.get_attribute("type") or "text").lower() in ("text", "tel", "email", "")
        ]

    username_input = username_candidates[-1] if username_candidates else None
    return username_input, password_input


def find_school_login_fields(driver):
    """从校园网账号框向后找对应密码框，排除验证码和改密区域。"""
    inputs = [element for element in visible_inputs(driver) if element.get_dom_attribute("readonly") is None]
    account_inputs = [
        element for element in inputs
        if (element.get_attribute("type") or "text").lower() in ("text", "tel", "email", "number")
    ]
    usernames = [
        element for element in account_inputs
        if (element.get_dom_attribute("placeholder") or "").strip() in {"校园网账号", "请输入校园网账号"}
    ]
    if not usernames:
        account_names = {"username", "loginname", "useraccount", "loginid", "txtusername"}
        usernames = [
            element for element in account_inputs
            if element.get_dom_attribute("autocomplete") == "username"
            or any((element.get_dom_attribute(attr) or "").lower() in account_names for attr in ("id", "name"))
        ]
    if len(usernames) != 1:
        return None, None

    username = usernames[0]
    for field in inputs[inputs.index(username) + 1:]:
        if field in account_inputs:
            break
        if (field.get_attribute("type") or "").lower() == "password":
            if field.get_dom_attribute("autocomplete") == "new-password":
                break
            return username, field
    return None, None


def find_login_button(driver):
    # 只匹配真正的登录操作，避免点到“账号登录”标签或整个登录面板。
    return find_login_action(driver, {"登录", "登陆"})


def find_login_action(driver, labels):
    selector = "button,a,[role='button'],input[type='submit'],input[type='button'],[onclick],.login-btn,.layui-layer-btn0"
    for element in find_visible_elements(driver, By.CSS_SELECTOR, selector):
        text = element_text(element) or compact_text(element.get_attribute("value"))
        if text in labels and element.is_enabled() and not is_disabled(element):
            return element
    return None


def set_input_value(driver, element, value):
    driver.execute_script(
        """
        const element = arguments[0];
        const value = arguments[1];
        element.focus();
        element.value = "";
        element.dispatchEvent(new Event("input", {bubbles: true}));
        element.value = value;
        element.dispatchEvent(new Event("input", {bubbles: true}));
        element.dispatchEvent(new Event("change", {bubbles: true}));
        """,
        element,
        value,
    )


def fill_school_account(username, password, account):
    """用浏览器键盘事件填写，并确认页面实际保留了两项值。"""
    pairs = ((username, account["username"]), (password, account["password"]))
    try:
        for field, value in pairs:
            if field.get_property("value") != value:
                field.send_keys(Keys.CONTROL, "a", Keys.NULL, value)
        return all(field.get_property("value") == value for field, value in pairs)
    except InvalidElementStateException:
        return False


def submit_login(driver, login_button, password_input):
    if login_button:
        print(f"正在点击登录按钮：{describe_element(login_button)}")
        if safe_click(driver, login_button):
            return True

    print("尝试在密码框按回车登录。")
    try:
        password_input.send_keys(Keys.ENTER)
        time.sleep(0.5)
        return True
    except Exception:
        pass

    # 不用 form.submit() 绕过页面的校验或登录事件。
    return False


def login_service(url):
    """严格核对 HTTPS 来源，账号不自动填写到其他网站。"""
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.port not in (None, 443) or parsed.username is not None:
            return None
        if parsed.hostname == SMU_LOGIN_HOST and parsed.path == SMU_LOGIN_PATH:
            return "smu"
        if parsed.hostname in CASMART_LOGIN_HOSTS:
            return "casmart"
    except ValueError:
        pass
    return None


def load_school_login_url(path=SMU_LOGIN_FILE):
    """使用本机完整入口，检查学校登录页和 Casmart 回跳地址。"""
    url = path.read_text(encoding="utf-8-sig").strip()
    if any(char.isspace() or char == "\\" for char in url) or login_service(url) != "smu":
        raise ValueError("学校统一认证入口地址无效。")
    parsed = urlsplit(url)
    redirects = [value for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key == "redirect"]
    if parsed.fragment or redirects != [SMU_CASMART_CALLBACK]:
        raise ValueError("学校统一认证入口的 Casmart 回跳地址无效。")
    return url


def is_authenticated_casmart(driver):
    if login_service(driver.current_url) != "casmart" or urlsplit(driver.current_url).hostname != "member.casmart.com.cn":
        return False
    if any((element.get_attribute("type") or "").lower() == "password" for element in visible_inputs(driver)):
        return False
    # 正向检查会员中心的退出入口；“没有登录框”本身不能证明已登录。
    logout_xpath = (
        "//a[contains(normalize-space(.), '退出')] | //button[contains(normalize-space(.), '退出')]"
        " | //*[@id='logout' or contains(@class, 'logout')]"
    )
    return bool(find_visible_elements(driver, By.XPATH, logout_xpath))


def select_login_window(driver):
    """兼容认证在新窗口打开、回跳到原窗口的情况。"""
    candidate = None
    handles = driver.window_handles
    for handle in reversed(handles):
        try:
            driver.switch_to.window(handle)
            driver.switch_to.default_content()
            if is_authenticated_casmart(driver):
                return handle, "ready"
            service = login_service(driver.current_url)
            if service and (candidate is None or service == "smu"):
                candidate = handle, service
        except (NoSuchWindowException, StaleElementReferenceException):
            continue
    if candidate:
        driver.switch_to.window(candidate[0])
        driver.switch_to.default_content()
    return candidate


def auto_login_if_needed(driver, accounts, timeout=LOGIN_WAIT_SECONDS):
    """等待学校验证及商城回跳，兼容从商城进入的旧入口。"""
    print("正在等待登录；验证码、微信或二次验证请在浏览器手动完成。")
    deadline = time.monotonic() + timeout
    attempted = set()
    school_fill_attempts = {}
    announced = set()
    while time.monotonic() < deadline:
        if not driver.window_handles:
            print("浏览器已关闭，停止运行。")
            return False
        try:
            selected = select_login_window(driver)
            if not selected:
                if "other" not in announced:
                    print("正在等待 Casmart 或学校认证页面；如需其他验证，请在浏览器手动完成。")
                    announced.add("other")
                time.sleep(LOGIN_POLL_SECONDS)
                continue
            handle, service = selected
            if service == "ready":
                print("已确认统一认证完成，正在进入线下单据管理。")
                return True

            if service == "smu":
                account = accounts.get("smu")
                if account and (handle, service) not in attempted:
                    # 只有两个输入框都可见且可编辑时，才立即填写。
                    username, password = find_school_login_fields(driver)
                    if username and password:
                        tries = school_fill_attempts.get(handle, 0) + 1
                        school_fill_attempts[handle] = tries
                        # 页面重绘或输入未保留时，只再尝试一次；不提交学校表单。
                        if tries >= 2:
                            attempted.add((handle, service))
                        if fill_school_account(username, password, account):
                            attempted.add((handle, service))
                            print("已填写学校账号和密码，请完成页面验证并点击登录。")
                        elif tries >= 2:
                            print("学校页面未保留自动填写内容，请手动输入。")
                if service not in announced and (not account or (handle, service) not in attempted):
                    announced.add(service)
                    if account:
                        print("正在等待学校登录表单可用。")
                    else:
                        print("请在学校页面填写账号密码并完成验证。")
                time.sleep(LOGIN_POLL_SECONDS)
                continue

            if service == "casmart":
                sso_button = find_login_action(driver, {"去登录", "统一身份认证登录", "统一认证登录", "学校统一认证登录"})
                if sso_button and (handle, "sso") not in attempted:
                    attempted.add((handle, "sso"))
                    print("发现统一认证提示，正在前往学校登录页面。")
                    safe_click(driver, sso_button)
                    continue

            username_input, password_input = find_login_fields(driver)
            account = accounts.get(service)
            if username_input and password_input and account and (handle, service) not in attempted:
                set_input_value(driver, username_input, account["username"])
                set_input_value(driver, password_input, account["password"])
                attempted.add((handle, service))
                extra_inputs = [
                    element for element in visible_inputs(driver)
                    if element not in (username_input, password_input)
                    and (element.get_attribute("type") or "text").lower() in ("text", "tel", "number", "email")
                ]
                if not extra_inputs:
                    submit_login(driver, find_login_button(driver), password_input)
                else:
                    print("已填写该站账号密码，请在浏览器完成验证码等验证并点击登录。")
            elif service not in announced:
                print("正在等待 Casmart 登录。如未预填，可直接在浏览器输入。")
                announced.add(service)
        except (NoSuchWindowException, StaleElementReferenceException, NoSuchElementException):
            # 跳转期间元素可能失效，下轮只检查新页面，不重复提交账号密码。
            pass
        time.sleep(LOGIN_POLL_SECONDS)
    print("登录等待超时，未开始送审。可重新运行或调大 LOGIN_WAIT_SECONDS。")
    return False


def choose_approval_flow_if_needed(driver):
    """如果出现“审批流类型选择”弹窗，默认选择第一个可选项。"""
    radio_xpath = (
        "//div[contains(@class, 'el-dialog') and not(contains(@style, 'display: none'))]"
        "//label[contains(@class, 'el-radio') and not(contains(@class, 'is-disabled'))]"
    )
    radios = find_visible_elements(driver, By.XPATH, radio_xpath)
    if radios:
        selected = [
            radio for radio in radios if "is-checked" in (radio.get_attribute("class") or "")
        ]
        if not selected:
            safe_click(driver, radios[0])
            print("已选择第一个审批流类型。")


def find_confirm_buttons_in_current_context(driver, root=None):
    xpath = (
        ".//button | .//a | .//*[@role='button'] | "
        ".//*[contains(@class, 'el-button')] | .//*[contains(@class, 'ant-btn')] | "
        ".//*[contains(@class, 'layui-layer-btn')] | .//span"
    )
    search_root = root or driver
    candidates = [
        element
        for element in search_root.find_elements(By.XPATH, xpath)
        if element.is_displayed()
    ]

    buttons = []
    seen = set()
    for candidate in candidates:
        text = element_text(candidate)
        if not text:
            continue
        if not any(keyword in text for keyword in CONFIRM_KEYWORDS):
            continue
        if any(keyword in text for keyword in CANCEL_KEYWORDS):
            continue
        if root is None and text in SUBMIT_KEYWORDS:
            # iframe 的无弹窗兜底搜索不能把列表行的“送审”当成确认。
            continue

        button = clickable_ancestor(driver, candidate)
        if not button or not button.is_displayed() or not button.is_enabled():
            continue
        if is_disabled(button):
            continue
        if "layui-laypage" in (button.get_attribute("class") or ""):
            continue

        element_id = button.id
        if element_id not in seen:
            seen.add(element_id)
            buttons.append(button)

    def priority(element):
        classes = element.get_attribute("class") or ""
        text = element_text(element)
        score = 0
        if "layui-layer-btn0" in classes:
            score -= 40
        if "layui-layer-btn" in classes:
            score -= 30
        if "primary" in classes or "success" in classes:
            score -= 20
        if text in ("确定", "确认"):
            score -= 10
        if "送审" in text or "提交" in text:
            score -= 5
        return score

    return sorted(buttons, key=priority)


def find_confirm_button_in_frames(driver, depth=0, max_depth=3):
    if depth >= max_depth:
        return None

    frames = find_visible_elements(driver, By.CSS_SELECTOR, "iframe, frame")
    for frame in frames:
        driver.switch_to.frame(frame)
        # iframe 中也优先限定弹窗范围；只有独立确认页才使用按钮兜底。
        buttons = []
        for modal in reversed(visible_modal_containers(driver)):
            buttons = find_confirm_buttons_in_current_context(driver, root=modal)
            if buttons:
                break
        if not buttons:
            buttons = find_confirm_buttons_in_current_context(driver)
        if buttons:
            print(f"在第 {depth + 1} 层 iframe 中找到确认按钮。")
            return buttons[0]

        nested_button = find_confirm_button_in_frames(driver, depth + 1, max_depth)
        if nested_button:
            return nested_button
        driver.switch_to.parent_frame()

    # 未找到时保留调用层级，交给上层回到父 frame，避免嵌套搜索错层。
    return None


def find_confirm_button(driver):
    modals = visible_modal_containers(driver)
    for modal in reversed(modals):
        buttons = find_confirm_buttons_in_current_context(driver, root=modal)
        if buttons:
            return buttons[0]

    driver.switch_to.default_content()
    modals = visible_modal_containers(driver)
    for modal in reversed(modals):
        buttons = find_confirm_buttons_in_current_context(driver, root=modal)
        if buttons:
            return buttons[0]

    return find_confirm_button_in_frames(driver)


def print_dialog_debug(driver):
    try:
        _print_dialog_debug(driver)
    except (StaleElementReferenceException, NoSuchFrameException, NoSuchElementException):
        print("页面仍在刷新，暂时无法读取弹窗详情。")


def _print_dialog_debug(driver):
    driver.switch_to.default_content()
    modal_xpath = (
        "//*[contains(@class, 'layui-layer') or contains(@class, 'el-dialog') "
        "or contains(@class, 'el-message-box') "
        "or contains(@class, 'ant-modal') or contains(@class, 'ant-popover') "
        "or contains(@class, 'el-popover')]"
    )
    modals = find_visible_elements(driver, By.XPATH, modal_xpath)
    if modals:
        print("调试信息：当前可见弹窗文本如下：")
        for modal in modals[-3:]:
            text = compact_text(modal.get_attribute("innerText") or modal.text)
            if text:
                print(f"  - {text[:160]}")
    else:
        print("调试信息：未扫描到常见弹窗容器。")

    texts = collect_clickable_texts(driver)
    if texts:
        print("调试信息：当前可见按钮/链接文本如下：")
        for text in texts[:40]:
            print(f"  - {text}")


def has_visible_modal(driver, depth=0):
    if visible_modal_containers(driver):
        return True
    if depth < 3:
        for frame in find_visible_elements(driver, By.CSS_SELECTOR, "iframe, frame"):
            driver.switch_to.frame(frame)
            try:
                if has_visible_modal(driver, depth + 1):
                    return True
            finally:
                driver.switch_to.parent_frame()
    return False


def submit_dialog_closed(driver):
    # 确认后 iframe 本身可能被删除，每次都从顶层重新检查。
    driver.switch_to.default_content()
    return not has_visible_modal(driver)


def confirm_submit_dialog(driver):
    """确认送审弹窗。"""
    time.sleep(AFTER_SUBMIT_CLICK_SECONDS)

    end_time = time.monotonic() + WAIT_TIME
    refresh_reported = False
    while time.monotonic() < end_time:
        try:
            choose_approval_flow_if_needed(driver)
            confirm_btn = find_confirm_button(driver)
            if not confirm_btn:
                time.sleep(0.2)
                continue
            print(f"发现送审确认按钮，正在确认：{describe_element(confirm_btn)}")
            if not safe_click(driver, confirm_btn):
                return False
        except (StaleElementReferenceException, NoSuchFrameException, NoSuchElementException):
            # 仅在点击前节点失效时重新定位；不复用旧按钮，也不重发列表送审。
            if not refresh_reported:
                print("送审弹窗正在刷新，重新定位确认按钮……")
                refresh_reported = True
            driver.switch_to.default_content()
            time.sleep(0.2)
            continue

        # 点击成功后只观察关闭状态；等待期间的重绘不会再次点击确认。
        try:
            WebDriverWait(driver, 5, ignored_exceptions=(
                StaleElementReferenceException, NoSuchFrameException, NoSuchElementException,
            )).until(submit_dialog_closed)
            print("确认弹窗已关闭。")
            return True
        except TimeoutException:
            print("已尝试点击确认，但尚未确认弹窗关闭，请检查浏览器。")
            print_dialog_debug(driver)
            return False

    print("未找到确认按钮，本次送审可能没有弹窗或弹窗文案已变化。")
    print(f"点击送审后的当前地址：{driver.current_url}")
    print_dialog_debug(driver)
    return False


def print_toast_message(driver):
    try:
        messages = find_visible_elements(driver, By.CSS_SELECTOR, ".el-message, .el-notification")
        for message in messages:
            text = message.text.strip()
            if text:
                print(f"系统提示：{text}")
    except (StaleElementReferenceException, NoSuchFrameException):
        # 短暂提示可能随列表刷新而消失，业务结果仍由列表状态核对。
        pass


def process_current_page(driver, view=None):
    """逐条处理稳定列表，确认后重新检查该单据的送审入口。"""
    processed_count = 0
    if view is None:
        print("正在等待单据列表和行操作就绪……")
        view = wait_for_approval_list(driver)
    while view.first_action:
        order_key, button = view.first_action
        print(f"正在处理本页第 {processed_count + 1} 条可送审单据。")
        if not safe_click(driver, button) or not confirm_submit_dialog(driver):
            raise ApprovalListError("送审点击或弹窗确认未完成，请检查浏览器。")
        print_toast_message(driver)
        print("正在等待确认后的单据列表刷新……")
        view = wait_for_approval_list(driver, after_order=order_key)
        processed_count += 1
    print("单据列表已稳定，当前页没有可用的送审按钮。")
    return processed_count, view


def click_next_page(driver, view):
    """点击稳定列表的下一页，再等待页码与数据完成切换。"""
    if view.next_button is None:
        print("当前列表没有可用的下一页按钮。")
        return None
    print("正在翻到下一页并等待单据数据更新……")
    if not safe_click(driver, view.next_button):
        raise ApprovalListError("未能点击下一页，请检查浏览器。")
    return wait_for_approval_list(driver, after_page=view)


def switch_to_latest_window(driver):
    handles = driver.window_handles
    if handles:
        driver.switch_to.window(handles[-1])


def ensure_target_page(driver):
    """只在认证成功后进入单据列表，沿用本次 SSO 回跳的新参数。"""
    if not is_authenticated_casmart(driver):
        print("尚未确认登录完成，停止进入业务流程。")
        return False

    current = urlsplit(driver.current_url)
    if current.path.rstrip("/") != TARGET_PATH:
        query_keys = {
            "client-key", "sys_channel", "isGuorun", "institutesHost", "mallHost",
            "isMainAccount", "ccmyjsForbidSelfManage", "tmmuInstituetsId",
            "tmmuUserMemberId", "isSHZLSLong", "isSHZLS", "memberUrl",
        }
        query = urlencode([(key, value) for key, value in parse_qsl(current.query) if key in query_keys])
        target = urlunsplit(("https", "member.casmart.com.cn", TARGET_PATH, query, ""))
        print("已回到会员中心，正在打开线下单据管理。")
        driver.get(target)

    try:
        WebDriverWait(driver, WAIT_TIME, ignored_exceptions=(StaleElementReferenceException,)).until(
            lambda d: urlsplit(d.current_url).path.rstrip("/") == TARGET_PATH
            and d.execute_script("return document.readyState") == "complete"
            and is_authenticated_casmart(d)
        )
        wait_loading_finished(driver)
    except TimeoutException:
        print("未能确认已进入登录后的线下单据列表，未开始送审。")
        return False
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Casmart 登录与线下采购单据送审")
    parser.add_argument("--login-only", action="store_true", help="只验证登录和进入列表，不执行送审")
    parser.add_argument("--via-casmart", action="store_true", help="从商城入口开始登录")
    parser.add_argument("--wait-on-exit", action="store_true", help="任务结束后保留结果窗口，回车关闭")
    args = parser.parse_args(argv)
    direct = not args.via_casmart
    driver = None
    total_processed = 0
    login_finished = False

    try:
        try:
            start_url = load_school_login_url(SMU_LOGIN_FILE) if direct else TARGET_URL
        except (OSError, ValueError):
            print("请在 .local/smu-login-url.txt 保存完整的学校统一认证入口，或用 --via-casmart 从商城开始。")
            return 2

        credentials = ask_credentials(login_only=args.login_only, direct=direct)
        if credentials is None:
            print("已取消运行。")
            return 0

        driver = init_driver()
        print("正在打开学校统一认证入口。" if direct else "正在打开 Casmart 入口。")
        driver.get(start_url)
        if not auto_login_if_needed(driver, credentials):
            return 2
        if not ensure_target_page(driver):
            return 2
        login_finished = True
        if args.login_only:
            print("登录验证完成；本次仅进入列表，没有执行送审。")
            return 0

        page_count = 1
        view = None
        while True:
            print(f"\n--- 正在处理第 {page_count} 页 ---")
            current_count, view = process_current_page(driver, view)
            total_processed += current_count

            if MAX_PAGES and page_count >= MAX_PAGES:
                print(f"已达到最大处理页数：{MAX_PAGES}")
                break

            # 下一页函数返回已确认的列表，主流程用它开始处理新一页。
            view = click_next_page(driver, view)
            if view is None:
                break
            page_count += 1

        print(f"\n处理完成，本次检查 {page_count} 页，共触发送审 {total_processed} 条线下采购单据。")
        return 0

    except ApprovalListError as exc:
        print(f"\n已停止送审：{exc}")
        return 2
    except KeyboardInterrupt:
        print("\n用户中断脚本。")
        return 130
    except Exception as exc:
        # 登录导航异常可能包含带个人标识的 URL，只输出异常类型。
        print(f"程序异常终止：{exc if login_finished else type(exc).__name__}")
        return 2
    finally:
        if driver is not None:
            print("脚本运行结束，浏览器将保持打开，便于你检查结果。")
        if args.wait_on_exit:
            try:
                input("按回车关闭任务窗口。")
            except (EOFError, KeyboardInterrupt):
                pass


if __name__ == "__main__":
    sys.exit(main())
