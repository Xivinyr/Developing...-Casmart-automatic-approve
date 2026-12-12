"""可变列、整表复制和商品名称到签收的合成回归，不使用真实剪贴板或报账数据。"""
import base64
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import main
from attachment_settings import create_task_config, load_columns, save_columns, validate_columns
from attachments import __main__ as app
from attachments.clipboard import ClipboardInputError, read_whole_sheet_html
from attachments.core import Asset, AttachmentInputError, Cell, Sheet, classify
from receipt_batch import match_batch_plan


PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRAAAAABJRU5ErkJggg==')
SETTINGS = dict(product_column='B', supplier_column='E', start_row=2, end_row=None,
                columns={'C': '订单截图', 'D': '支付记录', 'G': '发票', 'I': '开箱实物图'})


class ColumnTests(unittest.TestCase):
    def test_saved_columns_are_restored_and_existing_task_config_is_frozen(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            settings_path = folder / 'columns.json'
            save_columns(settings_path, SETTINGS)
            menu = main.TaskMenu.__new__(main.TaskMenu)
            menu.root = Mock()
            with patch.object(main, 'COLUMN_SETTINGS', settings_path), patch.object(main, 'PROJECT', folder):
                first = menu.attachment_config()
                save_columns(settings_path, dict(SETTINGS, product_column='A'))
                second = menu.attachment_config()
            self.assertEqual(json.loads(first.read_text(encoding='utf-8'))['product_column'], 'B')
            self.assertEqual(json.loads(second.read_text(encoding='utf-8'))['product_column'], 'A')
            self.assertNotEqual(first, second)
            self.assertEqual(load_columns(settings_path)['supplier_column'], 'E')

    def test_local_xlsx_task_uses_gui_column_settings(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            source = folder / 'synthetic.xlsx'
            source.touch()
            settings_path = folder / 'columns.json'
            save_columns(settings_path, SETTINGS)
            menu = main.TaskMenu.__new__(main.TaskMenu)
            menu.root, menu.start = Mock(), Mock()
            with patch.object(main, 'COLUMN_SETTINGS', settings_path), patch.object(main, 'PROJECT', folder), \
                 patch.object(main.filedialog, 'askopenfilename', return_value=str(source)):
                menu.local_xlsx()
            args = menu.start.call_args.args[0]
            self.assertEqual(args[3], 'xlsx')
            config = json.loads(Path(args[args.index('--config') + 1]).read_text(encoding='utf-8'))
            self.assertEqual((config['product_column'], config['supplier_column'], config['columns']), ('B', 'E', SETTINGS['columns']))

    def test_gui_column_dialog_saves_letters_and_keeps_previous_values_on_cancel(self):
        with TemporaryDirectory() as temp, patch.object(main, 'COLUMN_SETTINGS', Path(temp) / 'columns.json'):
            menu = main.TaskMenu.__new__(main.TaskMenu)
            menu.root, menu.status, menu.process = Mock(), Mock(), None
            with patch.object(main, 'ColumnSettingsDialog', return_value=Mock(result=SETTINGS)):
                menu.configure_columns()
            with patch.object(main, 'ColumnSettingsDialog', return_value=Mock(result=None)) as dialog:
                menu.configure_columns()
            self.assertEqual(dialog.call_args.args[1], SETTINGS)
            self.assertEqual(load_columns(main.COLUMN_SETTINGS), SETTINGS)

    def test_duplicate_missing_and_out_of_range_columns_are_rejected(self):
        for changes in ({'product_column': 'E'}, {'product_column': ''}, {'product_column': 'A1'},
                        {'supplier_column': 'XFE'}, {'start_row': 1}, {'end_row': 1},
                        {'columns': {'C': '订单截图'}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_columns(dict(SETTINGS, **changes))
        self.assertEqual(validate_columns(dict(SETTINGS, product_column=' b '))['product_column'], 'B')

    def test_actual_clipboard_cli_uses_a1_rows_and_marks_custom_invoice_column(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            config = create_task_config(SETTINGS, folder)
            prepared = folder / 'prepared.json'
            rows = ['<tr>' + '<td>新模板表头</td>' * 10 + '</tr>']
            values = ['备注', '商品名称原值 T12', '', '', '供应商甲', '', '完全不同的发票99.pdf', '', '', '其他列']
            rows.append('<tr>' + ''.join('<td>' + value + '</td>' for value in values) + '</tr>')
            argv = ['attachments', 'clipboard', '--manual-selection', '--config', str(config),
                    '--prepare', str(prepared), '--invoice-links']
            with patch.object(sys, 'argv', argv), patch.object(app, 'read_windows_html', return_value='<table>'+''.join(rows)+'</table>'), redirect_stdout(StringIO()):
                self.assertIsNone(app.main())
            cells = json.loads(prepared.read_text(encoding='utf-8'))[0]['cells']
            self.assertEqual(next(cell['text'] for cell in cells if (cell['row'], cell['col']) == (2, 2)), values[1])
            self.assertEqual([(cell['row'], cell['col']) for cell in cells if cell.get('invoice_link')], [(2, 7)])

    def test_full_sheet_rejects_old_partial_range_and_multiple_tables(self):
        config = dict(SETTINGS, clipboard_mode='whole_sheet')
        for raw in ('<table><tr>'+'<td></td>'*4+'</tr></table>',
                    '<table><tr><td>x</td></tr></table><table><tr><td>y</td></tr></table>'):
            with self.subTest(raw=raw), self.assertRaises(ClipboardInputError):
                read_whole_sheet_html(raw, config)

    def test_prepare_ignores_unselected_data_and_stores_inline_images_once(self):
        invalid = '<img src="data:bad">'
        embedded = base64.b64encode(PNG).decode()
        header = '<tr><th colspan="9">表头' + invalid + '</th></tr>'
        fields = ['其他列' + invalid, '商品 102' + invalid, f'<img src="data:image/png;base64,{embedded}">',
                  '', '供应商甲' + invalid, '', '票.pdf', '', '']
        data = '<tr>' + ''.join(f'<td>{text}</td>' for text in fields) + '</tr>'
        footer = '<tr>' + '<td>范围外' + invalid + '</td>' * 9 + '</tr>'
        sheets = read_whole_sheet_html('<table>' + header + data + footer + '</table>', dict(SETTINGS, end_row=2))
        prepared = app.snapshot(sheets)
        text = json.dumps(prepared, ensure_ascii=False)
        self.assertTrue(all(value not in text for value in ('表头', '范围外', '其他列', 'data:')))
        self.assertEqual(text.count(embedded), 1)
        sheet, = app.from_snapshot(prepared)
        self.assertEqual(sheet.cell(2, 3).assets[0].data, PNG)
        self.assertEqual(sheet.cell(2, 2).text, '商品 102')
        self.assertEqual(sheet.cell(2, 5).text, '供应商甲')
        self.assertEqual({col for row, col in sheet.cells if row == 2}, {2, 3, 4, 5, 7, 9})

    def test_bad_inline_data_in_selected_attachment_is_still_rejected(self):
        row = '<td></td>' * 2 + '<td><img src="data:bad"></td>' + '<td></td>' * 6
        html = '<table><tr><th colspan="9">标题</th></tr><tr>' + row + '</tr></table>'
        with self.assertRaisesRegex(ClipboardInputError, 'clipboard_invalid_attachment'):
            read_whole_sheet_html(html, SETTINGS)

    def test_sparse_sheet_retains_merged_attachments_and_supplier_within_range(self):
        sheet = Sheet('合成', {(2, 2): Cell('共同商品'), (2, 5): Cell('供应商甲'),
                    (2, 3): Cell(assets=[Asset('inline', PNG)]), (1048576, 14): Cell('无关尾行')},
                    [(2, 3, 5, 3), (2, 2, 5, 2), (2, 5, 5, 5)])
        with TemporaryDirectory() as temp:
            _, report = classify(iter([sheet]), temp, dict(SETTINGS, start_row=3, end_row=4))
            record, = report['records']
            self.assertEqual((record['rows'], record['row'], record['supplier']), ([3, 4], 2, '供应商甲'))
            self.assertEqual((report['saved'], report['duplicates']), (1, 1))

    def test_overlapping_merges_or_missing_names_in_later_sheet_leave_no_output(self):
        valid = Sheet('合成', {(2, 2): Cell('商品')})
        for sheet in (Sheet('缺名', {(5, 3): Cell('附件')}),
                      Sheet('重叠', merges=[(2, 5, 4, 5), (4, 5, 6, 5)])):
            with self.subTest(name=sheet.name), TemporaryDirectory() as temp:
                with self.assertRaises(AttachmentInputError):
                    classify([valid, sheet], temp, SETTINGS)
                self.assertEqual(list(Path(temp).iterdir()), [])

    def test_product_name_with_digits_wins_over_invoice_name_and_matches_receipt(self):
        name = '商品名称原值 T12 100'
        cells = {(2, 2): Cell(name), (2, 5): Cell('供应商甲')}
        for col, category in SETTINGS['columns'].items():
            number = {'C': 3, 'D': 4, 'G': 7, 'I': 9}[col]
            cells[2, number] = Cell('完全不同的发票99.50.pdf' if category == '发票' else '',
                                   [Asset('fixture', b'%PDF-1.4\n%%EOF' if category == '发票' else PNG)])
        with TemporaryDirectory() as temp:
            root, report = classify([Sheet('原表', cells)], temp, SETTINGS)
            self.assertEqual(report['records'][0]['product'], name)
            self.assertEqual(report['records'][0]['product_column'], 'B')
            plan, indices, reason = match_batch_plan(root / 'manifest.json', report, '供应商甲', [name])
            self.assertIsNotNone(plan)
            self.assertEqual((indices, reason), ((0,), ''))
            wrong, _, reason = match_batch_plan(root / 'manifest.json', report, '供应商甲', ['完全不同的发票'])
            self.assertIsNone(wrong)
            self.assertIn('商品名称', reason)

    def test_blank_explicit_product_never_falls_back_to_invoice_or_writes_output(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / 'outputs'
            sheet = Sheet('原表', {(2, 7): Cell('发票名99.pdf', [Asset('fixture', b'%PDF-1.4\n%%EOF')])})
            with self.assertRaises(AttachmentInputError):
                classify([sheet], output, SETTINGS)
            self.assertFalse(output.exists())
