"""飞书知识库链接与桌面入口；使用模拟启动，不访问真实表格。"""
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import main

class FeishuMenuTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.entries_path = Path(directory.name) / "sheet-entries.json"
        settings = patch.object(main, "SHEET_ENTRIES", self.entries_path)
        settings.start()
        self.addCleanup(settings.stop)
        columns = patch.object(main, "COLUMN_SETTINGS", Path(directory.name) / "attachment-columns.json")
        columns.start()
        self.addCleanup(columns.stop)

    def menu(self):
        menu = main.TaskMenu.__new__(main.TaskMenu)
        menu.root, menu.start, menu.status = Mock(), Mock(), Mock()
        menu.process = None
        return menu

    def test_wiki_sheet_url_is_preserved_and_other_sites_are_rejected(self):
        self.assertTrue(main.is_feishu_sheet_url("https://team.feishu.cn/wiki/test?sheet=abc&fromScene=spaceOverview"))
        self.assertTrue(main.is_feishu_sheet_url("https://team.feishu.cn/sheets/test"))
        for url in (
            "http://team.feishu.cn/wiki/test", "https://feishu.cn.evil.test/wiki/test",
            "https://user@team.feishu.cn/wiki/test", "https://team.feishu.cn:444/wiki/test",
            "https://team.feishu.cn/docx/test", "https://team.feishu.cn/base/test",
            "https://team.feishu.cn/wiki/test\n", "https://team.feishu.cn\\@evil.test/wiki/test",
        ):
            with self.subTest(url=url):
                self.assertFalse(main.is_feishu_sheet_url(url))

    def test_menu_starts_feishu_script_with_full_sheet_query(self):
        menu = self.menu()
        url = "https://team.feishu.cn/wiki/test?sheet=abc"
        with patch.object(main.shutil, "which", return_value="node.exe"), \
             patch.object(main.subprocess, "run", return_value=Mock(returncode=0)), \
             patch.object(main, "SheetSelectionDialog", return_value=Mock(result=(url, "12月"))) as dialog:
            menu.feishu_sheet()
        args, label = menu.start.call_args.args
        self.assertEqual(label, main.FEISHU_TASK)
        self.assertEqual(args[1], str(main.PROJECT / "browser" / "feishu.mjs"))
        self.assertEqual(args[2], url)
        self.assertEqual(args[-2:], ["12月", "--selection-only"])
        self.assertTrue(menu.start.call_args.kwargs["attachment"])
        dialog.assert_called_once_with(menu.root, main.FEISHU_TASK + " · 入口设置", provider="feishu", initial={}, save_only=False)

        # 换一个菜单实例模拟重启；持久化入口应跳过链接弹窗，直接使用完整工作表参数。
        restarted = self.menu()
        with patch.object(main.shutil, "which", return_value="node.exe"), \
             patch.object(main.subprocess, "run", return_value=Mock(returncode=0)), \
             patch.object(main, "SheetSelectionDialog") as dialog:
            restarted.feishu_sheet()
        dialog.assert_not_called()
        restarted_args = restarted.start.call_args.args[0]
        self.assertEqual(restarted_args[:4] + restarted_args[5:], args[:4] + args[5:])
        self.assertEqual(json.loads(Path(restarted_args[4]).read_text(encoding="utf-8")),
                         json.loads(Path(args[4]).read_text(encoding="utf-8")))

    def test_edit_entry_prefills_existing_values_and_preserves_other_provider(self):
        main.save_sheet_entry("feishu", "https://team.feishu.cn/wiki/old?sheet=old", "旧批次")
        main.save_sheet_entry("tencent", "https://docs.qq.com/sheet/synthetic", "腾讯批次")
        menu = self.menu()
        with patch.object(main, "SheetSelectionDialog", return_value=Mock(
                result=("https://team.feishu.cn/wiki/new?sheet=new", "新批次"))) as dialog:
            menu.sheet_entry("feishu", configure=True)
        self.assertTrue(dialog.call_args.kwargs["save_only"])
        self.assertEqual(dialog.call_args.kwargs["initial"]["batch"], "旧批次")
        menu.start.assert_not_called()
        restarted = self.menu()
        self.assertEqual(restarted.sheet_entry("feishu"), ("https://team.feishu.cn/wiki/new?sheet=new", "新批次"))
        self.assertEqual(restarted.sheet_entry("tencent"), ("https://docs.qq.com/sheet/synthetic", "腾讯批次"))

    def test_cancel_edit_keeps_saved_entry(self):
        main.save_sheet_entry("feishu", "https://team.feishu.cn/wiki/synthetic", "")
        before = self.entries_path.read_bytes()
        with patch.object(main, "SheetSelectionDialog", return_value=Mock(result=None)):
            self.assertIsNone(self.menu().sheet_entry("feishu", configure=True))
        self.assertEqual(self.entries_path.read_bytes(), before)

    def test_corrupt_or_invalid_saved_entry_requires_setup_instead_of_opening(self):
        for content in ('invalid json', '[]', '{"feishu":{"url":"https://untrusted.test/wiki/test","batch":""}}'):
            with self.subTest(content=content):
                self.entries_path.write_text(content, encoding="utf-8")
                menu = self.menu()
                with patch.object(main, "SheetSelectionDialog", return_value=Mock(result=None)) as dialog:
                    self.assertIsNone(menu.sheet_entry("feishu"))
                dialog.assert_called_once()
                self.assertEqual(dialog.call_args.kwargs["initial"], {})
                menu.start.assert_not_called()
