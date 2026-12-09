"""验证误用无 Selenium 的 Python 启动菜单时的环境回退，不访问真实网站。"""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import main
import task_runtime


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.current = self.root / "python.exe"
        self.current.touch()
        self.dedicated = self.root / "reimbursement_auto" / "python.exe"
        self.dedicated.parent.mkdir()
        self.dedicated.touch()

    def resolve(self, candidates, outcomes):
        with patch.object(task_runtime, "python_candidates", return_value=iter(candidates)), \
             patch.object(task_runtime.subprocess, "run", side_effect=outcomes) as run:
            result = task_runtime.resolve_selenium_python()
        return result, run

    def test_missing_selenium_falls_back_to_dedicated_environment(self):
        result, run = self.resolve([self.current, self.dedicated],
                                   [Mock(returncode=1), Mock(returncode=0)])
        self.assertEqual(result, str(self.dedicated))
        self.assertEqual([call.args[0][0] for call in run.call_args_list],
                         [str(self.current), str(self.dedicated)])

    def test_working_current_environment_is_preserved(self):
        result, run = self.resolve([self.current, self.dedicated], [Mock(returncode=0)])
        self.assertEqual(result, str(self.current))
        self.assertEqual(run.call_count, 1)

    def test_missing_files_and_duplicate_candidates_are_skipped(self):
        result, run = self.resolve([self.root / "missing.exe", self.current, self.current, self.dedicated],
                                   [Mock(returncode=1), Mock(returncode=0)])
        self.assertEqual(result, str(self.dedicated))
        self.assertEqual(run.call_count, 2)

    def test_broken_or_timed_out_interpreter_can_fall_back(self):
        for failure in (OSError("synthetic"), subprocess.TimeoutExpired("python", 5)):
            with self.subTest(failure=type(failure).__name__):
                result, _ = self.resolve([self.current, self.dedicated], [failure, Mock(returncode=0)])
                self.assertEqual(result, str(self.dedicated))

    def test_no_usable_environment_reports_how_to_recover(self):
        with self.assertRaisesRegex(RuntimeError, "Selenium.*Tk"):
            self.resolve([self.current], [Mock(returncode=1)])

    def test_pythonw_uses_sibling_console_interpreter(self):
        self.assertEqual(task_runtime.console_python(self.root / "pythonw.exe"), self.current)

    def test_registered_named_environment_is_discovered(self):
        registry = self.root / ".conda" / "environments.txt"
        registry.parent.mkdir()
        registry.write_text(f"{self.root / 'other'}\n{self.dedicated.parent}\n", encoding="utf-8")
        with patch.object(task_runtime.Path, "home", return_value=self.root), \
             patch.object(task_runtime, "console_python", return_value=self.current), \
             patch.dict(task_runtime.os.environ, {}, clear=True), \
             patch.object(task_runtime.shutil, "which", return_value=None):
            candidates = list(task_runtime.python_candidates())
        self.assertEqual(candidates[:2], [self.current, self.dedicated])
        self.assertNotIn(self.root / "other" / "python.exe", candidates)


class MenuStartupTests(unittest.TestCase):
    def setUp(self):
        self.menu = main.TaskMenu.__new__(main.TaskMenu)
        self.menu.process = None
        self.menu.root = Mock()
        self.menu.status = Mock()
        self.menu.start = Mock()

    def test_both_approval_modes_use_checked_python_and_keep_console(self):
        for action, label, arguments in (
            (self.menu.submit, "自动送审", []),
            (self.menu.login_only, "仅验证登录", ["--login-only"]),
        ):
            with self.subTest(label=label), \
                 patch.object(main, "resolve_selenium_python", return_value="dedicated/python.exe"):
                action()
                self.menu.start.assert_called_with(
                    ["dedicated/python.exe", str(main.PROJECT / "songshen.py"), *arguments, "--wait-on-exit"],
                    label, console=True,
                )

    def test_dependency_failure_explains_problem_without_spawning(self):
        with patch.object(main, "resolve_selenium_python", side_effect=RuntimeError("缺少 Selenium")), \
             patch.object(main.messagebox, "showerror") as show:
            self.menu.login_only()
        self.menu.start.assert_not_called()
        show.assert_called_once_with("报账运行环境不可用", "缺少 Selenium", parent=self.menu.root)
        self.menu.status.set.assert_called_once()


if __name__ == "__main__":
    unittest.main()
