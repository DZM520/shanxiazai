"""HTTP/1.1 keep-alive 回归：POST 带 {} 请求体后，同一连接的下一次 GET 不能残留请求体导致 501。"""
import http.client
import json
import threading
import unittest

import server


class KeepAliveBodyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ApiServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_post_clear_with_body_then_get_jobs_same_connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/api/jobs/clear", body=b"{}",
                         headers={"Content-Type": "application/json", "Content-Length": "2"})
            r1 = conn.getresponse()
            body1 = r1.read()
            self.assertEqual(r1.status, 200, body1[:200])
            self.assertTrue(json.loads(body1.decode("utf-8"))["ok"])

            # 复用同一条 keep-alive 连接
            conn.request("GET", "/api/jobs")
            r2 = conn.getresponse()
            body2 = r2.read()
            self.assertEqual(r2.status, 200, body2[:200])
            self.assertTrue(json.loads(body2.decode("utf-8"))["ok"])
        finally:
            conn.close()

    def test_post_settings_with_body_then_get_same_connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/api/jobs/clear", body=b"{}", headers={"Content-Type": "application/json"})
            r1 = conn.getresponse()
            r1.read()
            conn.request("GET", "/api/settings")
            r2 = conn.getresponse()
            body2 = r2.read()
            self.assertEqual(r2.status, 200, body2[:200])
            self.assertIn("settings", json.loads(body2.decode("utf-8")))
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()