import { columnNumber } from './auto_selection.mjs';

function failure(code) {
  return Object.assign(new Error(code), { code });
}

export function selectionColumns(settings = {}, requestedStart = 'T') {
  // 原采购表的 K 列为供应商，T 到 W 为附件。自定义表格可通过配置调整。
  const supplierColumn = String(settings.supplier_column ?? 'K').toUpperCase();
  const attachmentColumns = Object.keys(settings.columns ?? { T: '', U: '', V: '', W: '' })
    .map(column => column.toUpperCase());
  const columns = [requestedStart.toUpperCase(), supplierColumn, ...attachmentColumns]
    .map(label => ({ label, number: columnNumber(label) }));
  if (!attachmentColumns.length || columns.some(column => !column.number || column.number > 16384)
      || attachmentColumns.includes(supplierColumn)) {
    throw failure('invalid_selection_config');
  }
  columns.sort((a, b) => a.number - b.number);
  return {
    startCol: columns[0].label, endCol: columns.at(-1).label, supplierColumn,
    attachmentColumns: attachmentColumns.map(columnNumber),
  };
}

export function prepareSelectionMetadata(sheets, range, startRow = 2,
  { allowAttachmentsOnly = false, requireSupplier = false } = {}) {
  const fullLeft = columnNumber(range.startCol), fullRight = columnNumber(range.endCol);
  const supplier = columnNumber(range.supplierColumn);
  const attachmentColumns = new Set(range.attachmentColumns);
  return sheets.map(sheet => {
    const firstCol = Math.min(...sheet.cells.map(cell => cell.col));
    const attachmentsOnly = allowAttachmentsOnly && firstCol === Math.min(...attachmentColumns)
      && !sheet.cells.some(cell => cell.col === supplier);
    // 飞书批次用于采购签收时必须同时取得供应商，不能只下载四列附件后才发现缺字段。
    if (requireSupplier && attachmentsOnly) throw failure('supplier_range_required');
    const left = attachmentsOnly ? Math.min(...attachmentColumns) : fullLeft;
    const right = attachmentsOnly ? Math.max(...attachmentColumns) : fullRight;
    const lastRow = Math.max(0, ...sheet.cells.map(cell => cell.row), ...sheet.merges.map(merge => merge[2]));
    const size = (lastRow - startRow + 1) * (right - left + 1);
    if (lastRow < startRow || size < 1 || size > 65536) throw failure('clipboard_range_mismatch');
    const positions = new Set();
    const cells = new Map();
    const mark = (row, col) => {
      if (row < startRow || row > lastRow || col < left || col > right) {
        throw failure('clipboard_range_mismatch');
      }
      positions.add(row + ':' + col);
    };
    for (const cell of sheet.cells) {
      mark(cell.row, cell.col);
      cells.set(cell.row + ':' + cell.col, cell);
    }
    for (const [firstRow, firstCol, endRow, endCol] of sheet.merges) {
      if (endRow - firstRow > lastRow - startRow || endCol - firstCol > right - left) {
        throw failure('clipboard_range_mismatch');
      }
      for (let row = firstRow; row <= endRow; row++) {
        for (let col = firstCol; col <= endCol; col++) mark(row, col);
      }
    }
    if (positions.size !== size) throw failure('clipboard_range_mismatch');

    // 使用同一份剪贴板的行号及显式合并格对应供应商与商品，下载前核对归属。
    const productRows = new Set();
    for (const cell of sheet.cells) {
      if (!attachmentColumns.has(cell.col) || (!cell.text.trim() && !cell.assets.length)) continue;
      const merge = sheet.merges.find(([row, col]) => row === cell.row && col === cell.col);
      for (let row = cell.row; row <= (merge?.[2] ?? cell.row); row++) productRows.add(row);
    }
    if (!productRows.size) throw failure('selection_has_no_attachments');
    for (const row of attachmentsOnly ? [] : productRows) {
      const merge = sheet.merges.find(([r1, c1, r2, c2]) => r1 <= row && row <= r2 && c1 <= supplier && supplier <= c2);
      const key = merge ? merge[0] + ':' + merge[1] : row + ':' + supplier;
      if (!cells.get(key)?.text.trim()) throw failure('supplier_missing');
    }

    // 中间列只用于保证选区坐标。下载及保存阶段仅保留供应商文字和附件列。
    return {
      ...sheet,
      cells: sheet.cells.filter(cell => cell.col === supplier || attachmentColumns.has(cell.col))
        .map(cell => cell.col === supplier ? { ...cell, assets: [] } : cell),
    };
  });
}
