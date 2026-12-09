"""读取原生审批流确认弹窗；只接续唯一、已选择且无需额外材料的流程。"""
READ_WORKFLOW = r"""
const visible=e=>e && e.getClientRects().length && getComputedStyle(e).visibility!=='hidden';
const clean=s=>(s||'').replace(/\s/g,'');
const panels=[...document.querySelectorAll('.layui-layer')].filter(layer=>
    visible(layer) && clean(layer.querySelector('.layui-layer-title')?.innerText)==='审批流类型选择');
return panels.map(root=>{
    const form=root.querySelector('form#workflowForm');
    if(!form)return {root,ready:false};
    // layui 隐藏原生 radio，使用旁边的自绘单选框；仍读取原生 checked 值。
    const radios=[...form.querySelectorAll('input[type="radio"][name="flowId"]')].filter(input=>!input.disabled);
    if(!radios.length)return {root,ready:false};
    if(radios.length!==1)return {root,blocked:'multiple'};
    const flow=radios[0];
    if(!flow.checked || !flow.value)return {root,blocked:'unselected'};
    const extra=[...form.querySelectorAll('.upload-attachment,input[type="file"],[name="contractTemplateId"],select,textarea')]
        .some(field=>visible(field.closest('.layui-form-item') || field));
    if(extra)return {root,blocked:'extra'};
    const buttons=[...root.querySelectorAll('.layui-layer-btn a,.layui-layer-btn button')]
        .filter(button=>visible(button) && clean(button.innerText)==='确定');
    if(buttons.length!==1)return {root,ready:false};
    return {root,ready:true,button:buttons[0],flow_id:flow.value,
        name:flow.title || flow.getAttribute('aria-label') || flow.nextElementSibling?.innerText || ''};
});
"""
