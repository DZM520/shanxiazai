# -*- coding: utf-8 -*-
"""2.5.0 新增能力单元测试：批量画质预设、浏览器 Cookie、合集勾选与缓存清理。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import server


class BatchQualityTests(unittest.TestCase):
    def setUp(self):
        self._orig_settings = dict(server._settings)

    def tearDown(self):
        server._settings.clear()
        server._settings.update(self._orig_settings)

    def _opts(self):
        return [
            {"id": "v2160", "kind": "video", "label": "2160P", "height": 2160, "recommended": True},
            {"id": "v1080", "kind": "video", "label": "1080P", "height": 1080, "recommended": False},
            {"id": "v720", "kind": "video", "label": "720P", "height": 720, "recommended": False},
            {"id": "a0", "kind": "audio", "label": "MP3"},
        ]

    def test_pick_batch_video_option_presets(self):
        opts = self._opts()
        self.assertEqual(server.pick_batch_video_option(opts, "best")["id"], "v2160")
        self.assertEqual(server.pick_batch_video_option(opts, "1080")["id"], "v1080")
        self.assertEqual(server.pick_batch_video_option(opts, "720")["id"], "v720")
        # 没有低于上限的档位时不强行降级
        only_4k = [{"id": "v2160", "kind": "video", "label": "2160P", "recommended": True}]
        self.assertEqual(server.pick_batch_video_option(only_4k, "720")["id"], "v2160")
        # 无 height 字段时从 label 解析
        label_only = [{"id": "v1080", "kind": "video", "label": "1080P", "recommended": True},
                      {"id": "v720", "kind": "video", "label": "720P", "recommended": False}]
        self.assertEqual(server.pick_batch_video_option(label_only, "720")["id"], "v720")
        self.assertIsNone(server.pick_batch_video_option([{"kind": "audio", "id": "a0"}], "best"))

    def test_add_playlist_jobs_uses_batch_quality_setting(self):
        server._settings["batch_quality"] = "720"
        calls = []

        def fake_parse_any(url, force_refresh=False):
            return {"sid": "sid1", "options": self._opts()}

        def fake_add(sid, oid, folder="", playlist_index=None):
            calls.append((sid, oid, folder, playlist_index))
            return {"id": "job1", "title": "t"}

        entries = [{"url": "https://example.com/1", "title": "一", "index": 1}]
        with mock.patch.object(server, "parse_any", side_effect=fake_parse_any), \
                mock.patch.object(server, "add_job", side_effect=fake_add), \
                mock.patch.object(server, "get_download_record", return_value={}):
            res = server.add_playlist_jobs(entries)
        self.assertEqual(res["added"][0]["label"], "720P")
        self.assertEqual(calls, [("sid1", "v720", "", 1)])

    def test_settings_validation(self):
        with mock.patch.object(server, "save_settings"):
            out = server.update_settings({"cookies_from_browser": "Edge", "batch_quality": "1080"})
            self.assertEqual(out["cookies_from_browser"], "edge")
            self.assertEqual(out["batch_quality"], "1080")
            with self.assertRaises(server.UserError):
                server.update_settings({"cookies_from_browser": "opera"})
            with self.assertRaises(server.UserError):
                server.update_settings({"batch_quality": "4k"})
            out2 = server.update_settings({"cookies_from_browser": "", "batch_quality": "best"})
            self.assertEqual(out2["cookies_from_browser"], "")
            self.assertEqual(out2["batch_quality"], "best")

    def test_load_settings_ignores_invalid_new_fields(self):
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "settings.json"
            sf.write_text(json.dumps({
                "cookies_from_browser": "invalid",
                "batch_quality": "abc",
                "playlist_jobs": 15,
            }), encoding="utf-8")
            with mock.patch.object(server, "SETTINGS_FILE", sf), \
                    mock.patch.object(server, "default_download_dir", return_value=td):
                server.load_settings()
            self.assertEqual(server.get_settings()["cookies_from_browser"], "")
            self.assertEqual(server.get_settings()["batch_quality"], "best")
            self.assertEqual(server.get_settings()["playlist_jobs"], 15)


class CookieOptsTests(unittest.TestCase):
    def setUp(self):
        self._orig_settings = dict(server._settings)
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.explicit = self.root / "cookies.txt"
        self.explicit.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
        self.bili = self.root / "bili_cookies.txt"
        self.bili.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
        server._settings.update({"cookies_file": "", "cookies_from_browser": "", "proxy": ""})

    def tearDown(self):
        server._settings.clear()
        server._settings.update(self._orig_settings)
        self._tmp.cleanup()

    def test_cookie_precedence(self):
        with mock.patch.object(server, "BILI_COOKIE_FILE", self.bili):
            server._settings.update({"cookies_file": str(self.explicit), "cookies_from_browser": "edge"})
            opts = server._base_ytdlp_opts()
            self.assertEqual(opts.get("cookiefile"), str(self.explicit))
            self.assertNotIn("cookiesfrombrowser", opts)

            server._settings["cookies_file"] = ""
            opts = server._base_ytdlp_opts()
            self.assertEqual(opts.get("cookiesfrombrowser"), ("edge", None, None, None))
            self.assertNotIn("cookiefile", opts)

            server._settings["cookies_from_browser"] = "chrome"
            opts = server._base_ytdlp_opts()
            self.assertEqual(opts.get("cookiesfrombrowser"), ("chrome", None, None, None))

            server._settings["cookies_from_browser"] = ""
            opts = server._base_ytdlp_opts()
            self.assertEqual(opts.get("cookiefile"), str(self.bili))
            self.assertNotIn("cookiesfrombrowser", opts)


class StorageCleanupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.temp_dir = self.root / "temp"
        self.thumb_dir = self.root / "thumbs"
        self.update_dir = self.root / "updates"
        for d in (self.temp_dir, self.thumb_dir, self.update_dir):
            d.mkdir(parents=True)
        self._orig = {
            "TEMP_DIR": server.TEMP_DIR,
            "THUMB_DIR": server.THUMB_DIR,
            "UPDATE_DIR": server.UPDATE_DIR,
            "DATA_DIR": server.DATA_DIR,
            "_jobs": list(server._jobs),
            "_update_task": server._update_task,
        }
        server.TEMP_DIR = self.temp_dir
        server.THUMB_DIR = self.thumb_dir
        server.UPDATE_DIR = self.update_dir
        server.DATA_DIR = self.root
        server._jobs[:] = [{"id": "jobkeep01", "status": "paused"}]
        server._update_task = {"status": "ready", "path": str(self.update_dir / "active.zip")}

    def tearDown(self):
        server.TEMP_DIR = self._orig["TEMP_DIR"]
        server.THUMB_DIR = self._orig["THUMB_DIR"]
        server.UPDATE_DIR = self._orig["UPDATE_DIR"]
        server.DATA_DIR = self._orig["DATA_DIR"]
        server._jobs[:] = self._orig["_jobs"]
        server._update_task = self._orig["_update_task"]
        self._tmp.cleanup()

    def test_storage_summary_and_safe_cleanup(self):
        (self.temp_dir / "jobkeep01").mkdir()
        (self.temp_dir / "jobkeep01" / "a.mp4.part").write_bytes(b"a" * 100)
        (self.temp_dir / "orphan99").mkdir()
        (self.temp_dir / "orphan99" / "b.part").write_bytes(b"b" * 300)
        (self.temp_dir / "loose.tmp").write_bytes(b"c" * 50)
        (self.thumb_dir / "jobkeep01.img").write_bytes(b"img" * 10)
        (self.thumb_dir / "ghost99.img").write_bytes(b"img" * 20)
        (self.update_dir / "active.zip").write_bytes(b"z" * 200)
        (self.update_dir / "active.zip.part").write_bytes(b"p" * 40)
        (self.update_dir / "old.zip").write_bytes(b"o" * 400)
        (self.update_dir / "keep.log").write_text("log", encoding="utf-8")

        before = server.storage_summary()
        self.assertEqual(before["total_files"], 9)
        res = server.cleanup_cache_safely()
        self.assertGreater(res["freed_bytes"], 0)
        self.assertFalse((self.temp_dir / "orphan99").exists())
        self.assertFalse((self.temp_dir / "loose.tmp").exists())
        self.assertTrue((self.temp_dir / "jobkeep01" / "a.mp4.part").exists())
        self.assertFalse((self.thumb_dir / "ghost99.img").exists())
        self.assertTrue((self.thumb_dir / "jobkeep01.img").exists())
        self.assertTrue((self.update_dir / "active.zip").exists())
        self.assertTrue((self.update_dir / "active.zip.part").exists())
        self.assertFalse((self.update_dir / "old.zip").exists())
        self.assertTrue((self.update_dir / "keep.log").exists())
        self.assertEqual(res["after_bytes"], server.storage_summary()["total_bytes"])


class UiV250ContractTests(unittest.TestCase):
    def test_new_ui_ids_and_playlist_checkboxes_present(self):
        html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        for anchor in (
            'id="setCookiesBrowser"', 'id="setBatchQuality"',
            'id="btnCleanStorage"', 'id="btnOpenDataDir"',
            'id="storageStatus"', 'id="btnPlSelectAll"',
        ):
            self.assertIn(anchor, html)
        self.assertIn("data-pl-check=", html)
        self.assertIn("function batchQualityLimit()", html)
        self.assertIn("/api/storage/clean", html)
        self.assertIn("cookies_from_browser", html)
        self.assertIn("batch_quality", html)


if __name__ == "__main__":
    unittest.main()