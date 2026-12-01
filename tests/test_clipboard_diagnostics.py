"""使用合成表格与模拟读取，不接触 Windows 的真实剪贴板。"""
import ctypes
import base64
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch

from attachments import clipboard
from attachments.clipboard import ClipboardInputError, read_html, read_manual_html, read_windows_html
from attachments import __main__ as app


TABLE = b'<table><tr><td>included</td></tr></table>'
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRAAAAABJRU5ErkJggg==")


class ClipboardDiagnosticsTests(unittest.TestCase):
    def test_manual_four_columns_keep_attachment_positions_and_invoice_markers(self):
        raw = '<table><tr><td></td><td></td><td>合成商品.pdf</td><td></td></tr></table>'
        sheets = read_manual_html(raw, config={"supplier_column": "K"})
        self.assertEqual({col for row, col in sheets[0].cells}, {20, 21, 22, 23})
        captured = app.snapshot(sheets, invoice_config={}, include_filenames=True)
        self.assertEqual([cell["col"] for cell in captured[0]["cells"] if cell.get("invoice_link")], [22])

    def test_manual_full_range_inherits_supplier_merge_without_moving_attachments(self):
        middle = '<td></td>' * 8
        raw = ('<table><tr><td rowspan="2">合成供应商</td>' + middle +
               '<td></td><td></td><td>商品甲.pdf</td><td></td></tr><tr>' + middle +
               '<td></td><td></td><td>商品乙.pdf</td><td></td></tr></table>')
        sheet, = read_manual_html(raw, config={"supplier_column": "K"})
        self.assertEqual(sheet.cell(3, 11).text, "合成供应商")
        self.assertEqual(sheet.cell(3, 22).text, "商品乙.pdf")

    def test_manual_incomplete_or_wrong_width_stops_with_specific_message(self):
        for raw in ('<table><tr><td></td><td></td></tr></table>',
                    '<table><tr><td></td><td></td><td></td><td></td></tr><tr><td></td></tr></table>'):
            with self.subTest(raw=raw), self.assertRaises(ClipboardInputError):
                read_manual_html(raw)

    def test_actual_manual_cli_prepares_and_saves_images_from_four_columns(self):
        image = '<td><img src="data:image/png;base64,' + base64.b64encode(PNG).decode() + '"></td>'
        raw = ('<table><tr>' + image + image + '<td>合成商品.pdf</td>' + image + '</tr></table>').encode()
        with TemporaryDirectory() as temp:
            root = Path(temp)
            prepared = root / "prepared.json"
            argv = ["attachments", "clipboard", "--manual-selection", "--supplier-column", "K",
                    "--prepare", str(prepared), "--invoice-links", "--human"]
            with patch.object(sys, "argv", argv), patch.object(app, "read_windows_html", return_value=raw), redirect_stdout(StringIO()):
                app.main()
            data = json.loads(prepared.read_text(encoding="utf-8"))
            self.assertEqual({cell["col"] for cell in data[0]["cells"]}, {20, 21, 22, 23})
            argv = ["attachments", "snapshot", str(prepared), "--output", str(root / "outputs"), "--supplier-column", "K"]
            output = StringIO()
            with patch.object(sys, "argv", argv), redirect_stdout(output):
                self.assertEqual(app.main(), 2)  # 合成选区只提供发票文件名，三类图片应保存成功。
            summary = json.loads(output.getvalue())
            report = json.loads((Path(summary["output"]) / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(report["saved"], 3)
            self.assertEqual(report["records"][0]["product"], "合成商品")

    def test_unexpected_cli_error_reports_location_without_private_config(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            html, config = root / "input.html", root / "config.json"
            html.write_bytes(TABLE)
            config.write_text(json.dumps({"columns": [], "private": "private_test_value"}), encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", "-m", "attachments", "html", str(html),
                                     "--config", str(config), "--output", str(root / "outputs")],
                                    cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(result.returncode, 2)
            self.assertIn("AttributeError", result.stdout)
            self.assertRegex(result.stdout, r"core\.py 第 \d+ 行")
            self.assertNotIn("private_test_value", result.stdout + result.stderr)

    def test_retries_when_clipboard_is_busy_or_html_arrives_late(self):
        with patch.object(clipboard, '_read_windows_html_once', side_effect=[
            ClipboardInputError('clipboard_busy'),
            ClipboardInputError('clipboard_has_no_html'),
            TABLE,
        ]), patch.object(clipboard.time, 'sleep') as sleep:
            self.assertEqual(read_windows_html(), TABLE)
        self.assertEqual(sleep.call_count, 2)

    def test_non_html_retry_is_bounded_and_preserves_reason(self):
        with patch.object(clipboard, '_read_windows_html_once', side_effect=ClipboardInputError('clipboard_has_no_html')) as read, \
             patch.object(clipboard.time, 'sleep'):
            with self.assertRaises(ClipboardInputError) as raised:
                read_windows_html()
        self.assertEqual(raised.exception.code, 'clipboard_has_no_html')
        self.assertEqual(read.call_count, 8)

    def test_automatic_copy_waits_for_a_different_sequence(self):
        with patch.object(clipboard, '_read_windows_html_once', side_effect=[
            ClipboardInputError('clipboard_not_updated'),
            TABLE,
        ]) as read, patch.object(clipboard.time, 'sleep'):
            self.assertEqual(read_windows_html(after_sequence=42), TABLE)
        self.assertEqual(read.call_args_list, [call(42), call(42)])

    def test_stale_clipboard_is_not_read(self):
        api = Mock()
        with patch.object(ctypes, 'windll', api, create=True), patch.object(clipboard.os, 'name', 'nt'), \
             patch.object(clipboard, 'clipboard_sequence', return_value=42), \
             self.assertRaises(ClipboardInputError) as raised:
            clipboard._read_windows_html_once(after_sequence=42)
        self.assertEqual(raised.exception.code, 'clipboard_not_updated')
        api.user32.GetClipboardData.assert_not_called()
        api.user32.CloseClipboard.assert_called_once()

    def test_automatic_copy_rejects_geometry_mismatch(self):
        four_cells = b'<td></td>' * 4
        for raw in (
            b'<table><tr>' + four_cells + b'</tr><tr><td>too narrow</td></tr></table>',
            b'<table><tr>' + four_cells + b'</tr></table>',
            b'<table><tr>' + four_cells + b'<td>extra</td></tr><tr>' + four_cells + b'</tr></table>',
            b'<table><tr><td rowspan="3">outside</td>' + b'<td></td>' * 3 + b'</tr></table>',
        ):
            with self.subTest(raw=raw), self.assertRaises(ClipboardInputError) as raised:
                read_html(raw, expected_end=(3, 23), trim_trailing_empty=True)
            self.assertEqual(raised.exception.code, 'clipboard_range_mismatch')

    def test_trim_preserves_internal_blank_rows_and_image_only_data(self):
        raw = (
            b'<table><tr><td rowspan="4">record</td><td></td><td></td><td></td></tr>'
            b'<tr><td>&nbsp;</td><td> </td><td></td></tr>'
            b'<tr><td></td><td></td><td><img src="data:image/png;base64,eA=="></td></tr>'
            b'<tr><td></td><td> </td><td></td></tr></table>'
        )
        sheet, = read_html(raw, expected_end=(5, 23), trim_trailing_empty=True)
        self.assertEqual({row for row, col in sheet.cells}, {2, 3, 4})
        self.assertEqual(sheet.merges, [(2, 20, 4, 20)])
        self.assertTrue(sheet.cells[(4, 23)].assets)

    def test_automatic_copy_with_only_whitespace_has_no_records(self):
        raw = b'<table><tr><td>&nbsp;</td><td></td><td> </td><td></td></tr></table>'
        with self.assertRaises(ClipboardInputError) as raised:
            read_html(raw, expected_end=(2, 23), trim_trailing_empty=True)
        self.assertEqual(raised.exception.code, 'clipboard_empty_selection')

    def test_invalid_offsets_use_explicit_fragment_without_surrounding_tables(self):
        raw = (
            b'StartFragment:0000000020\r\nEndFragment:9999999999\r\n'
            b'<table><tr><td>outside</td></tr></table><!--StartFragment-->'
            + TABLE + b'<!--EndFragment-->'
        )
        sheet, = read_html(raw)
        self.assertEqual([cell.text for cell in sheet.cells.values()], ['included'])

    def test_format_errors_have_distinct_redacted_codes(self):
        for raw, code in (
            (b'StartFragment:00\nEndFragment:9999\n' + TABLE, 'invalid_cf_html'),
            (b'<img alt="sensitive_test_value" src="blob:irrelevant">', 'clipboard_no_table'),
            (b'<table><tr><td colspan="sensitive_test_value"></td></tr></table>', 'clipboard_invalid_span'),
            (b'<table><tr><td><img src="data:;base64,sensitive_test_value"></td></tr></table>', 'clipboard_invalid_attachment'),
        ):
            with self.subTest(code=code):
                with self.assertRaises(ClipboardInputError) as raised:
                    read_html(raw)
                self.assertEqual(raised.exception.code, code)
                self.assertNotIn('sensitive_test_value', str(raised.exception))
