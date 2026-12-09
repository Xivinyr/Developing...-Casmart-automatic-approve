import { parseDocumentUrl, invoiceSource } from './document_sites.mjs';
const maxPdfBytes = 30 * 1024 * 1024;
const maxTotalBytes = 120 * 1024 * 1024;
const maxRequests = 100;
const totalMillis = 120_000;

async function fetchPdf(page, url, maxBytes, timeout, origin, credentials) {
  return page.evaluate(async ({ url, maxBytes, timeout, origin, credentials }) => {
    if (window.location.origin !== origin) throw Error('unexpected_page');
    const response = await fetch(url, {
      credentials, redirect: 'error', signal: AbortSignal.timeout(timeout),
    });
    if (!response.ok || !response.body || Number(response.headers.get('Content-Length')) > maxBytes) {
      throw Error('pdf_unavailable');
    }
    const reader = response.body.getReader();
    const chunks = [];
    let size = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        size += value.length;
        if (size > maxBytes) throw Error('pdf_too_large');
        chunks.push(value);
      }
    } catch (error) {
      await reader.cancel().catch(() => {});
      throw error;
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.length;
    }
    if (String.fromCharCode(...bytes.subarray(0, 5)) !== '%PDF-') throw Error('not_pdf');
    let binary = '';
    for (let start = 0; start < bytes.length; start += 8192) {
      binary += String.fromCharCode(...bytes.subarray(start, start + 8192));
    }
    return { base64: btoa(binary), size };
  }, { url, maxBytes, timeout, origin, credentials });
}

export async function hydrateInvoiceLinks(page, sheets, { provider = 'tencent' } = {}) {
  const result = { downloaded: 0, unavailable: 0 };
  const documentUrl = parseDocumentUrl(page.url(), provider);
  if (!documentUrl) return result;
  const fetched = new Map();
  const deadline = Date.now() + totalMillis;
  let left = maxTotalBytes;
  for (const sheet of sheets) for (const cell of sheet.cells) {
    if (cell.invoice_link !== true) continue;
    for (const asset of cell.assets) {
      if (asset.base64 !== null) continue;
      const url = invoiceSource(asset.source, provider);
      const maxBytes = Math.min(maxPdfBytes, left);
      const timeout = Math.min(12_000, deadline - Date.now());
      if (!url || page.isClosed()) {
        result.unavailable++;
        continue;
      }
      if (!fetched.has(url) && fetched.size < maxRequests && maxBytes > 0 && timeout > 0) {
        try {
          const pdf = await fetchPdf(page, url, maxBytes, timeout, documentUrl.origin, provider === 'feishu' ? 'include' : 'same-origin');
          fetched.set(url, pdf);
        } catch {
          fetched.set(url, null);
        }
      }
      const pdf = fetched.get(url);
      if (pdf && pdf.size <= left) {
        asset.base64 = pdf.base64;
        left -= pdf.size;
        result.downloaded++;
      } else {
        result.unavailable++;
      }
    }
  }
  return result;
}
