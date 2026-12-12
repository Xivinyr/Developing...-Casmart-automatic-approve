// 合成整表经过真实 Python 解析、浏览器取图、补票、分类及签收材料核对，不连接真实站点。
import assert from 'node:assert/strict';
import test from 'node:test';
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, readFile, writeFile, mkdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { prepareSelectionMetadata, selectionColumns } from './selection_metadata.mjs';
import { hydrateSelectionAssets } from './selection_assets.mjs';

const repo = fileURLToPath(new URL('../', import.meta.url));
const python = process.env.CASMART_TEST_PYTHON || process.env.TEST_PYTHON || 'python';
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRAAAAABJRU5ErkJggg==', 'base64');
const origin = 'https://synthetic.feishu.cn';
const settings = { product_column: 'B', supplier_column: 'E', start_row: 2, end_row: null,
  columns: { C: '订单截图', D: '支付记录', G: '发票', I: '开箱实物图' },
  clipboard_mode: 'whole_sheet' };
const names = ['商品原名 T12 100', '另一个商品 304'];
const invoices = ['不同发票名称99.50.pdf', '票面名称77.pdf'];

function runPython(args, expected = 0) {
  const result = spawnSync(python, ['-B', ...args], { cwd: repo, encoding: 'utf8',
    env: { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' } });
  assert.equal(result.status, expected, result.stdout + result.stderr);
  return result.stdout;
}

function syntheticHtml() {
  const header = '<tr>' + Array.from({ length: 11 }, (_, i) =>
    '<th>已改成导入模板表头' + i + '<img src="' + origin + '/header"></th>').join('') + '</tr>';
  const rows = [2, 3, 4].map(row => {
    let cells = '';
    for (let col = 1; col <= 11; col++) {
      if ((col === 2 && row === 3) || (col === 5 && row > 2)) continue;
      let text = '', span = '';
      if (col === 1) text = '不作为商品名的其他属性';
      if (col === 2) { text = names[row === 4 ? 1 : 0] + '<img src="' + origin + '/product-icon">'; if (row === 2) span = ' rowspan="2"'; }
      if (col === 5) { text = '供应商甲<img src="' + origin + '/vendor-icon">'; span = ' rowspan="3"'; }
      if ([3, 4, 9].includes(col)) text = '<img src="' + origin + '/asset-' + row + '-' + col + '.png">';
      if (col === 7 && row !== 3) text = invoices[row === 4 ? 1 : 0];
      if (col === 10) text = '<img src="' + origin + '/unrelated">';
      cells += '<td' + span + '>' + text + '</td>';
    }
    return '<tr>' + cells + '</tr>';
  }).join('');
  return '<table>' + header + rows + '<tr>' + '<td></td>'.repeat(11) + '</tr></table>';
}

async function prepared(folder) {
  const config = path.join(folder, 'config.json'), html = path.join(folder, 'whole.html');
  await writeFile(config, JSON.stringify(settings), 'utf8');
  await writeFile(html, syntheticHtml(), 'utf8');
  const source = 'import json,sys; from pathlib import Path; from attachments.clipboard import read_whole_sheet_html; '
    + 'from attachments.__main__ import snapshot; c=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")); '
    + 's=read_whole_sheet_html(Path(sys.argv[2]).read_text(encoding="utf-8"),c); '
    + 'print(json.dumps(snapshot(s,invoice_config=c,include_filenames=True),ensure_ascii=False))';
  const raw = JSON.parse(runPython(['-c', source, config, html]));
  return { config, raw, sheets: prepareSelectionMetadata(raw, selectionColumns(settings, 'A'), 2) };
}

test('全选整表：非连续自定义列、额外列、表头、商品/供应商合并，补票后按商品原名匹配签收', async () => {
  const folder = await mkdtemp(path.join(tmpdir(), 'casmart-whole-sheet-'));
  let browser;
  try {
    const { config, sheets } = await prepared(folder);
    assert.ok(sheets[0].cells.every(cell => cell.row >= 2 && [2, 3, 4, 5, 7, 9].includes(cell.col)));
    assert.ok(sheets[0].cells.filter(cell => [2, 5].includes(cell.col)).every(cell => cell.assets.length === 0));
    assert.deepEqual(sheets[0].cells.filter(cell => cell.invoice_link).map(cell => [cell.row, cell.col]), [[2, 7], [4, 7]]);
    browser = await chromium.launch({ headless: true,
      ...(process.platform === 'win32' && !existsSync(chromium.executablePath()) ? { channel: 'msedge' } : {}) });
    const context = await browser.newContext();
    const fetched = [];
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin !== origin) return route.abort();
      if (url.pathname.startsWith('/asset-')) {
        fetched.push(url.pathname);
        return route.fulfill({ contentType: 'image/png', body: Buffer.concat([png, Buffer.from(url.pathname)]) });
      }
      if (url.pathname !== '/wiki/test') fetched.push(url.pathname);
      return route.fulfill({ contentType: 'text/html', body: '<meta charset="utf-8"><p>合成页面</p>' });
    });
    const page = await context.newPage();
    await page.goto(origin + '/wiki/test');
    assert.equal(await hydrateSelectionAssets(page, sheets), 0);
    assert.equal(fetched.length, 9);
    assert.ok(fetched.every(url => url.startsWith('/asset-')));
    const capture = path.join(folder, 'capture.json');
    await writeFile(capture, JSON.stringify(sheets), 'utf8');
    const invoiceDir = path.join(folder, 'invoices');
    await mkdir(invoiceDir);
    for (const name of invoices) await writeFile(path.join(invoiceDir, name), '%PDF-1.4\nSynthetic invoice\n%%EOF');
    for (const phase of ['initial', 'backfill', 'backfill-again']) {
      const args = ['-m', 'attachments', 'snapshot', capture, '--config', config, '--output', path.join(folder, phase)];
      if (phase !== 'initial') args.push('--invoice-dir', invoiceDir);
      const summary = JSON.parse(runPython(args, phase === 'initial' ? 2 : 0));
      const manifest = path.join(summary.output, 'manifest.json');
      const report = JSON.parse(await readFile(manifest, 'utf8'));
      assert.deepEqual(report.records.map(record => record.product), names);
      assert.deepEqual(report.records.map(record => record.rows), [[2, 3], [4]]);
      assert.ok(report.records.every(record => record.supplier === '供应商甲' && record.product_column === 'B'));
      assert.ok(report.records.every(record => record.missing.length === (phase === 'initial' ? 1 : 0)));
      if (phase === 'initial') continue;
      const check = 'import json,sys; from pathlib import Path; from receipt_batch import match_batch_plan; '
        + 'p=Path(sys.argv[1]); r=json.loads(p.read_text(encoding="utf-8")); '
        + 'names=json.loads(sys.argv[2]); plan,idx,why=match_batch_plan(p,r,"供应商甲",names); '
        + 'assert plan is not None and not why; '
        + 'wrong,_,_=match_batch_plan(p,r,"供应商甲",["不同发票名称"]); assert wrong is None; '
        + 'print(json.dumps([product.product for product in plan.products],ensure_ascii=False))';
      assert.deepEqual(JSON.parse(runPython(['-c', check, manifest, JSON.stringify(names)])), names);
    }
  } finally {
    await browser?.close();
    assert.ok(path.resolve(folder).startsWith(path.resolve(tmpdir()) + path.sep + 'casmart-whole-sheet-'));
    await rm(folder, { recursive: true, force: true });
  }
});

test('商品名缺失、供应商缺失、漏列及横向合并在下载之前停止；结束行可排除表尾', async () => {
  const folder = await mkdtemp(path.join(tmpdir(), 'casmart-whole-sheet-'));
  try {
    const { raw } = await prepared(folder);
    const range = selectionColumns(settings, 'A');
    for (const [column, code] of [[2, 'product_missing'], [5, 'supplier_missing']]) {
      const bad = structuredClone(raw);
      bad[0].cells.filter(cell => cell.col === column && cell.row >= 2).forEach(cell => { cell.text = ''; });
      assert.throws(() => prepareSelectionMetadata(bad, range), { code });
    }
    const narrow = structuredClone(raw);
    narrow[0].cells = narrow[0].cells.filter(cell => cell.col < 9);
    assert.throws(() => prepareSelectionMetadata(narrow, range), { code: 'clipboard_range_mismatch' });
    const conflicting = structuredClone(raw);
    conflicting[0].cells.push({ row: 3, col: 5, text: '另一个供应商', assets: [] });
    assert.throws(() => prepareSelectionMetadata(conflicting, range), { code: 'clipboard_metadata_merge' });
    const gap = structuredClone(raw);
    gap[0].cells = gap[0].cells.filter(cell => cell.row !== 3 || cell.col !== 4);
    assert.throws(() => prepareSelectionMetadata(gap, range), { code: 'clipboard_range_mismatch' });
    const horizontal = structuredClone(raw);
    horizontal[0].merges.push([2, 2, 2, 3]);
    assert.throws(() => prepareSelectionMetadata(horizontal, range), { code: 'clipboard_metadata_merge' });
    const result = prepareSelectionMetadata(raw, range, 2, { endRow: 3 });
    assert.ok(result[0].cells.every(cell => cell.row <= 3));
    assert.deepEqual(result[0].merges.find(merge => merge[1] === 5), [2, 5, 3, 5]);
  } finally {
    assert.ok(path.resolve(folder).startsWith(path.resolve(tmpdir()) + path.sep + 'casmart-whole-sheet-'));
    await rm(folder, { recursive: true, force: true });
  }
});
