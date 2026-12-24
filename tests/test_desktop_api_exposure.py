# -*- coding: utf-8 -*-
"""回归：pywebview 注入 JS API 时不能递归扫描 Window/native 对象图。

pywebview.util.inject_pywebview 会对 js_api 的所有公开（非下划线）属性执行
dir + getattr 递归扫描。如果 DesktopApi 把 Window 存成公开属性 self.window，
扫描会深入 WinForms/WebView2 COM 对象，输出大量 "Error while processing
window.native..." 日志并阻塞 UI 线程，表现为启动很慢、界面“未响应”。
"""
import logging
import threading
import time
import unittest

import app
import webview.util as wv_util


class _FakeEvent:
    def __init__(self):
        self._ev = threading.Event()

    def set(self):
        self._ev.set()

    def wait(self, timeout=None):
        return self._ev.wait(timeout)


class _FakeEvents:
    def __init__(self):
        self.before_load = _FakeEvent()
        self._pywebviewready = _FakeEvent()
        self.loaded = _FakeEvent()


class _FakeWindow:
    """够 inject_pywebview 跑完 generate_js_object 的最小替身。"""

    def __init__(self, js_api):
        self.uid = "unit-test-window"
        self.js_api_endpoint = "http://127.0.0.1/js_api"
        self.text_select = True
        self.zoomable = False
        self.draggable = False
        self.easy_drag = False
        self.frameless = False
        self.state = {}
        self._js_api = js_api
        self._functions = {}
        self._expose_lock = threading.Lock()
        self.events = _FakeEvents()
        self.payloads = []
        self.dialog_calls = []

    def run_js(self, code):
        self.payloads.append(code)

    @property
    def native(self):
        # 真实 Window.native 会触发 WinForms/WebView2 COM 跨线程异常；
        # pywebview 的递归扫描一旦走到这里就会刷满 Error while processing 日志。
        raise RuntimeError("Window.native 不应被 pywebview 递归扫描")

    def create_file_dialog(self, dialog_type, directory=""):
        self.dialog_calls.append((dialog_type, directory))
        return ["C:\\Users\\m\\Downloads"]


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record.getMessage())


class DesktopApiExposureTests(unittest.TestCase):
    def test_public_window_attribute_is_not_exposed(self):
        api = app.DesktopApi()
        self.assertFalse(hasattr(api, "window"), "DesktopApi 不应有公开 window 属性")
        self.assertTrue(hasattr(api, "_window"))

    def test_inject_pywebview_scans_only_api_and_no_native_graph(self):
        api = app.DesktopApi()
        fake = _FakeWindow(api)
        api._window = fake
        cap = _Capture()
        logger = logging.getLogger("pywebview")
        old_level = logger.level
        logger.addHandler(cap)
        logger.setLevel(logging.DEBUG)
        try:
            wv_util.inject_pywebview("edgechromium", fake)
            self.assertTrue(fake.events._pywebviewready.wait(5), "注入 JS API 超时")
            self.assertTrue(fake.events.loaded.wait(5), "loaded 事件超时")
            # 等 generate_js_object 收尾写完 finish_script
            deadline = time.time() + 3
            while time.time() < deadline and not any("choose_folder" in p for p in fake.payloads):
                time.sleep(0.05)
        finally:
            logger.removeHandler(cap)
            logger.setLevel(old_level)

        errors = [m for m in cap.records if "Error while processing" in m]
        self.assertEqual(errors, [], f"注入时仍在扫描 native 对象图: {errors[:2]}")
        finish = fake.payloads[-1] if fake.payloads else ""
        self.assertIn("choose_folder", finish)
        self.assertIn("notify", finish)
        self.assertIn("get_settings", finish)
        self.assertNotIn("window.native", finish, "暴露函数里出现了 native 对象路径")

        # 文件夹选择仍走 _window
        self.assertEqual(api.choose_folder(""), "C:\\Users\\m\\Downloads")
        self.assertEqual(len(fake.dialog_calls), 1)


if __name__ == "__main__":
    unittest.main()