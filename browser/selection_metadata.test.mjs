import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { prepareSelectionMetadata, selectionColumns } from './selection_metadata.mjs';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const python = process.env.CASMART_TEST_PYTHON || 'python';
const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRAAAAABJRU5ErkJggg==';
const pdf = Buffer.from('%PDF-1.4\nSynthetic invoice\n%%EOF\n').toString('base64');

function runAttachments(args) {
  const result = spawnSync(python, ['-B', '-m', 'attachments', ...args], {
    cwd: repo, encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
  });
  assert.equal(result.status, 0, result.stdout + result.stderr);
  return result.stdout.trim();
}

function snapshot() {
  return [{
    name: '网页选区', merges: [], warnings: [],
    cells: Array.from({ length: 13 }, (_, index) => ({
      row: 2, col: 11 + index, text: index === 0 ? '供应商甲' : '',
      assets: index === 9 ? [{ source: 'image', base64: png }] : [],
    })),
  }];
}

test('默认选区包含供应商列，自定义列配置一起参与范围计算', () => {
  assert.deepEqual(selectionColumns(), {
    startCol: 'K', endCol: 'W', supplierColumn: 'K', attachmentColumns: [20, 21, 22, 23],
  });
  assert.equal(selectionColumns({ supplier_column: 'D' }).startCol, 'D');
  assert.equal(selectionColumns({ supplier_column: 'Y' }).endCol, 'Y');
  assert.throws(() => selectionColumns({ supplier_column: 'V' }), { code: 'invalid_selection_config' });
});

test('图片下载前核对供应商，保留附件标记并滤去其他列的资源', () => {
  const sheets = snapshot();
  sheets[0].cells[0].assets = [{ source: 'supplier-icon', base64: null }];
  sheets[0].cells[1].assets = [{ source: 'unrelated', base64: null }];
  sheets[0].cells[11].invoice_link = true;
  const result = prepareSelectionMetadata(sheets, selectionColumns());
  assert.deepEqual(result[0].cells.map(cell => cell.col), [11, 20, 21, 22, 23]);
  assert.deepEqual(result[0].cells[0].assets, []);
  assert.equal(result[0].cells.find(cell => cell.col === 22).invoice_link, true);
  assert.equal(sheets[0].cells[0].assets.length, 1);
});

test('缺供应商和只复制旧四列的选区会在下载前提示重新选择', () => {
  const sheets = snapshot();
  sheets[0].cells[0].text = '';
  assert.throws(() => prepareSelectionMetadata(sheets, selectionColumns()), { code: 'supplier_missing' });
  sheets[0].cells = sheets[0].cells.slice(0, 4);
  assert.throws(() => prepareSelectionMetadata(sheets, selectionColumns()), { code: 'clipboard_range_mismatch' });
});

test('手动附件四列保持 T 到 W 的坐标并可继续下载图片', () => {
  const sheets = snapshot();
  sheets[0].cells = sheets[0].cells.filter(cell => cell.col >= 20);
  const result = prepareSelectionMetadata(sheets, selectionColumns(), 2, { allowAttachmentsOnly: true });
  assert.deepEqual(result[0].cells.map(cell => cell.col), [20, 21, 22, 23]);
  assert.equal(result[0].cells[0].assets.length, 1);
});

test('从其他工作目录启动手动流程也使用当前项目的 Python 模块', async () => {
  const folder = await mkdtemp(path.join(tmpdir(), 'casmart-manual-batch-'));
  try {
    const image = '<td><img src="data:image/png;base64,' + png + '"></td>';
    const input = path.join(folder, 'manual.html');
    const prepared = path.join(folder, 'prepared.json');
    const output = path.join(folder, 'outputs');
    await writeFile(input, '<table><tr>' + image + image +
      '<td><a href="data:application/pdf;base64,' + pdf + '">合成商品.pdf</a></td>' + image + '</tr></table>', 'utf8');
    const prepareArgs = ['html', input, '--manual-selection', '--supplier-column', 'K', '--prepare', prepared];
    const classifyArgs = ['snapshot', prepared, '--supplier-column', 'K', '--output', output];
    const helper = new URL('./export_xlsx.mjs', import.meta.url).href;
    const source = 'import { runAttachments } from ' + JSON.stringify(helper) + ';\n' +
      'let code = await runAttachments(' + JSON.stringify(python) + ', ' + JSON.stringify(prepareArgs) + ');\n' +
      'if (code === 0) code = await runAttachments(' + JSON.stringify(python) + ', ' + JSON.stringify(classifyArgs) + ');\n' +
      'process.exitCode = code;\n';
    const result = spawnSync(process.execPath, ['--input-type=module', '--eval', source], {
      cwd: folder, encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
    });
    assert.equal(result.status, 0, result.stdout + result.stderr);
    const summary = JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1));
    const manifest = JSON.parse(await readFile(path.join(summary.output, 'manifest.json'), 'utf8'));
    assert.equal(manifest.saved, 4);
    assert.equal(manifest.records[0].product, '合成商品');
    assert.equal(manifest.records[0].supplier, undefined);
  } finally {
    assert.ok(path.resolve(folder).startsWith(path.resolve(tmpdir()) + path.sep + 'casmart-manual-batch-'));
    await rm(folder, { recursive: true, force: true });
  }
});

test('同一次新选区生成的图片和供应商直接写入新 manifest，支持供应商纵向合并', async () => {
  const folder = await mkdtemp(path.join(tmpdir(), 'casmart-new-supplier-batch-'));
  try {
    const middle = '<td><img src="data:image/png;base64,' + png + '"></td>' + '<td></td>'.repeat(7);
    const image = '<td><img src="data:image/png;base64,' + png + '"></td>';
    const names = ['合成商品甲', '合成商品乙', '合成商品丙'];
    const rows = names.map((name, index) => {
      const supplier = index === 0 ? '<td rowspan="2">供应商甲</td>' :
        index === 2 ? '<td>供应商乙</td>' : '';
      const invoice = '<td><a href="data:application/pdf;base64,' + pdf + '">' + name + '.pdf</a></td>';
      return '<tr>' + supplier + middle + image + image + invoice + image + '</tr>';
    });
    const input = path.join(folder, 'new-selection.html');
    const prepared = path.join(folder, 'prepared.json');
    const captured = path.join(folder, 'capture.json');
    const config = path.join(repo, 'config.example.json');
    await writeFile(input, '<table>' + rows.join('') + '</table>', 'utf8');
    runAttachments(['html', input, '--manual-selection', '--start-row', '2',
      '--config', config, '--supplier-column', 'K', '--prepare', prepared]);
    const sheets = prepareSelectionMetadata(JSON.parse(await readFile(prepared, 'utf8')), selectionColumns());
    await writeFile(captured, JSON.stringify(sheets), 'utf8');

    for (const batch of ['download', 'invoice-reclassify']) {
      const summary = JSON.parse(runAttachments(['snapshot', captured, '--config', config,
        '--supplier-column', 'K', '--output', path.join(folder, batch)]));
      const manifest = JSON.parse(await readFile(path.join(summary.output, 'manifest.json'), 'utf8'));
      assert.deepEqual(manifest.records.map(record => record.product), names);
      assert.deepEqual(manifest.records.map(record => record.supplier), ['供应商甲', '供应商甲', '供应商乙']);
      assert.ok(manifest.records.every(record => record.files.length === 4 && record.missing.length === 0));
      for (const record of manifest.records) {
        for (const file of record.files) {
          assert.ok((await readFile(path.join(summary.output, file.path))).length > 0);
        }
      }
    }
  } finally {
    assert.ok(path.resolve(folder).startsWith(path.resolve(tmpdir()) + path.sep + 'casmart-new-supplier-batch-'));
    await rm(folder, { recursive: true, force: true });
  }
});

test('飞书用于签收的批次必须包含供应商；腾讯四列入口仍兼容', () => {
  const sheets = snapshot();
  const options = { allowAttachmentsOnly: true, requireSupplier: true };
  const complete = prepareSelectionMetadata(sheets, selectionColumns(), 2, options);
  assert.equal(complete[0].cells.find(cell => cell.col === 11).text, '供应商甲');
  sheets[0].cells = sheets[0].cells.filter(cell => cell.col >= 20);
  assert.throws(() => prepareSelectionMetadata(sheets, selectionColumns(), 2, options),
    { code: 'supplier_range_required' });
  assert.equal(prepareSelectionMetadata(sheets, selectionColumns(), 2,
    { allowAttachmentsOnly: true })[0].cells.length, 4);
});
