"""Casmart 保存网页所示的验货图片区：只操作普通文件控件和成功后的图库。"""
from receipt_materials import ReceiptStopped

READ_CASMART_IMAGE_FORM = r"""
const labels = arguments[0], fullPage = arguments[1];
const visible = e => e && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
if (!fullPage || document.readyState !== 'complete') return [];
const form = document.querySelector('form#detailForm.layui-form');
const button = document.querySelector('#btnSave');
const root = form?.closest('.body-right');
const trigger = form?.querySelector('#uploadImg');
const gallery = form?.querySelector('#img_ul');
const input = trigger?.nextElementSibling;
if (document.querySelectorAll('#detailForm').length !== 1 || document.querySelectorAll('#btnSave').length !== 1
    || !visible(root) || !root.contains(button) || !visible(form) || !visible(button)
    || !labels.includes(button.innerText.replace(/\s/g,'')) || !gallery
    || !input?.matches('input[type="file"].layui-upload-file') || !form.contains(input)
    || !input.accept.split(',').every(type => type.trim().startsWith('image/'))) return [];
const files = [...gallery.querySelectorAll('li')].map(element => {
    const image = element.querySelector('img.img_li_img');
    let source = '';
    try {
        const url = new URL(image?.getAttribute('src') || '', location.href);
        if (url.protocol === 'https:' && !url.username && !url.password && image?.getAttribute('src')) source = url.href;
    } catch {}
    return {element, source, name: '', status: element.matches('.img_inDB') && source ? 'success' : 'unknown'};
});
const supplierLabels = arguments[2] || ['商家','供应商','供应商名称'];
const suppliers = [...form.querySelectorAll('label')].filter(label =>
    visible(label) && supplierLabels.includes(label.innerText.replace(/[\s：:]/g,'')))
    .map(label => label.nextElementSibling).filter(visible).map(value => value.innerText.trim());
return [{
    root, text: root.innerText, suppliers, buttons: [button], files,
    layout: 'casmart-inspection-images',
    inputs: [{input, accept: input.accept, multiple: input.multiple, selected: input.files.length,
        category: '验货照片', max_files: 30, max_bytes: 10 * 1024 * 1024,
        targetOK: !input.form || new URL(input.form.action, location.href).origin === location.origin}]
}];
"""


def image_gallery(rows):
    """图库没有原文件名，使用逐次上传产生的元素及服务端图片地址核对。"""
    found = {}
    for row in rows:
        element = row.get("element")
        key = element.id if element is not None else None
        source = row.get("source")
        if not key or not source or row.get("status") != "success" or key in found:
            raise ReceiptStopped("验货图片区有无法核对的图片或上传状态。")
        found[key] = source
    return found


def image_receipts_match(rows, receipts):
    expected = {key: source for _name, key, source in receipts}
    return len(expected) == len(receipts) and image_gallery(rows) == expected
