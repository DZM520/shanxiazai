# -*- coding: utf-8 -*-
"""2.6.0 新增能力测试：「支持闪下载」微信收款码入口、弹窗与公开静态资源。"""
import base64
import http.client
import threading
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image

import server

ROOT = Path(__file__).resolve().parents[1]
HTML_PATH = ROOT / "static" / "index.html"
QR_PATH = ROOT / "static" / "support-wechat.png"
QR_B64 = ROOT / "assets" / "support_wechat.png.b64"


class SupportUiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = HTML_PATH.read_text(encoding="utf-8")
        cls.markup = cls.html.split("<script>", 1)[0]

    def test_support_entry_in_settings_sidebar_and_about_pane(self):
        nav_start = self.markup.index('<nav class="settings-nav"')
        nav = self.markup[nav_start:self.markup.index("</nav>", nav_start)]
        self.assertIn('id="btnSupportSide"', nav)
        self.assertIn("支持闪下载", nav)
        about_start = self.markup.index('data-settings-pane="about"')
        self.assertIn('id="btnSupportAbout"', self.markup[about_start:])
        # 支持入口是独立按钮，不参与设置分页的 data-settings-tab 契约
        side_btn = nav[nav.index('id="btnSupportSide"') - 80:nav.index('id="btnSupportSide"') + 80]
        self.assertNotIn("data-settings-tab", side_btn)

    def test_support_modal_structure_and_qr_image(self):
        self.assertIn(
            '<div id="supportModal" class="modal top hidden" role="dialog" aria-modal="true" aria-label="支持闪下载">',
            self.markup,
        )
        modal_start = self.markup.index('id="supportModal"')
        modal = self.markup[modal_start:self.markup.index('<div id="toastWrap"', modal_start)]
        for anchor in (
            'id="btnCloseSupport"', 'class="modal-card support-card"',
            'src="/support-wechat.png"', 'width="222" height="301"',
            'alt="微信支持二维码"', "支持闪下载",
        ):
            self.assertIn(anchor, modal)
        self.assertTrue(QR_PATH.is_file())
        with Image.open(QR_PATH) as im:
            self.assertEqual(im.format, "PNG")
            self.assertEqual(im.size, (222, 301))
        # 仓库以纯文本 b64 保存收款码，静态 PNG 由 tools/make_icon.py 还原
        self.assertEqual(base64.b64decode(QR_B64.read_text(encoding="ascii")), QR_PATH.read_bytes())

    def test_support_modal_open_close_and_escape_order(self):
        self.assertIn("function openSupport(){ $('#supportModal').classList.remove('hidden'); }", self.html)
        self.assertIn("function closeSupport(){ $('#supportModal').classList.add('hidden'); }", self.html)
        self.assertIn("$('#btnSupportSide').addEventListener('click', openSupport);", self.html)
        self.assertIn("$('#btnSupportAbout').addEventListener('click', openSupport);", self.html)
        self.assertIn("$('#btnCloseSupport').addEventListener('click', closeSupport);", self.html)
        self.assertIn(
            "$('#supportModal').addEventListener('click', function(e){ if (e.target === $('#supportModal')) closeSupport(); });",
            self.html,
        )
        open_body = self.html.split("function openSupport(){", 1)[1].split("\n", 1)[0]
        self.assertNotIn("openSettings", open_body)
        self.assertNotIn("loadSettings", open_body)
        esc = self.html.split("if (e.key === 'Escape') {", 1)[1].split("}", 1)[0]
        self.assertLess(
            esc.index("if (!$('#supportModal').classList.contains('hidden')) closeSupport();"),
            esc.index("else if (!$('#logModal').classList.contains('hidden')) closeLogs();"),
        )

    def test_logs_modal_copy_button_and_helper(self):
        self.assertIn('id="btnCopyLogs"', self.markup)
        self.assertIn(">复制日志</button>", self.markup)
        self.assertIn("function copyText(text, okMsg){", self.html)
        self.assertIn("function copyLogs(){", self.html)
        self.assertIn("copyText(text, '已复制日志');", self.html)
        self.assertIn("$('#btnCopyLogs').addEventListener('click', copyLogs);", self.html)
        self.assertIn("text === '加载中…'", self.html)


class SupportAssetRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._old_token = server.API_TOKEN
        server.API_TOKEN = "test-secret-token-v260"
        cls.httpd = server.ApiServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(
            target=cls.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        ).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.API_TOKEN = cls._old_token

    def _get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", path)
            r = conn.getresponse()
            return r.status, r.read(), r.getheader("Content-Type") or ""
        finally:
            conn.close()

    def test_support_qr_is_public_png_route(self):
        st, body, ctype = self._get("/support-wechat.png")
        self.assertEqual(st, 200)
        self.assertEqual(ctype, "image/png")
        self.assertTrue(body.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(body, QR_PATH.read_bytes())
        with Image.open(BytesIO(body)) as im:
            self.assertEqual(im.size, (222, 301))


if __name__ == "__main__":
    unittest.main()