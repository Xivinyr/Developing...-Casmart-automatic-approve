"""报账自动化的桌面任务入口。各任务使用原有独立程序。"""
import json
import os
from pathlib import Path
from queue import Empty
import shutil
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText
from urllib.parse import urlsplit

from task_runtime import console_python, resolve_selenium_python
from gui_tasks import DesktopTask
from attachment_settings import CATEGORIES, DEFAULT_COLUMNS, create_task_config, load_columns, save_columns, validate_columns


PROJECT = Path(__file__).resolve().parent
OUTPUTS = PROJECT / "outputs"
ONLINE_TASK = "腾讯网页选区分类"
FEISHU_TASK = "飞书网页选区分类"
SHEET_ENTRIES = PROJECT / ".local" / "sheet-entries.json"
COLUMN_SETTINGS = PROJECT / ".local" / "attachment-columns.json"


def is_tencent_sheet_url(url):
    """交给浏览器的入口限于腾讯文档的 HTTPS 地址。"""
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https"
            and parsed.hostname == "docs.qq.com"
            and parsed.port in (None, 443)
            and parsed.username is None
            and "\\" not in url
            and not any(char.isspace() for char in url)
        )
    except ValueError:
        return False


def is_feishu_sheet_url(url):
    """接受普通飞书表格和知识库内表格，完整保留 sheet 参数。"""
    import re
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https"
            and bool(re.fullmatch(r"(?:[a-z0-9-]+\.)*feishu\.cn", parsed.hostname or ""))
            and parsed.port in (None, 443)
            and parsed.username is None
            and "\\" not in url
            and not any(char.isspace() for char in url)
            and bool(re.fullmatch(r"/(?:sheets|wiki)/[A-Za-z0-9_-]+/?", parsed.path))
        )
    except ValueError:
        return False


def load_sheet_entries():
    """表格入口仅保存在 Git 已忽略的本机目录，不读取浏览器历史。"""
    try:
        entries = json.loads(SHEET_ENTRIES.read_text(encoding="utf-8"))
        return entries if isinstance(entries, dict) else {}
    except (OSError, ValueError):
        return {}


def save_sheet_entry(provider, url, batch):
    entries = load_sheet_entries()
    entries[provider] = dict(url=url, batch=batch)
    SHEET_ENTRIES.parent.mkdir(parents=True, exist_ok=True)
    temporary = SHEET_ENTRIES.with_suffix(".tmp")
    temporary.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(SHEET_ENTRIES)


class SheetSelectionDialog(simpledialog.Dialog):
    def __init__(self, parent, title, provider="tencent", initial=None, save_only=False):
        self.provider = provider
        self.saved_entry = initial or {}
        self.save_only = save_only
        super().__init__(parent, title)

    def body(self, parent):
        ttk.Label(parent, text="飞书表格链接" if self.provider == "feishu" else "腾讯表格链接").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=6)
        self.url = ttk.Entry(parent, width=48)
        self.url.grid(row=0, column=1, sticky="ew", pady=6)
        self.url.insert(0, self.saved_entry.get("url", ""))
        ttk.Label(parent, text="批次名（可选）").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=6)
        self.batch = ttk.Entry(parent, width=48)
        self.batch.grid(row=1, column=1, sticky="ew", pady=6)
        self.batch.insert(0, self.saved_entry.get("batch", ""))
        ttk.Label(parent, text="例如 2026-11，用于区分输出目录。").grid(row=2, column=1, sticky="w")
        ttk.Label(parent, text="设置一次后直接打开此入口；月份工作表在网页切换，下载时全选整张表。",
                  wraplength=390).grid(row=3, column=0, columnspan=2, sticky="w", pady=(10, 0))
        return self.url

    def buttonbox(self):
        buttons = ttk.Frame(self, padding=(0, 4, 0, 8))
        ttk.Button(buttons, text="保存设置" if self.save_only else "保存并打开", command=self.ok).pack(side="left", padx=6)
        ttk.Button(buttons, text="取消", command=self.cancel).pack(side="left", padx=6)
        buttons.pack()
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def validate(self):
        url, batch = self.url.get().strip(), self.batch.get().strip()
        validator = is_feishu_sheet_url if self.provider == "feishu" else is_tencent_sheet_url
        if not validator(url):
            hint = ("请粘贴 https://租户.feishu.cn/sheets/… 或 /wiki/… 的表格链接。"
                    if self.provider == "feishu" else "请粘贴 https://docs.qq.com 开头的表格链接。")
            messagebox.showwarning("链接格式不匹配", hint, parent=self)
            return False
        if len(batch) > 40:
            messagebox.showwarning("批次名过长", "请使用不超过 40 个字的批次名。", parent=self)
            self.initial_focus = self.batch
            return False
        self.result = url, batch
        return True


class ColumnSettingsDialog(simpledialog.Dialog):
    def __init__(self, parent, settings):
        self.settings = settings
        super().__init__(parent, "读取列设置 · 全部附件任务通用")

    def body(self, parent):
        ttk.Label(parent, text="填写原表中的列字母；在网页全选整张表（从 A1 含表头）后复制。",
                  wraplength=440).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        fields = [("product_column", "商品名称列", self.settings["product_column"]),
                  ("supplier_column", "供应商列", self.settings["supplier_column"])]
        mapping = {category: label for label, category in self.settings["columns"].items()}
        fields += [(category, category + "列", mapping[category]) for category in CATEGORIES]
        fields += [("start_row", "首条数据行", self.settings["start_row"]),
                   ("end_row", "结束行（留空自动）", self.settings["end_row"] or "")]
        self.entries = {}
        for row, (key, label, value) in enumerate(fields, 1):
            ttk.Label(parent, text=label + "：").grid(row=row, column=0, sticky="w", padx=(0, 16), pady=4)
            entry = ttk.Entry(parent, width=22)
            entry.insert(0, value)
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            self.entries[key] = entry
        ttk.Label(parent, text="商品名称用于清单命名和签收核对。发票文件名只用于匹配 PDF。\n"
                  "首条数据行默认 2；如表头有多行，可调整。设置保存后在下次任务生效。",
                  wraplength=440).grid(row=len(fields) + 1, column=0, columnspan=2, sticky="w", pady=(10, 0))
        return self.entries["product_column"]

    def validate(self):
        values = {key: entry.get().strip() for key, entry in self.entries.items()}
        try:
            settings = dict(product_column=values["product_column"], supplier_column=values["supplier_column"],
                            start_row=int(values["start_row"]), end_row=int(values["end_row"]) if values["end_row"] else None,
                            columns={values[category]: category for category in CATEGORIES})
            self.result = validate_columns(settings)
        except ValueError as exc:
            messagebox.showwarning("读取列设置不正确", str(exc), parent=self)
            return False
        return True

    def buttonbox(self):
        buttons = ttk.Frame(self, padding=(0, 8))
        ttk.Button(buttons, text="保存设置", command=self.ok).pack(side="left", padx=6)
        ttk.Button(buttons, text="取消", command=self.cancel).pack(side="left", padx=6)
        buttons.pack()
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)


class TaskMenu:
    def __init__(self, root):
        self.root = root
        self.process = None
        self.pending_request = None
        self.stopping = False
        self.close_when_done = False
        self.buttons = []
        root.title(f"报账自动化系统 · {PROJECT}")
        root.geometry("1120x760")
        root.minsize(1020, 660)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        root.protocol("WM_DELETE_WINDOW", self.close)

        style = ttk.Style(root)
        style.configure("TaskTitle.TLabel", font=("Microsoft YaHei UI", 19, "bold"))
        style.configure("TaskHint.TLabel", foreground="#465769")
        style.configure("Task.TButton", padding=(10, 7), anchor="w")

        body = ttk.Frame(root, padding=(18, 16))
        body.grid(sticky="nsew")
        body.columnconfigure(1, weight=1)
        body.rowconfigure(2, weight=1)
        ttk.Label(body, text="报账自动化系统", style="TaskTitle.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(body, text="在左侧选择任务，在右侧查看进度并完成操作。", style="TaskHint.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(4, 14))
        tasks = ttk.Frame(body)
        tasks.grid(row=2, column=0, sticky="nsw", padx=(0, 16))

        approval = ttk.LabelFrame(tasks, text="Casmart 采购单据", padding=(10, 6))
        approval.grid(sticky="ew")
        self.add_task(approval, "自动送审", "完成学校认证后，按原流程送审线下采购单据。", self.submit)
        self.add_task(approval, "采购单据签收", "自动上传并连续签收。可先离线检查材料。", self.receive_order,
                      settings=lambda: self.receive_order(check_only=True), settings_label="材料预检")
        self.add_task(approval, "自动删除", "预览筛选范围，逐条处理有可用删除按钮的单据。", self.delete_orders)
        self.add_task(approval, "仅验证登录", "登录并进入单据列表，适合检查学校认证。", self.login_only)

        attachments = ttk.LabelFrame(tasks, text="文档附件下载与分类", padding=(10, 6))
        attachments.grid(sticky="ew", pady=(10, 0))
        self.add_task(attachments, FEISHU_TASK, "全选并复制整张表，按设置的列下载。", self.feishu_sheet,
                      settings=lambda: self.sheet_entry("feishu", configure=True))
        self.add_task(attachments, ONLINE_TASK, "全选复制，保留商品名与供应商供签收。", self.online_sheet,
                      settings=lambda: self.sheet_entry("tencent", configure=True))
        self.add_task(attachments, "本地 XLSX 附件分类", "在线和 XLSX 共用右侧的读取列设置。", self.local_xlsx,
                      settings=self.configure_columns, settings_label="读取列设置")

        work = ttk.LabelFrame(body, text="当前任务", padding=12)
        work.grid(row=2, column=1, sticky="nsew")
        work.columnconfigure(0, weight=1)
        work.rowconfigure(3, weight=1)
        self.task_title = tk.StringVar(master=root, value="尚未启动任务")
        ttk.Label(work, textvariable=self.task_title, font=("Microsoft YaHei UI", 12, "bold")).grid(sticky="w")
        self.progress = ttk.Progressbar(work, mode="indeterminate")
        self.progress.grid(row=1, column=0, sticky="ew", pady=8)
        self.instruction = tk.StringVar(master=root, value="任务日志会显示在这里，无需打开 CMD 窗口。")
        ttk.Label(work, textvariable=self.instruction, wraplength=500, style="TaskHint.TLabel").grid(
            row=2, column=0, sticky="ew", pady=(0, 8))
        self.notebook = ttk.Notebook(work)
        self.notebook.grid(row=3, column=0, sticky="nsew")
        self.log = ScrolledText(self.notebook, width=58, height=16, wrap="word", state="disabled",
                                font=("Microsoft YaHei UI", 10))
        self.preview = ScrolledText(self.notebook, width=58, height=16, wrap="word", state="disabled",
                                    font=("Microsoft YaHei UI", 10))
        self.notebook.add(self.log, text="运行日志")
        self.notebook.add(self.preview, text="删除预览")
        self.actions = ttk.Frame(work)
        self.actions.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        tools = ttk.Frame(work)
        tools.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        self.stop_button = ttk.Button(tools, text="中止当前任务", command=self.stop_task, state="disabled")
        self.stop_button.pack(side="left")
        ttk.Button(tools, text="清空显示", command=lambda: self.set_text(self.log, "")).pack(side="right")

        footer = ttk.Frame(body)
        footer.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        footer.columnconfigure(0, weight=1)
        self.status = tk.StringVar(master=root, value="等待选择任务")
        ttk.Label(footer, textvariable=self.status, style="TaskHint.TLabel", wraplength=850).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Button(footer, text="打开输出目录", command=self.open_outputs).grid(row=0, column=1, sticky="e", padx=(12, 0))

    def add_task(self, parent, label, description, action, *, settings=None, settings_label="入口设置"):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=4)
        button = ttk.Button(row, text=label, width=23, style="Task.TButton", command=action)
        button.grid(row=0, column=0, sticky="w")
        self.buttons.append(button)
        if settings:
            settings_button = ttk.Button(row, text=settings_label, command=settings)
            settings_button.grid(row=0, column=1, sticky="e", padx=(6, 0))
            self.buttons.append(settings_button)
        ttk.Label(row, text=description, style="TaskHint.TLabel", wraplength=290).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(2, 3)
        )

    def submit(self):
        self.start_casmart("songshen.py", "自动送审")

    def login_only(self):
        self.start_casmart("songshen.py", "仅验证登录", "--login-only")

    def receive_order(self, *, check_only=False):
        if self.process is not None:
            return
        source = filedialog.askdirectory(parent=self.root, title="选择包含 manifest.json 的分类批次文件夹",
                                         initialdir=OUTPUTS if OUTPUTS.is_dir() else PROJECT)
        if not source:
            return
        if check_only:
            # 本地预检只调用标准库脚本，既不探测 Selenium，也不进入登录和业务流程。
            self.start([str(console_python()), str(PROJECT / "receipt_materials.py"), "--folder", source],
                       "材料预检", attachment=True)
        else:
            self.start_casmart("order_receipt.py", "采购单据签收", "--folder", source, "--execute")

    def delete_orders(self):
        # 删除是独立任务，不能由送审或附件分类流程自动触发。
        self.start_casmart("order_delete.py", "自动删除", "--execute")

    def start_casmart(self, script, label, *arguments):
        if self.process is not None:
            return
        try:
            python = resolve_selenium_python()
        except RuntimeError as exc:
            self.status.set(f"{label}未启动：报账运行环境不可用。")
            messagebox.showerror("报账运行环境不可用", str(exc), parent=self.root)
            return
        # 沿用业务脚本，标准输出进入主窗口；不再等待终端回车。
        self.start([python, str(PROJECT / script), *arguments], label)

    def local_xlsx(self):
        filename = filedialog.askopenfilename(parent=self.root, title="选择导出的报账表格", filetypes=[("Excel 表格", "*.xlsx")])
        if not filename:
            return
        source = Path(filename).resolve()
        if not source.is_file() or source.suffix.lower() != ".xlsx":
            messagebox.showwarning("请选择 XLSX 表格", "请选择导出的 .xlsx 文件。", parent=self.root)
            return
        config = self.attachment_config()
        if config is None:
            return
        self.start(
            [str(console_python()), "-m", "attachments", "xlsx", str(source), "--config", str(config),
             "--output", str(OUTPUTS), "--human"],
            "本地 XLSX 附件分类", attachment=True,
        )

    def feishu_sheet(self):
        self.online_sheet(provider="feishu")

    def configure_columns(self):
        if self.process is not None:
            return
        try:
            settings = load_columns(COLUMN_SETTINGS)
        except (OSError, ValueError):
            settings = DEFAULT_COLUMNS
        result = ColumnSettingsDialog(self.root, settings).result
        if result is None:
            return
        try:
            save_columns(COLUMN_SETTINGS, result)
        except OSError:
            messagebox.showerror("保存失败", "无法保存读取列设置，请检查项目 .local 目录是否可写。", parent=self.root)
            return
        self.status.set("读取列设置已保存。下次任务请从 A1 全选复制，清单以商品名称列为准。")

    def attachment_config(self):
        try:
            return create_task_config(load_columns(COLUMN_SETTINGS), PROJECT / ".local")
        except (OSError, ValueError) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "无法保存任务配置，请检查项目 .local 目录。"
            messagebox.showerror("读取列设置不可用", message, parent=self.root)
            return None

    def sheet_entry(self, provider, *, configure=False):
        if self.process is not None:
            return None
        entry = load_sheet_entries().get(provider, {})
        validator = is_feishu_sheet_url if provider == "feishu" else is_tencent_sheet_url
        if not (isinstance(entry, dict) and isinstance(entry.get("url"), str) and validator(entry["url"])
                and isinstance(entry.get("batch", ""), str) and len(entry.get("batch", "")) <= 40):
            entry = {}
        # 已保存时直接启动；只有首次设置或主动修改才显示链接输入框。
        if entry and not configure:
            return entry["url"], entry.get("batch", "")
        label = FEISHU_TASK if provider == "feishu" else ONLINE_TASK
        selection = SheetSelectionDialog(self.root, label + " · 入口设置", provider=provider,
                                         initial=entry, save_only=configure).result
        if selection is None:
            return None
        try:
            save_sheet_entry(provider, *selection)
        except OSError:
            messagebox.showerror("入口保存失败", "请检查项目 .local 目录是否可写，保存后再打开任务。", parent=self.root)
            return None
        if configure:
            self.status.set(f"{label}入口已保存，下次点击任务直接打开。")
        return selection

    def online_sheet(self, provider="tencent"):
        if self.process is not None:
            return
        # 先检查当前环境，避免收集链接后才发现运行时未安装。
        bundled_node = Path(sys.executable).with_name("node.exe")
        node = str(bundled_node) if bundled_node.is_file() else shutil.which("node")
        if not node:
            messagebox.showwarning(
                "缺少 Node.js", "请在安装 Node.js 20 或以上版本后，从报账 Conda 环境重新打开主程序。",
                parent=self.root,
            )
            return
        env = os.environ.copy()
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(PROJECT / ".local" / "pw-browsers"))
        try:
            probe = subprocess.run(
                [node, "-e", "if(+process.versions.node.split('.')[0]<20)process.exit(1);require('playwright');"],
                cwd=PROJECT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            probe = None
        if probe is None or probe.returncode:
            messagebox.showwarning(
                "在线模式依赖尚未就绪",
                "请按 docs/ATTACHMENTS.md 安装 Node.js 20+ 和 Playwright，再试一次。",
                parent=self.root,
            )
            return

        label = FEISHU_TASK if provider == "feishu" else ONLINE_TASK
        selection = self.sheet_entry(provider)
        if selection is None:
            return
        url, batch = selection
        config = self.attachment_config()
        if config is None:
            return
        script = "feishu.mjs" if provider == "feishu" else "authorized.mjs"
        args = [node, str(PROJECT / "browser" / script), url, str(console_python()), str(config), "A"]
        if batch:
            args.append(batch)
        args.append("--selection-only")
        self.start(
            args, label, attachment=True, env=env,
        )

    def start(self, args, label, *, attachment=False, env=None):
        if self.process is not None:
            return
        try:
            self.process = DesktopTask(args, cwd=PROJECT, env=env)
        except OSError:
            self.status.set(f"{label}启动失败，请检查运行环境。")
            messagebox.showerror("任务启动失败", "请检查运行环境和项目目录后重试。", parent=self.root)
            return

        for button in self.buttons:
            button.state(["disabled"])
        self.stopping = False
        self.task_title.set(label)
        self.clear_actions()
        self.set_text(self.preview, "")
        self.notebook.select(self.log)
        self.append_log(f"\n—— {label} ——\n")
        self.instruction.set("正在处理，请查看下方日志。登录验证和网页选区在浏览器中完成。")
        self.stop_button.state(["!disabled"])
        self.progress.start(12)
        self.status.set(f"正在运行{label}。")
        self.root.after(100, self.check_result, label, attachment)

    def check_result(self, label, attachment):
        # 只在 Tk 主线程更新控件；限制每轮处理量，日志较多时窗口仍能响应。
        lines = []
        for _ in range(150):
            try:
                kind, value = self.process.messages.get_nowait()
            except Empty:
                break
            if kind == "log":
                lines.append(value)
                continue
            # 连续日志合并刷新，交互和退出前先显示已有内容，保持事件顺序。
            if lines:
                self.append_log("".join(lines))
                lines.clear()
            if kind == "request" and not self.stopping:
                self.show_request(value)
            elif kind == "stop_error":
                self.stopping = self.close_when_done = False
                self.stop_button.state(["!disabled"])
                self.status.set(value)
                self.append_log(value + "\n")
            elif kind == "exit":
                self.finish_task(value, label, attachment)
                return
        if lines:
            self.append_log("".join(lines))
        self.root.after(100, self.check_result, label, attachment)

    def finish_task(self, result, label, attachment):
        self.process = None
        self.clear_actions()
        self.progress.stop()
        self.stop_button.state(["disabled"])
        for button in self.buttons:
            button.state(["!disabled"])
        if self.stopping:
            self.status.set(f"{label}已中止。请核对网页状态和已产生的结果后再运行。")
        elif label == "材料预检" and result in (0, 2):
            self.status.set("材料预检发现问题，请查看日志中的原表行号和原因。" if result else
                            "本地材料及供应商检查通过。网页支持的文件类型和数量仍需在签收时核对。")
        elif attachment and result == 2:
            self.status.set(f"{label}有缺项或错误。若已生成结果，请查看输出目录里的清单。")
        elif result != 0:
            self.status.set(f"{label}异常结束（退出码 {result}）。")
        elif attachment:
            self.status.set(f"{label}已结束，已生成的结果可在输出目录查看。")
        else:
            self.status.set(f"{label}已结束，请查看本窗口日志和浏览器结果。")
        self.instruction.set(self.status.get())
        self.append_log(self.status.get() + "\n")
        if self.close_when_done:
            self.root.destroy()

    @staticmethod
    def set_text(widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("end", text)
        widget.configure(state="disabled")

    def append_log(self, text):
        # 旧脚本的文字提示转成按钮名称；交互状态由结构化请求决定，不解析日志。
        for old, new in (("输入 c", "点击“下载已复制选区”"), ("输入 p", "点击“补齐发票”"),
                         ("输入 q", "点击“结束附件任务”")):
            text = text.replace(old, new)
        at_bottom = self.log.yview()[1] >= 0.98
        self.log.configure(state="normal")
        self.log.insert("end", text)
        excess = int(self.log.index("end-1c").split(".")[0]) - 1500
        if excess > 0:
            self.log.delete("1.0", f"{excess + 1}.0")
        self.log.configure(state="disabled")
        if at_bottom:
            self.log.see("end")

    def clear_actions(self):
        self.pending_request = None
        for button in self.actions.winfo_children():
            button.destroy()

    def action(self, label, value):
        ttk.Button(self.actions, text=label, command=lambda: self.reply(value)).pack(side="left", padx=(0, 6), pady=3)

    def show_request(self, request):
        self.clear_actions()
        self.pending_request = request
        self.progress.stop()
        kind = request["kind"]
        if kind == "attachment_command":
            self.instruction.set("在表格中全选整张表（从 A1 含表头）并按 Ctrl+C，然后点击“下载已复制选区”。读取列设置在下次任务生效。")
            self.action("下载已复制选区", "c")
            self.action("补齐发票", "p")
            self.action("结束附件任务", "q")
        elif kind == "invoice_folder":
            self.instruction.set("选择 PDF 来源。默认使用本次浏览器任务收到的发票，也可选择本地文件夹。")
            self.action("使用本次下载的 PDF", "")
            ttk.Button(self.actions, text="选择 PDF 文件夹…", command=self.choose_invoices).pack(side="left", padx=(0, 6))
            self.action("返回", "__cancel__")
        elif kind == "delete_preview":
            count = request["count"]
            self.instruction.set(f"本次可删除 {count} 条。请核对“删除预览”；修改网页筛选后点击“刷新预览”。")
            self.set_text(self.preview, request.get("preview", "") or "当前没有可删除单据。")
            self.notebook.select(self.preview)
            if count > 0:
                ttk.Button(self.actions, text=f"确认删除 {count} 条", command=self.confirm_delete).pack(side="left", padx=(0, 6))
            self.action("刷新预览", "r")
            self.action("取消删除", "")
        else:
            self.instruction.set("遇到无法识别的交互请求，请中止任务后检查运行版本。")
        self.status.set("等待操作：" + self.task_title.get())

    def reply(self, value):
        request = self.pending_request
        if self.process is None or request is None:
            return
        try:
            self.process.reply(request["id"], value)
        except (OSError, ValueError):
            self.status.set("任务已结束或连接已断开，请查看日志。")
            self.clear_actions()
            return
        # 立即撤下按钮，避免双击或旧确认被应用到下一轮请求。
        self.clear_actions()
        self.progress.start(12)
        self.instruction.set("正在处理，请查看下方日志。")
        self.status.set("正在运行" + self.task_title.get())
        self.notebook.select(self.log)

    def choose_invoices(self):
        folder = filedialog.askdirectory(parent=self.root, title="选择已确认的发票 PDF 文件夹")
        if folder:
            self.reply(folder)

    def confirm_delete(self):
        request = self.pending_request
        if request and request["kind"] == "delete_preview" and messagebox.askyesno(
                "确认删除", f"将逐条删除刚才预览的 {request['count']} 条单据，确定继续？", parent=self.root):
            self.reply(f"删除 {request['count']} 条")

    def stop_task(self, *, closing=False):
        if self.process is None or self.stopping:
            return
        if not messagebox.askyesno("中止当前任务", "将中止当前任务及其子进程。已上传、送审、签收或删除的操作不会撤销。\n"
                                  "请在下次运行前核对网页状态，确定中止？", parent=self.root):
            return
        self.stopping = True
        self.close_when_done = closing
        self.clear_actions()
        self.stop_button.state(["disabled"])
        self.status.set("正在中止任务，请稍候。")
        self.process.stop()

    def open_outputs(self):
        try:
            OUTPUTS.mkdir(exist_ok=True)
            os.startfile(str(OUTPUTS))
        except (AttributeError, OSError):
            messagebox.showinfo("输出目录", str(OUTPUTS), parent=self.root)

    def close(self):
        if self.process is not None:
            self.stop_task(closing=True)
            return
        self.root.destroy()


def main():
    root = tk.Tk()
    TaskMenu(root)
    root.mainloop()


if __name__ == "__main__":
    main()
