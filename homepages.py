# -*- coding: utf-8 -*-
"""主页 / 频道 / 播放列表批量解析的公共逻辑。

- 识别可批量解析的主页链接（B 站 UP 主/合集、小红书、抖音、yt-dlp 原生频道/列表）。
- 从无头浏览器抓回的链接与页面文本中整理作品列表。
- 生成与现有「合集」卡片兼容的 playlist 结果结构。

注意：小红书 / 抖音主页抓取依赖登录态与平台风控，属于实验性能力；
这里只做链接归一化与结果整理，不包含任何绕过验证码或风控的逻辑。
"""
from __future__ import annotations

import html as html_lib
import re
import urllib.parse
import urllib.request

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

SHORT_HOSTS = {"xhslink.com", "v.douyin.com", "v.kuaishou.com"}

PLATFORM_LABELS = {
    "bilibili": "哔哩哔哩 UP 主",
    "douyin": "抖音主页",
    "xiaohongshu": "小红书主页",
    "kuaishou": "快手主页",
    "ytdlp": "频道 / 播放列表",
}

_BILI_SPACE_RE = re.compile(r"^/(\d+)(?:/upload)?/video/?$")
_BILI_SPACE_ROOT_RE = re.compile(r"^/(\d+)/?$")
_BILI_LIST_RE = re.compile(
    r"^/(?:\d+/(?:lists|channel/(?:collectiondetail|seriesdetail)|favlist)|list/|medialist/)", re.I
)
_DOUYIN_PROFILE_RE = re.compile(r"^/(?:share/)?user/([A-Za-z0-9_-]{6,})/?$")
_XHS_PROFILE_RE = re.compile(r"^/user/profile/([0-9a-zA-Z]{6,})/?$")
_KUAISHOU_PROFILE_RE = re.compile(r"^/profile/([A-Za-z0-9_-]{6,})/?$")
_XHS_NOTE_RE = re.compile(r"/(?:explore|discovery/item)/([0-9a-fA-F]{8,})")
_DOUYIN_ITEM_RE = re.compile(r"/(?:video|note|slides)/(\d{15,25})")


def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url or "").hostname or "").lower()
    except Exception:
        return ""


def normalize_homepage_url(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        return u
    p = urllib.parse.urlparse(u)
    host = (p.hostname or "").lower()
    if host.endswith("iesdouyin.com") or host.endswith("douyin.com"):
        m = _DOUYIN_PROFILE_RE.match(p.path or "")
        if m and not host.startswith("www.douyin.com"):
            return f"https://www.douyin.com/user/{m.group(1)}"
    return u


def is_profile_short_url(url: str) -> bool:
    return host_of(url) in SHORT_HOSTS


def resolve_short_url(url: str, timeout: float = 6.0) -> str:
    """解析小红书 / 抖音 / 快手分享短链；失败时返回原链接。"""
    if not is_profile_short_url(url):
        return url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": DESKTOP_UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.geturl() or url
    except Exception:
        return url


def detect_homepage(url: str):
    """判断链接是否属于主页 / 频道 / 播放列表；是则返回描述 dict，否则 None。"""
    u = normalize_homepage_url(url)
    p = urllib.parse.urlparse(u)
    host = (p.hostname or "").lower()
    path = p.path or "/"
    q = urllib.parse.parse_qs(p.query or "")

    # B 站：UP 主投稿页、合集 / 系列 / 收藏夹
    if host == "space.bilibili.com":
        if _BILI_SPACE_RE.match(path) or _BILI_SPACE_ROOT_RE.match(path):
            return {
                "platform": "bilibili",
                "type": "space",
                "url": u,
                "label": PLATFORM_LABELS["bilibili"],
                "experimental": False,
            }
        if _BILI_LIST_RE.match(path):
            return {
                "platform": "bilibili",
                "type": "list",
                "url": u,
                "label": "哔哩哔哩合集",
                "experimental": False,
            }
        return None
    if host in ("www.bilibili.com", "bilibili.com", "m.bilibili.com"):
        if path.startswith("/list/") or path.startswith("/medialist/"):
            return {
                "platform": "bilibili",
                "type": "list",
                "url": u,
                "label": "哔哩哔哩合集",
                "experimental": False,
            }
        return None

    # 抖音：用户主页（www.douyin.com/user/<sec_uid> 等）
    if host == "douyin.com" or host.endswith(".douyin.com") or host.endswith(".iesdouyin.com"):
        if _DOUYIN_PROFILE_RE.match(path):
            m = _DOUYIN_PROFILE_RE.match(path)
            return {
                "platform": "douyin",
                "type": "profile",
                "url": f"https://www.douyin.com/user/{m.group(1)}",
                "label": PLATFORM_LABELS["douyin"],
                "experimental": True,
            }
        return None

    # 小红书：用户主页
    if host == "xiaohongshu.com" or host.endswith(".xiaohongshu.com"):
        m = _XHS_PROFILE_RE.match(path)
        if m:
            return {
                "platform": "xiaohongshu",
                "type": "profile",
                "url": u,
                "label": PLATFORM_LABELS["xiaohongshu"],
                "experimental": True,
            }
        return None

    # 快手：识别主页面，但当前解析引擎没有可用下载器，返回明确提示
    if host.endswith(".kuaishou.com"):
        if _KUAISHOU_PROFILE_RE.match(path):
            return {
                "platform": "kuaishou",
                "type": "profile",
                "url": u,
                "label": PLATFORM_LABELS["kuaishou"],
                "experimental": True,
            }
        return None

    # yt-dlp 原生支持的频道 / 播放列表
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        if path.startswith("/playlist") or (
            path in ("/watch", "/watch/") and q.get("list")
        ):
            return {
                "platform": "ytdlp",
                "type": "playlist",
                "url": u,
                "label": "YouTube 播放列表",
                "experimental": False,
            }
        if (
            path.startswith(("/channel/", "/c/", "/user/"))
            or re.match(r"^/@[^/]+(?:/(?:videos|streams|shorts|playlists))?/?$", path)
        ):
            return {
                "platform": "ytdlp",
                "type": "channel",
                "url": u,
                "label": "YouTube 频道",
                "experimental": False,
            }
        return None
    if host in ("weibo.com", "www.weibo.com", "m.weibo.cn") and re.match(
        r"^/(?:u/\d+|\d+)/?$", path
    ):
        return {
            "platform": "ytdlp",
            "type": "channel",
            "url": u,
            "label": "微博用户",
            "experimental": False,
        }

    # 其它站点：只识别常见的频道 / 播放列表路径，单条视频链接不在这里处理
    if re.search(r"^/(?:playlist|channel/|c/|user/|videos/?$|collections?/|series/|sets/|list/|medialist/)", path, re.I):
        return {
            "platform": "ytdlp",
            "type": "list",
            "url": u,
            "label": PLATFORM_LABELS["ytdlp"],
            "experimental": False,
        }
    return None


def _clean_title(text, fallback: str) -> str:
    t = html_lib.unescape(str(text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return fallback
    # 常见卡片统计信息不作为标题
    if re.fullmatch(r"[\d.,万wW+\s]*(?:赞|喜欢|收藏|评论|播放|浏览|次播放|粉丝)?", t):
        return fallback
    return t[:120]


def _norm_href(href: str, base: str) -> str:
    h = html_lib.unescape(str(href or "")).strip()
    if not h:
        return ""
    if h.startswith("//"):
        return "https:" + h
    if h.startswith("/"):
        return base.rstrip("/") + h
    if h.startswith("http://") or h.startswith("https://"):
        return h
    return ""


def _xhs_note_url(href: str, base: str):
    full = _norm_href(href, base)
    if not full:
        return ""
    p = urllib.parse.urlparse(full)
    m = _XHS_NOTE_RE.search(p.path or "")
    if not m:
        return ""
    nid = m.group(1).lower()
    qs = urllib.parse.parse_qs(p.query or "")
    keep = []
    for k in ("xsec_token", "xsec_source"):
        v = (qs.get(k) or [""])[0]
        if v:
            keep.append((k, v))
    url = f"https://www.xiaohongshu.com/explore/{nid}"
    if keep:
        url += "?" + urllib.parse.urlencode(keep)
    return url


def _douyin_item_url(href: str, base: str):
    full = _norm_href(href, base)
    if not full:
        return ""
    p = urllib.parse.urlparse(full)
    m = _DOUYIN_ITEM_RE.search(p.path or "")
    if not m:
        return ""
    return f"https://www.douyin.com/video/{m.group(1)}"


def extract_profile_entries(platform: str, anchors, limit: int, page_text: str = "") -> list:
    """把浏览器抓回的锚点（href/title）整理成去重后的作品条目列表。"""
    limit = max(1, min(100, int(limit or 30)))
    entries = []
    seen = set()
    if platform == "xiaohongshu":
        base = "https://www.xiaohongshu.com"
        for a in anchors or []:
            if not isinstance(a, dict):
                continue
            url = _xhs_note_url(a.get("href") or "", base)
            if not url:
                continue
            m = _XHS_NOTE_RE.search(urllib.parse.urlparse(url).path or "")
            nid = m.group(1).lower() if m else url
            if nid in seen:
                continue
            seen.add(nid)
            idx = len(entries) + 1
            title = _clean_title(a.get("title"), f"小红书笔记 {idx}")
            entries.append({"index": idx, "title": title, "duration": None, "url": url})
            if len(entries) >= limit:
                break
        return entries

    if platform == "douyin":
        base = "https://www.douyin.com"
        for a in anchors or []:
            if not isinstance(a, dict):
                continue
            url = _douyin_item_url(a.get("href") or "", base)
            if not url:
                continue
            m = _DOUYIN_ITEM_RE.search(urllib.parse.urlparse(url).path or "")
            aid = m.group(1) if m else url
            if aid in seen:
                continue
            seen.add(aid)
            idx = len(entries) + 1
            title = _clean_title(a.get("title"), f"作品 {idx}")
            entries.append({"index": idx, "title": title, "duration": None, "url": url})
            if len(entries) >= limit:
                break
        return entries

    return entries


def make_playlist_result(
    platform: str,
    label: str,
    title: str,
    entries: list,
    source_url: str,
    limit: int,
    experimental: bool = False,
    notice: str = "",
) -> dict:
    """生成与现有合集卡片兼容的 playlist 结果。"""
    entries = list(entries or [])
    return {
        "kind": "playlist",
        "url": source_url,
        "homepage": {
            "platform": platform,
            "label": label,
            "experimental": bool(experimental),
            "limit": int(limit),
            "count": len(entries),
            "notice": notice or "",
        },
        "info": {
            "title": title or label,
            "uploader": "",
            "extractor": label,
            "webpage_url": source_url,
            "thumbnail": "",
        },
        "playlist": {
            "title": title or label,
            "count": len(entries),
            "entries": entries,
        },
    }