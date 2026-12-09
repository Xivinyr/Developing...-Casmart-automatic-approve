"""送审弹窗重绘回归；可选 Edge 场景只使用本机生成的合成页面。"""
from contextlib import redirect_stdout
from io import StringIO
import os
import unittest
from unittest.mock import Mock, patch

from selenium import webdriver
from selenium.webdriver.edge.service import Service
from selenium.webdriver.common.by import By
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException

import songshen as approval


class ConfirmRefreshTests(unittest.TestCase):
    def setUp(self):
        self.driver = Mock()
        self.output = StringIO()

    def test_stale_before_click_relocates_button(self):
        old, fresh = Mock(), Mock()
        with patch.object(approval.time, "sleep"), \
             patch.object(approval, "choose_approval_flow_if_needed"), \
             patch.object(approval, "find_confirm_button", side_effect=[old, fresh]), \
             patch.object(approval, "safe_click", side_effect=[StaleElementReferenceException(), True]) as click, \
             patch.object(approval, "has_visible_modal", return_value=False), redirect_stdout(self.output):
            self.assertTrue(approval.confirm_submit_dialog(self.driver))
        self.assertEqual([call.args[1] for call in click.call_args_list], [old, fresh])

    def test_stale_during_dialog_disappearance_does_not_click_again(self):
        button = Mock()
        with patch.object(approval.time, "sleep"), \
             patch.object(approval, "choose_approval_flow_if_needed"), \
             patch.object(approval, "find_confirm_button", return_value=button), \
             patch.object(approval, "safe_click", return_value=True) as click, \
             patch.object(approval, "has_visible_modal", side_effect=[StaleElementReferenceException(), False]), \
             redirect_stdout(self.output):
            self.assertTrue(approval.confirm_submit_dialog(self.driver))
        click.assert_called_once_with(self.driver, button)

    def test_disappearing_iframe_is_rechecked_from_top(self):
        with patch.object(approval.time, "sleep"), \
             patch.object(approval, "choose_approval_flow_if_needed"), \
             patch.object(approval, "find_confirm_button", return_value=Mock()), \
             patch.object(approval, "safe_click", return_value=True), \
             patch.object(approval, "has_visible_modal", return_value=False), redirect_stdout(self.output):
            self.assertTrue(approval.confirm_submit_dialog(self.driver))
        self.driver.switch_to.default_content.assert_called()

    def test_perpetual_redraw_is_bounded(self):
        clock = iter(range(100))
        with patch.object(approval.time, "sleep"), \
             patch.object(approval.time, "monotonic", side_effect=lambda: next(clock)), \
             patch.object(approval, "WAIT_TIME", 3), \
             patch.object(approval, "choose_approval_flow_if_needed", side_effect=StaleElementReferenceException()), \
             patch.object(approval, "safe_click") as click, \
             patch.object(approval, "print_dialog_debug"), redirect_stdout(self.output):
            self.assertFalse(approval.confirm_submit_dialog(self.driver))
        click.assert_not_called()

    def test_uncertain_click_is_not_retried(self):
        with patch.object(approval.time, "sleep"), \
             patch.object(approval, "choose_approval_flow_if_needed"), \
             patch.object(approval, "find_confirm_button", return_value=Mock()), \
             patch.object(approval, "safe_click", return_value=False) as click, redirect_stdout(self.output):
            self.assertFalse(approval.confirm_submit_dialog(self.driver))
        self.assertEqual(click.call_count, 1)

    def test_modal_timeout_does_not_resubmit(self):
        with patch.object(approval.time, "sleep"), \
             patch.object(approval, "choose_approval_flow_if_needed"), \
             patch.object(approval, "find_confirm_button", return_value=Mock()), \
             patch.object(approval, "safe_click", return_value=True) as click, \
             patch.object(approval, "WebDriverWait") as wait, \
             patch.object(approval, "print_dialog_debug"), redirect_stdout(self.output):
            wait.return_value.until.side_effect = TimeoutException()
            self.assertFalse(approval.confirm_submit_dialog(self.driver))
        self.assertEqual(click.call_count, 1)

    def test_stale_click_does_not_try_other_click_methods_on_old_element(self):
        element = Mock()
        element.click.side_effect = StaleElementReferenceException()
        with patch.object(approval.time, "sleep"), patch.object(approval, "ActionChains") as actions:
            with self.assertRaises(StaleElementReferenceException):
                approval.safe_click(self.driver, element)
        actions.assert_not_called()

    def test_optional_toast_redraw_does_not_abort_state_verification(self):
        with patch.object(approval, "find_visible_elements", side_effect=StaleElementReferenceException()):
            approval.print_toast_message(self.driver)


FIXTURE = r"""<!doctype html><meta charset="utf-8">
<table><tbody><tr><td>SYN-001</td><td><button onclick="window.rowClicks++">送审</button></td></tr></tbody></table>
<div id="modal" class="layui-layer layui-layer-dialog">
<div class="layui-layer-btn"><a id="confirm" class="layui-layer-btn1" onclick="finish()">确定</a></div></div>
<script>
window.confirmClicks=0; window.rowClicks=0; window.replacements=0;
function finish(){window.confirmClicks++; document.querySelector('#modal').remove();}
const originalScroll = Element.prototype.scrollIntoView;
Element.prototype.scrollIntoView = function(...args){
  if(window.redraw && this.id==='confirm' && !window.replacements){
    window.replacements++; this.outerHTML=this.outerHTML; return;
  }
  return originalScroll.apply(this,args);
};
</script>"""


@unittest.skipUnless(os.environ.get("CASMART_APPROVAL_BROWSER_TEST") == "1", "需显式启用 Edge 合成送审测试")
class ConfirmBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        options = webdriver.EdgeOptions()
        options.add_argument("--headless=new")
        options.add_argument("--disable-background-networking")
        options.add_argument("--no-first-run")
        options.add_argument("--window-size=1280,900")
        cls.driver = webdriver.Edge(service=Service(os.environ["CASMART_TEST_EDGEDRIVER"]), options=options)

    @classmethod
    def tearDownClass(cls):
        cls.driver.quit()

    def open(self, *, redraw=False, iframe=False):
        self.driver.switch_to.default_content()
        self.driver.get("about:blank")
        self.driver.execute_script("document.open();document.write(arguments[0]);document.close();", FIXTURE)
        if iframe:
            self.driver.execute_script("""
                const modal=document.querySelector('#modal');
                modal.innerHTML='<iframe></iframe>';
                modal.className='layui-layer layui-layer-iframe';
                const doc=modal.querySelector('iframe').contentDocument;
                doc.open();doc.write('<button id="confirm" onclick="parent.finish()">确定</button>');doc.close();
            """)
        self.driver.execute_script("window.redraw=arguments[0];", redraw)

    def test_scroll_redraw_relocates_and_confirms_exactly_once(self):
        self.open(redraw=True)
        self.assertTrue(approval.confirm_submit_dialog(self.driver))
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("return [confirmClicks,rowClicks,replacements]"), [1, 0, 1])

    def test_confirming_iframe_can_remove_itself(self):
        self.open(iframe=True)
        self.assertTrue(approval.confirm_submit_dialog(self.driver))
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("return [confirmClicks,rowClicks]"), [1, 0])

    def test_dialog_search_excludes_row_actions(self):
        self.open()
        modal = self.driver.find_element(By.ID, "modal")
        buttons = approval.find_confirm_buttons_in_current_context(self.driver, root=modal)
        self.assertEqual([element.text for element in buttons], ["确定"])

    def test_frame_fallback_does_not_use_row_action_as_confirmation(self):
        self.open()
        self.driver.execute_script("""
            document.querySelector('#modal').remove();
            const frame=document.createElement('iframe');document.body.append(frame);
            frame.contentDocument.body.innerHTML='<button>送审</button>';
        """)
        self.assertIsNone(approval.find_confirm_button(self.driver))

    def test_redraw_then_continues_to_second_order_without_duplicate(self):
        self.open(redraw=True)
        self.driver.execute_script("""
            document.querySelector('#modal').remove();
            document.querySelector('table').innerHTML='<thead><tr><th>单据号</th><th>操作</th></tr></thead>'+
                '<tbody><tr><td>SYN-001</td><td><button data-order="SYN-001" onclick="begin(this)">送审</button></td></tr>'+
                '<tr><td>SYN-002</td><td><button data-order="SYN-002" onclick="begin(this)">送审</button></td></tr></tbody>';
            window.confirmed=[];
            window.begin=button=>{
                window.rowClicks++; window.pending=button;
                document.body.insertAdjacentHTML('beforeend','<div id="modal" class="layui-layer layui-layer-dialog">'+
                    '<div class="layui-layer-btn"><a id="confirm" class="layui-layer-btn1" onclick="finish()">确定</a></div></div>');
            };
            window.finish=()=>{
                window.confirmClicks++; window.confirmed.push(window.pending.dataset.order);
                window.pending.remove(); document.querySelector('#modal').remove();
            };
        """)

        def local_list(driver, *, after_order=None):
            # 仅替换线上地址检查和等待时钟；单据仍由生产 JS 从真实 DOM 读取。
            # 列表稳定和分页等待已由 test_approval_list 的独立场景覆盖。
            driver.switch_to.default_content()
            with patch.object(approval, "TARGET_URL", "null" + approval.TARGET_PATH):
                view = approval.read_approval_list(driver)
            self.assertIsNotNone(view)
            if after_order is not None:
                self.assertFalse(any(key == after_order for key, _, _ in view.actions))
            return view

        with patch.object(approval, "wait_for_approval_list", side_effect=local_list):
            count, view = approval.process_current_page(self.driver)
        self.assertEqual(count, 2)
        self.assertIsNone(view.first_action)
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("return [rowClicks,confirmClicks,confirmed]"),
                         [2, 2, ["SYN-001", "SYN-002"]])


if __name__ == "__main__":
    unittest.main()
