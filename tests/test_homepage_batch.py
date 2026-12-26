# -*- coding: utf-8 -*-
"""主页 / 频道 / 播放列表批量解析测试。

覆盖：
- 主页链接识别与短链跳转路由（不依赖外网）
- 小红书 / 抖音锚点整理与去重
- 小红书 / 抖音无头 Edge 抓取（本机合成页面，需要 Windows + Edge + websocket-client）
- yt-dlp 原生列表解析参数、条目整理与 B 站风控错误提示
- 快手等暂不支持平台的明确提示
"""
import json
import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import homepages
import server


class DetectHomepageTests(unittest.TestCase):
    def test_bilibili_space_and_list(self):
        hp = homepages.detect_homepage("https://space.bilibili.com/3985676/video")
        self.assertEqual(hp["platform"], "bilibili")
        self.assertEqual(hp["type"], "space")
        self.assertFalse(hp["experimental"])
        self.assertEqual(homepages.detect_homepage("https://space.bilibili.com/3985676")["type"], "space")
        # 单视频链接不识别为主页
        self.assertIsNone(homepages.detect_homepage("https://www.bilibili.com/video/BV1xx411c7fZ"))
        # 合集 / 系列 / 收藏夹
        for u in (
            "https://space.bilibili.com/123/lists/456?type=season",
            "https://space.bilibili.com/123/channel/collectiondetail?sid=1",
            "https://space.bilibili.com/123/favlist?fid=2",
        ):
            self.assertEqual(homepages.detect_homepage(u)["platform"], "bilibili", u)

    def test_douyin_xiaohongshu_kuaishou_profiles(self):
        dy = homepages.detect_homepage("https://www.douyin.com/user/MS4wLjABAAAA_test123")
        self.assertEqual((dy["platform"], dy["experimental"], dy["url"]),
                         ("douyin", True, "https://www.douyin.com/user/MS4wLjABAAAA_test123"))
        # 分享页统一成 www.douyin.com/user/<sec_uid>
        dy2 = homepages.detect_homepage("https://www.iesdouyin.com/share/user/MS4wLjABAAAA_test123")
        self.assertEqual(dy2["url"], "https://www.douyin.com/user/MS4wLjABAAAA_test123")
        self.assertIsNone(homepages.detect_homepage("https://www.douyin.com/video/7123456789012345678"))

        xhs = homepages.detect_homepage("https://www.xiaohongshu.com/user/profile/abc123456789")
        self.assertEqual((xhs["platform"], xhs["experimental"]), ("xiaohongshu", True))
        self.assertIsNone(homepages.detect_homepage("https://www.xiaohongshu.com/explore/abcdef1234567890abcdef12"))

        ks = homepages.detect_homepage("https://www.kuaishou.com/profile/3xabc123456")
        self.assertEqual(ks["platform"], "kuaishou")
        with self.assertRaises(server.UserError) as ctx:
            server.parse_homepage("https://www.kuaishou.com/profile/3xabc123456", ks)
        self.assertIn("快手主页批量暂不支持", str(ctx.exception))

    def test_youtube_and_generic_lists(self):
        self.assertEqual(homepages.detect_homepage("https://www.youtube.com/@foo/videos")["platform"], "ytdlp")
        self.assertEqual(homepages.detect_homepage("https://www.youtube.com/playlist?list=PL123")["type"], "playlist")
        self.assertEqual(homepages.detect_homepage("https://www.youtube.com/watch?v=abc&list=PL123")["type"], "playlist")
        self.assertIsNone(homepages.detect_homepage("https://www.youtube.com/watch?v=abc"))
        self.assertEqual(homepages.detect_homepage("https://weibo.com/u/123456")["platform"], "ytdlp")


class ExtractProfileEntriesTests(unittest.TestCase):
    def test_xiaohongshu_normalizes_keeps_token_and_dedupes(self):
        anchors = [
            {"href": "https://www.xiaohongshu.com/explore/abcdef1234567890abcdef12?xsec_token=TOK&xsec_source=pc_user&utm=1",
             "title": "笔记标题一"},
            {"href": "/explore/abcdef1234567890abcdef12?xsec_token=TOK2", "title": "重复"},
            {"href": "https://www.xiaohongshu.com/discovery/item/1234567890abcdef12345678", "title": ""},
            {"href": "https://www.xiaohongshu.com/user/profile/abc123456789", "title": "主页"},
        ]
        out = homepages.extract_profile_entries("xiaohongshu", anchors, 10)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["index"], 1)
        self.assertEqual(out[0]["title"], "笔记标题一")
        self.assertEqual(out[0]["url"],
                         "https://www.xiaohongshu.com/explore/abcdef1234567890abcdef12?xsec_token=TOK&xsec_source=pc_user")
        self.assertEqual(out[1]["title"], "小红书笔记 2")
        self.assertEqual(out[1]["url"], "https://www.xiaohongshu.com/explore/1234567890abcdef12345678")

    def test_douyin_normalizes_dedupes_and_honors_limit(self):
        anchors = [
            {"href": "https://www.douyin.com/video/7123456789012345678", "title": "作品一"},
            {"href": "//www.douyin.com/video/7123456789012345678?x=1", "title": "重复"},
            {"href": "https://www.douyin.com/note/7234567890123456789", "title": ""},
            {"href": "https://www.douyin.com/video/7334567890123456789", "title": "超过上限"},
        ]
        out = homepages.extract_profile_entries("douyin", anchors, 2)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["url"], "https://www.douyin.com/video/7123456789012345678")
        self.assertEqual(out[0]["title"], "作品一")
        self.assertEqual(out[1]["url"], "https://www.douyin.com/video/7234567890123456789")
        self.assertEqual(out[1]["title"], "作品 2")

    def test_make_playlist_result_shape(self):
        res = homepages.make_playlist_result(
            "xiaohongshu", "小红书主页", "测试博主",
            [{"index": 1, "title": "a", "url": "https://www.xiaohongshu.com/explore/abcdef1234567890abcdef12"}],
            "https://www.xiaohongshu.com/user/profile/abc123456789", 30,
            experimental=True, notice="实验性",
        )
        self.assertEqual(res["kind"], "playlist")
        self.assertEqual(res["homepage"]["platform"], "xiaohongshu")
        self.assertTrue(res["homepage"]["experimental"])
        self.assertEqual(res["homepage"]["count"], 1)
        self.assertEqual(res["info"]["title"], "测试博主")
        self.assertEqual(res["playlist"]["entries"][0]["index"], 1)


class _FakeYDL:
    calls = []
    next_result = None
    next_error = None

    def __init__(self, opts):
        self.opts = dict(opts)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=False):
        type(self).calls.append({"opts": self.opts, "url": url, "download": download})
        if type(self).next_error is not None:
            raise type(self).next_error
        return type(self).next_result


class ParseHomepageYtdlpTests(unittest.TestCase):
    def setUp(self):
        _FakeYDL.calls = []
        _FakeYDL.next_error = None
        fake_module = type("FakeYtDlp", (), {"YoutubeDL": _FakeYDL})
        self.patcher = mock.patch.object(server, "yt_dlp", fake_module)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()

    def test_flat_playlist_opts_entries_filter_and_notice(self):
        _FakeYDL.next_result = {
            "_type": "playlist",
            "title": "3985676",
            "entries": [
                {"_type": "url", "url": "https://www.bilibili.com/video/BV1aaa", "title": "第一集"},
                {"_type": "url", "url": "https://www.bilibili.com/video/BV1bbb", "title": ""},
                {"_type": "playlist", "url": "https://space.bilibili.com/2/video", "title": "嵌套合集"},
                {"_type": "url", "url": "https://space.bilibili.com/999/video", "title": "嵌套主页"},
                {"_type": "url", "url": "https://www.bilibili.com/video/BV1ccc", "title": "第三集"},
                {"_type": "url", "url": "https://www.bilibili.com/video/BV1eee", "title": "超限"},
                {"_type": "url", "url": "ftp://invalid", "title": "非 http"},
            ],
        }
        hp = {"platform": "bilibili", "label": "哔哩哔哩 UP 主"}
        res = server._parse_homepage_ytdlp("https://space.bilibili.com/3985676/video", hp, 3)
        self.assertEqual(len(_FakeYDL.calls), 1)
        opts = _FakeYDL.calls[0]["opts"]
        self.assertFalse(opts["noplaylist"])
        self.assertEqual(opts["playlistend"], 3)
        self.assertEqual(opts["extract_flat"], "in_playlist")
        self.assertEqual(res["homepage"]["platform"], "bilibili")
        self.assertFalse(res["homepage"]["experimental"])
        self.assertEqual(res["homepage"]["count"], 3)
        self.assertIn("风控", res["homepage"]["notice"])
        self.assertEqual(res["info"]["title"], "哔哩哔哩 UP 主 3985676")
        entries = res["playlist"]["entries"]
        self.assertEqual([e["url"] for e in entries], [
            "https://www.bilibili.com/video/BV1aaa",
            "https://www.bilibili.com/video/BV1bbb",
            "https://www.bilibili.com/video/BV1ccc",
        ])
        self.assertEqual(entries[1]["title"], "视频 BV1bbb")
        self.assertEqual([e["index"] for e in entries], [1, 2, 3])

    def test_bilibili_risk_control_error_maps_to_login_hint(self):
        _FakeYDL.next_error = server.DownloadError(
            "ERROR: [BiliBiliSpaceVideo] Unable to download JSON metadata: HTTP Error 412: Precondition Failed (352)"
        )
        hp = {"platform": "bilibili", "label": "哔哩哔哩 UP 主"}
        with self.assertRaises(server.UserError) as ctx:
            server._parse_homepage_ytdlp("https://space.bilibili.com/3985676/video", hp, 30)
        msg = str(ctx.exception)
        self.assertIn("B 站主页被风控拦截", msg)
        self.assertIn("扫码登录", msg)

    def test_non_playlist_result_errors(self):
        _FakeYDL.next_result = {"_type": "video", "title": "单条"}
        hp = {"platform": "ytdlp", "label": "频道 / 播放列表"}
        with self.assertRaises(server.UserError) as ctx:
            server._parse_homepage_ytdlp("https://example.com/playlist?list=1", hp, 30)
        self.assertIn("没解析到可批量下载的作品列表", str(ctx.exception))


class ParseAnyHomepageRoutingTests(unittest.TestCase):
    def test_space_url_routes_to_homepage_not_single_parse(self):
        with mock.patch.object(server, "parse_homepage", return_value={"kind": "playlist", "marker": 1}) as ph, \
                mock.patch.object(server, "parse_ytdlp", side_effect=AssertionError("不应走单条解析")):
            res = server.parse_any("https://space.bilibili.com/3985676/video")
        self.assertEqual(res, {"kind": "playlist", "marker": 1})
        self.assertEqual(ph.call_count, 1)
        url, hp = ph.call_args[0]
        self.assertEqual(url, "https://space.bilibili.com/3985676/video")
        self.assertEqual(hp["platform"], "bilibili")

    def test_short_link_resolves_then_routes_to_homepage(self):
        canonical = "https://www.xiaohongshu.com/user/profile/abc123456789"
        with mock.patch.object(homepages, "resolve_short_url", return_value=canonical) as rs, \
                mock.patch.object(server, "parse_homepage", return_value={"kind": "playlist", "marker": 2}) as ph:
            res = server.parse_any("http://xhslink.com/a/test123")
        self.assertEqual(res, {"kind": "playlist", "marker": 2})
        self.assertEqual(rs.call_count, 1)
        url, hp = ph.call_args[0]
        self.assertEqual(url, canonical)
        self.assertEqual(hp["platform"], "xiaohongshu")

    def test_open_homepage_login_rejects_unknown_platform(self):
        with self.assertRaises(server.UserError) as ctx:
            server.open_homepage_login("bilibili")
        self.assertIn("暂不支持主页抓取登录", str(ctx.exception))


_XHS_HTML = """<!doctype html><html><head><meta charset='utf-8'><title>测试博主 - 小红书</title></head><body>
<a href="/explore/abcdef1234567890abcdef12?xsec_token=TOK1&xsec_source=pc_user"><span>小红书笔记A</span></a>
<a href="/explore/abcdef1234567890abcdef13?xsec_token=TOK2&xsec_source=pc_user"><span>小红书笔记B</span></a>
<a href="/explore/abcdef1234567890abcdef12?xsec_token=dup"><span>重复</span></a>
<div style='height:1600px'></div>
</body></html>"""

_DY_HTML = """<!doctype html><html><head><meta charset='utf-8'><title>测试抖音号 - 抖音</title></head><body>
<a href="https://www.douyin.com/video/7123456789012345678"><span>抖音作品A</span></a>
<a href="//www.douyin.com/video/7123456789012345679"><span>抖音作品B</span></a>
</body></html>"""


class _SyntheticPageHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = _XHS_HTML if self.path.startswith("/xhs") else _DY_HTML
        raw = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def _browser_ready():
    if os.name != "nt" or not server._HAS_WEBSOCKET:
        return False
    return bool(server._find_edge_exe())


@unittest.skipUnless(_browser_ready(), "需要 Windows + Microsoft Edge + websocket-client")
class HomepageBrowserIntegrationTests(unittest.TestCase):
    def test_headless_edge_scrapes_xhs_and_douyin_synthetic_pages(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _SyntheticPageHandler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        tmp = Path(tempfile.mkdtemp(prefix="sxd_home_test_"))
        try:
            with mock.patch.object(server, "DATA_DIR", tmp):
                xhs = server.parse_profile_with_browser(
                    f"http://127.0.0.1:{port}/xhs/profile/abc",
                    {"platform": "xiaohongshu", "label": "小红书主页"}, 10)
                self.assertEqual(xhs["homepage"]["platform"], "xiaohongshu")
                self.assertTrue(xhs["homepage"]["experimental"])
                self.assertEqual(xhs["playlist"]["count"], 2)
                self.assertEqual(xhs["info"]["title"], "测试博主")
                self.assertEqual(xhs["playlist"]["entries"][0]["title"], "小红书笔记A")
                self.assertEqual(
                    xhs["playlist"]["entries"][0]["url"],
                    "https://www.xiaohongshu.com/explore/abcdef1234567890abcdef12?xsec_token=TOK1&xsec_source=pc_user",
                )

                dy = server.parse_profile_with_browser(
                    f"http://127.0.0.1:{port}/dy/user/abc",
                    {"platform": "douyin", "label": "抖音主页"}, 10)
                self.assertEqual(dy["homepage"]["platform"], "douyin")
                self.assertEqual(dy["playlist"]["count"], 2)
                self.assertEqual(dy["info"]["title"], "测试抖音号")
                self.assertEqual(dy["playlist"]["entries"][1]["url"],
                                 "https://www.douyin.com/video/7123456789012345679")
        finally:
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()