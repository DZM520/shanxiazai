# -*- coding: utf-8 -*-
"""v2.4.0 新功能回归：下载档案、文件名模板、快手解析、异步任务与应用更新。"""
import hashlib
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import server


class _IsolatedArchiveMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_archive = server.ARCHIVE_FILE
        server.ARCHIVE_FILE = Path(self._tmp.name) / "download_archive.json"
        server.reset_archive_cache()

    def tearDown(self):
        server.ARCHIVE_FILE = self._orig_archive
        server.reset_archive_cache()
        self._tmp.cleanup()


class ArchiveAndTemplateTests(_IsolatedArchiveMixin, unittest.TestCase):
    def test_archive_key_platforms(self):
        self.assertEqual(server.media_archive_key("https://www.bilibili.com/video/BV1xx411c7mD?p=2"), "bili:BV1xx411c7mD:p2")
        self.assertEqual(server.media_archive_key("https://www.douyin.com/video/7123456789012345678"), "douyin:7123456789012345678")
        self.assertEqual(server.media_archive_key("https://www.xiaohongshu.com/explore/65ab12cd34ef567890abcdef"), "xhs:65ab12cd34ef567890abcdef")
        self.assertEqual(server.media_archive_key("https://www.kuaishou.com/short-video/3xgazs48yvdbytc"), "ks:3xgazs48yvdbytc")
        self.assertEqual(server.media_archive_key("https://example.com/watch?v=abc&utm_source=x"), "url:https://example.com/watch?v=abc")

    def test_record_persist_and_clear(self):
        key = "bili:BV1xx411c7mD:p1"
        server.record_download(key, "测试视频", r"D:\下载\test.mp4", 1234, "https://www.bilibili.com/video/BV1xx411c7mD")
        self.assertTrue(server.get_download_record(key=key)["title"] == "测试视频")
        # 清空内存缓存后应从文件重新加载
        server._archive_cache_path = None
        server._archive_cache.clear()
        rec = server.get_download_record(key=key)
        self.assertEqual(rec["filename"], "test.mp4")
        self.assertEqual(rec["size"], 1234)
        self.assertEqual(server.clear_download_archive(), 1)
        self.assertEqual(server.get_download_record(key=key), {})

    def test_finish_session_and_playlist_marks(self):
        url = "https://www.bilibili.com/video/BV1xx411c7mD"
        server.record_download("bili:BV1xx411c7mD:p1", "已下载视频", "a.mp4", 10, url)
        session = {
            "engine": "direct", "source_url": url,
            "internal_options": {"v0": {"id": "v0"}},
            "data": {"kind": "media", "url": url,
                     "info": {"id": "BV1xx411c7mD", "title": "已下载视频", "extractor": "BiliBili"},
                     "options": [{"id": "v0", "kind": "video", "label": "1080P"}]},
            "thumb": None,
        }
        out = server.finish_media_session(session)
        self.assertTrue(out["downloaded"])
        self.assertEqual(out["downloaded_file"], "a.mp4")
        pl = server.decorate_playlist_result({
            "kind": "playlist", "info": {"title": "合集"},
            "playlist": {"title": "合集", "entries": [
                {"url": url, "title": "一", "index": 1},
                {"url": "https://www.bilibili.com/video/BV1yy411c7mD", "title": "二", "index": 2},
            ]},
        })
        self.assertEqual(pl["downloaded_count"], 1)
        self.assertTrue(pl["playlist"]["entries"][0]["downloaded"])
        self.assertFalse(pl["playlist"]["entries"][1]["downloaded"])

    def test_filename_template(self):
        meta = {"title": "测试标题", "author": "作者", "platform": "哔哩哔哩", "quality": "1080P", "date": "20261226", "index": "03"}
        self.assertEqual(server.render_filename_template("{title}_{quality}_{index}", meta, "fallback"), "测试标题_1080P_03")
        self.assertEqual(server.render_filename_template("", meta, "fallback"), "")
        self.assertEqual(server.render_filename_template("{unknown}", meta, "fallback"), "fallback")
        self.assertEqual(server.render_filename_template("{title}", {"title": "a/b:c"}, "fallback"), "a/b:c")


class SettingsValidationTests(unittest.TestCase):
    def test_organize_and_template_settings(self):
        with tempfile.TemporaryDirectory() as td:
            orig = dict(server._settings)
            orig_file = server.SETTINGS_FILE
            server.SETTINGS_FILE = Path(td) / "settings.json"
            try:
                with mock.patch.object(server, "_apply_proxy"):
                    res = server.update_settings({"organize_folders": False, "filename_template": "{title}_{quality}"})
                self.assertFalse(res["organize_folders"])
                self.assertEqual(res["filename_template"], "{title}_{quality}")
                with mock.patch.object(server, "_apply_proxy"):
                    with self.assertRaises(server.UserError):
                        server.update_settings({"filename_template": "x" * 121})
                    with self.assertRaises(server.UserError):
                        server.update_settings({"filename_template": "{title}\n{index}"})
            finally:
                server.SETTINGS_FILE = orig_file
                server._settings.clear()
                server._settings.update(orig)


class MoveFolderTests(unittest.TestCase):
    def test_move_creates_subfolder_and_uses_template(self):
        orig = dict(server._settings)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            temp_dir = root / "temp"
            dl_dir = root / "downloads"
            temp_dir.mkdir()
            (temp_dir / "raw name.mp4").write_bytes(b"x" * 2048)
            (temp_dir / "raw name.srt").write_text("sub", encoding="utf-8")
            try:
                server._settings["organize_folders"] = True
                server._settings["filename_template"] = "{title}_{quality}_{index}"
                payload = {"folder": "我的合集", "title": "第一集", "quality": "1080P", "index": 2, "opt": {"kind": "video"}}
                files, primary = server._move_temp_to_download("job1", temp_dir, dl_dir, "第一集", payload)
            finally:
                server._settings.clear()
                server._settings.update(orig)
            self.assertEqual(len(files), 2)
            self.assertTrue(primary["primary"] is True if "primary" in primary else primary["name"].endswith(".mp4"))
            self.assertTrue((dl_dir / "我的合集" / "第一集_1080P_02.mp4").is_file())
            self.assertTrue((dl_dir / "我的合集" / "raw name.srt").is_file())

    def test_move_flat_when_disabled(self):
        orig = dict(server._settings)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            temp_dir = root / "temp"
            dl_dir = root / "downloads"
            temp_dir.mkdir()
            (temp_dir / "a.mp4").write_bytes(b"123")
            try:
                server._settings["organize_folders"] = False
                server._settings["filename_template"] = ""
                files, _ = server._move_temp_to_download("job2", temp_dir, dl_dir, "a", {"folder": "合集A"})
            finally:
                server._settings.clear()
                server._settings.update(orig)
            self.assertEqual([f["name"] for f in files], ["a.mp4"])
            self.assertTrue((dl_dir / "a.mp4").is_file())


class KuaishouParseTests(unittest.TestCase):
    def _fixture(self):
        photo = {
            "caption": "测试 快手 作品", "userName": "作者", "duration": 15000,
            "timestamp": 1700000000000, "viewCount": 1234, "ext_params": None,
            "coverUrls": [{"url": "https://example.com/cover.jpg"}],
            "manifest": {"adaptationSet": [{"representation": [
                {"url": "https://cdn/720-low.mp4", "height": 720, "avgBitrate": 900, "videoCodec": "avc1", "fileSize": 1000},
                {"url": "https://cdn/720-high.mp4", "height": 720, "avgBitrate": 1500, "videoCodec": "avc1", "fileSize": 2000},
                {"url": "https://cdn/1080.mp4", "height": 1080, "avgBitrate": 2500, "videoCodec": "h265", "fileSize": 4000},
                {"url": "https://cdn/noh.mp4", "avgBitrate": 500},
            ]}]},
        }
        html = "window.INIT_STATE = " + json.dumps({"cache": {"x": {"photo": photo}}}) + "</script>"
        return html.encode("utf-8")

    def test_parse_kuaishou_picks_best_bitrate_and_headers(self):
        url = "https://www.kuaishou.com/short-video/3xgazs48yvdbytc"
        with mock.patch.object(server, "FFMPEG_EXE", "/fake/ffmpeg"), \
                mock.patch.object(server, "_resolve_kuaishou_url", return_value=url), \
                mock.patch.object(server, "fetch_raw", return_value=(200, {}, url, self._fixture())), \
                mock.patch.object(server, "fetch_bytes", return_value=(b"img", "image/jpeg")):
            res = server.parse_kuaishou(url)
        self.assertEqual(res["engine"], "direct")
        info = res["data"]["info"]
        self.assertEqual(info["uploader"], "作者")
        self.assertEqual(info["duration"], 15)
        self.assertRegex(info["upload_date"], r"^\d{4}-\d{2}-\d{2}$")
        vids = [o for o in res["data"]["options"] if o["kind"] == "video"]
        self.assertEqual(len(vids), 3)
        self.assertEqual(vids[0]["label"], "1080P")
        self.assertTrue(vids[0]["recommended"])
        self.assertIn("2500 kbps", vids[0]["note"])
        self.assertIn("H.265", vids[0]["note"])
        self.assertEqual(vids[1]["label"], "720P")
        self.assertEqual(res["internal_options"][vids[1]["id"]]["direct_url"], "https://cdn/720-high.mp4")
        headers = res["internal_options"][vids[0]["id"]]["http_headers"]
        self.assertIn("Referer", headers)
        self.assertIn("m.gifshow.com", headers["Referer"])
        kinds = [o["kind"] for o in res["data"]["options"]]
        self.assertIn("audio", kinds)
        self.assertIn("cover", kinds)
        self.assertEqual(res["thumb"], (b"img", "image/jpeg"))

    def test_parse_kuaishou_rejects_unknown_link(self):
        with mock.patch.object(server, "_resolve_kuaishou_url", return_value="https://www.kuaishou.com/"):
            with self.assertRaises(server.UserError):
                server.parse_kuaishou("https://www.kuaishou.com/")


class AsyncTaskTests(_IsolatedArchiveMixin, unittest.TestCase):
    def _wait(self, getter, tid, timeout=4.0):
        end = time.time() + timeout
        while time.time() < end:
            task = getter(tid)
            if task.get("status") != "running":
                return task
            time.sleep(0.02)
        self.fail("异步任务超时未完成")

    def test_homepage_async_progress_and_done(self):
        hp = {"platform": "douyin", "label": "抖音", "experimental": True, "limit": 30}

        def fake_parse(url, hp, progress_cb=None, cancel_event=None):
            if progress_cb:
                progress_cb({"found": 2, "limit": 30, "message": "正在识别作品…"})
            return {"kind": "playlist", "info": {"title": "某主页", "extractor": "douyin"},
                    "playlist": {"title": "某主页", "entries": [
                        {"url": "https://www.douyin.com/video/1", "title": "a", "index": 1},
                        {"url": "https://www.douyin.com/video/2", "title": "b", "index": 2},
                    ]}}

        with mock.patch.object(server.homepages, "detect_homepage", return_value=hp), \
                mock.patch.object(server, "parse_homepage", side_effect=fake_parse), \
                mock.patch.object(server, "get_download_record", return_value={}):
            task = server.start_homepage_parse("https://www.douyin.com/user/abc")
            self.assertIn(task["status"], ("running", "done"))
            done = self._wait(server.get_homepage_task, task["id"])
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["found"], 2)
        self.assertEqual(done["result"]["downloaded_count"], 0)

    def test_homepage_cancel(self):
        hp = {"platform": "xiaohongshu", "label": "小红书", "experimental": True, "limit": 30}
        started = threading.Event()

        def fake_parse(url, hp, progress_cb=None, cancel_event=None):
            started.set()
            cancel_event.wait(3)
            raise server.HomepageCancelled()

        with mock.patch.object(server.homepages, "detect_homepage", return_value=hp), \
                mock.patch.object(server, "parse_homepage", side_effect=fake_parse):
            task = server.start_homepage_parse("https://www.xiaohongshu.com/user/profile/abc")
            self.assertTrue(started.wait(2))
            server.cancel_homepage_task(task["id"])
            done = self._wait(server.get_homepage_task, task["id"])
        self.assertEqual(done["status"], "cancelled")

    def test_playlist_jobs_async_skip_fail_retry_data(self):
        calls = []

        def fake_parse_any(url, force_refresh=False):
            if "bad" in url:
                raise server.UserError("解析失败")
            return {"sid": "sid-" + url[-1],
                    "options": [{"id": "v0", "kind": "video", "label": "1080P", "recommended": True},
                                {"id": "a0", "kind": "audio", "label": "仅音频", "recommended": False}]}

        def fake_add(sid, oid, folder="", playlist_index=None):
            calls.append((sid, oid, folder, playlist_index))
            return {"id": "job%d" % len(calls), "title": "视频"}

        entries = [
            {"url": "https://example.com/1", "title": "一", "index": 1},
            {"url": "https://example.com/bad", "title": "坏", "index": 2},
            {"url": "https://example.com/skip", "title": "已下载", "index": 3},
            {"url": "https://example.com/1", "title": "重复", "index": 4},
        ]
        with mock.patch.object(server, "parse_any", side_effect=fake_parse_any), \
                mock.patch.object(server, "add_job", side_effect=fake_add), \
                mock.patch.object(server, "get_download_record", side_effect=lambda key="", info=None: {"title": "old"} if "skip" in str(key) else {}):
            task = server.start_playlist_jobs(entries, folder="合集A", skip_downloaded=True)
            done = self._wait(server.get_playlist_task, task["id"])
        self.assertEqual(done["status"], "done")
        self.assertEqual(len(done["added"]), 1)
        self.assertEqual(len(done["failed"]), 1)
        self.assertEqual(len(done["skipped"]), 1)
        self.assertEqual(done["total"], 3)
        self.assertEqual(calls, [("sid-1", "v0", "合集A", 1)])

    def test_archive_clear_endpoint_function(self):
        server.record_download("ks:abc12345", "t", "f.mp4", 1, "")
        self.assertEqual(server.clear_download_archive(), 1)
        self.assertEqual(server.get_download_record(key="ks:abc12345"), {})


class AppUpdateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_update_dir = server.UPDATE_DIR
        self._orig_task = server._update_task
        self._orig_event = server._update_event
        server.UPDATE_DIR = Path(self._tmp.name) / "updates"
        server._update_task = None
        server._update_event = None

    def tearDown(self):
        server.UPDATE_DIR = self._orig_update_dir
        server._update_task = self._orig_task
        server._update_event = self._orig_event
        self._tmp.cleanup()

    def _info(self, payload, sha=None):
        return {
            "has_update": True, "latest": "9.9.9",
            "asset": {
                "name": "ShanXiaZai-9.9.9-win-x64.zip", "size": len(payload),
                "download_url": "https://github.com/huuohuo/shanxiazai/releases/download/v9.9.9/ShanXiaZai-9.9.9-win-x64.zip",
                "sha256": sha if sha is not None else hashlib.sha256(payload).hexdigest(),
            },
        }

    def _fake_response(self, payload):
        class Resp:
            headers = {"Content-Length": str(len(payload))}
            def __init__(self):
                self.buf = payload
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def read(self, n=-1):
                if not self.buf:
                    return b""
                chunk = self.buf[:n] if n and n > 0 else self.buf
                self.buf = self.buf[len(chunk):]
                return chunk
        return Resp()

    def _wait_update(self):
        end = time.time() + 4
        while time.time() < end:
            task = server._public_update_task()
            if task.get("status") not in ("downloading", "verifying", None, "idle"):
                return task
            time.sleep(0.02)
        self.fail("更新任务超时")

    def test_download_verify_success(self):
        payload = b"fake zip data " * 1000
        with mock.patch.object(server, "check_app_update", return_value=self._info(payload)), \
                mock.patch.object(server.urllib.request, "urlopen", return_value=self._fake_response(payload)):
            server.start_app_update_download()
            task = self._wait_update()
        self.assertEqual(task["status"], "ready")
        self.assertEqual(task["percent"], 100.0)
        zip_path = Path(task["path"])
        self.assertTrue(zip_path.is_file())
        self.assertEqual(hashlib.sha256(zip_path.read_bytes()).hexdigest(), hashlib.sha256(payload).hexdigest())

    def test_download_sha_mismatch_deletes_file(self):
        payload = b"fake zip data " * 500
        with mock.patch.object(server, "check_app_update", return_value=self._info(payload, sha="0" * 64)), \
                mock.patch.object(server.urllib.request, "urlopen", return_value=self._fake_response(payload)):
            server.start_app_update_download()
            task = self._wait_update()
        self.assertEqual(task["status"], "error")
        self.assertIn("SHA256", task["error"])
        self.assertFalse(Path(task["path"]).exists())

    def test_rejects_bad_url_and_missing_sha(self):
        payload = b"x"
        bad_url = self._info(payload)
        bad_url["asset"]["download_url"] = "https://evil.example.com/a.zip"
        with mock.patch.object(server, "check_app_update", return_value=bad_url):
            with self.assertRaises(server.UserError):
                server.start_app_update_download()
        no_sha = self._info(payload, sha="")
        with mock.patch.object(server, "check_app_update", return_value=no_sha):
            with self.assertRaises(server.UserError):
                server.start_app_update_download()

    def test_build_update_script(self):
        script = server.build_update_apply_script(4321, Path(r"C:\tmp\更新.zip"), Path(r"C:\Apps\闪下载"), Path(r"C:\tmp\update.log"))
        self.assertIn("$pid0 = 4321", script)
        self.assertIn("Expand-Archive", script)
        self.assertIn("robocopy", script)
        self.assertIn("闪下载.exe", script)
        self.assertIn("Start-Process", script)
        self.assertIn("更新.zip", script)

    def test_apply_requires_ready_and_launches_script(self):
        with mock.patch.object(server, "FROZEN", False):
            with self.assertRaises(server.UserError):
                server.apply_app_update()
        payload = b"zip"
        zip_path = Path(self._tmp.name) / "ready.zip"
        zip_path.write_bytes(payload)
        sha = hashlib.sha256(payload).hexdigest()
        server._update_task = {"status": "ready", "version": "9.9.9", "path": str(zip_path), "sha256": sha}
        with mock.patch.object(server, "FROZEN", True), \
                mock.patch.object(server, "active_job_counts", return_value=(0, 0)), \
                mock.patch.object(server.subprocess, "Popen") as popen_mock:
            res = server.apply_app_update()
        self.assertTrue(res["restarting"])
        script_path = Path(res["script"])
        self.assertTrue(script_path.is_file())
        self.assertTrue(script_path.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertTrue(popen_mock.called)
        args = popen_mock.call_args[0][0]
        self.assertIn(str(script_path), args)


if __name__ == "__main__":
    unittest.main()