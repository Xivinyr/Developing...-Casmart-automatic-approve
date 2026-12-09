"""真实保存网页的控件结构回放；不执行原网页脚本或访问线上接口。"""
import base64
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from selenium import webdriver
from selenium.webdriver.edge.service import Service
from attachments.core import Asset, Cell, Sheet, classify
import order_receipt as receipt
from receipt_materials import ReceiptStopped, build_supplier_plan, load_manifest
from test_order_receipt_browser import FixtureBrowser

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRAAAAABJRU5ErkJggg==")
SUPPLIER = "合成供应商甲"
NATIVE_HTML = """<!doctype html><meta charset="utf-8">
<style>.layui-upload-file{display:none}.layui-hide{display:none}</style>
<div class="body-right"><div class="card body-content"><form id="detailForm" class="layui-form">
<label>商家：</label><span>合成供应商甲</span>
<div class="layui-form-item"><div class="layui-inline"><div class="layui-input-inline">
<div class="layui-colla-content"><ul id="img_ul"></ul>
<div id="uploadImg" class="upload-container-new">点击上传图片</div><input type="file"
class="layui-upload-file" accept="image/jpg,image/png,image/jpeg" multiple>
<div id="uploadVideo" style="display:none">点击上传视频</div><input class="layui-upload-file" type="file" accept="video/mp4">
</div></div></div></div></form></div>
<div class="row-bottom-float"><button id="btnSave" type="button">签收</button></div></div>
<div id="buyerNameSignUploadDiv" style="display:none"><input type="file" id="buyerNameSignUploadUpload"></div>
"""
# 回放保存网页的 done 回调所生成的 img_inDB / img_li_img 结构，不发送网络请求。
HOOK = r"""
window.events=[]; window.serial=0;
const input=document.querySelector('#uploadImg').nextElementSibling;
input.onchange=()=> {
    const files=[...input.files]; if(!files.length)return;
    events.push(['image-upload',files.map(file=>file.name)]);
    if (arguments[0] === 'failed') {
        const m=document.createElement('div');m.className='layui-layer layui-layer-msg';
        m.innerHTML='<div class="layui-layer-content"><i class="layui-layer-ico layui-layer-ico5"></i>上传文件失败</div>';
        document.body.append(m); return;
    }
    setTimeout(()=>{
        const count=arguments[0] === 'extra' ? 2 : 1;
        for(let n=0;n<count;n++){
            const li=document.createElement('li');li.className='img_li rel img_inDB';
            const image=document.createElement('img');image.className='img_li_img';
            image.src='https://member.casmart.com.cn/synthetic-image/'+(++window.serial)+'.png';
            li.append(image);document.querySelector('#img_ul').append(li);
        }
    },60);
};
document.querySelector('#btnSave').onclick=()=>{
    events.push(['finish']);
    const m=document.createElement('div');m.className='layui-layer layui-layer-msg';
    const mode=arguments[0];
    if (String(mode).startsWith('workflow')) {
        m.className='layui-layer layui-layer-page';
        m.innerHTML='<div class="layui-layer-title">审批流类型选择</div>'
            + '<div class="layui-layer-content"><form id="workflowForm" class="layui-form">'
            + '<div class="layui-form-item"><div class="layui-input-block">'
            + '<input style="display:none" type="radio" name="flowId" value="synthetic-flow" title="线下采购验货审批" checked>'
            + '<span>线下采购验货审批</span></div></div></form></div>'
            + '<div class="layui-layer-btn"><a class="layui-layer-btn0">取消</a><a class="layui-layer-btn1">确定</a></div>';
        const form=m.querySelector('form');
        if(mode==='workflow-multiple') form.insertAdjacentHTML('beforeend',
            '<input type="radio" name="flowId" value="other-flow" title="另一个流程">');
        if(mode==='workflow-unselected') form.querySelector('input').checked=false;
        if(mode==='workflow-extra') form.insertAdjacentHTML('beforeend',
            '<div class="layui-form-item"><button type="button" class="upload-attachment">上传附件</button></div>');
        m.querySelector('.layui-layer-btn1').onclick=()=>{
            events.push(['workflow-confirm']);
            m.remove();
            if(mode==='workflow-lost')return;
            const result=document.createElement('div');result.className='layui-layer layui-layer-msg';
            result.innerHTML=mode==='workflow-error'
                ? '<div class="layui-layer-content"><i class="layui-layer-ico layui-layer-ico5"></i>流程提交失败</div>'
                : '<div class="layui-layer-content"><i class="layui-layer-ico layui-layer-ico6"></i>保存成功</div>';
            document.body.append(result);
        };
    } else {
        m.innerHTML='<div class="layui-layer-content"><i class="layui-layer-ico layui-layer-ico6"></i>操作成功</div>';
    }
    document.body.append(m);
};
"""


def image_plan(directory, supplier=SUPPLIER, count=3):
    cells={(1,5):Cell("供应商名称")}
    for row,name in enumerate(("合成商品甲","合成商品乙","合成商品丙")[:count],2):
        cells[row,5]=Cell(supplier)
        for col in (20,21,22,23):
            cells[row,col]=Cell(name+".png" if col==22 else "",
                [Asset("synthetic",PNG+bytes([row,col]))])
    folder,report=classify([Sheet("合成表",cells)],directory)
    return build_supplier_plan(folder/"manifest.json",report,supplier)


def without_active_content(raw):
    raw=re.sub(r"<script\b[^>]*>.*?</script\s*>","",raw,flags=re.I|re.S)
    raw=re.sub(r"<(?:link|base|meta)\b[^>]*>","",raw,flags=re.I|re.S)
    raw=re.sub(r"""\s+on\w+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""","",raw,flags=re.I)
    return '<meta charset="utf-8"><style>.layui-hide,.layui-upload-file{display:none!important}</style>'+raw


@unittest.skipUnless(os.environ.get("CASMART_RECEIPT_BROWSER_TEST")=="1","需显式开启断网 Edge 上传回放")
class CasmartImageUploadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        options=webdriver.EdgeOptions()
        options.add_argument("--headless=new")
        options.add_argument("--no-first-run")
        options.add_argument("--disable-background-networking")
        cls.driver=webdriver.Edge(service=Service(os.environ["CASMART_TEST_EDGEDRIVER"]),options=options)
        cls.addClassCleanup(cls.driver.quit)
        cls.driver.execute_cdp_cmd("Network.enable",{})
        cls.driver.execute_cdp_cmd("Network.emulateNetworkConditions",
            {"offline":True,"latency":0,"downloadThroughput":0,"uploadThroughput":0})

    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.plan=image_plan(temp.name)

    def start(self,mode="success",html=NATIVE_HTML):
        url="data:text/html;charset=utf-8;base64,"+base64.b64encode(html.encode()).decode()
        self.driver.get(url)
        browser=FixtureBrowser(self.driver,timeout=5,supplier_names={SUPPLIER})
        browser.open_url="https://member.casmart.com.cn/synthetic-list"
        self.driver.execute_script(HOOK,mode)
        return browser

    def test_real_layout_uses_only_picture_input_and_uploads_twelve_images(self):
        browser=self.start()
        form,groups=browser.preflight_upload(self.plan)
        self.assertEqual(form["layout"],"casmart-inspection-images")
        self.assertEqual(len(form["inputs"]),1)
        self.assertEqual(groups[0][0]["category"],"验货照片")
        self.assertEqual(len(groups[0][1]),12)
        with redirect_stdout(StringIO()):
            browser.upload(self.plan)
            browser.finish(self.plan)
        events=self.driver.execute_script("return events")
        self.assertEqual([event[1][0] for event in events if event[0]=="image-upload"],list(self.plan.names))
        self.assertEqual(events[-1],["finish"])
        self.assertEqual(len(browser.image_uploads),12)
        self.assertEqual(self.driver.execute_script("return document.querySelector('#buyerNameSignUploadUpload').files.length"),0)
        self.assertEqual(self.driver.execute_script("return document.querySelector('#uploadVideo').nextElementSibling.files.length"),0)

    def test_failed_upload_does_not_repeat_or_reach_final_button(self):
        browser=self.start("failed")
        with redirect_stdout(StringIO()),self.assertRaisesRegex(ReceiptStopped,"上传失败"):
            browser.upload(self.plan)
        self.assertEqual(len(self.driver.execute_script("return events")),1)

    def test_extra_gallery_image_stops_before_next_file(self):
        browser=self.start("extra")
        with redirect_stdout(StringIO()),self.assertRaisesRegex(ReceiptStopped,"额外图片"):
            browser.upload(self.plan)
        self.assertEqual(len(self.driver.execute_script("return events")),1)

    def test_unique_checked_workflow_is_confirmed_once_after_final_click(self):
        browser=self.start("workflow")
        with redirect_stdout(StringIO()):
            browser.upload(self.plan)
            self.assertIs(browser.finish(self.plan),True)
        events=self.driver.execute_script("return events")
        self.assertEqual(sum(event[0]=="finish" for event in events),1)
        self.assertEqual(sum(event[0]=="workflow-confirm" for event in events),1)
        self.assertEqual(sum(event[0]=="image-upload" for event in events),12)

    def small_plan(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.plan=image_plan(temp.name,count=1)

    def test_ambiguous_or_additional_workflow_fields_do_not_auto_submit(self):
        self.small_plan()
        for mode,reason in (("workflow-multiple","多个审批流"),("workflow-unselected","尚未选择"),("workflow-extra","附件或合同")):
            with self.subTest(mode=mode):
                browser=self.start(mode)
                with redirect_stdout(StringIO()):
                    browser.upload(self.plan)
                    with self.assertRaisesRegex(ReceiptStopped,reason):
                        browser.finish(self.plan)
                events=self.driver.execute_script("return events")
                self.assertEqual(sum(event[0]=="finish" for event in events),1)
                self.assertFalse(any(event[0]=="workflow-confirm" for event in events))

    def test_missing_workflow_response_does_not_repeat_final_or_confirmation(self):
        self.small_plan()
        browser=self.start("workflow-lost")
        with redirect_stdout(StringIO()):
            browser.upload(self.plan)
            with self.assertRaisesRegex(ReceiptStopped,"未看到明确"):
                browser.finish(self.plan)
        events=self.driver.execute_script("return events")
        self.assertEqual(sum(event[0]=="finish" for event in events),1)
        self.assertEqual(sum(event[0]=="workflow-confirm" for event in events),1)

    def test_workflow_failure_icon_stops_without_retry(self):
        self.small_plan()
        browser=self.start("workflow-error")
        with redirect_stdout(StringIO()):
            browser.upload(self.plan)
            with self.assertRaisesRegex(ReceiptStopped,"审批流确认失败"):
                browser.finish(self.plan)
        events=self.driver.execute_script("return events")
        self.assertEqual(sum(event[0]=="workflow-confirm" for event in events),1)

    @unittest.skipUnless(os.environ.get("CASMART_SAVED_RECEIPT_HTML"),"需提供用户保存网页路径，只在本机回放")
    def test_actual_saved_html_detects_image_control_and_preflights(self):
        raw=Path(os.environ["CASMART_SAVED_RECEIPT_HTML"]).read_text(encoding="utf-8")
        html=without_active_content(raw)
        url="data:text/html;charset=utf-8;base64,"+base64.b64encode(html.encode()).decode()
        self.driver.get(url)
        browser=FixtureBrowser(self.driver,timeout=5)
        browser.open_url="https://member.casmart.com.cn/synthetic-list"
        state=browser.read_form()
        self.assertIsNotNone(state)
        form=state[1]
        self.assertEqual(form["layout"],"casmart-inspection-images")
        self.assertEqual(len(form["inputs"]),1)
        self.assertTrue(form["products"])
        self.assertEqual(form["inputs"][0]["category"],"验货照片")
        materials=os.environ.get("CASMART_RECEIPT_MATERIALS")
        if materials:
            manifest,report=load_manifest(materials)
            plan=build_supplier_plan(manifest,report,form["supplier_name"])
        else:
            temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
            plan=image_plan(temp.name,form["supplier_name"])
        checked,groups=browser.preflight_upload(plan)
        self.assertEqual(groups[0][1],plan.files)
        self.assertGreater(len(groups[0][1]),0)
        self.assertEqual(len(checked["files"]),0)
