"""飞书知识库链接与桌面入口；使用模拟启动，不访问真实表格。"""
from unittest import TestCase
from unittest.mock import Mock, patch
import main

class FeishuMenuTests(TestCase):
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
        menu = main.TaskMenu.__new__(main.TaskMenu)
        menu.root, menu.start = Mock(), Mock()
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
        dialog.assert_called_once_with(menu.root, main.FEISHU_TASK, provider="feishu")
