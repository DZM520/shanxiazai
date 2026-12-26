"""多链接批量解析 / 合集批量入队 / 失败重试 / 抖音回退标记的单元测试（不依赖外网）。"""
import unittest
from unittest import mock

import server


def _parsed(title, options=None, kind="media", **extra):
    out = {
        "sid": "sid_" + title,
        "kind": kind,
        "url": "https://example.com/" + title,
        "info": {"title": title, "extractor": "哔哩哔哩", "webpage_url": "https://example.com/" + title},
        "options": options or [
            {"id": "v0", "kind": "video", "label": "1080P", "recommended": True, "size": 1024},
            {"id": "a0", "kind": "audio", "label": "仅音频", "recommended": False},
        ],
        "has_thumb": False,
    }
    out.update(extra)
    return out


class ExtractUrlsTests(unittest.TestCase):
    def test_multiple_share_texts_dedupe_and_strip_punctuation(self):
        raw = (
            "复制打开抖音 https://v.douyin.com/abc123/，看看视频\n"
            "【标题】https://www.bilibili.com/video/BV1xx411c7mD。\n"
            "重复链接 https://v.douyin.com/abc123/\n"
            "没链接的一行\n"
        )
        urls = server.extract_urls(raw)
        self.assertEqual(urls, [
            "https://v.douyin.com/abc123/",
            "https://www.bilibili.com/video/BV1xx411c7mD",
        ])

    def test_no_url(self):
        self.assertEqual(server.extract_urls("纯文本没有链接"), [])


class ParseBatchTests(unittest.TestCase):
    def test_mixed_success_playlist_expand_and_failure(self):
        playlist = {
            "kind": "playlist",
            "info": {"title": "四集合集", "extractor": "哔哩哔哩"},
            "playlist": {
                "title": "四集合集",
                "entries": [
                    {"index": 1, "title": "P1 · 第一集", "url": "https://www.bilibili.com/video/BV1?p=1"},
                    {"index": 2, "title": "P2 · 第二集", "url": "https://www.bilibili.com/video/BV1?p=2"},
                ],
            },
        }

        def fake_parse(url, force_refresh=False):
            if "broken" in url:
                raise server.UserError("作品不存在或已被删除")
            if "BV1" in url and url.endswith(("BV1", "BV1?p=1", "BV1?p=2")) and "?p=" not in url:
                return playlist
            if "?p=1" in url:
                return _parsed("第一集")
            if "?p=2" in url:
                return _parsed("第二集")
            return _parsed("单条视频")

        raw = (
            "https://example.com/broken\n"
            "https://www.bilibili.com/video/BV1\n"
            "https://www.bilibili.com/video/BV2\n"
        )
        with mock.patch.object(server, "parse_any", side_effect=fake_parse):
            res = server.parse_batch(raw)
        self.assertEqual(res["total"], 4)
        self.assertFalse(res["truncated"])
        self.assertEqual([it["ok"] for it in res["items"]], [False, True, True, True])
        self.assertIn("作品不存在", res["items"][0]["error"])
        self.assertEqual(res["items"][1]["playlist_title"], "四集合集")
        self.assertEqual(res["items"][1]["playlist_index"], 1)
        self.assertEqual(res["items"][1]["entry_title"], "P1 · 第一集")
        self.assertTrue(res["items"][1]["result"]["sid"])
        self.assertEqual(res["items"][3]["result"]["info"]["title"], "单条视频")

    def test_limits_links_and_items(self):
        urls = "\n".join(f"https://example.com/v{i}" for i in range(15))
        seen = []

        def fake_parse(url, force_refresh=False):
            seen.append(url)
            return _parsed(url)

        with mock.patch.object(server, "parse_any", side_effect=fake_parse):
            res = server.parse_batch(urls)
        self.assertEqual(len(seen), server.MAX_BATCH_LINKS)
        self.assertEqual(res["total"], server.MAX_BATCH_LINKS)
        self.assertTrue(res["truncated"])

    def test_empty_input_raises(self):
        with self.assertRaises(server.UserError):
            server.parse_batch("没有链接")


class PlaylistJobsTests(unittest.TestCase):
    def test_adds_recommended_video_and_records_failures(self):
        added_calls = []

        def fake_parse(url, force_refresh=False):
            if "bad" in url:
                raise server.UserError("解析失败")
            return _parsed("视频" + url[-1], options=[
                {"id": "v0", "kind": "video", "label": "2K", "recommended": True},
                {"id": "a0", "kind": "audio", "label": "仅音频", "recommended": False},
            ])

        def fake_add(sid, oid, **kwargs):
            added_calls.append((sid, oid))
            return {"id": "job%d" % len(added_calls), "title": "视频" + sid[-1]}

        entries = [
            {"url": "https://example.com/1", "title": "一"},
            {"url": "https://example.com/bad", "title": "坏"},
            {"url": "https://example.com/1", "title": "重复"},
            {"url": "https://example.com/2", "title": "二"},
        ]
        with mock.patch.object(server, "parse_any", side_effect=fake_parse), \
                mock.patch.object(server, "add_job", side_effect=fake_add):
            res = server.add_playlist_jobs(entries)
        self.assertEqual(res["total"], 3)  # 去重后 3 个，上限内
        self.assertEqual(len(res["added"]), 2)
        self.assertEqual(len(res["failed"]), 1)
        self.assertEqual(res["failed"][0]["title"], "坏")
        # 只选视频档，不把音频档当视频
        self.assertTrue(all(oid == "v0" for _, oid in added_calls))

    def test_empty_entries_raises(self):
        with self.assertRaises(server.UserError):
            server.add_playlist_jobs([])


class RetryJobTests(unittest.TestCase):
    def test_retry_matches_same_label_then_replaces_old_job(self):
        old_job = {"id": "oldjob1", "url": "https://example.com/v", "status": "error",
                   "option": {"kind": "video", "label": "720P"}}
        server._jobs.append(old_job)
        try:
            parsed = _parsed("重试视频", options=[
                {"id": "v0", "kind": "video", "label": "1080P", "recommended": True},
                {"id": "v1", "kind": "video", "label": "720P", "recommended": False},
                {"id": "a0", "kind": "audio", "label": "仅音频", "recommended": False},
            ])
            with mock.patch.object(server, "parse_any", return_value=parsed), \
                    mock.patch.object(server, "add_job", return_value={"id": "newjob1"}) as add_mock, \
                    mock.patch.object(server, "delete_job") as del_mock:
                new_job = server.retry_job("oldjob1")
            self.assertEqual(new_job["id"], "newjob1")
            add_mock.assert_called_once_with(parsed["sid"], "v1", folder="", playlist_index=None)
            del_mock.assert_called_once_with("oldjob1")
        finally:
            if old_job in server._jobs:
                server._jobs.remove(old_job)

    def test_retry_rejects_running_job(self):
        job = {"id": "runjob1", "url": "https://example.com/v", "status": "running", "option": {}}
        server._jobs.append(job)
        try:
            with self.assertRaises(server.UserError):
                server.retry_job("runjob1")
        finally:
            server._jobs.remove(job)


if __name__ == "__main__":
    unittest.main()