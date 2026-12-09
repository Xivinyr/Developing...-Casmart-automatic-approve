// 读取复制选区明确给出的资源；保留浏览器的 CORS 和既有登录权限。
export async function hydrateSelectionAssets(page, sheets) {
  let failures = 0;
  const documentUrl = page.url();
  for (const s of sheets) for (const c of s.cells) for (const a of c.assets) {
    if (a.base64 !== null) continue;
    try {
      const parsed = new URL(a.source, page.url());
      if (!['https:','blob:'].includes(parsed.protocol)) throw Error('scheme');
      // 浏览器原生 Fetch 遵循 CORS 和既有登录授权；不注入认证头，不绕过验证。
      const bytesBase64 = await page.evaluate(async ({ url, invoice, documentUrl }) => {
        if (location.href !== documentUrl) throw Error('unexpected_page');
        const r = await fetch(url,{credentials:'include',signal:AbortSignal.timeout(30000)});
        if (!r.ok) throw Error('download_failed');
        if (!r.body || Number(r.headers.get('Content-Length')) > 30*1024*1024) throw Error('too_large');
        const reader = r.body.getReader(), chunks = [];
        let size = 0;
        try {
          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            size += value.length;
            if (size > 30*1024*1024) throw Error('too_large');
            chunks.push(value);
          }
        } catch (error) { await reader.cancel().catch(() => {}); throw error; }
        const bytes = new Uint8Array(size);
        let offset = 0;
        for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length; }
        if (invoice && String.fromCharCode(...bytes.subarray(0, 5)) !== '%PDF-') throw Error('not_pdf');
        let text = ''; for (let i=0;i<bytes.length;i+=8192) text += String.fromCharCode(...bytes.subarray(i,i+8192));
        return btoa(text);
      }, { url: parsed.href, invoice: c.invoice_link === true && /\.pdf$/i.test(c.text.trim()), documentUrl });
      a.base64 = bytesBase64;
    } catch {
      if (!(c.invoice_link === true && /\.pdf$/i.test(c.text.trim()))) failures++;
    }
  }
  // PDF 预览/登录页不能占住发票来源，失败后允许同名下载或本地补齐。
  for (const sheet of sheets) for (const cell of sheet.cells) {
    if (cell.invoice_link === true && /\.pdf$/i.test(cell.text.trim())) cell.assets = cell.assets.filter(asset => asset.base64 !== null);
  }
  return failures;
}
