"""连续签收只匹配当前单据的完整商品清单，不把同供应商其他单据的材料混入。"""
from collections import Counter
from dataclasses import replace

from attachments.core import product_key
from receipt_materials import build_supplier_plan, record_product, record_supplier


# 签收仅忽略分页位置输入框；筛选、排序和每页条数仍参与范围核对。
READ_RECEIPT_SCOPE = r"""
const address = new URL(location.href);
for (const key of ['page','pageNo','pageNum','currentPage']) address.searchParams.delete(key);
return [address.href,
    [...document.querySelectorAll('input,select,textarea')]
        .filter(e => !e.closest('table,.el-table,.ant-table,.el-pagination__jump,' +
            '.ant-pagination-options-quick-jumper,.layui-laypage-skip') &&
            !['hidden','password','button','submit'].includes(e.type))
        .map(e => [e.id,e.name,e.type,e.value,e.checked]),
    [...document.querySelectorAll('th.ascending,th.descending,th[aria-sort]')]
        .map(e => [e.innerText,e.className,e.getAttribute('aria-sort')])];
"""


# 原生商品明细取可见名称；兼容带明确商品列的普通表格，不按整页文字猜商品。
READ_DETAIL_TABLES = r"""
const root = arguments[0], labels = arguments[1], supplierLabels = arguments[2];
const visible = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
const empty = () => ({products:[],suppliers:[]});
if ([...root.querySelectorAll('.el-pagination,.ant-pagination,.layui-laypage')].some(visible)) return empty();
const native = root.querySelector('#productHtml');
if (native) {
    const rows = [...native.rows].filter(visible);
    const names = rows.map(row => [...row.querySelectorAll('.productNameLink')].filter(visible));
    return rows.length && names.every(items => items.length === 1 && items[0].innerText.trim())
        ? {products:names.map(items => items[0].innerText.trim()),suppliers:[]} : empty();
}
const tables = [...root.querySelectorAll('.el-table,.ant-table,table')].filter(e =>
    !e.parentElement.closest('.el-table,.ant-table,table'));
const found = [], suppliers = [];
for (const table of tables) {
    const headers = [...table.querySelectorAll('thead th,thead td')].filter(visible);
    const indices = titles => headers.map((cell, index) =>
        titles.includes(cell.innerText.replace(/[\s*＊：:]/g,'')) ? index : -1).filter(index => index >= 0);
    const columns = indices(labels), vendorColumns = indices(supplierLabels);
    if (!columns.length) continue;
    if (columns.length !== 1 || vendorColumns.length > 1) return empty();
    const index = columns[0], names = [], spans = new Map();
    for (const row of [...table.querySelectorAll('tbody tr')].filter(visible)) {
        const cells = new Map();
        for (const [col, span] of spans) {
            cells.set(col, {cell:span.cell,inherited:true});
            if (--span.left <= 0) spans.delete(col);
        }
        let col = 0;
        for (const cell of [...row.cells].filter(visible)) {
            while (cells.has(col)) col++;
            for (let n = 0; n < cell.colSpan; n++) {
                const value = cell.colSpan === 1 ? cell : null;
                cells.set(col+n, {cell:value,inherited:false});
                if (cell.rowSpan > 1) spans.set(col+n, {left:cell.rowSpan-1,cell:value});
            }
            col += cell.colSpan;
        }
        const value = cells.get(index), cell = value?.cell;
        if (!cell || value.inherited) return empty();
        const label = cell.querySelector('.productNameLink') ||
            (headers[index].innerText.trim() === '商品信息' ? cell.querySelector('a') : cell);
        if (!label || !label.innerText.trim()) return empty();
        names.push(label.innerText.trim());
        if (vendorColumns.length) {
            const vendor = cells.get(vendorColumns[0])?.cell;
            if (!vendor?.innerText.trim()) return empty();
            suppliers.push(vendor.innerText.trim());
        }
    }
    if (names.length) found.push(names);
}
return found.length === 1 ? {products:found[0],suppliers:[...new Set(suppliers)]} : empty();
"""


# 订单抬头和原生入口属性只用于去重及点击前复核，材料归属仍以供应商和商品明细核对。
READ_ENTRY = r"""
const button = arguments[0];
const row = button.closest('tr,[role=row]') || button.parentElement;
let header = '';
for (let prev = row.previousElementSibling; prev; prev = prev.previousElementSibling) {
    if (/线下单号[：:]/.test(prev.innerText)) { header = prev.innerText; break; }
}
return [row.innerText, header, button.getAttribute('href') || '',
    button.getAttribute('onclick') || '', button.getAttribute('data-id') || ''];
"""


def match_batch_plan(manifest, report, supplier, products, used=()):
    """商品名和同名记录数均须完整对应；成功处理过的记录不再复用。"""
    supplier = product_key(supplier)
    if not supplier:
        return None, (), '未读到供应商'
    if not products or any(product_key(name) in ('', '未识别商品') for name in products):
        return None, (), '未读到完整商品明细'
    available = [(index, record) for index, record in enumerate(report['records'])
                 if index not in used and record_supplier(record) == supplier]
    if not available:
        return None, (), '本批次没有该供应商尚未处理的材料'
    wanted = Counter(product_key(name) for name in products)
    present = Counter(record_product(record) for _, record in available)
    if any(present[name] != count for name, count in wanted.items()):
        names = '、'.join(f'{name}×{count}' for name, count in present.items())
        return None, (), f'商品名称或同名记录数与本批次不一致（清单待处理：{names}）'
    selected = [(index, record) for index, record in available if record_product(record) in wanted]
    subset = dict(report, records=[record for _, record in selected])
    plan = build_supplier_plan(manifest, subset, supplier)
    return replace(plan, web_products=tuple(map(product_key, products))), tuple(index for index, _ in selected), ''
