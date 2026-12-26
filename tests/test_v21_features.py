# -*- coding: utf-8 -*-
"""2.1 新增能力单元测试：暂停/跨重启续传、本地接口令牌、批量进度/取消、
B 站扫码登录保存态、应用更新检查、设置校验、日志读取、抖音移动端详情快速路径。

运行：.venv\\Scripts\\python.exe -m unittest tests.test_v21_features -v
"""
import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import server

DATAS = b"ABCDEFGH" * (128 * 1024)  # 1 MiB


class SlowRangeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    stop_event = None

    def log_message(self, *args):
        return

    def do_GET(self):
        rng = self.headers.get("Range") or ""
        start = 0
        if rng.startswith("bytes="):
            try:
                start = int(rng[len("bytes="):].split("-")[0])
            except ValueError:
                start = 0
        end = len(DATAS)
        if start > 0:
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end - 1}/{len(DATAS)}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(end - start))
        self.send_header("Content-Type", "application/octet-stream")
        self.end_headers()
        pos = start
        try:
            while pos < end:
                if self.stop_event is not None and self.stop_event.is_set():
                    break
                chunk = DATAS[pos:pos + 32 * 1024]
                self.wfile.write(chunk)
                self.wfile.flush()
                pos += len(chunk)
                time.sleep(0.02)
        except OSError:
            pass


class JobPauseAndRestartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sxd_v21_jobs_"))
        self.old_jobs = list(server._jobs)
        self.old_payloads = dict(server._payloads)
        self.old_temp = server.TEMP_DIR
        server._jobs[:] = []
        server._payloads.clear()
        server.TEMP_DIR = self.tmp

    def tearDown(self):
        server._jobs[:] = self.old_jobs
        server._payloads.clear()
        server._payloads.update(self.old_payloads)
        server.TEMP_DIR = self.old_temp
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_running_job_pause_keeps_part_then_resume_requeues(self):
        SlowRangeHandler.stop_event = threading.Event()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), SlowRangeHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        jid = "abc123def0"
        payload = {
            "url": f"http://127.0.0.1:{port}/v.mp4",
            "engine": "douyin",
            "title": "pause-test",
            "opt": {"id": "v0", "kind": "video", "label": "1080P", "ext": "mp4",
                    "direct_url": f"http://127.0.0.1:{port}/v.mp4"},
        }
        job = {"id": jid, "status": "running", "progress": 0, "payload": payload, "option": {}}
        server._jobs.append(job)
        server._payloads[jid] = payload
        server._cancel_events[jid] = threading.Event()
        t = threading.Thread(target=server._worker, args=(jid,), daemon=True)
        try:
            t.start()
            part = None
            deadline = time.time() + 4
            while time.time() < deadline:
                cands = list((self.tmp / jid).glob("*.part")) if (self.tmp / jid).exists() else []
                if cands and cands[0].stat().st_size > 0:
                    part = cands[0]
                    break
                time.sleep(0.05)
            self.assertIsNotNone(part, "直链下载未生成 .part 分片")
            st = server.pause_job(jid)
            self.assertFalse(st.get("pause_requested"))
            t.join(timeout=5)
            self.assertFalse(t.is_alive(), "暂停后 worker 未及时退出")
            self.assertEqual(job["status"], "paused")
            self.assertIsNone(job.get("error"))
            self.assertTrue(part.exists(), "暂停后 .part 被误删")
            st2 = server.resume_job(jid)
            self.assertEqual(st2["status"], "queued")
            self.assertIsNone(st2["error"])
            self.assertIn(jid, server._payloads)
        finally:
            SlowRangeHandler.stop_event.set()
            srv.shutdown()
            srv.server_close()
            server._cancel_events.pop(jid, None)

    def test_restart_restores_paused_payload_and_keeps_part(self):
        jobs_file = self.tmp / "jobs.json"
        temp_root = self.tmp / "temp"
        keep_dir = temp_root / "jidpaused01"
        orphan_dir = temp_root / "jidorphan99"
        keep_dir.mkdir(parents=True)
        orphan_dir.mkdir(parents=True)
        (keep_dir / "movie.mp4.part").write_bytes(b"x" * 1024)
        payload = {"url": "https://example.com/v", "engine": "ytdlp", "title": "t",
                   "opt": {"id": "v0", "kind": "video", "label": "1080P"}}
        jobs_file.write_text(json.dumps([
            {"id": "jidpaused01", "status": "running", "payload": payload, "title": "t"},
            {"id": "jidqueued02", "status": "queued", "payload": payload, "title": "t2"},
            {"id": "jiddone0003", "status": "done", "title": "done"},
        ]), encoding="utf-8")
        with mock.patch.object(server, "JOBS_FILE", jobs_file), \
                mock.patch.object(server, "TEMP_DIR", temp_root), \
                mock.patch.object(server, "_last_save", 0):
            server.load_jobs()
            server.cleanup_orphan_temps()
        by_id = {j["id"]: j for j in server._jobs}
        self.assertEqual(by_id["jidpaused01"]["status"], "paused")
        self.assertEqual(by_id["jidqueued02"]["status"], "paused")
        self.assertEqual(by_id["jiddone0003"]["status"], "done")
        self.assertIn("jidpaused01", server._payloads)
        self.assertEqual(server._payloads["jidqueued02"]["opt"]["id"], "v0")
        self.assertTrue((keep_dir / "movie.mp4.part").exists(), "重启清理误删了暂停任务的 .part")
        self.assertFalse(orphan_dir.exists(), "无主临时目录应被清理")

    def test_stream_resumes_existing_part_from_previous_run(self):
        SlowRangeHandler.stop_event = None
        srv = ThreadingHTTPServer(("127.0.0.1", 0), SlowRangeHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        dest = self.tmp / "resume.bin"
        part = dest.with_name(dest.name + ".part")
        half = 300 * 1024
        part.write_bytes(DATAS[:half])
        jid = "resumejob01"
        server._jobs.append({"id": jid, "status": "running", "progress": 0})
        try:
            size = server._stream_to_file(
                f"http://127.0.0.1:{srv.server_address[1]}/file", dest, jid, threading.Event(),
                headers={}, pct_from=0, pct_to=100,
            )
            self.assertEqual(size, len(DATAS))
            self.assertEqual(dest.read_bytes(), DATAS)
            self.assertFalse(part.exists())
        finally:
            srv.shutdown()
            srv.server_close()
            server._jobs[:] = [j for j in server._jobs if j.get("id") != jid]


class BatchAsyncTests(unittest.TestCase):
    def test_async_batch_progress_and_ordering(self):
        seen = []

        def fake_parse(url, force_refresh=False):
            time.sleep(0.05)
            seen.append(url)
            return {"sid": "sid_" + url[-1], "kind": "media",
                    "info": {"title": "v" + url[-1], "extractor": "test"},
                    "options": [{"id": "v0", "kind": "video", "label": "1080P", "recommended": True}],
                    "has_thumb": False}

        raw = "\n".join(f"https://example.com/v{i}" for i in range(3))
        with mock.patch.object(server, "parse_any", side_effect=fake_parse):
            res = server.start_batch_parse(raw)
            bid = res["batch_id"]
            deadline = time.time() + 5
            st = None
            while time.time() < deadline:
                st = server.get_batch_state(bid)
                if st["status"] != "running":
                    break
                time.sleep(0.03)
        self.assertEqual(st["status"], "done")
        self.assertEqual(st["total"], 3)
        self.assertEqual(st["done_links"], 3)
        self.assertEqual([it["source_url"][-1] for it in st["items"]], ["0", "1", "2"])

    def test_async_batch_cancel(self):
        def slow_parse(url, force_refresh=False):
            time.sleep(2.0)
            return {"sid": "sid", "kind": "media", "info": {"title": "x"},
                    "options": [], "has_thumb": False}

        with mock.patch.object(server, "parse_any", side_effect=slow_parse):
            bid = server.start_batch_parse("https://example.com/a\nhttps://example.com/b")["batch_id"]
            server.cancel_batch_parse(bid)
            deadline = time.time() + 4
            st = None
            while time.time() < deadline:
                st = server.get_batch_state(bid)
                if st["status"] != "running":
                    break
                time.sleep(0.05)
        self.assertEqual(st["status"], "cancelled")
        self.assertIn("取消", st["error"])


class ApiTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._old_token = server.API_TOKEN
        server.API_TOKEN = "test-secret-token-123"
        cls.httpd = server.ApiServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.API_TOKEN = cls._old_token

    def _req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def test_health_public_but_api_requires_token(self):
        st, _ = self._req("GET", "/api/health")
        self.assertEqual(st, 200)
        st, _ = self._req("GET", "/api/settings")
        self.assertEqual(st, 401)
        st, _ = self._req("GET", "/api/settings", headers={"X-SXD-Token": server.API_TOKEN})
        self.assertEqual(st, 200)
        st, _ = self._req("GET", f"/api/logo.png?token={server.API_TOKEN}")
        self.assertEqual(st, 404)  # 不存在但说明令牌通过（不是 401）

    def test_cross_origin_post_rejected_and_same_origin_allowed(self):
        tok = server.API_TOKEN
        headers = {"X-SXD-Token": tok, "Content-Type": "application/json", "Content-Length": "2",
                   "Origin": "https://evil.example"}
        st, _ = self._req("POST", "/api/jobs/clear", body=b"{}", headers=headers)
        self.assertEqual(st, 403)
        headers["Origin"] = f"http://127.0.0.1:{self.port}"
        st, body = self._req("POST", "/api/jobs/clear", body=b"{}", headers=headers)
        self.assertEqual(st, 200, body[:200])
        self.assertTrue(json.loads(body)["ok"])


class SettingsAndMiscTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sxd_v21_set_"))
        self.old_settings = dict(server._settings)
        self.old_file = server.SETTINGS_FILE
        server.SETTINGS_FILE = self.tmp / "settings.json"

    def tearDown(self):
        server._settings.clear()
        server._settings.update(self.old_settings)
        server.SETTINGS_FILE = self.old_file
        server._apply_proxy(server._settings.get("proxy", ""))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_settings_new_fields_validate_and_persist(self):
        d = self.tmp / "dl"
        res = server.update_settings({
            "download_dir": str(d), "concurrency": 2, "cookies_file": "",
            "batch_links": 6, "batch_items": 15, "playlist_jobs": 12,
            "speed_limit_kb": 512, "proxy": "", "notify_on_done": False,
            "clipboard_watch": True, "minimize_to_tray": True,
        })
        self.assertEqual(res["batch_links"], 6)
        self.assertEqual(res["speed_limit_kb"], 512)
        self.assertFalse(res["notify_on_done"])
        self.assertTrue(res["clipboard_watch"])
        self.assertTrue((self.tmp / "settings.json").exists())
        with self.assertRaises(server.UserError):
            server.update_settings({"batch_links": 0})
        with self.assertRaises(server.UserError):
            server.update_settings({"proxy": "bad proxy"})

    def test_read_app_logs_tail(self):
        log_dir = self.tmp / "logs"
        log_dir.mkdir()
        with open(log_dir / "app.log", "w", encoding="utf-8") as f:
            for i in range(400):
                f.write(f"line-{i}\n")
        with mock.patch.object(server, "DATA_DIR", self.tmp):
            res = server.read_app_logs(max_lines=50)
        self.assertTrue(res["exists"])
        self.assertEqual(len(res["text"].splitlines()), 50)
        self.assertIn("line-399", res["text"])


class BiliLoginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sxd_v21_bili_"))
        self.old_data = server.DATA_DIR
        self.old_cookie = server.BILI_COOKIE_FILE
        self.old_account = server.BILI_ACCOUNT_FILE
        server.DATA_DIR = self.tmp
        server.BILI_COOKIE_FILE = self.tmp / "bilibili_cookies.txt"
        server.BILI_ACCOUNT_FILE = self.tmp / "bilibili_account.json"
        server._bili_status_cache.update({"t": 0.0, "data": None})
        server._bili_qr_sessions.clear()

    def tearDown(self):
        server.DATA_DIR = self.old_data
        server.BILI_COOKIE_FILE = self.old_cookie
        server.BILI_ACCOUNT_FILE = self.old_account
        server._bili_status_cache.update({"t": 0.0, "data": None})
        server._bili_qr_sessions.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_qr_start_and_poll_success_saves_cookie_and_status(self):
        gen = {"code": 0, "data": {"url": "https://example.com/qr", "qrcode_key": "KEY123"}}
        poll = {"code": 0, "data": {"code": 0, "url": "https://passport.bilibili.com/x?SESSDATA=abc%2Cdef&bili_jct=JCT&Expires=1999999999&DedeUserID=42&DedeUserID__ckMd5=MD5"}}
        nav = {"code": 0, "data": {"isLogin": True, "uname": "测试用户", "mid": 42, "vipStatus": 1}}
        with mock.patch.object(server, "_bili_json", side_effect=[gen, poll, nav]):
            start = server.bili_qr_start()
            self.assertTrue(start["qr_data_url"].startswith("data:image/png;base64,"))
            self.assertEqual(start["key"], "KEY123")
            res = server.bili_qr_poll("KEY123")
        self.assertEqual(res["status"], "confirmed")
        self.assertTrue(res["logged_in"])
        self.assertEqual(res["uname"], "测试用户")
        text = server.BILI_COOKIE_FILE.read_text(encoding="utf-8")
        self.assertIn("SESSDATA", text)
        self.assertIn("bili_jct", text)
        self.assertTrue(server.BILI_ACCOUNT_FILE.exists())
        # 状态接口缓存已更新
        st = server.bili_login_status()
        self.assertTrue(st["logged_in"])

    def test_poll_scanned_expired_and_logout(self):
        server._bili_qr_sessions["K2"] = {"url": "u", "created": time.time()}
        with mock.patch.object(server, "_bili_json", return_value={"code": 0, "data": {"code": 86090}}):
            self.assertEqual(server.bili_qr_poll("K2")["status"], "scanned")
        with mock.patch.object(server, "_bili_json", return_value={"code": 0, "data": {"code": 86038}}):
            self.assertEqual(server.bili_qr_poll("K2")["status"], "expired")
        self.assertNotIn("K2", server._bili_qr_sessions)
        server.BILI_COOKIE_FILE.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
        st = server.bili_logout()
        self.assertFalse(st["logged_in"])
        self.assertFalse(server.BILI_COOKIE_FILE.exists())


class AppUpdateAndDouyinTests(unittest.TestCase):
    def test_check_app_update_compares_version_and_finds_zip(self):
        payload = {
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/huuohuo/shanxiazai/releases/tag/v9.9.9",
            "published_at": "2026-12-31T00:00:00Z",
            "body": "notes",
            "assets": [
                {"name": "checksums.txt", "size": 10, "browser_download_url": "https://example.com/c"},
                {"name": "ShanXiaZai-9.9.9-win-x64.zip", "size": 123, "browser_download_url": "https://example.com/z",
                 "digest": "sha256:abcdef"},
            ],
        }

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(payload).encode("utf-8")

        with mock.patch.object(server.urllib.request, "urlopen", return_value=Resp()):
            res = server.check_app_update()
        self.assertTrue(res["has_update"])
        self.assertEqual(res["latest"], "9.9.9")
        self.assertEqual(res["current"], server.VERSION)
        self.assertEqual(res["asset"]["name"], "ShanXiaZai-9.9.9-win-x64.zip")
        self.assertEqual(res["asset"]["sha256"], "abcdef")

    def test_douyin_fast_detail_skips_browser(self):
        video = {"bit_rate": [{"gear_name": "normal_1080_0", "bit_rate": 2000000,
                               "play_addr": {"url_list": ["https://example.com/v.mp4"], "data_size": 1000}}]}
        with mock.patch.object(server, "fetch_douyin_detail_legacy", return_value=video) as leg, \
                mock.patch.object(server, "fetch_douyin_detail_browser", side_effect=AssertionError("不应启动 Edge")):
            server._EDGE_DETAIL_CACHE.pop("1234567890123456789", None)
            got = server.fetch_douyin_detail_best("1234567890123456789", 8.0, True)
        self.assertEqual(got, video)
        leg.assert_called_once()

    def test_douyin_failure_reason_recorded(self):
        with mock.patch.object(server, "fetch_douyin_detail_legacy", return_value=None), \
                mock.patch.object(server, "fetch_douyin_detail_browser", return_value=None):
            got = server.fetch_douyin_detail_best("9999999999999999999", 8.0, True)
        self.assertIsNone(got)
        self.assertTrue(server._DOUYIN_EDGE_LAST_ERROR)


if __name__ == "__main__":
    unittest.main(verbosity=2)