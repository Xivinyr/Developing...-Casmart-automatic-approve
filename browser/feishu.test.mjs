import assert from 'node:assert/strict';
import test from 'node:test';
import { existsSync } from 'node:fs';
import { readFile, writeFile, mkdtemp, readdir } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { chromium } from 'playwright';
import { parseDocumentUrl, invoiceSource } from './document_sites.mjs';
import { hydrateSelectionAssets } from './selection_assets.mjs';
import { hydrateVisibleSelectionInvoices } from './selection_invoices.mjs';
import { downloadVisibleSelectionInvoices } from './selection_download.mjs';
import { prepareSelectionMetadata, selectionColumns } from './selection_metadata.mjs';
import { saveInvoiceDownload } from './export_xlsx.mjs';

const origin = 'https://synthetic.feishu.cn';
const wiki = origin + '/wiki/test?sheet=current';
const project = fileURLToPath(new URL('../', import.meta.url));
const pdf = '%PDF-1.7\nsynthetic only\n%%EOF';
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRAAAAABJRU5ErkJggg==', 'base64');
const launch = () => chromium.launch({ headless: true,
  ...(process.platform === 'win32' && !existsSync(chromium.executablePath()) ? { channel: 'msedge' } : {}) });
const selected = text => ({ row: 2, col: 22, text, invoice_link: true, assets: [] });
function runPython(args, input) {
  const result = spawnSync(process.env.TEST_PYTHON || 'python', ['-B', ...args], {
    cwd: project, input, encoding: 'utf8', env: { ...process.env, PYTHONUTF8: '1' },
  });
  assert.equal(result.status, 0, result.stdout + result.stderr);
  return result.stdout;
}

test('飞书知识库和普通表格保留工作表参数，拒绝相似域名及非表格入口', () => {
  assert.equal(parseDocumentUrl(wiki, 'feishu').href, wiki);
  assert.ok(parseDocumentUrl(origin + '/sheets/test', 'feishu'));
  for (const url of ['http://synthetic.feishu.cn/wiki/test', 'https://feishu.cn.evil.test/wiki/test',
    origin + ':444/wiki/test', 'https://user@synthetic.feishu.cn/wiki/test',
    origin + '/docx/test', origin + '/base/test', wiki + '\n']) {
    assert.equal(parseDocumentUrl(url, 'feishu'), null);
  }
  assert.equal(parseDocumentUrl(wiki), null);
  assert.equal(invoiceSource('https://docs.qq.com/file/test', 'feishu'), null);
  assert.equal(invoiceSource('https://files.feishucdn.com/invoice.pdf', 'feishu'), 'https://files.feishucdn.com/invoice.pdf');
});

test('飞书合成选区：供应商、图片、PDF 到分类落盘；图片字节不变', async () => {
  const browser = await launch();
  const temp = await mkdtemp(path.join(tmpdir(), 'casmart-feishu-'));
  try {
    const page = await browser.newPage();
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.pathname === '/wiki/test') return route.fulfill({ contentType: 'text/html', body: '<main>synthetic</main>' });
      if (url.pathname.endsWith('.png')) return route.fulfill({ contentType: 'image/png', body: png });
      if (url.pathname === '/invoice.pdf') return route.fulfill({ contentType: 'application/pdf', body: pdf });
      return route.abort();
    });
    await page.goto(wiki);
    const raw = '<table><tr><td>合成供应商</td>' + '<td></td>'.repeat(8)
      + '<td><img src="' + origin + '/order.png"></td><td><img src="' + origin + '/pay.png"></td>'
      + '<td><a href="' + origin + '/invoice.pdf">商品12.50.pdf</a></td>'
      + '<td><img src="' + origin + '/product.png"></td></tr></table>';
    const code = ['import json,sys', 'from attachments.clipboard import read_manual_html',
      'from attachments.__main__ import snapshot',
      'print(json.dumps(snapshot(read_manual_html(sys.stdin.read()),invoice_config={},include_filenames=True),ensure_ascii=False))'].join('\n');
    const data = JSON.parse(runPython(['-c', code], raw));
    const sheets = prepareSelectionMetadata(data, selectionColumns(), 2, { allowAttachmentsOnly: true, requireSupplier: true });
    assert.equal(await hydrateSelectionAssets(page, sheets), 0);
    const capture = path.join(temp, 'capture.json');
    await writeFile(capture, JSON.stringify(sheets));
    const summary = JSON.parse(runPython(['-m', 'attachments', 'snapshot', capture, '--supplier-column', 'K', '--output', path.join(temp, 'output')]));
    assert.equal(summary.saved, 4);
    assert.equal(summary.missing_records, 0);
    const report = JSON.parse(await readFile(path.join(summary.output, 'manifest.json'), 'utf8'));
    assert.equal(report.records[0].supplier, '合成供应商');
    const receiptCode = ['import json,sys', 'from pathlib import Path',
      'from receipt_materials import build_supplier_plan',
      'p=Path(sys.argv[1]);r=json.loads(p.read_text(encoding="utf-8"))',
      'plan=build_supplier_plan(p,r,"合成供应商")',
      'print(json.dumps({"products":len(plan.products),"files":len(plan.files)}))'].join('\n');
    assert.deepEqual(JSON.parse(runPython(['-c', receiptCode, path.join(summary.output, 'manifest.json')])),
      { products: 1, files: 4 });
    const files = (await readdir(summary.output, { recursive: true })).filter(file => /\.(png|pdf)$/.test(file));
    assert.equal(files.length, 4);
    for (const file of files) assert.deepEqual(await readFile(path.join(summary.output, file)),
      file.endsWith('.pdf') ? Buffer.from(pdf) : png);
  } finally { await browser.close(); }
});

test('飞书发票预览失败后仍可补齐，登录 HTML 和外站不作 PDF 保存', async () => {
  const browser = await launch();
  try {
    const page = await browser.newPage();
    const requests = [];
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.pathname === '/wiki/test') return route.fulfill({
        contentType: 'text/html; charset=utf-8',
        body: '<div role="grid"><div role="gridcell" aria-colindex="22">'
          + '<a href="/good.pdf">good.pdf</a><a href="/login.pdf">login.pdf</a>'
          + '<a href="https://outside.invalid/outside.pdf">outside.pdf</a></div></div>',
      });
      requests.push(url.pathname);
      return route.fulfill({ contentType: url.pathname === '/good.pdf' ? 'application/pdf' : 'text/html',
        body: url.pathname === '/good.pdf' ? pdf : '<html>登录</html>' });
    });
    await page.goto(wiki);
    const good = selected('good.pdf'), login = selected('login.pdf'), outside = selected('outside.pdf');
    login.assets.push({ source: origin + '/preview', base64: null });
    assert.equal(await hydrateSelectionAssets(page, [{ cells: [login] }]), 0);
    assert.equal(login.assets.length, 0);
    const result = await hydrateVisibleSelectionInvoices(page, [{ cells: [good, login, outside] }], { provider: 'feishu' });
    assert.deepEqual(result, { eligible: 3, matched: 3, downloaded: 1, unavailable: 2 });
    assert.equal(Buffer.from(good.assets[0].base64, 'base64').toString(), pdf);
    assert.equal(login.assets.length, 0);
    assert.ok(!requests.includes('/outside.pdf'));
    assert.equal((await hydrateVisibleSelectionInvoices(page, [{ cells: [selected('good.pdf')] }])).downloaded, 0);
  } finally { await browser.close(); }
});

test('飞书附件浮层只下载对应文件，跳过重名和歧义控件', { timeout: 20_000 }, async () => {
  const browser = await launch();
  const temp = await mkdtemp(path.join(tmpdir(), 'casmart-feishu-pdf-'));
  try {
    const page = await browser.newPage({ acceptDownloads: true });
    const body = '<table><tr><td aria-colindex="22"><button type="button" data-file="good">good.pdf</button></td></tr>'
      + '<tr><td aria-colindex="22"><button type="button" data-file="ambiguous">ambiguous.pdf</button></td></tr>'
      + '<tr><td aria-colindex="22"><button type="button" data-file="duplicate">duplicate.pdf</button></td></tr></table>'
      + '<script>window.deleted=0; window.opened=[];'
      + 'document.querySelectorAll("[data-file]").forEach(button => button.onclick=()=>{'
      + 'opened.push(button.dataset.file);document.querySelector("[role=dialog]")?.remove();'
      + 'const dialog=document.createElement("aside");dialog.setAttribute("role","dialog");'
      + 'dialog.setAttribute("aria-label",button.innerText);'
      + 'dialog.innerHTML=\'<button type="button">下载</button><button type="button" onclick="deleted++">删除</button>\';'
      + 'dialog.querySelector("button").onclick=()=>{const a=document.createElement("a");'
      + 'a.download=button.innerText;a.href=URL.createObjectURL(new Blob([' + JSON.stringify(pdf)
      + '],{type:"application/pdf"}));a.click();};'
      + 'if(button.dataset.file==="ambiguous")dialog.innerHTML+=\'<button type="button">下载</button>\';'
      + 'document.body.append(dialog);});</script>';
    await page.route('**/*', route => route.fulfill({ contentType: 'text/html; charset=utf-8', body }));
    await page.goto(wiki);
    const jobs = [];
    page.on('download', download => jobs.push(saveInvoiceDownload(download, temp)));
    const cells = ['good.pdf', 'ambiguous.pdf', 'duplicate.pdf', 'duplicate.pdf'].map(selected);
    const result = await downloadVisibleSelectionInvoices(page, [{ cells }], { provider: 'feishu' });
    assert.deepEqual(result, { attempted: 1, downloaded: 1 });
    assert.deepEqual(await Promise.all(jobs), ['saved']);
    assert.equal(await readFile(path.join(temp, 'good.pdf'), 'utf8'), pdf);
    assert.deepEqual(await page.evaluate(() => ({ deleted, opened })), { deleted: 0, opened: ['good', 'ambiguous'] });
  } finally { await browser.close(); }
});
