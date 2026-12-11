// 浏览器使用单独的附件任务配置；手动登录、导出和复制选区。
import { createRequire } from 'node:module';
import { existsSync } from 'node:fs';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createTaskInput } from './task_input.mjs';
import { processExport, runAttachments, saveInvoiceDownload } from './export_xlsx.mjs';
import { hydrateVisibleSelectionInvoices } from './selection_invoices.mjs';
import { downloadVisibleSelectionInvoices } from './selection_download.mjs';
import { columnNumber } from './auto_selection.mjs';
import { prepareSelectionMetadata, selectionColumns } from './selection_metadata.mjs';
import { hydrateSelectionAssets } from './selection_assets.mjs';
import { parseDocumentUrl } from './document_sites.mjs';
const require = createRequire(import.meta.url);
const { chromium } = require('playwright');
export async function runAuthorized({ provider = 'tencent', args = process.argv.slice(2) } = {}) {
  const launchArgs = args;
  const feishu = provider === 'feishu';
  const selectionOnly = feishu || launchArgs.includes('--selection-only');
  const [url, python = 'python', configInput, startCol = 'T', batchName = ''] = launchArgs.filter(arg => arg !== '--selection-only');
  const config = configInput ? path.resolve(configInput) : undefined;
  const project = fileURLToPath(new URL('../', import.meta.url));
  const sheetUrl = parseDocumentUrl(url, provider);
  if (!sheetUrl) {
    console.error(feishu ? '请提供 https://租户.feishu.cn/sheets/… 或 /wiki/… 的飞书表格链接。'
      : '请提供 https://docs.qq.com 的腾讯文档表格链接。');
    process.exitCode = 2;
    return;
  }
  const local = path.join(project, '.local');
  // 批次名只决定 outputs 下的子目录；前缀与净化后的单段名称避免路径穿越。
  const batch = batchName.trim().replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').slice(0, 40).replace(/^[. ]+|[. ]+$/g, '');
  const selectionOutput = batch ? path.join(project, 'outputs', '批次-' + batch) : path.join(project, 'outputs');
  const settings = config ? JSON.parse((await readFile(config,'utf8')).replace(/^\uFEFF/,'')) : {};
  const wholeSheet = settings.clipboard_mode === 'whole_sheet';
  let selection;
  try {
    selection = selectionColumns(settings, startCol);
  } catch {
    console.error('无法确认商品名称、供应商和附件列，请检查读取列设置。');
    process.exit(2);
  }
  const selectionArgs = [...(config ? ['--config', config] : []), '--supplier-column', selection.supplierColumn];
  const attachmentLabels = Object.keys(settings.columns ?? { T: '', U: '', V: '', W: '' })
    .sort((a, b) => columnNumber(a.toUpperCase()) - columnNumber(b.toUpperCase()));
  const attachmentRange = attachmentLabels[0] + ' 到 ' + attachmentLabels.at(-1);
  await mkdir(local,{recursive:true});
  const useEdge = process.platform === 'win32' && !existsSync(chromium.executablePath());
  // 飞书采用全新的独立目录，不读取旧 .feishu-edge-profile 或腾讯登录状态。
  const profile = path.join(local, feishu
    ? (useEdge ? 'feishu-attachments-edge-profile' : 'feishu-attachments-chromium-profile')
    : (useEdge ? 'edge-attachments-profile' : 'chromium-profile'));
  let context;
  try {
    context = await chromium.launchPersistentContext(profile, {
      headless: false, acceptDownloads: true, ...(useEdge ? { channel: 'msedge' } : {}),
    });
  } catch {
    console.error('无法打开附件浏览器。请确认 Edge 或 Chromium 已安装，并关闭重复打开的附件窗口。');
    process.exit(2);
  }
  const page = context.pages()[0] || await context.newPage();
  const downloads = new Set();
  const closing = new AbortController();
  const rl = createTaskInput({ onClose: () => closing.abort() });
  const invoiceDir = path.join(local, 'invoice-downloads', crypto.randomUUID());
  const configArgs = config ? ['--config', config] : [];
  const selectionHints = {
    clipboard_range_mismatch: wholeSheet ? '请从 A1 全选整张表（含表头），并检查商品名称、供应商和附件的读取列设置。' : feishu
      ? '请复制 ' + selection.startCol + ' 到 ' + selection.endCol + ' 的完整数据区域（包含供应商），再输入 c。'
      : '请手动复制完整的附件列，或 ' + selection.startCol + ' 到 ' + selection.endCol + ' 列后重试。',
    supplier_missing: '有商品缺少对应的供应商名称，请在原表补齐后重新复制。',
    product_missing: '有记录缺少商品名称，请检查商品名称列设置或补齐原表；不会使用发票文件名代替。',
    product_range_required: '本次选区未包含商品名称列，请复制包含商品名称和供应商的完整表格。',
    clipboard_metadata_merge: '数据行中有横向合并或跨越表头的字段，无法确认商品与附件的对应关系，请检查原表。',
    supplier_range_required: '本次只复制了附件列，尚未包含供应商。请复制 ' + selection.startCol + ' 到 '
      + selection.endCol + ' 的完整数据区域（含 ' + selection.supplierColumn + ' 列供应商），再输入 c。',
    selection_has_no_attachments: '选区中没有可分类的商品附件或发票文件名。',
  };
  let pendingInvoices = Promise.resolve();
  let invoiceConflict = false;
  let lastCapture = null;
  let lastExport = null;
  let clipboardNeedsReview = false;
  let exportNeedsReview = false;
  context.on('close', () => closing.abort());
  context.on('page', bind);
  bind(page);

  function bind(p) {
    p.on('download', d => {
      if (/\.pdf$/i.test(d.suggestedFilename())) {
        // 串行写入同一任务的 PDF，避免同名的重复下载还未写完就被判为冲突。
        pendingInvoices = pendingInvoices.then(() => saveInvoiceDownload(d, invoiceDir)).then(status => {
          if (status === 'saved' || status === 'already_saved') {
            console.log('已收到发票 PDF。下载完毕后输入 p 归类。');
          } else if (status === 'name_conflict') {
            invoiceConflict = true;
            console.log('收到内容不同的同名 PDF，请核对并选择已确认的发票文件夹。');
          } else {
            console.log('下载内容无法作为 PDF 发票收集，请检查原文件。');
          }
        }).catch(() => console.log('发票 PDF 保存失败，请使用浏览器正常下载后选择本地文件夹。'));
        return;
      }
      if (selectionOnly) {
        console.log('网页选区任务仅处理已复制的选区和发票 PDF。整本工作簿可从主菜单单独处理。');
        return;
      }
      const job = processExport(d, {
        local, python, config, page, onSnapshot: prepared => { lastExport = prepared; },
      }).then(code => {
        if (code !== 0) {
          exportNeedsReview = true;
          console.log('导出表格处理需复核，请查看上方结果或检查表格格式。');
        }
      }).catch(() => {
        exportNeedsReview = true;
        console.log('导出下载或本地分类失败。');
      });
      downloads.add(job);
      void job.finally(() => downloads.delete(job));
    });
  }
  try {
    await page.goto(sheetUrl.href, { waitUntil: 'domcontentloaded' });
    console.log((feishu ? '飞书' : '腾讯文档') + '附件任务目录：' + project);
    if (feishu) console.log('请在此独立浏览器登录，并确认已打开需要处理的月份工作表。');
    if (wholeSheet) {
      console.log('请在表格中全选整张表（从 A1 含表头），按 Ctrl+C 后输入 c 下载。');
      console.log('商品名称列：' + selection.productColumn + '；供应商列：' + selection.supplierColumn
        + '；首条数据行：' + (settings.start_row ?? 2) + '。商品命名及签收核对以商品名称列为准。');
    } else if (selectionOnly) {
      console.log(feishu
        ? '请手动选择 ' + selection.startCol + ' 到 ' + selection.endCol + ' 的完整数据区域（含 '
          + selection.supplierColumn + ' 列供应商），按 Ctrl+C 后输入 c 下载分类。供应商将写入清单供采购签收使用。'
        : '请手动选择 ' + attachmentRange + ' 附件列，按 Ctrl+C 后输入 c 提取图片。'
          + '需要同时保存供应商时，选择 ' + selection.startCol + ' 到 ' + selection.endCol + ' 列。');
    } else {
      console.log('请在浏览器登录并完成验证。导出 XLSX 后会自动分类，并尝试下载表格保留的发票链接。' +
        '手动选区请复制 ' + selection.startCol + ' 到 ' + selection.endCol + ' 列。');
    }
    while (!closing.signal.aborted) {
      const prompt = selectionOnly
        ? '手动复制后处理 c；补齐发票 p；退出 q：'
        : '复制表格选区后输入 c；下载发票后输入 p；退出输入 q：';
      const command = (await rl.question(prompt, { signal: closing.signal })).trim();
      if (command === 'q') break;
      if (command === 'p') {
        const capture = lastCapture || lastExport;
        if (!capture) {
          console.log('请先处理表格选区。程序需要选区中的发票文件名来匹配 PDF。');
          continue;
        }
        const input = (await rl.question(rl.gui ? '使用本任务下载的 PDF，或选择已确认的 PDF 文件夹。'
          : '直接回车使用本任务下载的 PDF，或粘贴 PDF 所在文件夹路径：',
          { signal: closing.signal, kind: 'invoice_folder' })).trim();
        if (closing.signal.aborted) break;
        if (rl.gui && input === '__cancel__') continue;
        const folder = input.replace(/^"(.*)"$/, '$1');
        await pendingInvoices;
        if (!folder && invoiceConflict) {
          console.log('请核对内容不同的同名发票，再输入 p 并选择已确认的文件夹。');
          continue;
        }
        const output = capture === lastCapture ? selectionOutput : 'outputs';
        const captureArgs = capture === lastCapture ? selectionArgs : configArgs;
        const code = await runAttachments(python, ['snapshot', capture, ...captureArgs, '--output', output, '--invoice-dir', folder || invoiceDir, '--human']);
        if (capture === lastCapture) clipboardNeedsReview = code !== 0;
        else exportNeedsReview = code !== 0;
        continue;
      }
      if (command !== 'c') continue;
      lastCapture = null;
      const prepared = path.join(local, 'prepared-' + crypto.randomUUID() + '.json');
      const prepareArgs = [...selectionArgs, ...(selectionOnly ? ['--invoice-links'] : [])];
      const startRow = settings.start_row ?? 2;
      const preparedCode = await runAttachments(python, ['clipboard', '--manual-selection', '--start-row', String(startRow),
        '--prepare', prepared, '--human', ...prepareArgs]);
      if (preparedCode !== 0) {
        clipboardNeedsReview = true;
        continue;
      }
      let sheets;
      try {
        sheets = prepareSelectionMetadata(JSON.parse(await readFile(prepared,'utf8')), selection, startRow,
          { allowAttachmentsOnly: true, requireSupplier: feishu, endRow: settings.end_row ?? null });
      } catch (error) {
        clipboardNeedsReview = true;
        console.log(selectionHints[error.code] || '无法核对本次选区，请重新复制。');
        continue;
      }
      const hasSupplier = sheets.some(sheet => sheet.cells.some(cell => cell.col === columnNumber(selection.supplierColumn)));
      console.log(wholeSheet ? '已读取商品名称、供应商和配置的附件列；已排除表头及其他列。'
        : hasSupplier ? '已读取供应商和附件选区。' : '已读取附件选区，开始提取图片。');
      if (selectionOnly) console.log('已触发自动检查，正在核对本次选区的发票链接和下载控件。');
      const failures = await hydrateSelectionAssets(page, sheets);
      const captured = path.join(local,`capture-${crypto.randomUUID()}.json`);
      if (selectionOnly) {
        for (const sheet of sheets) sheet.name = '网页选区';
        const links = await hydrateVisibleSelectionInvoices(page, sheets, { provider });
        if (links.eligible) {
          const native = await downloadVisibleSelectionInvoices(page, sheets, { provider });
          console.log(
            `发票检查完成。待匹配 ${links.eligible} 份，找到 ${links.matched} 个直链（取得 ${links.downloaded} 份），`
            + `尝试网页下载 ${native.attempted} 次（收到 ${native.downloaded} 个下载事件）。`,
          );
          if (!links.matched && !native.attempted) {
            console.log('网页未提供可确认的发票下载入口，已识别的图片仍会分类。');
          }
        } else {
          console.log('发票检查完成。选区里没有待按文件名匹配的 PDF。');
        }
        await pendingInvoices;
      }
      await writeFile(captured,JSON.stringify(sheets));
      lastCapture = captured;
      const invoiceArgs = selectionOnly && !invoiceConflict && existsSync(invoiceDir) ? ['--invoice-dir', invoiceDir] : [];
      const code = await runAttachments(python, ['snapshot', captured, ...selectionArgs, '--output', selectionOutput, ...invoiceArgs, '--human']);
      clipboardNeedsReview = failures > 0 || code !== 0;
      if (failures) console.log(`另有 ${failures} 个显式附件链接未获取。`);
    }
  } catch {
    if (!closing.signal.aborted) {
      exportNeedsReview = true;
      console.error('表格访问或附件处理失败，请检查链接、网络及输出目录。');
    }
  } finally {
    await Promise.allSettled([...downloads, pendingInvoices]);
    rl.close();
    await context.close();
    if (clipboardNeedsReview || exportNeedsReview) process.exitCode = 2;
  }
}
