import { columnNumber } from './auto_selection.mjs';

function failure(code) {
  return Object.assign(new Error(code), { code });
}

export function selectionColumns(settings = {}, requestedStart = 'T') {
  // 原采购表的 K 列为供应商，T 到 W 为附件。自定义表格可通过配置调整。
  const supplierColumn = String(settings.supplier_column ?? 'K').toUpperCase();
  const attachmentColumns = Object.keys(settings.columns ?? { T: '', U: '', V: '', W: '' })
    .map(column => column.toUpperCase());
  const productColumn = settings.product_column ? String(settings.product_column).toUpperCase() : null;
  const wholeSheet = settings.clipboard_mode === 'whole_sheet';
  const columns = [...(wholeSheet ? [] : [requestedStart.toUpperCase()]), supplierColumn, ...attachmentColumns, ...(productColumn ? [productColumn] : [])]
    .map(label => ({ label, number: columnNumber(label) }));
  if (!attachmentColumns.length || columns.some(column => !column.number || column.number > 16384)
      || attachmentColumns.includes(supplierColumn) || (wholeSheet && !productColumn)
      || (productColumn && (productColumn === supplierColumn || attachmentColumns.includes(productColumn)))) {
    throw failure('invalid_selection_config');
  }
  columns.sort((a, b) => a.number - b.number);
  return {
    startCol: wholeSheet ? 'A' : columns[0].label, endCol: columns.at(-1).label, supplierColumn,
    attachmentColumns: attachmentColumns.map(columnNumber),
    ...(productColumn ? { productColumn } : {}), ...(wholeSheet ? { wholeSheet: true } : {}),
  };
}

function prepareWholeSheet(sheet, range, startRow, endRow) {
  const product = columnNumber(range.productColumn), supplier = columnNumber(range.supplierColumn);
  const attachments = new Set(range.attachmentColumns), wanted = new Set([product, supplier, ...attachments]);
  let firstRow = Infinity, width = 0;
  const rows = new Set();
  let hasAttachments = false;
  for (const cell of sheet.cells) {
    firstRow = Math.min(firstRow, cell.row);
    width = Math.max(width, cell.col);
    if (cell.row < startRow || (endRow && cell.row > endRow)
        || (cell.col !== product && !attachments.has(cell.col)) || (!cell.text.trim() && !cell.assets.length)) continue;
    rows.add(cell.row);
    if (attachments.has(cell.col)) hasAttachments = true;
  }
  for (const [r1, c1, r2, c2] of sheet.merges) {
    width = Math.max(width, c2);
    if (!rows.has(r1) || c1 !== c2 || (!attachments.has(c1) && c1 !== product)) continue;
    for (let row = r1; row <= Math.min(r2, endRow || r2); row++) rows.add(row);
  }
  if (firstRow !== 1 || width < Math.max(...wanted) || startRow < 2) throw failure('clipboard_range_mismatch');
  if (!hasAttachments) throw failure('selection_has_no_attachments');
  const lastRow = [...rows].reduce((last, row) => Math.max(last, row), 0);
  if ((lastRow - startRow + 1) * wanted.size > 1000000) throw failure('clipboard_range_mismatch');

  // 整表里可有任意额外列；只保留数据行的商品名、供应商和配置附件，表头与其他资源均不下载。
  const cells = sheet.cells.filter(cell => cell.row >= startRow && cell.row <= lastRow && wanted.has(cell.col));
  // 坐标只索引一次。合并格指向首格，核对每行时不再遍历全部合并区间。
  const values = new Map();
  const key = (row, col) => row * 16384 + col;
  for (const cell of cells) {
    const position = key(cell.row, cell.col);
    if (values.has(position)) throw failure('clipboard_range_mismatch');
    values.set(position, cell);
  }
  const columns = [...wanted];
  const merges = sheet.merges.filter(([r1, c1, r2, c2]) =>
    r2 >= startRow && r1 <= lastRow && columns.some(col => c1 <= col && col <= c2));
  for (const [r1, c1, r2, c2] of merges) {
    if (r1 < startRow || c1 !== c2) throw failure('clipboard_metadata_merge');
    const first = values.get(key(r1, c1));
    if (!first || first.row !== r1) throw failure('clipboard_range_mismatch');
    for (let row = r1 + 1; row <= Math.min(r2, lastRow); row++) {
      const position = key(row, c1);
      if (values.has(position)) throw failure('clipboard_metadata_merge');
      values.set(position, first);
    }
  }
  // 所有键均来自选定矩形且已排除重复，数量一致即表示没有漏格。
  if (values.size !== (lastRow - startRow + 1) * wanted.size) throw failure('clipboard_range_mismatch');
  for (const row of rows) {
    if (!values.get(key(row, product))?.text.trim()) throw failure('product_missing');
    if (!values.get(key(row, supplier))?.text.trim()) throw failure('supplier_missing');
  }
  return { ...sheet, merges: merges.map(([r1, c1, r2, c2]) => [r1, c1, Math.min(r2, lastRow), c2]),
    cells: cells.map(cell => attachments.has(cell.col) ? cell : { ...cell, assets: [] }) };
}

export function prepareSelectionMetadata(sheets, range, startRow = 2,
  { allowAttachmentsOnly = false, requireSupplier = false, endRow = null } = {}) {
  if (range.wholeSheet) return sheets.map(sheet => prepareWholeSheet(sheet, range, startRow, endRow));
  const fullLeft = columnNumber(range.startCol), fullRight = columnNumber(range.endCol);
  const supplier = columnNumber(range.supplierColumn);
  const product = range.productColumn ? columnNumber(range.productColumn) : null;
  const attachmentColumns = new Set(range.attachmentColumns);
  return sheets.map(sheet => {
    const firstCol = Math.min(...sheet.cells.map(cell => cell.col));
    const attachmentsOnly = allowAttachmentsOnly && firstCol === Math.min(...attachmentColumns)
      && !sheet.cells.some(cell => cell.col === supplier);
    // 飞书批次用于采购签收时必须同时取得供应商，不能只下载四列附件后才发现缺字段。
    if (requireSupplier && attachmentsOnly) throw failure('supplier_range_required');
    if (product && attachmentsOnly) throw failure('product_range_required');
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
      if (product) {
        const merged = sheet.merges.find(([r1, c1, r2, c2]) => r1 <= row && row <= r2 && c1 <= product && product <= c2);
        const productKey = merged ? merged[0] + ':' + merged[1] : row + ':' + product;
        if (!cells.get(productKey)?.text.trim()) throw failure('product_missing');
      }
    }

    // 中间列只用于保证选区坐标。下载及保存阶段仅保留供应商文字和附件列。
    return {
      ...sheet,
      cells: sheet.cells.filter(cell => cell.col === product || cell.col === supplier || attachmentColumns.has(cell.col))
        .map(cell => cell.col === supplier || cell.col === product ? { ...cell, assets: [] } : cell),
    };
  });
}
