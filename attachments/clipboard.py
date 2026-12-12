"""Windows CF_HTML 与 rowspan/colspan 解析；不读取其他剪贴板格式。"""
import base64
import os
import re
import time
from html.parser import HTMLParser
from .core import DEFAULT, Asset, Cell, Sheet, column


class ClipboardInputError(ValueError):
    """可向用户解释的剪贴板错误，代码不包含复制的数据。"""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def clipboard_sequence():
    """读取 Windows 剪贴板更新编号，不读取其中的数据。"""
    if os.name != 'nt':
        raise ClipboardInputError('clipboard_not_supported')

    import ctypes
    from ctypes import wintypes
    get_sequence = ctypes.windll.user32.GetClipboardSequenceNumber
    get_sequence.argtypes = []
    get_sequence.restype = wintypes.DWORD
    sequence = get_sequence()
    if not sequence:
        raise ClipboardInputError('clipboard_sequence_unavailable')
    return sequence


def read_windows_html(after_sequence=None):
    # 浏览器可能稍后才发布 HTML 格式，或剪贴板暂时被其他程序占用。
    for attempt in range(8):
        try:
            if after_sequence is None:
                return _read_windows_html_once()
            return _read_windows_html_once(after_sequence)
        except ClipboardInputError as exc:
            if exc.code not in ('clipboard_busy', 'clipboard_has_no_html', 'clipboard_not_updated') or attempt == 7:
                raise
            time.sleep(0.15)


def _read_windows_html_once(after_sequence=None):
    if os.name != 'nt':
        raise ClipboardInputError('clipboard_not_supported')

    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalSize.argtypes = [wintypes.HANDLE]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]

    fmt = user32.RegisterClipboardFormatW('HTML Format')
    if not fmt:
        raise ClipboardInputError('clipboard_not_supported')
    if not user32.OpenClipboard(None):
        raise ClipboardInputError('clipboard_busy')
    try:
        # 仍持有剪贴板锁，等待浏览器发布的本次复制，不能把旧选区当作新选区。
        if after_sequence is not None and clipboard_sequence() == after_sequence:
            raise ClipboardInputError('clipboard_not_updated')
        handle = user32.GetClipboardData(fmt)
        if not handle:
            raise ClipboardInputError('clipboard_has_no_html')
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            raise ClipboardInputError('clipboard_lock_failed')
        try:
            return ctypes.string_at(pointer, kernel32.GlobalSize(handle))
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def fragment(raw):
    if isinstance(raw, str):
        raw = raw.encode('utf-8')
    # 偏移以整个 CF_HTML 的字节计数；只在 HTML 之前读取头部。
    header = raw[:4096].split(b'<', 1)[0]
    start = re.search(rb'(?:\A|[\r\n])(?:\xef\xbb\xbf)?StartFragment:[ \t]*(\d{1,12})(?=\s|$)', header)
    end = re.search(rb'(?:\A|[\r\n])EndFragment:[ \t]*(\d{1,12})(?=\s|$)', header)
    if start and end and len(header) <= int(start[1]) < int(end[1]) <= len(raw):
        raw = raw[int(start[1]):int(end[1])]
    else:
        # 偏移不可用时仅接受明确的片段标记，避免误取前后的表格。
        marker_start = re.search(rb'<!--\s*StartFragment\s*-->', raw, re.I)
        marker_end = re.search(rb'<!--\s*EndFragment\s*-->', raw, re.I)
        if marker_start and marker_end and marker_start.end() < marker_end.start():
            raw = raw[marker_start.end():marker_end.start()]
        elif marker_start or marker_end or re.search(rb'(?:\A|[\r\n])(?:\xef\xbb\xbf)?(?:Version|StartHTML|StartFragment|EndFragment):', header):
            raise ClipboardInputError('invalid_cf_html')
    return raw.decode('utf-8-sig', errors='replace').rstrip('\x00')


class TableParser(HTMLParser):
    def __init__(self, start_row=2, start_col=20, expected_end=None, *, single_table=False, max_cells=None, selection=None):
        super().__init__(convert_charrefs=True)
        self.sheet = Sheet('clipboard')
        self.row = start_row-1
        self.col = start_col
        self.start_col = start_col
        self.current = None
        self.occupied = set()
        self.start_row = start_row
        self.expected_end = expected_end
        self.tables = 0
        self.single_table = single_table
        self.max_cells = max_cells
        self.cell_count = 0
        self.selection = selection
        self.keep_assets = True

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'table' and (self.expected_end or self.single_table):
            self.tables += 1
            if self.tables > 1:
                raise ClipboardInputError('clipboard_range_mismatch')
        if tag == 'tr':
            self.row += 1
            self.col = self.start_col
            if self.expected_end and self.row > self.expected_end[0]:
                raise ClipboardInputError('clipboard_range_mismatch')
        if tag in ('td','th'):
            while (self.row,self.col) in self.occupied: self.col += 1
            try:
                rs, cs = int(attrs.get('rowspan', 1)), int(attrs.get('colspan', 1))
            except (TypeError, ValueError):
                raise ClipboardInputError('clipboard_invalid_span') from None
            if not 1 <= rs <= 10000 or not 1 <= cs <= 16384:
                raise ClipboardInputError('clipboard_invalid_span')
            # 限制按原表面积计算，跳过的列也计入总数。
            self.cell_count += rs * cs
            if self.max_cells and self.cell_count > self.max_cells:
                raise ClipboardInputError('clipboard_selection_too_large')
            if self.selection and cs > 1 and any((self.row, c) in self.occupied
                                                  for c in range(self.col, self.col + cs)):
                raise ClipboardInputError('clipboard_range_mismatch')
            if self.expected_end:
                last_row, last_col = self.expected_end
                if (self.row < self.start_row or self.row + rs - 1 > last_row or self.col + cs - 1 > last_col
                        or any((r,c) in self.occupied
                               for r in range(self.row, self.row + rs) for c in range(self.col, self.col + cs))):
                    raise ClipboardInputError('clipboard_range_mismatch')
            self.current = None
            if self.selection:
                # 所有格都参与定位，但无关列、表头和范围外的数据不进入中间文件。
                first, last, wanted, attachments = self.selection
                in_range = first <= self.row and (not last or self.row <= last)
                if self.row == 1 and (self.col == 1 or self.col in wanted):
                    self.sheet.cells[self.row, self.col] = Cell()  # 只留表头坐标
                if in_range and self.col in wanted:
                    self.current = Cell()
                    self.keep_assets = self.col in attachments
            else:
                self.current = Cell()
            if self.current is not None:
                self.sheet.cells[self.row, self.col] = self.current
            if rs > 1 or cs > 1:
                self.sheet.merges.append((self.row,self.col,self.row+rs-1,self.col+cs-1))
                for r in range(self.row,self.row+rs):
                    for c in range(self.col,self.col+cs): self.occupied.add((r,c))
            self.col += cs
        elif self.current is not None:
            url = attrs.get('src') if tag == 'img' else attrs.get('href') if tag == 'a' else None
            if url and self.keep_assets:
                data = None
                if url.startswith('data:'):
                    head, sep, body = url.partition(',')
                    if not sep or ';base64' not in head:
                        raise ClipboardInputError('clipboard_invalid_attachment')
                    try:
                        data = base64.b64decode(body, validate=True)
                    except ValueError:
                        raise ClipboardInputError('clipboard_invalid_attachment') from None
                # 内嵌图片保留一份内容即可，不再同时存储完整 data URL 与 Base64。
                self.current.assets.append(Asset(url if data is None else "inline", data))
            if tag == 'br': self.current.text += '\n'

    def handle_endtag(self, tag):
        if tag in ('td','th'): self.current = None

    def handle_data(self, data):
        if self.current is not None: self.current.text += data


def read_html(raw, start_row=2, start_col=20, *, expected_end=None, trim_trailing_empty=False,
              single_table=False, max_cells=None, selection=None):
    if expected_end:
        rows = expected_end[0] - start_row + 1
        cols = expected_end[1] - start_col + 1
        if min(start_row, start_col, rows, cols) < 1 or rows * cols > 65536:
            raise ClipboardInputError('clipboard_range_mismatch')
    parser = TableParser(start_row, start_col, expected_end, single_table=single_table, max_cells=max_cells, selection=selection)
    try:
        parser.feed(fragment(raw))
    except AssertionError:
        raise ClipboardInputError('invalid_cf_html') from None
    if not parser.sheet.cells:
        raise ClipboardInputError('clipboard_no_table')
    sheet = parser.sheet
    if expected_end:
        covered = set(sheet.cells) | parser.occupied
        # 没有行列坐标可证明浏览器省略的位置，要求复制区域的每格都可定位。
        if parser.row != expected_end[0] or len(covered) != rows * cols:
            raise ClipboardInputError('clipboard_range_mismatch')
    if trim_trailing_empty:
        last_data_row = max((row for (row, _), cell in sheet.cells.items()
                             if cell.text.strip() or cell.assets), default=0)
        if not last_data_row:
            raise ClipboardInputError('clipboard_empty_selection')
        sheet.cells = {position: cell for position, cell in sheet.cells.items() if position[0] <= last_data_row}
        # 保留末行之前的空行，且不让跨越空白尾部的合并区域把末行再扩回去。
        sheet.merges = [(r1, c1, min(r2, last_data_row), c2) for r1, c1, r2, c2 in sheet.merges
                        if r1 <= last_data_row and (r1 < min(r2, last_data_row) or c1 != c2)]
    return [sheet]


def read_manual_html(raw, start_row=2, config=None):
    """手动复制支持附件四列，也支持同时复制供应商到附件的完整范围。"""
    config = DEFAULT | (config or {})
    attachment_cols = [column(label) for label in config["columns"]]
    left, right = min(attachment_cols), max(attachment_cols)
    supplier = column(config["supplier_column"] or "K")
    ranges = [(left, right), (min(left, supplier), max(right, supplier))]
    if config["product_column"]:
        product_col = column(config["product_column"])
        ranges.insert(0, (min(left, supplier, product_col), max(right, supplier, product_col)))
    preview, = read_html(raw, start_row, 1)
    width = max([col for _row, col in preview.cells] + [merge[3] for merge in preview.merges])
    last_row = max([row for row, _col in preview.cells] + [merge[2] for merge in preview.merges])
    for first_col, last_col in ranges:
        if width == last_col - first_col + 1:
            return read_html(raw, start_row, first_col, expected_end=(last_row, last_col))
    raise ClipboardInputError("manual_range_mismatch")


def read_whole_sheet_html(raw, config=None):
    """整表复制从 A1 定位，只保留配置列的有效数据与校验所需的坐标。"""
    config = DEFAULT | (config or {})
    if not config["product_column"] or not config["supplier_column"]:
        raise ClipboardInputError("whole_sheet_columns_required")
    attachments = {column(label) for label in config["columns"]}
    columns = attachments | {column(config["product_column"]), column(config["supplier_column"])}
    selection = config["start_row"], config["end_row"], columns, attachments
    sheets = read_html(raw, 1, 1, trim_trailing_empty=True, single_table=True, max_cells=1000000,
                       selection=selection)
    sheet, = sheets
    width = max([col for row, col in sheet.cells] + [merge[3] for merge in sheet.merges])
    if min(columns) < 1 or width < max(columns):
        raise ClipboardInputError("whole_sheet_columns_missing")
    return sheets
