"""使用真实管道和 Tk 按钮验证桌面交互；不连接真实报账服务。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import tkinter as tk
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import Mock, patch

import main
import order_receipt
from gui_tasks import DesktopTask, EVENT_PREFIX


PROJECT = Path(__file__).resolve().parents[1]


class PipeTests(unittest.TestCase):
    def test_unicode_log_request_stale_reply_and_nonzero_exit(self):
        script = ("from gui_tasks import request_choice; import sys; "
                  "print('中文任务日志', flush=True); "
                  "answer=request_choice('delete_preview','核对预览',count=2,preview='合成单据'); "
                  "print('收到：'+answer); sys.exit(2)")
        task = DesktopTask([sys.executable, "-c", script], cwd=PROJECT)
        self.addCleanup(lambda: task.child.kill() if task.child.poll() is None else None)
        self.assertEqual(task.messages.get(timeout=5), ("log", "中文任务日志\n"))
        kind, request = task.messages.get(timeout=5)
        self.assertEqual(kind, "request")
        self.assertEqual(request["preview"], "合成单据")
        task.reply("过期按钮", "删除 999 条")
        task.reply(request["id"], "r")
        self.assertEqual(task.messages.get(timeout=5), ("log", "收到：r\n"))
        self.assertEqual(task.messages.get(timeout=5), ("exit", 2))
        self.assertTrue(task.child.stdout.closed)
        self.assertTrue(task.child.stdin.closed)

    def test_closed_input_cancels_instead_of_confirming(self):
        code = "from gui_tasks import request_choice; print(repr(request_choice('delete_preview','核对')))"
        result = subprocess.run([sys.executable, "-c", code], cwd=PROJECT, input="", text=True,
                                encoding="utf-8", capture_output=True, env={**os.environ, "PYTHONUTF8": "1"})
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.splitlines()[-1], "''")

    def test_production_delete_prompt_keeps_count_preview_and_confirmation_phrase(self):
        task = DesktopTask([sys.executable, "-c",
                            "from order_delete import preview_choice; print(preview_choice(2, '合成甲、乙'))"], cwd=PROJECT)
        kind, request = task.messages.get(timeout=5)
        self.assertEqual(kind, "request")
        self.assertEqual((request["kind"], request["count"], request["preview"]), ("delete_preview", 2, "合成甲、乙"))
        task.reply(request["id"], "删除 2 条")
        self.assertEqual(task.messages.get(timeout=5), ("log", "删除 2 条\n"))
        self.assertEqual(task.messages.get(timeout=5), ("exit", 0))

    @unittest.skipUnless(shutil.which("node"), "需要 Node.js")
    def test_real_node_process_exchanges_unicode_folder_with_desktop(self):
        script = ("import {createTaskInput} from './browser/task_input.mjs'; "
                  "const task=createTaskInput(); const folder=await task.question('PDF来源',{kind:'invoice_folder'}); "
                  "console.log(folder); task.close();")
        task = DesktopTask([shutil.which("node"), "--input-type=module", "-e", script], cwd=PROJECT)
        kind, request = task.messages.get(timeout=5)
        self.assertEqual((kind, request["kind"]), ("request", "invoice_folder"))
        task.reply(request["id"], "C:/合成发票/PDF 文件")
        self.assertEqual(task.messages.get(timeout=5), ("log", "C:/合成发票/PDF 文件\n"))
        self.assertEqual(task.messages.get(timeout=5), ("exit", 0))

    def test_malformed_event_is_visible_log(self):
        task = DesktopTask([sys.executable, "-c", f"print({(EVENT_PREFIX + 'invalid')!r})"], cwd=PROJECT)
        self.assertEqual(task.messages.get(timeout=5), ("log", EVENT_PREFIX + "invalid\n"))
        self.assertEqual(task.messages.get(timeout=5), ("exit", 0))

    def test_stop_ends_real_child_and_reports_exit(self):
        script = ("import subprocess, sys, time; "
                  "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
                  "print('就绪'); time.sleep(30)")
        task = DesktopTask([sys.executable, "-c", script], cwd=PROJECT)
        self.addCleanup(lambda: task.child.kill() if task.child.poll() is None else None)
        self.assertEqual(task.messages.get(timeout=5), ("log", "就绪\n"))
        task.stop()
        kind, code = task.messages.get(timeout=20)
        self.assertEqual(kind, "exit")
        self.assertNotEqual(code, 0)


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.menu = main.TaskMenu(self.root)
        self.addCleanup(self.menu.progress.stop)

    def buttons(self):
        return {button.cget("text"): button for button in self.menu.actions.winfo_children()}

    def test_download_button_replies_once_and_is_removed_while_busy(self):
        self.menu.process = Mock()
        self.menu.show_request(dict(kind="attachment_command", id="capture-1"))
        self.buttons()["下载已复制选区"].invoke()
        self.menu.reply("c")
        self.menu.process.reply.assert_called_once_with("capture-1", "c")
        self.assertEqual(self.buttons(), {})

    def test_invoice_folder_cancel_keeps_request_and_back_sends_cancel(self):
        self.menu.process = Mock()
        self.menu.show_request(dict(kind="invoice_folder", id="pdf-1"))
        with patch.object(main.filedialog, "askdirectory", return_value=""):
            self.buttons()["选择 PDF 文件夹…"].invoke()
        self.menu.process.reply.assert_not_called()
        self.buttons()["返回"].invoke()
        self.menu.process.reply.assert_called_once_with("pdf-1", "__cancel__")

    def test_invoice_folder_with_spaces_and_unicode_is_one_reply(self):
        self.menu.process = Mock()
        self.menu.show_request(dict(kind="invoice_folder", id="pdf-2"))
        with patch.object(main.filedialog, "askdirectory", return_value="C:/合成材料/PDF 文件"):
            self.buttons()["选择 PDF 文件夹…"].invoke()
        self.menu.process.reply.assert_called_once_with("pdf-2", "C:/合成材料/PDF 文件")

    def test_delete_preview_requires_explicit_confirmation_and_supports_refresh(self):
        self.menu.process = Mock()
        self.menu.show_request(dict(kind="delete_preview", id="delete-1", count=2, preview="合成甲\n合成乙"))
        self.assertIn("合成乙", self.menu.preview.get("1.0", "end"))
        with patch.object(main.messagebox, "askyesno", return_value=False):
            self.buttons()["确认删除 2 条"].invoke()
        self.menu.process.reply.assert_not_called()
        self.buttons()["刷新预览"].invoke()
        self.menu.process.reply.assert_called_once_with("delete-1", "r")
        self.menu.show_request(dict(kind="delete_preview", id="delete-2", count=1, preview="合成甲"))
        with patch.object(main.messagebox, "askyesno", return_value=True):
            self.buttons()["确认删除 1 条"].invoke()
        self.menu.process.reply.assert_called_with("delete-2", "删除 1 条")

    def test_empty_delete_preview_has_no_confirmation_button(self):
        self.menu.show_request(dict(kind="delete_preview", id="empty", count=0, preview=""))
        self.assertEqual(set(self.buttons()), {"刷新预览", "取消删除"})

    def test_real_child_output_is_drained_to_gui_and_completion_unlocks_tasks(self):
        self.menu.start([sys.executable, "-c", "print('合成任务已完成')"], "离线合成任务")
        limit = time.monotonic() + 6
        while self.menu.process is not None and time.monotonic() < limit:
            self.root.update()
            time.sleep(0.01)
        self.assertIsNone(self.menu.process)
        self.assertIn("合成任务已完成", self.menu.log.get("1.0", "end"))
        self.assertTrue(all(not button.instate(["disabled"]) for button in self.menu.buttons))
        self.assertIsNone(self.menu.pending_request)

    def test_spawn_failure_is_reported_without_locking_menu(self):
        with patch.object(main, "DesktopTask", side_effect=OSError("合成启动失败")), \
             patch.object(main.messagebox, "showerror"):
            self.menu.start(["missing"], "合成任务")
        self.assertIsNone(self.menu.process)
        self.assertIn("启动失败", self.menu.status.get())
        self.assertTrue(all(not button.instate(["disabled"]) for button in self.menu.buttons))

    def test_stop_requires_confirmation_and_waits_for_exit(self):
        self.menu.process = Mock()
        with patch.object(main.messagebox, "askyesno", return_value=False):
            self.menu.stop_task()
        self.menu.process.stop.assert_not_called()
        task = self.menu.process
        with patch.object(main.messagebox, "askyesno", return_value=True):
            self.menu.stop_task()
        task.stop.assert_called_once()
        self.menu.finish_task(1, "合成任务", False)
        self.assertIn("已中止", self.menu.status.get())

    def test_local_check_button_uses_no_browser_or_execution_flag(self):
        buttons = {b.cget("text"): b for b in self.menu.buttons}
        with patch.object(main.filedialog, "askdirectory", return_value="C:/合成批次"), \
             patch.object(main, "resolve_selenium_python") as probe, patch.object(self.menu, "start") as start:
            buttons["材料预检"].invoke()
        probe.assert_not_called()
        self.assertEqual(start.call_args.args[0], [str(main.console_python()),
                         str(PROJECT / "receipt_materials.py"), "--folder", "C:/合成批次"])
        self.menu.finish_task(2, "材料预检", True)
        self.assertIn("原表行号", self.menu.status.get())

    def test_receipt_folder_is_selected_in_main_window(self):
        with patch.object(main.filedialog, "askdirectory", return_value="C:/合成批次"), \
             patch.object(main, "resolve_selenium_python", return_value=sys.executable), \
             patch.object(self.menu, "start") as start:
            self.menu.receive_order()
        args = start.call_args.args[0]
        # 真实业务入口解析 GUI 生成的参数，并在本地预检处停止，绝不进入登录。
        with patch.object(order_receipt, "load_manifest", side_effect=order_receipt.ReceiptStopped("合成预检停止")) as load, \
             patch.object(order_receipt.shared, "ask_credentials") as accounts, redirect_stdout(StringIO()):
            self.assertEqual(order_receipt.main(args[2:]), 2)
        load.assert_called_once_with("C:/合成批次")
        accounts.assert_not_called()


if __name__ == "__main__":
    unittest.main()
