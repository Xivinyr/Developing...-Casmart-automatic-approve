// 仅识别文档入口与明确的资源链接，不根据 token 拼接私有下载接口。
export function parseDocumentUrl(value, provider = 'tencent') {
  try {
    if (typeof value !== 'string' || /[\s\\]/u.test(value)) return null;
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.port || url.username || url.password) return null;
    if (provider === 'tencent') return url.origin === 'https://docs.qq.com' ? url : null;
    if (provider !== 'feishu' || !/(^|\.)feishu\.cn$/.test(url.hostname)) return null;
    return /^\/(?:sheets|wiki)\/[A-Za-z0-9_-]+\/?$/.test(url.pathname) ? url : null;
  } catch { return null; }
}

export function invoiceSource(source, provider = 'tencent') {
  try {
    const url = new URL(source);
    const hosts = provider === 'feishu' ? ['feishu.cn', 'feishucdn.com'] : ['docs.qq.com'];
    if (!['tencent', 'feishu'].includes(provider) || url.protocol !== 'https:' || url.port
        || url.username || url.password || !hosts.some(host => url.hostname === host || url.hostname.endsWith('.' + host))) return null;
    url.hash = '';
    return url.href;
  } catch { return null; }
}
