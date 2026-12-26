#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""闪下载 — 本地视频解析下载器

设计借鉴（仅思路，代码全部自研）：
- metube：持久化任务队列 + 可配置并发数 + 可配置保存目录
- cobalt：极简「粘贴链接 → 选择 → 下载」交互与清晰的错误提示
- Douyin_TikTok_Download_API：分享文案里提取链接、抖音无水印/图集解析思路
- BiliDown / Bili23-Downloader：B 站多 P 列表、字幕、弹幕下载
- KS-Downloader：快手作品解析、已下载档案防重复、按作者归档与自定义文件名模板
- Tartube：下载档案库；Open Video Downloader：合集独立子文件夹、清单勾选与浏览器 Cookie
- YTDLnis：批量任务进度、取消、失败项重试与缓存清理
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import hashlib
import http.client
import http.cookiejar
import importlib.util
import io
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import homepages
from version import APP_NAME, APP_REPO, VERSION

APP_DIR = Path(__file__).resolve().parent
FROZEN = bool(getattr(sys, "frozen", False))
if FROZEN:
    # PyInstaller 打包后的桌面应用：静态资源在解包目录，用户数据放到本机应用数据目录
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    STATIC_DIR = BUNDLE_DIR / "static"
    STATE_DIR = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "ShanXiaZai"
    DATA_DIR = STATE_DIR / "data"
    TEMP_DIR = STATE_DIR / "temp"
else:
    BUNDLE_DIR = APP_DIR
    STATIC_DIR = APP_DIR / "static"
    DATA_DIR = APP_DIR / "data"
    TEMP_DIR = APP_DIR / "temp"
THUMB_DIR = DATA_DIR / "jobthumbs"
SETTINGS_FILE = DATA_DIR / "settings.json"
JOBS_FILE = DATA_DIR / "jobs.json"
BILI_COOKIE_FILE = DATA_DIR / "bilibili_cookies.txt"
BILI_ACCOUNT_FILE = DATA_DIR / "bilibili_account.json"
ARCHIVE_FILE = DATA_DIR / "download_archive.json"
UPDATE_DIR = DATA_DIR / "updates"
API_TOKEN = ""  # bootstrap() 时生成；为空时不校验（仅用于单测直接构造 Handler 的场景）

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1"
)
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DOUYIN_TIERS = [("1080p", "1080P"), ("720p", "720P"), ("540p", "540P")]

URL_RE = re.compile(r"https?://[^\s\u4e00-\u9fff，。！？、；：\"'<>（）【】]+")
BILI_BV_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
BILI_AV_RE = re.compile(r"/video/av(\d+)", re.I)
DOUYIN_ID_RE = re.compile(r"/(?:video|note|slides)/(\d{15,25})")
WIN_INVALID_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')
WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "LPT1", "LPT2", "LPT3"}

# ----------------------------------------------------------------------------
# 依赖：yt-dlp / ffmpeg
# ----------------------------------------------------------------------------
YTDLP_UPDATE_ROOT = DATA_DIR / "pylibs" / "yt_dlp"
_YTDLP_OVERRIDE_DIR = None
_YTDLP_OVERRIDE_VERSION = ""


def _version_key(v) -> tuple:
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))[:6]]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    return tuple(nums)


def _find_ytdlp_override():
    """数据目录里用户点「检查更新」下载的 yt-dlp 新版本：返回 (version, 目录) 或 None。"""
    if not YTDLP_UPDATE_ROOT.is_dir():
        return None
    best = None
    try:
        for d in YTDLP_UPDATE_ROOT.iterdir():
            if not d.is_dir() or d.name.startswith("."):
                continue
            if not (d / "yt_dlp" / "__init__.py").is_file():
                continue
            key = _version_key(d.name)
            if best is None or key > best[0]:
                best = (key, d.name, d)
    except OSError:
        return None
    if not best:
        return None
    return best[1], best[2]


def _import_ytdlp_from_dir(target: Path):
    """显式从指定目录加载 yt_dlp（打包成 exe 后也能覆盖内置版本）。"""
    for k in list(sys.modules):
        if k == "yt_dlp" or k.startswith("yt_dlp."):
            sys.modules.pop(k, None)
    pkg_dir = target / "yt_dlp"
    spec = importlib.util.spec_from_file_location(
        "yt_dlp", pkg_dir / "__init__.py", submodule_search_locations=[str(pkg_dir)]
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["yt_dlp"] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_ytdlp_with_override():
    """优先用内置版本；数据目录里有更新版本时覆盖加载。"""
    global _YTDLP_OVERRIDE_DIR, _YTDLP_OVERRIDE_VERSION
    import yt_dlp as builtin_mod
    builtin_ver = getattr(getattr(builtin_mod, "version", None), "__version__", "unknown")
    found = _find_ytdlp_override()
    if found and _version_key(found[0]) > _version_key(builtin_ver):
        version, target = found
        try:
            mod = _import_ytdlp_from_dir(target)
            _YTDLP_OVERRIDE_DIR = target
            _YTDLP_OVERRIDE_VERSION = version
            return mod
        except Exception as exc:  # 更新包损坏时回退内置版本
            print(f"[yt-dlp] 加载更新包 {version} 失败，回退内置版本: {exc!r}", flush=True)
            for k in list(sys.modules):
                if k == "yt_dlp" or k.startswith("yt_dlp."):
                    sys.modules.pop(k, None)
            import yt_dlp as builtin_again
            return builtin_again
    return builtin_mod


try:
    yt_dlp = _load_ytdlp_with_override()
    from yt_dlp.utils import DownloadCancelled, DownloadError
    YTDLP_VERSION = getattr(getattr(yt_dlp, "version", None), "__version__", "unknown")
except Exception as _exc:  # pragma: no cover
    yt_dlp = None
    DownloadCancelled = Exception  # type: ignore
    DownloadError = Exception  # type: ignore
    YTDLP_VERSION = "missing"

FFMPEG_EXE = ""
if FROZEN:
    _bundled_ffmpeg = BUNDLE_DIR / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if _bundled_ffmpeg.is_file():
        FFMPEG_EXE = str(_bundled_ffmpeg)
if not FFMPEG_EXE:
    try:
        import imageio_ffmpeg
        FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        FFMPEG_EXE = shutil.which("ffmpeg") or ""


class UserError(Exception):
    """面向用户的错误（400）。"""


# ----------------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------------
def now_ts() -> float:
    return round(time.time(), 3)


def default_download_dir() -> str:
    home = Path.home()
    for name in ("Downloads", "下载"):
        p = home / name
        if p.is_dir():
            return str(p)
    return str(home)


def safe_filename(name: str, max_len: int = 80) -> str:
    name = WIN_INVALID_RE.sub(" ", str(name or "")).strip(" .")
    name = re.sub(r"\s+", " ", name)
    if not name:
        name = "video"
    if name.upper() in WIN_RESERVED:
        name = "_" + name
    name = name[:max_len].rstrip(" .")
    return name or "video"


def unique_dest(directory: Path, filename: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    filename = safe_filename(filename, max_len=140)
    dest = directory / filename
    stem, suffix = os.path.splitext(filename)
    i = 1
    while dest.exists():
        dest = directory / f"{stem} ({i}){suffix}"
        i += 1
    return dest


def atomic_write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def human_size(n) -> str:
    if not n:
        return ""
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return ""


def extract_url(text: str) -> str:
    text = (text or "").strip()
    m = URL_RE.search(text)
    if not m:
        return ""
    return m.group(0).rstrip(".,;:!?)]}'\"，。；：）》】")


def extract_urls(text: str) -> list:
    """从多行文本/分享文案中提取全部去重后的链接（保持出现顺序）。"""
    urls = []
    seen = set()
    for m in URL_RE.finditer(text or ""):
        u = m.group(0).rstrip(".,;:!?)]}'\"，。；：）》】")
        if u and u not in seen:
            seen.add(u)
            urls.append(u)
    return urls


def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def fetch_bytes(url: str, ua: str = DESKTOP_UA, referer: str = None, timeout: int = 12,
                max_bytes: int = 8 * 1024 * 1024):
    headers = {"User-Agent": ua, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        ct = (r.headers.get("Content-Type") or "application/octet-stream").split(";")[0].strip()
        data = r.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError("response too large")
        return data, ct


def fetch_text(url: str, ua: str = DESKTOP_UA, referer: str = None, timeout: int = 15):
    final_url, status, ctype, body = fetch_raw(url, ua=ua, referer=referer, timeout=timeout)
    charset = "utf-8"
    m = re.search(r"charset=([\w-]+)", ctype or "", re.I)
    if m:
        charset = m.group(1)
    try:
        text = body.decode(charset, "replace")
    except Exception:
        text = body.decode("utf-8", "replace")
    return final_url, text


def fetch_raw(url: str, ua: str = DESKTOP_UA, referer: str = None, timeout: int = 15):
    headers = {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
    }
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl(), r.status, r.headers.get("Content-Type", ""), r.read()


# ----------------------------------------------------------------------------
# 设置
# ----------------------------------------------------------------------------
_settings_lock = threading.RLock()
_settings = {
    "download_dir": default_download_dir(),
    "concurrency": 2,
    "cookies_file": "",
    "cookies_from_browser": "",
    "batch_quality": "best",
    "batch_links": 10,
    "batch_items": 24,
    "playlist_jobs": 30,
    "homepage_items": 30,
    "speed_limit_kb": 0,
    "proxy": "",
    "notify_on_done": True,
    "clipboard_watch": False,
    "minimize_to_tray": False,
    "organize_folders": True,
    "filename_template": "",
}

DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
COOKIE_BROWSERS = ("edge", "chrome", "firefox")
BATCH_QUALITY_LIMITS = {"best": 0, "1080": 1080, "720": 720}


def _apply_proxy(proxy: str) -> None:
    """全局限速/代理：把代理设置应用到 urllib 默认 opener（yt-dlp 另外单独传 proxy）。"""
    p = (proxy or "").strip()
    try:
        if p:
            handler = urllib.request.ProxyHandler({"http": p, "https": p})
            urllib.request.install_opener(urllib.request.build_opener(handler))
        else:
            urllib.request.install_opener(urllib.request.build_opener())
    except Exception:
        traceback.print_exc()


def load_settings() -> None:
    with _settings_lock:
        if SETTINGS_FILE.exists():
            try:
                raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    d = raw.get("download_dir")
                    if isinstance(d, str) and d.strip() and Path(d).expanduser().is_absolute():
                        _settings["download_dir"] = str(Path(d).expanduser())
                    c = raw.get("concurrency")
                    if isinstance(c, int) and 1 <= c <= 4:
                        _settings["concurrency"] = c
                    cf = raw.get("cookies_file")
                    if isinstance(cf, str):
                        _settings["cookies_file"] = cf.strip()
                    cb = raw.get("cookies_from_browser")
                    if isinstance(cb, str) and cb.strip().lower() in ("",) + COOKIE_BROWSERS:
                        _settings["cookies_from_browser"] = cb.strip().lower()
                    bq = raw.get("batch_quality")
                    if isinstance(bq, str) and bq.strip().lower() in BATCH_QUALITY_LIMITS:
                        _settings["batch_quality"] = bq.strip().lower()
                    for key, lo, hi in (
                        ("batch_links", 1, 50),
                        ("batch_items", 1, 100),
                        ("playlist_jobs", 1, 100),
                        ("homepage_items", 1, 100),
                    ):
                        v = raw.get(key)
                        if isinstance(v, int) and lo <= v <= hi:
                            _settings[key] = v
                    v = raw.get("speed_limit_kb")
                    if isinstance(v, int) and 0 <= v <= 102400:
                        _settings["speed_limit_kb"] = v
                    if isinstance(raw.get("proxy"), str):
                        _settings["proxy"] = raw["proxy"].strip()
                    for key in ("notify_on_done", "clipboard_watch", "minimize_to_tray", "organize_folders"):
                        if isinstance(raw.get(key), bool):
                            _settings[key] = raw[key]
                    tpl = raw.get("filename_template")
                    if isinstance(tpl, str):
                        _settings["filename_template"] = tpl.strip()[:120]
            except Exception:
                pass
        # 下载目录不存在则尝试创建，失败回退到默认 Downloads
        try:
            Path(_settings["download_dir"]).mkdir(parents=True, exist_ok=True)
        except Exception:
            _settings["download_dir"] = default_download_dir()
            try:
                Path(_settings["download_dir"]).mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
        proxy = _settings.get("proxy", "")
    _apply_proxy(proxy)


def save_settings() -> None:
    with _settings_lock:
        try:
            atomic_write_json(SETTINGS_FILE, dict(_settings))
        except Exception:
            traceback.print_exc()


def get_settings() -> dict:
    with _settings_lock:
        return dict(_settings)


def public_settings() -> dict:
    s = get_settings()
    free = None
    try:
        free = shutil.disk_usage(s["download_dir"]).free
    except Exception:
        pass
    out = {
        "download_dir": s["download_dir"],
        "concurrency": s["concurrency"],
        "cookies_file": s["cookies_file"],
        "cookies_from_browser": s["cookies_from_browser"],
        "batch_quality": s["batch_quality"],
        "batch_links": s["batch_links"],
        "batch_items": s["batch_items"],
        "playlist_jobs": s["playlist_jobs"],
        "homepage_items": s["homepage_items"],
        "speed_limit_kb": s["speed_limit_kb"],
        "proxy": s["proxy"],
        "notify_on_done": s["notify_on_done"],
        "clipboard_watch": s["clipboard_watch"],
        "minimize_to_tray": s["minimize_to_tray"],
        "organize_folders": s["organize_folders"],
        "filename_template": s["filename_template"],
        "disk_free": free,
        "version": VERSION,
        "yt_dlp": YTDLP_VERSION,
        "ffmpeg": bool(FFMPEG_EXE),
    }
    return out


def update_settings(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise UserError("参数格式错误")
    with _settings_lock:
        updated = dict(_settings)
        if "download_dir" in payload:
            d = str(payload.get("download_dir") or "").strip()
            if not d:
                raise UserError("保存目录不能为空")
            p = Path(d).expanduser()
            if not p.is_absolute():
                raise UserError("请填写绝对路径，例如 D:\\下载")
            try:
                p.mkdir(parents=True, exist_ok=True)
                probe = p / f".sxd_write_test_{uuid.uuid4().hex[:6]}"
                probe.write_bytes(b"ok")
                probe.unlink()
            except Exception:
                raise UserError("这个目录不可写，请换一个目录")
            updated["download_dir"] = str(p)
        if "concurrency" in payload:
            try:
                c = int(payload.get("concurrency"))
            except Exception:
                raise UserError("同时下载数无效")
            if not 1 <= c <= 4:
                raise UserError("同时下载数需在 1–4 之间")
            updated["concurrency"] = c
        if "cookies_file" in payload:
            cf = str(payload.get("cookies_file") or "").strip()
            if cf:
                cp = Path(cf).expanduser()
                if not cp.is_file():
                    raise UserError("cookies.txt 文件不存在，请检查路径")
                cf = str(cp)
            updated["cookies_file"] = cf
        if "cookies_from_browser" in payload:
            cb = str(payload.get("cookies_from_browser") or "").strip().lower()
            if cb and cb not in COOKIE_BROWSERS:
                raise UserError("不支持的浏览器 Cookie 来源")
            updated["cookies_from_browser"] = cb
        if "batch_quality" in payload:
            bq = str(payload.get("batch_quality") or "").strip().lower()
            if bq not in BATCH_QUALITY_LIMITS:
                raise UserError("批量默认画质无效")
            updated["batch_quality"] = bq
        for key, label, lo, hi in (
            ("batch_links", "单次批量链接数", 1, 50),
            ("batch_items", "单次批量结果数", 1, 100),
            ("playlist_jobs", "单次合集入队数", 1, 100),
            ("homepage_items", "主页批量抓取上限", 1, 100),
        ):
            if key in payload:
                try:
                    v = int(payload.get(key))
                except Exception:
                    raise UserError(f"{label}无效")
                if not lo <= v <= hi:
                    raise UserError(f"{label}需在 {lo}–{hi} 之间")
                updated[key] = v
        if "speed_limit_kb" in payload:
            try:
                v = int(payload.get("speed_limit_kb") or 0)
            except Exception:
                raise UserError("限速值无效")
            if not 0 <= v <= 102400:
                raise UserError("限速需在 0–102400 KB/s 之间（0 表示不限速）")
            updated["speed_limit_kb"] = v
        if "proxy" in payload:
            px = str(payload.get("proxy") or "").strip()
            if px and not re.match(r"^(https?|socks5h?)://[^\s]+$", px, re.I):
                raise UserError("代理格式示例：http://127.0.0.1:7890")
            updated["proxy"] = px
        for key in ("notify_on_done", "clipboard_watch", "minimize_to_tray", "organize_folders"):
            if key in payload:
                updated[key] = bool(payload.get(key))
        if "filename_template" in payload:
            tpl = str(payload.get("filename_template") or "").strip()
            if len(tpl) > 120:
                raise UserError("文件名模板最多 120 个字符")
            if any(ch in tpl for ch in ("\r", "\n", "\x00")):
                raise UserError("文件名模板不能包含换行")
            updated["filename_template"] = tpl
        _settings.update(updated)
        try:
            atomic_write_json(SETTINGS_FILE, dict(_settings))
        except Exception:
            traceback.print_exc()
    _apply_proxy(_settings.get("proxy", ""))
    return public_settings()


# ----------------------------------------------------------------------------
# 下载档案（重复下载提示）与文件名模板（借鉴 KS-Downloader / Tartube）
# ----------------------------------------------------------------------------
_archive_lock = threading.RLock()
_archive_cache = {}
_archive_cache_path = None
FILENAME_TEMPLATE_TOKEN_RE = re.compile(r"\{([a-zA-Z_]+)\}")


def _archive_store_locked() -> dict:
    """按当前 ARCHIVE_FILE 懒加载档案，兼容单测切换数据目录。"""
    global _archive_cache_path
    path_key = str(ARCHIVE_FILE)
    if _archive_cache_path != path_key:
        _archive_cache.clear()
        _archive_cache_path = path_key
        try:
            if ARCHIVE_FILE.is_file():
                raw = json.loads(ARCHIVE_FILE.read_text(encoding="utf-8"))
                items = raw.get("items") if isinstance(raw, dict) else None
                if isinstance(items, dict):
                    _archive_cache.update(items)
        except Exception:
            traceback.print_exc()
    return _archive_cache


def _save_archive_locked() -> None:
    try:
        ARCHIVE_FILE.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(ARCHIVE_FILE, {"version": 1, "items": dict(_archive_cache)})
    except Exception:
        traceback.print_exc()


def reset_archive_cache() -> None:
    global _archive_cache_path
    with _archive_lock:
        _archive_cache.clear()
        _archive_cache_path = None


def media_archive_key(url: str = "", info: dict = None) -> str:
    """为视频生成稳定的去重键：B 站 BV+分P、抖音 aweme_id、小红书笔记 ID、快手作品 ID，其余用站点 ID 或规整 URL。"""
    info = info or {}
    candidates = [str(url or ""), str(info.get("webpage_url") or ""), str(info.get("original_url") or "")]
    blob = " ".join([c for c in candidates if c])
    if not blob and not info.get("id"):
        return ""
    m = BILI_BV_RE.search(blob)
    if m:
        page = 1
        for u in candidates:
            if not u:
                continue
            try:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(u).query)
                p = (qs.get("p") or [""])[0]
                if p.isdigit() and int(p) > 0:
                    page = int(p)
                    break
            except Exception:
                pass
        return f"bili:{m.group(1)}:p{page}"
    m = DOUYIN_ID_RE.search(blob)
    if m:
        return f"douyin:{m.group(1)}"
    m = re.search(r"/(?:explore|discovery/item)/([0-9a-fA-F]{16,32})", blob)
    if m:
        return "xhs:" + m.group(1).lower()
    if any(k in blob.lower() for k in ("kuaishou", "gifshow", "chenzhongtech")):
        m = re.search(r"/(?:short-video|fw/photo|photo|playback)/([0-9A-Za-z_-]{6,})", blob)
        if m:
            return "ks:" + m.group(1)
    vid = str(info.get("id") or "").strip()
    if vid:
        ext = str(info.get("extractor") or info.get("extractor_key") or "").lower()
        ext = re.sub(r"[^a-z0-9]+", "", ext) or "media"
        return f"{ext}:{vid}"
    for u in candidates:
        if not u:
            continue
        try:
            p = urllib.parse.urlsplit(u)
            drop = {"xsec_token", "xsec_source", "timestamp", "is_from_webapp", "sender_device"}
            q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=False)
                 if not k.lower().startswith(("utm_", "share_")) and k.lower() not in drop]
            return "url:" + urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"),
                                                     urllib.parse.urlencode(sorted(q)), ""))
        except Exception:
            continue
    return ""


def get_download_record(url: str = "", info: dict = None, key: str = "") -> dict:
    key = key or media_archive_key(url, info)
    if not key:
        return {}
    with _archive_lock:
        rec = _archive_store_locked().get(key)
        return dict(rec) if isinstance(rec, dict) else {}


def record_download(key: str, title: str, filepath: str = "", size=None, url: str = "") -> None:
    if not key:
        return
    with _archive_lock:
        store = _archive_store_locked()
        store[key] = {
            "title": str(title or ""),
            "filename": Path(filepath).name if filepath else "",
            "path": str(filepath or ""),
            "size": size,
            "url": str(url or ""),
            "ts": now_ts(),
        }
        _save_archive_locked()


def clear_download_archive() -> int:
    with _archive_lock:
        store = _archive_store_locked()
        n = len(store)
        store.clear()
        _save_archive_locked()
    return n


def platform_display_name(extractor: str = "") -> str:
    e = str(extractor or "").lower()
    if "bili" in e or "哔哩哔哩" in str(extractor or ""):
        return "哔哩哔哩"
    if "douyin" in e or "抖音" in str(extractor or ""):
        return "抖音"
    if "xiaohongshu" in e or "红书" in str(extractor or ""):
        return "小红书"
    if "kuaishou" in e or "快手" in str(extractor or ""):
        return "快手"
    if "youtube" in e:
        return "YouTube"
    return str(extractor or "视频")


def render_filename_template(template: str, meta: dict, fallback: str) -> str:
    """按模板渲染文件名主体（不含扩展名）；未知占位符保留为空，结果为空时回退原标题。"""
    tpl = str(template or "").strip()
    if not tpl:
        return ""
    def repl(m):
        key = m.group(1).lower()
        val = meta.get(key)
        if val is None:
            return ""
        return str(val)
    out = FILENAME_TEMPLATE_TOKEN_RE.sub(repl, tpl)
    out = re.sub(r"\s+", " ", out).strip(" ._-")
    if not out:
        return fallback or ""
    return out


# ----------------------------------------------------------------------------
# yt-dlp 在线更新（国内镜像优先；更新包装到用户数据目录，启动时优先加载）
# ----------------------------------------------------------------------------
_YTDLP_INDEXES = [
    ("华为云镜像", "https://mirrors.huaweicloud.com/repository/pypi/simple/yt-dlp/", "simple"),
    ("清华镜像", "https://pypi.tuna.tsinghua.edu.cn/simple/yt-dlp/", "simple"),
    ("PyPI", "https://pypi.org/pypi/yt-dlp/json", "json"),
]


def _fetch_ytdlp_latest():
    """查询最新版 yt-dlp，返回 (version, wheel_url, source_name, sha256)。"""
    errors = []
    for name, index_url, kind in _YTDLP_INDEXES:
        try:
            req = urllib.request.Request(index_url, headers={"User-Agent": DESKTOP_UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=7) as r:
                body = r.read().decode("utf-8", "replace")
            if kind == "json":
                data = json.loads(body)
                ver = str((data.get("info") or {}).get("version") or "")
                for u in (data.get("urls") or []):
                    fn = str(u.get("filename") or "")
                    if fn.endswith("-py3-none-any.whl"):
                        sha = str((u.get("digests") or {}).get("sha256") or "")
                        if ver and u.get("url"):
                            return ver, str(u["url"]), name, sha
            else:
                best = None
                for href in re.findall(r'href="([^"]+)"', body):
                    raw_href, frag = (href.split("#", 1) + [""])[:2]
                    fn = urllib.parse.unquote(urllib.parse.urlparse(raw_href).path.rsplit("/", 1)[-1])
                    m = re.match(r"^yt_dlp-([^-]+)-py3-none-any\.whl$", fn)
                    if not m:
                        continue
                    ver = m.group(1)
                    key = _version_key(ver)
                    if best is None or key > best[0]:
                        sha_m = re.search(r"sha256=([0-9a-fA-F]{64})", frag)
                        url = urllib.parse.urljoin(index_url, raw_href)
                        best = (key, ver, url, sha_m.group(1).lower() if sha_m else "")
                if best:
                    return best[1], best[2], name, best[3]
            errors.append(f"{name}: 未找到可用的安装包")
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    raise UserError("检查更新失败，网络无法访问镜像或 PyPI（" + "；".join(errors[:2]) + "）")


def _download_ytdlp_wheel(version: str, url: str, sha256: str = ""):
    tmp_dir = YTDLP_UPDATE_ROOT / ".download"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    whl = tmp_dir / f"yt_dlp-{version}-py3-none-any.whl"
    req = urllib.request.Request(url, headers={"User-Agent": DESKTOP_UA, "Accept": "*/*"})
    h = hashlib.sha256()
    total = 0
    try:
        with urllib.request.urlopen(req, timeout=30) as r, open(whl, "wb") as f:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                total += len(chunk)
                if total > 80 * 1024 * 1024:
                    raise UserError("yt-dlp 更新包异常过大，已中止")
    except UserError:
        raise
    except Exception as exc:
        raise UserError(f"下载 yt-dlp 更新包失败：{exc}")
    if total < 500 * 1024:
        try:
            whl.unlink()
        except OSError:
            pass
        raise UserError("yt-dlp 更新包不完整，请稍后重试")
    if sha256 and h.hexdigest().lower() != sha256.lower():
        try:
            whl.unlink()
        except OSError:
            pass
        raise UserError("yt-dlp 更新包校验失败，请稍后重试")
    return whl


def _safe_extract_ytdlp_wheel(whl: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = str(dest.resolve()) + os.sep
    with zipfile.ZipFile(whl) as zf:
        for zi in zf.infolist():
            name = zi.filename
            if not (name.startswith("yt_dlp/") or (name.startswith("yt_dlp-") and ".dist-info/" in name)):
                continue
            if name.startswith("/") or ".." in Path(name).parts:
                continue
            target = (dest / name).resolve()
            if not str(target).startswith(dest_resolved):
                continue
            if zi.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(zi))


def update_ytdlp() -> dict:
    """检查并更新 yt-dlp；有新版本时下载到数据目录并热加载。"""
    global yt_dlp, DownloadCancelled, DownloadError, YTDLP_VERSION, _YTDLP_OVERRIDE_DIR, _YTDLP_OVERRIDE_VERSION
    current = YTDLP_VERSION
    latest, url, source, sha = _fetch_ytdlp_latest()
    if _version_key(latest) <= _version_key(current):
        return {
            "updated": False, "current": current, "latest": latest, "source": source,
            "message": f"已是最新版本（{current}）",
        }
    whl = _download_ytdlp_wheel(latest, url, sha)
    tmp_dir = YTDLP_UPDATE_ROOT / f".install-{uuid.uuid4().hex[:8]}"
    try:
        _safe_extract_ytdlp_wheel(whl, tmp_dir)
        if not (tmp_dir / "yt_dlp" / "__init__.py").is_file() or not (tmp_dir / "yt_dlp" / "version.py").is_file():
            raise UserError("yt-dlp 更新包内容不完整，请稍后重试")
        target = YTDLP_UPDATE_ROOT / latest
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        tmp_dir.replace(target)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        try:
            whl.unlink()
        except OSError:
            pass
    # 热加载新版本（失败也不影响下次启动时自动加载）
    reloaded = False
    new_version = latest
    try:
        mod = _import_ytdlp_from_dir(target)
        new_version = getattr(getattr(mod, "version", None), "__version__", latest)
        from yt_dlp.utils import DownloadCancelled as _DC, DownloadError as _DE
        yt_dlp = mod
        DownloadCancelled = _DC
        DownloadError = _DE
        YTDLP_VERSION = new_version
        _YTDLP_OVERRIDE_DIR = target
        _YTDLP_OVERRIDE_VERSION = new_version
        reloaded = True
    except Exception as exc:
        traceback.print_exc()
        print(f"[yt-dlp] 热加载新版本失败，下次启动生效: {exc!r}", flush=True)
    msg = f"已更新到 {new_version}（{source}）" if reloaded else f"已下载 {latest}，重启应用后生效"
    return {"updated": True, "current": new_version, "previous": current, "latest": latest,
            "source": source, "reloaded": reloaded, "message": msg}


# ----------------------------------------------------------------------------
# B 站扫码登录（保存 Netscape cookie 给 yt-dlp 使用，解锁 1080P 高码率/4K/60帧/HDR）
# ----------------------------------------------------------------------------
_bili_lock = threading.RLock()
_bili_qr_sessions = {}
_bili_status_cache = {"t": 0.0, "data": None}
BILI_HEADERS = {
    "User-Agent": DESKTOP_UA,
    "Referer": "https://www.bilibili.com/",
    "Accept": "application/json, text/plain, */*",
}


def _make_cookie_opener(cj=None):
    cj = cj or http.cookiejar.CookieJar()
    handlers = [urllib.request.HTTPCookieProcessor(cj)]
    px = get_settings().get("proxy") or ""
    if px:
        handlers.append(urllib.request.ProxyHandler({"http": px, "https": px}))
    return urllib.request.build_opener(*handlers), cj


def _bili_json(url: str, headers: dict = None, opener=None, timeout: int = 8) -> dict:
    hd = dict(BILI_HEADERS)
    if headers:
        hd.update(headers)
    req = urllib.request.Request(url, headers=hd)
    op = opener or urllib.request.build_opener()
    with op.open(req, timeout=timeout) as r:
        body = r.read().decode("utf-8", "replace")
    return json.loads(body)


def _read_bili_cookie_dict() -> dict:
    out = {}
    if not BILI_COOKIE_FILE.is_file():
        return out
    try:
        for line in BILI_COOKIE_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 7 and parts[5]:
                out[parts[5]] = parts[6]
    except Exception:
        pass
    return out


def _write_bili_cookie_file(cookies: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    exp = int(time.time()) + 30 * 86400
    lines = ["# Netscape HTTP Cookie File", "# Generated by 闪下载 Bilibili QR login"]
    for name, value in cookies.items():
        if not name or value is None:
            continue
        lines.append(f".bilibili.com\tTRUE\t/\tFALSE\t{exp}\t{name}\t{value}")
    tmp = BILI_COOKIE_FILE.with_name(BILI_COOKIE_FILE.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(BILI_COOKIE_FILE)


def bili_login_status(force: bool = False) -> dict:
    """查询 B 站登录态：有 cookie 时请求 nav 接口校验并返回用户名。"""
    cached = _bili_status_cache.get("data")
    if not force and cached and time.time() - _bili_status_cache.get("t", 0) < 45:
        return dict(cached)
    cookies = _read_bili_cookie_dict()
    if not cookies.get("SESSDATA"):
        data = {"logged_in": False, "uname": "", "mid": "", "verified": False, "message": "未登录（当前最高通常 720P/1080P 低码率）"}
        _bili_status_cache.update({"t": time.time(), "data": data})
        return dict(data)
    cookie_hdr = "; ".join(f"{k}={v}" for k, v in cookies.items())
    try:
        j = _bili_json("https://api.bilibili.com/x/web-interface/nav", headers={"Cookie": cookie_hdr}, timeout=7)
        if j.get("code") == 0 and (j.get("data") or {}).get("isLogin"):
            d = j.get("data") or {}
            data = {"logged_in": True, "uname": d.get("uname") or "", "mid": str(d.get("mid") or ""),
                    "vip": bool((d.get("vipStatus") or 0)), "verified": True, "message": "已登录，可解锁高码率/4K/60帧/HDR（取决于账号权限）"}
        else:
            data = {"logged_in": False, "uname": "", "mid": "", "verified": True,
                    "message": "B 站登录已失效，请重新扫码登录"}
        _bili_status_cache.update({"t": time.time(), "data": data})
        return dict(data)
    except Exception as exc:
        meta = {}
        try:
            if BILI_ACCOUNT_FILE.is_file():
                meta = json.loads(BILI_ACCOUNT_FILE.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
        data = {"logged_in": True, "uname": meta.get("uname") or "", "mid": str(meta.get("mid") or ""),
                "verified": False, "message": f"已保存登录信息（离线未能校验：{exc}）"}
        return dict(data)


def bili_qr_start() -> dict:
    try:
        j = _bili_json("https://passport.bilibili.com/x/passport-login/web/qrcode/generate", timeout=8)
        if j.get("code") != 0:
            raise UserError(f"获取登录二维码失败：{j.get('message') or j.get('code')}")
        d = j.get("data") or {}
        qr_url = str(d.get("url") or "")
        key = str(d.get("qrcode_key") or "")
        if not qr_url or not key:
            raise UserError("获取登录二维码失败：返回内容为空")
        import qrcode
        img = qrcode.make(qr_url)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    except UserError:
        raise
    except Exception as exc:
        raise UserError(f"获取 B 站登录二维码失败：{exc}")
    with _bili_lock:
        now = time.time()
        for k in [k for k, v in _bili_qr_sessions.items() if now - v.get("created", 0) > 600]:
            _bili_qr_sessions.pop(k, None)
        _bili_qr_sessions[key] = {"url": qr_url, "created": now}
    return {"key": key, "qr_url": qr_url, "qr_data_url": "data:image/png;base64," + b64, "expires_in": 180}


def bili_qr_poll(key: str) -> dict:
    if not key:
        raise UserError("缺少二维码 key")
    with _bili_lock:
        if key not in _bili_qr_sessions:
            return {"status": "expired", "message": "二维码已过期，请重新生成"}
    try:
        op, cj = _make_cookie_opener()
        j = _bili_json(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key=" + urllib.parse.quote(key),
            opener=op, timeout=8,
        )
        d = j.get("data") or {}
        sub = d.get("code", j.get("code"))
        if sub == 0:
            cookies = {}
            try:
                up = urllib.parse.urlparse(str(d.get("url") or ""))
                for k, v in urllib.parse.parse_qsl(up.query):
                    if k in ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid"):
                        cookies[k] = v
            except Exception:
                pass
            for c in cj:
                if c.name in ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid", "buvid3"):
                    cookies[c.name] = c.value
            if not cookies.get("SESSDATA"):
                return {"status": "error", "message": "登录成功但未拿到 SESSDATA，请重试"}
            _write_bili_cookie_file(cookies)
            with _bili_lock:
                _bili_qr_sessions.pop(key, None)
            _bili_status_cache.update({"t": 0.0, "data": None})
            st = bili_login_status(force=True)
            try:
                if st.get("logged_in"):
                    atomic_write_json(BILI_ACCOUNT_FILE, {"uname": st.get("uname") or "", "mid": st.get("mid") or "", "saved_at": now_ts()})
            except Exception:
                pass
            return {"status": "confirmed", "message": "登录成功", "logged_in": True, **st}
        if sub == 86101:
            return {"status": "waiting", "message": "请使用哔哩哔哩 App 扫码"}
        if sub == 86090:
            return {"status": "scanned", "message": "已扫码，请在手机上确认登录"}
        if sub == 86038:
            with _bili_lock:
                _bili_qr_sessions.pop(key, None)
            return {"status": "expired", "message": "二维码已过期，请重新生成"}
        return {"status": "error", "message": j.get("message") or d.get("message") or f"登录状态异常（{sub}）"}
    except Exception as exc:
        return {"status": "error", "message": f"查询扫码状态失败：{exc}"}


def bili_logout() -> dict:
    for p in (BILI_COOKIE_FILE, BILI_ACCOUNT_FILE):
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass
    with _bili_lock:
        _bili_qr_sessions.clear()
    _bili_status_cache.update({"t": 0.0, "data": None})
    return bili_login_status(force=True)


# ----------------------------------------------------------------------------
# 应用自身更新检查 / 日志查看 / 剪贴板读取
# ----------------------------------------------------------------------------
def check_app_update() -> dict:
    url = f"https://api.github.com/repos/{APP_REPO}/releases/latest"
    req = urllib.request.Request(url, headers={
        "User-Agent": f"ShanXiaZai/{VERSION}",
        "Accept": "application/vnd.github+json",
    })
    try:
        with urllib.request.urlopen(req, timeout=9) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {"current": VERSION, "latest": VERSION, "has_update": False, "html_url": f"https://github.com/{APP_REPO}/releases",
                    "published_at": "", "notes": "", "asset": None, "message": "仓库还没有发布正式版本"}
        raise UserError(f"检查应用更新失败：GitHub 返回 HTTP {exc.code}")
    except Exception as exc:
        raise UserError(f"检查应用更新失败：{exc}")
    tag = str(data.get("tag_name") or "").strip()
    latest = tag[1:] if tag.lower().startswith("v") else tag
    latest = latest or VERSION
    asset = None
    checksum_url = ""
    for a in data.get("assets") or []:
        name = str(a.get("name") or "")
        low = name.lower()
        if low.endswith(".sha256.txt") or low.endswith(".sha256"):
            checksum_url = str(a.get("browser_download_url") or "")
        if asset is None and low.endswith(".zip") and "win" in low:
            asset = {"name": name, "size": a.get("size"), "download_url": a.get("browser_download_url"),
                     "sha256": str(a.get("digest") or "").replace("sha256:", "").lower()}
    if asset and not asset.get("sha256") and checksum_url:
        try:
            req_c = urllib.request.Request(checksum_url, headers={"User-Agent": f"ShanXiaZai/{VERSION}"})
            with urllib.request.urlopen(req_c, timeout=7) as rc:
                txt = rc.read(4096).decode("utf-8", "replace")
            m = re.search(r"\b([0-9a-fA-F]{64})\b", txt)
            if m:
                asset["sha256"] = m.group(1).lower()
        except Exception:
            pass
    has_update = _version_key(latest) > _version_key(VERSION)
    return {
        "current": VERSION,
        "latest": latest,
        "has_update": has_update,
        "can_auto_update": bool(FROZEN and os.name == "nt" and asset and asset.get("sha256")),
        "html_url": data.get("html_url") or f"https://github.com/{APP_REPO}/releases/latest",
        "published_at": data.get("published_at") or "",
        "notes": str(data.get("body") or "")[:800],
        "asset": asset,
        "message": f"发现新版本 v{latest}" if has_update else f"已是最新版本 v{VERSION}",
    }


# ----------------------------------------------------------------------------
# 应用内更新：下载 zip → SHA256 校验 → 后台脚本替换并重启
# ----------------------------------------------------------------------------
class UpdateCancelled(Exception):
    pass


_update_lock = threading.RLock()
_update_task = None
_update_event = None


def _public_update_task() -> dict:
    with _update_lock:
        if not _update_task:
            return {"status": "idle", "message": ""}
        out = dict(_update_task)
        out["percent"] = (round(out.get("downloaded", 0) * 100.0 / out["total"], 1)
                          if out.get("total") else 0)
        return out


def _set_update_task(**fields) -> dict:
    with _update_lock:
        if _update_task is not None:
            _update_task.update(fields)
        return _public_update_task()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def start_app_update_download() -> dict:
    """检查最新 Release 并后台下载与校验；同一时间只允许一个更新任务。"""
    global _update_task, _update_event
    with _update_lock:
        if _update_task and _update_task.get("status") in ("downloading", "verifying"):
            return _public_update_task()
    info = check_app_update()
    if not info.get("has_update"):
        raise UserError("当前已是最新版本")
    asset = info.get("asset") or {}
    download_url = str(asset.get("download_url") or "")
    expected = str(asset.get("sha256") or "").lower()
    prefixes = (
        f"https://github.com/{APP_REPO}/releases/download/",
        "https://github.com/DZM520/shanxiazai/releases/download/",  # 旧用户名的 GitHub 跳转兼容
    )
    if not any(download_url.startswith(p) for p in prefixes):
        raise UserError("安装包地址异常，请前往 GitHub 下载")
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise UserError("发行包缺少 SHA256 校验值，请前往 GitHub 下载")
    version = str(info.get("latest") or "")
    filename = safe_filename(str(asset.get("name") or f"ShanXiaZai-{version}-win-x64.zip"), max_len=120)
    if not filename.lower().endswith(".zip"):
        filename += ".zip"
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = UPDATE_DIR / filename
    part_path = zip_path.with_name(zip_path.name + ".part")
    ev = threading.Event()
    with _update_lock:
        _update_event = ev
        _update_task = {
            "status": "downloading", "version": version, "asset": filename,
            "downloaded": 0, "total": int(asset.get("size") or 0),
            "speed": None, "message": "准备下载…", "error": None,
            "path": str(zip_path), "sha256": expected, "started_at": now_ts(),
        }

    def finish_error(msg: str):
        _set_update_task(status="error", error=msg, message=msg, speed=None)

    def run():
        try:
            # 已有完整且校验通过的包：直接复用
            if zip_path.is_file() and _sha256_file(zip_path) == expected:
                _set_update_task(status="ready", downloaded=zip_path.stat().st_size,
                                 total=zip_path.stat().st_size, message="已下载并通过校验，可立即安装")
                return
            try:
                if part_path.exists():
                    part_path.unlink()
            except Exception:
                pass
            req = urllib.request.Request(download_url, headers={
                "User-Agent": f"ShanXiaZai/{VERSION}", "Accept": "application/octet-stream"})
            with urllib.request.urlopen(req, timeout=30) as r:
                cl = r.headers.get("Content-Length")
                total = int(cl) if cl and cl.isdigit() else int(asset.get("size") or 0)
                _set_update_task(total=total, message="正在下载更新…")
                done = 0
                t0 = time.time()
                last_ui = 0.0
                with open(part_path, "wb") as f:
                    while True:
                        if ev.is_set():
                            raise UpdateCancelled()
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        now = time.time()
                        if now - last_ui >= 0.35:
                            last_ui = now
                            speed = done / max(0.001, now - t0)
                            _set_update_task(downloaded=done, total=total or done, speed=round(speed, 1),
                                             message="正在下载更新…")
            if ev.is_set():
                raise UpdateCancelled()
            size_done = part_path.stat().st_size
            _set_update_task(status="verifying", downloaded=size_done, total=size_done or _update_task.get("total"),
                             speed=None, message="正在校验 SHA256…")
            actual = _sha256_file(part_path)
            if actual.lower() != expected:
                try:
                    part_path.unlink()
                except Exception:
                    pass
                finish_error("更新包 SHA256 校验失败，已删除安装包")
                return
            if zip_path.exists():
                try:
                    zip_path.unlink()
                except Exception:
                    pass
            part_path.replace(zip_path)
            _set_update_task(status="ready", downloaded=zip_path.stat().st_size,
                             total=zip_path.stat().st_size, message="已下载并通过校验，可立即安装")
        except UpdateCancelled:
            try:
                if part_path.exists():
                    part_path.unlink()
            except Exception:
                pass
            _set_update_task(status="cancelled", speed=None, message="已取消下载", error=None)
        except Exception as exc:
            try:
                if part_path.exists():
                    part_path.unlink()
            except Exception:
                pass
            finish_error(f"下载更新失败：{str(exc)[:160]}")

    threading.Thread(target=run, name="app-update-download", daemon=True).start()
    return _public_update_task()


def cancel_app_update_download() -> dict:
    with _update_lock:
        ev = _update_event
        if ev:
            ev.set()
        if _update_task and _update_task.get("status") in ("downloading", "verifying"):
            _update_task["message"] = "正在取消…"
        return _public_update_task()


def _ps_single_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def build_update_apply_script(pid: int, zip_path: Path, dest_dir: Path, log_path: Path) -> str:
    """生成等待当前进程退出 → 解压 → robocopy 替换 → 重新启动的 PowerShell 脚本。"""
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        f"$pid0 = {int(pid)}",
        f"$zip = {_ps_single_quote(str(zip_path))}",
        f"$dest = {_ps_single_quote(str(dest_dir))}",
        f"$log = {_ps_single_quote(str(log_path))}",
        "$stage = Join-Path $env:TEMP ('sxd_update_' + [guid]::NewGuid().ToString('N').Substring(0,8))",
        "try {",
        "  $deadline = (Get-Date).AddSeconds(40)",
        "  while ((Get-Process -Id $pid0 -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 300 }",
        "  Start-Sleep -Milliseconds 600",
        "  Expand-Archive -LiteralPath $zip -DestinationPath $stage -Force",
        "  $src = Join-Path $stage '闪下载'",
        "  if (-not (Test-Path -LiteralPath (Join-Path $src '闪下载.exe'))) {",
        "    $exe = Get-ChildItem -LiteralPath $stage -Recurse -Filter '闪下载.exe' | Select-Object -First 1",
        "    if ($exe) { $src = $exe.DirectoryName }",
        "  }",
        "  if (-not (Test-Path -LiteralPath (Join-Path $src '闪下载.exe'))) { throw '更新包内未找到 闪下载.exe' }",
        "  & robocopy $src $dest /MIR /R:5 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null",
        "  if ($LASTEXITCODE -ge 8) { throw ('robocopy failed: ' + $LASTEXITCODE) }",
        "  Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue",
        "  Start-Process -FilePath (Join-Path $dest '闪下载.exe') -WorkingDirectory $dest",
        "} catch {",
        "  try { Set-Content -LiteralPath $log -Value $_.Exception.Message -Encoding UTF8 } catch {}",
        "} finally {",
        "  Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue",
        "}",
    ]) + "\n"


def apply_app_update() -> dict:
    """Windows 冻结版：校验更新包后启动后台替换脚本；调用方负责随后退出当前进程。"""
    if os.name != "nt" or not FROZEN:
        raise UserError("开发模式不支持自动替换，请前往 GitHub 下载安装包")
    with _update_lock:
        task = dict(_update_task or {})
    if task.get("status") != "ready":
        raise UserError("更新包尚未下载完成，请先下载更新")
    zip_path = Path(task.get("path") or "")
    expected = str(task.get("sha256") or "").lower()
    if not zip_path.is_file():
        raise UserError("更新包不存在，请重新下载")
    if _sha256_file(zip_path) != expected:
        raise UserError("更新包校验失败，请重新下载")
    queued, running = active_job_counts()
    if queued or running:
        raise UserError("还有下载任务在进行，请等待完成或取消后再安装更新")
    dest_dir = Path(sys.executable).resolve().parent
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    log_path = UPDATE_DIR / "update_error.log"
    try:
        if log_path.exists():
            log_path.unlink()
    except Exception:
        pass
    script_path = UPDATE_DIR / "apply_update.ps1"
    script_path.write_text(build_update_apply_script(os.getpid(), zip_path, dest_dir, log_path), encoding="utf-8-sig")
    flags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(script_path)],
        cwd=str(UPDATE_DIR), creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    _set_update_task(status="applying", message="即将退出并自动重启安装…")
    return {"restarting": True, "version": task.get("version") or "", "script": str(script_path)}


def read_app_logs(max_lines: int = 300) -> dict:
    log_path = DATA_DIR / "logs" / "app.log"
    text = ""
    if log_path.is_file():
        try:
            with open(log_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 256 * 1024))
                raw = f.read().decode("utf-8", "replace")
            lines = raw.splitlines()
            text = "\n".join(lines[-max_lines:])
        except Exception as exc:
            text = f"读取日志失败：{exc}"
    return {"path": str(log_path), "text": text, "exists": log_path.is_file()}


def read_clipboard_text() -> str:
    """读取 Windows 剪贴板纯文本（用于剪贴板链接监听）；非 Windows 或失败返回空串。"""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        u32.OpenClipboard.argtypes = [wintypes.HWND]
        u32.OpenClipboard.restype = wintypes.BOOL
        u32.GetClipboardData.argtypes = [wintypes.UINT]
        u32.GetClipboardData.restype = ctypes.c_void_p
        u32.CloseClipboard.restype = wintypes.BOOL
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.restype = wintypes.BOOL
        if not u32.OpenClipboard(None):
            return ""
        try:
            h = u32.GetClipboardData(13)  # CF_UNICODETEXT
            if not h:
                return ""
            ptr = k32.GlobalLock(h)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)[:8192]
            finally:
                k32.GlobalUnlock(h)
        finally:
            u32.CloseClipboard()
    except Exception:
        return ""


# ----------------------------------------------------------------------------
# 会话缓存（解析结果）
# ----------------------------------------------------------------------------
_sessions = {}
_sessions_lock = threading.RLock()
SESSION_TTL = 1800


def create_session(payload: dict) -> dict:
    sid = uuid.uuid4().hex[:16]
    with _sessions_lock:
        _sessions[sid] = dict(payload, created=time.time())
        # 清理过期 / 过多会话
        cutoff = time.time() - SESSION_TTL
        for k in [k for k, v in _sessions.items() if v.get("created", 0) < cutoff]:
            _sessions.pop(k, None)
        if len(_sessions) > 80:
            for k in sorted(_sessions, key=lambda x: _sessions[x].get("created", 0))[: len(_sessions) - 80]:
                _sessions.pop(k, None)
    return {"sid": sid}


def get_session(sid: str):
    with _sessions_lock:
        s = _sessions.get(sid)
        if s and time.time() - s.get("created", 0) > SESSION_TTL:
            _sessions.pop(sid, None)
            return None
        return s


# ----------------------------------------------------------------------------
# 抖音解析（分享页 _ROUTER_DATA，免登录无水印）
# ----------------------------------------------------------------------------
def is_douyin_url(url: str) -> bool:
    h = host_of(url)
    return h == "douyin.com" or h.endswith(".douyin.com") or h == "iesdouyin.com" or h.endswith(".iesdouyin.com")


def _douyin_aweme_id(url: str):
    m = DOUYIN_ID_RE.search(url or "")
    if m:
        return m.group(1)
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        for k in ("modal_id", "aweme_id", "vid"):
            v = (q.get(k) or [None])[0]
            if v and v.isdigit() and len(v) >= 15:
                return v
    except Exception:
        pass
    return None


def _find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            r = _find_key(v, key)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_key(v, key)
            if r is not None:
                return r
    return None


def _douyin_router_item(html: str):
    if not html:
        return None
    m = re.search(r"window\._ROUTER_DATA\s*=\s*", html)
    if not m:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(html[m.end():])
    except Exception:
        return None
    res = _find_key(data, "videoInfoRes")
    if isinstance(res, dict):
        items = res.get("item_list")
        if isinstance(items, list) and items:
            return items[0]
    return None


def _douyin_probe_size(url: str):
    headers = {
        "User-Agent": MOBILE_UA,
        "Referer": "https://www.douyin.com/",
        "Range": "bytes=0-0",
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            cr = r.headers.get("Content-Range") or ""
            if "/" in cr:
                tail = cr.rsplit("/", 1)[1].strip()
                if tail.isdigit():
                    return int(tail)
            cl = r.headers.get("Content-Length") or ""
            if r.status == 200 and cl.isdigit():
                return int(cl)
    except Exception:
        return None
    return None


try:
    import websocket  # type: ignore  # websocket-client，用于接收 Edge CDP 事件
    _HAS_WEBSOCKET = True
except Exception:  # pragma: no cover
    websocket = None
    _HAS_WEBSOCKET = False


# ----------------------------------------------------------------------------
# 抖音高画质：用系统 Edge 无头模式拿到带签名详情里的多档码率（2K/1080P/720P…）
# ----------------------------------------------------------------------------
_EDGE_DETAIL_CACHE: dict = {}
_EDGE_DETAIL_LOCK = threading.Lock()
_DOUYIN_EDGE_SLOT = threading.Lock()
_HOMEPAGE_EDGE_SLOT = threading.Lock()
_HOMEPAGE_LOGIN_URLS = {
    "xiaohongshu": "https://www.xiaohongshu.com/explore",
    "douyin": "https://www.douyin.com/",
}
_HOMEPAGE_NAMES = {"xiaohongshu": "小红书", "douyin": "抖音"}


class _CDPClient:
    """极简 CDP 客户端：只需要 enable / navigate / 读取响应体。"""

    def __init__(self, ws):
        self.ws = ws
        self._id = 0
        self.events = []

    def _recv(self, timeout):
        try:
            self.ws.settimeout(max(0.01, float(timeout)))
            raw = self.ws.recv()
        except Exception:
            return None
        if not raw or not isinstance(raw, str):
            return None
        try:
            return json.loads(raw)
        except Exception:
            return None

    def call(self, method: str, params: dict = None, timeout: float = 4.0):
        self._id += 1
        cid = self._id
        self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self._recv(deadline - time.time())
            if not msg:
                continue
            if "id" in msg:
                if msg.get("id") == cid:
                    if "error" in msg:
                        raise RuntimeError(str(msg["error"]))
                    return msg.get("result") or {}
            else:
                self.events.append(msg)
        raise TimeoutError(f"CDP {method} 超时")

    def poll(self, timeout: float = 0.15):
        msg = self._recv(timeout)
        if msg and "id" not in msg:
            self.events.append(msg)


def _find_edge_exe() -> str:
    cands = []
    for env_name in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env_name)
        if base:
            cands.append(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
    for p in cands:
        try:
            if p.is_file():
                return str(p)
        except Exception:
            pass
    return shutil.which("msedge") or ""


def _edge_log(msg: str) -> None:
    """写入应用日志（打包成 windowed exe 后 stdout 被重定向到 app.log）。"""
    try:
        print(f"[douyin-edge] {msg}", flush=True)
    except Exception:
        pass


def _pick_local_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def _homepage_profile_dir(platform: str) -> Path:
    d = DATA_DIR / "browser_profile" / "homepage" / platform
    d.mkdir(parents=True, exist_ok=True)
    return d


def open_homepage_login(platform: str) -> dict:
    """打开带独立配置的可见 Edge，供用户登录小红书 / 抖音后抓取主页（实验性）。"""
    platform = str(platform or "").strip().lower()
    login_url = _HOMEPAGE_LOGIN_URLS.get(platform)
    if not login_url:
        raise UserError("这个平台暂不支持主页抓取登录")
    edge = _find_edge_exe()
    if not edge:
        raise UserError("未找到 Microsoft Edge，无法打开主页抓取登录浏览器")
    profile_dir = _homepage_profile_dir(platform)
    args = [
        edge, f"--user-data-dir={profile_dir}", "--no-first-run", "--disable-extensions",
        "--mute-audio", "--window-size=1366,900", "--new-window", login_url,
    ]
    try:
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        raise UserError(f"打开浏览器失败：{str(exc)[:100]}")
    return {"started": True, "platform": platform}


def _homepage_browser_error(platform: str, reason: str) -> str:
    name = _HOMEPAGE_NAMES.get(platform, platform)
    if reason == "login":
        return (
            f"{name}主页需要登录：请到「设置 → 账号 → 主页批量抓取登录」点「打开{name}浏览器」，"
            "登录后关闭该浏览器窗口，再回来重试解析。"
        )
    if reason == "captcha":
        return (
            f"{name}主页触发了验证 / 风控：请稍后重试，或在「设置 → 账号 → 主页批量抓取登录」"
            f"打开{name}浏览器完成验证后再试。"
        )
    if reason == "empty":
        return (
            f"没从{name}主页抓到作品：可能主页未公开、需要登录，或页面结构已变化"
            "（主页抓取为实验性功能）。"
        )
    return f"{name}主页抓取失败：{reason}"


def _homepage_eval(cdp, expr: str, timeout: float = 5.0):
    res = cdp.call("Runtime.evaluate", {
        "expression": expr, "returnByValue": True, "awaitPromise": True,
    }, timeout=timeout)
    return (res.get("result") or {}).get("value")


_HOMEPAGE_COLLECT_JS = r"""
(() => {
  const out = [];
  const seen = {};
  document.querySelectorAll('a[href]').forEach(a => {
    const href = a.href || a.getAttribute('href') || '';
    if (!href || seen[href]) return;
    seen[href] = 1;
    let title = (a.getAttribute('title') || a.getAttribute('aria-label') || '').trim();
    if (!title) {
      const img = a.querySelector('img[alt]');
      if (img && img.alt) title = img.alt;
    }
    if (!title) {
      const card = a.closest('section, li, article, div');
      if (card) {
        const t = card.querySelector('[class*="title"], [class*="desc"], [class*="name"], h2, h3');
        if (t) title = (t.innerText || t.textContent || '').trim();
      }
    }
    if (!title) title = (a.innerText || a.textContent || '').trim();
    title = String(title || '').replace(/\s+/g, ' ').slice(0, 160);
    out.push({href: href, title: title});
  });
  return {
    url: location.href,
    title: document.title || '',
    body: (document.body ? document.body.innerText : '').slice(0, 5000),
    anchors: out.slice(0, 3000),
    height: document.documentElement ? document.documentElement.scrollHeight : 0
  };
})()
"""


def _browser_has_login_wall(body: str) -> bool:
    low = (body or "").lower()
    markers = (
        "登录后查看", "请先登录", "扫码登录", "登录后即可", "立即登录", "验证码", "安全验证",
        "captcha", "verify", "login to view", "sign in to view",
    )
    return any(m in low for m in markers)


class HomepageCancelled(Exception):
    pass


def parse_profile_with_browser(url: str, info: dict, limit: int, progress_cb=None, cancel_event=None) -> dict:
    """实验性主页抓取：无头 Edge 打开主页 → 滚动 → 从 DOM 锚点收集作品链接；支持进度回调与取消。"""
    platform = info.get("platform") or ""
    name = _HOMEPAGE_NAMES.get(platform, platform)

    def _cancelled() -> bool:
        return bool(cancel_event and cancel_event.is_set())

    def _report(found: int, message: str = ""):
        if progress_cb:
            progress_cb({"found": int(found), "limit": limit,
                         "message": message or f"正在抓取主页作品 {int(found)}/{limit}…"})

    if _cancelled():
        raise HomepageCancelled()
    if platform not in _HOMEPAGE_NAMES:
        raise UserError("这个平台暂不支持浏览器主页抓取")
    if os.name != "nt" or not _HAS_WEBSOCKET:
        raise UserError("主页抓取需要 Windows 与 websocket-client 组件")
    edge = _find_edge_exe()
    if not edge:
        raise UserError("未找到 Microsoft Edge，无法抓取主页")
    limit = max(1, min(50, int(limit or 30)))
    _report(0, "正在打开主页…")
    if not _HOMEPAGE_EDGE_SLOT.acquire(timeout=6.0):
        raise UserError("主页抓取浏览器正忙，请稍后再试")
    if _cancelled():
        _HOMEPAGE_EDGE_SLOT.release()
        raise HomepageCancelled()
    proc = None
    ws = None
    try:
        port = _pick_local_port()
        profile_dir = _homepage_profile_dir(platform)
        args = [
            edge, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions",
            "--mute-audio", "--disable-blink-features=AutomationControlled", "--log-level=3",
            "--lang=zh-CN", "--remote-allow-origins=*", f"--remote-debugging-port={port}",
            f"--user-data-dir={profile_dir}", "--window-size=1366,1000", "about:blank",
        ]
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        ws_url = None
        deadline = time.time() + 7.0
        while time.time() < deadline and ws_url is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=0.8) as r:
                    targets = json.loads(r.read().decode("utf-8", "replace"))
                for t in targets:
                    if isinstance(t, dict) and t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        ws_url = t["webSocketDebuggerUrl"]
                        break
            except Exception:
                time.sleep(0.12)
        if not ws_url:
            raise UserError(
                f"无头 Edge 调试端口未就绪：请先关闭之前打开的{name}登录浏览器窗口后重试，"
                "或检查安全软件是否拦截了 Edge 调试端口"
            )
        ws = websocket.create_connection(ws_url, timeout=2.5, suppress_origin=True)
        cdp = _CDPClient(ws)
        cdp.call("Page.enable", timeout=3)
        cdp.call("Runtime.enable", timeout=3)
        cdp.call("Page.navigate", {"url": url}, timeout=5)
        # 等页面基本加载完成
        end = time.time() + 12.0
        while time.time() < end:
            if _cancelled():
                raise HomepageCancelled()
            try:
                if _homepage_eval(cdp, "document.readyState", timeout=2.0) == "complete":
                    break
            except Exception:
                pass
            time.sleep(0.25)
        sleep_end = time.time() + 1.2
        while time.time() < sleep_end:
            if _cancelled():
                raise HomepageCancelled()
            time.sleep(0.1)

        anchors: dict = {}
        last_snapshot = None
        last_height = -1
        same_rounds = 0
        page_title = ""
        body_text = ""
        for _round in range(10):
            if _cancelled():
                raise HomepageCancelled()
            try:
                snap = _homepage_eval(cdp, _HOMEPAGE_COLLECT_JS, timeout=5.0) or {}
            except Exception:
                break
            if not isinstance(snap, dict):
                break
            page_title = str(snap.get("title") or page_title)
            body_text = str(snap.get("body") or body_text)
            for a in snap.get("anchors") or []:
                if isinstance(a, dict) and a.get("href"):
                    anchors.setdefault(a["href"], a)
            entries = homepages.extract_profile_entries(platform, list(anchors.values()), limit, body_text)
            _report(len(entries))
            if len(entries) >= limit:
                break
            height = snap.get("height") or 0
            snapshot = (len(anchors), height)
            if snapshot == last_snapshot:
                same_rounds += 1
                if same_rounds >= 2:
                    break
            else:
                same_rounds = 0
            last_snapshot = snapshot
            last_height = height
            try:
                _homepage_eval(cdp, "window.scrollTo(0, document.documentElement.scrollHeight); true", timeout=3.0)
            except Exception:
                break
            # 页面异步加载作品卡片，给接口返回留时间（期间可取消）
            sleep_end = time.time() + 1.1
            while time.time() < sleep_end:
                if _cancelled():
                    raise HomepageCancelled()
                time.sleep(0.1)

        if _cancelled():
            raise HomepageCancelled()
        entries = homepages.extract_profile_entries(platform, list(anchors.values()), limit, body_text)
        _report(len(entries), f"已抓取 {len(entries)} 个作品")
        if not entries:
            reason = "captcha" if any(k in (body_text or "").lower() for k in ("验证码", "安全验证", "captcha", "verify", "滑块")) else None
            if reason is None and _browser_has_login_wall(body_text):
                reason = "login"
            raise UserError(_homepage_browser_error(platform, reason or "empty"))
        title = re.sub(r"\s*[-_—|]\s*(小红书|抖音|抖音-记录美好生活|小红书 - 你的生活指南)\s*$", "", page_title or "").strip()
        if not title or len(title) > 80:
            title = f"{name}主页"
        notice = (
            f"实验性功能：通过登录后的无头浏览器抓取，最多抓取前 {limit} 个作品；"
            "遇到验证码或平台改版可能失败。"
        )
        result = homepages.make_playlist_result(
            platform=platform,
            label=info.get("label") or f"{name}主页",
            title=title,
            entries=entries,
            source_url=url,
            limit=limit,
            experimental=True,
            notice=notice,
        )
        result["info"]["uploader"] = title
        return result
    except HomepageCancelled:
        raise
    except UserError:
        raise
    except Exception as exc:
        _edge_log(f"主页抓取异常({platform}): {exc!r}")
        raise UserError(f"{name}主页抓取异常：{str(exc)[:120]}")
    finally:
        try:
            if ws is not None:
                ws.close()
        except Exception:
            pass
        if proc is not None:
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=4, creationflags=0x08000000,
                    )
                    try:
                        proc.wait(timeout=2)
                    except Exception:
                        pass
                else:
                    proc.terminate()
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            _HOMEPAGE_EDGE_SLOT.release()
        except Exception:
            pass


_DOUYIN_EDGE_LAST_ERROR = ""


def _douyin_set_error(msg: str) -> None:
    global _DOUYIN_EDGE_LAST_ERROR
    _DOUYIN_EDGE_LAST_ERROR = msg


def fetch_douyin_detail_legacy(aweme_id: str, timeout: float = 4.0):
    """移动端详情接口（免启动浏览器，快速路径）；接口失效时返回 None。"""
    if not aweme_id:
        return None
    url = f"https://www.iesdouyin.com/web/api/v2/aweme/iteminfo/?item_ids={urllib.parse.quote(str(aweme_id))}"
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": MOBILE_UA, "Referer": "https://www.douyin.com/", "Accept": "application/json",
        })
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        items = data.get("item_list") or []
        if items and isinstance(items[0], dict):
            video = items[0].get("video") or {}
            if video.get("bit_rate"):
                _edge_log(f"移动端详情接口命中（{len(video.get('bit_rate') or [])} 条码率档）")
                return video
    except Exception as exc:
        _edge_log(f"移动端详情接口不可用: {exc!r}")
    return None


def fetch_douyin_detail_best(aweme_id: str, timeout: float = 8.0, force_refresh: bool = False):
    """高画质通道：先走移动端详情接口（快），失败再用无头 Edge 兜底；记录明确失败原因。"""
    _douyin_set_error("")
    if not force_refresh:
        with _EDGE_DETAIL_LOCK:
            hit = _EDGE_DETAIL_CACHE.get(aweme_id)
            if hit and time.time() - hit[0] < 600:
                return hit[1]
    video = fetch_douyin_detail_legacy(aweme_id, timeout=4.0)
    if video:
        with _EDGE_DETAIL_LOCK:
            _EDGE_DETAIL_CACHE[aweme_id] = (time.time(), video)
        return video
    video = fetch_douyin_detail_browser(aweme_id, timeout=timeout, force_refresh=force_refresh)
    if video is None and not _DOUYIN_EDGE_LAST_ERROR:
        _douyin_set_error("未获取到带码率的详情数据（可能触发抖音风控或登录校验）")
    return video


def fetch_douyin_detail_browser(aweme_id: str, timeout: float = 8.0, force_refresh: bool = False):
    """打开抖音作品页（无头 Edge，复用本机 Cookie），截获 /aweme/v1/web/aweme/detail/ 的 JSON。

    返回 aweme_detail.video（含 bit_rate 多档码率列表）；失败返回 None，由调用方回退。
    force_refresh=True 时忽略内存缓存，强制重新抓一次（供前端「重试高画质」按钮用）。
    """
    if os.name != "nt" or not aweme_id or not _HAS_WEBSOCKET:
        if os.name == "nt" and not _HAS_WEBSOCKET:
            _edge_log("websocket-client 不可用，跳过高画质抓取")
            _douyin_set_error("缺少 websocket-client 组件")
        return None
    now = time.time()
    if not force_refresh:
        with _EDGE_DETAIL_LOCK:
            hit = _EDGE_DETAIL_CACHE.get(aweme_id)
            if hit and now - hit[0] < 600:
                return hit[1]
    edge = _find_edge_exe()
    if not edge:
        _edge_log("未找到 msedge.exe，跳过高画质抓取")
        _douyin_set_error("本机未安装 Microsoft Edge")
        return None
    if not _DOUYIN_EDGE_SLOT.acquire(timeout=max(0.5, timeout)):
        _edge_log("等待 Edge 槽位超时")
        _douyin_set_error("高画质抓取通道正忙，请稍后重试")
        return None
    proc = None
    ws = None
    try:
        port = _pick_local_port()
        profile_dir = DATA_DIR / "browser_profile" / "douyin"
        profile_dir.mkdir(parents=True, exist_ok=True)
        args = [
            edge, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions",
            "--mute-audio", "--disable-blink-features=AutomationControlled", "--log-level=3",
            "--remote-allow-origins=*", f"--remote-debugging-port={port}",
            f"--user-data-dir={profile_dir}", "--window-size=1366,900", "about:blank",
        ]
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW，避免闪黑框
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        ws_url = None
        deadline = time.time() + 6.5
        while time.time() < deadline and ws_url is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=0.8) as r:
                    targets = json.loads(r.read().decode("utf-8", "replace"))
                for t in targets:
                    if isinstance(t, dict) and t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        ws_url = t["webSocketDebuggerUrl"]
                        break
            except Exception:
                time.sleep(0.12)
        if not ws_url:
            _edge_log(f"Edge 调试端口未就绪 (port={port}, exit={proc.poll()})")
            _douyin_set_error("无头 Edge 调试端口未就绪，可能被安全软件拦截")
            return None
        ws = websocket.create_connection(ws_url, timeout=2.0, suppress_origin=True)
        cdp = _CDPClient(ws)
        cdp.call("Page.enable", timeout=3)
        cdp.call("Network.enable", timeout=3)
        cdp.call("Page.navigate", {"url": f"https://www.douyin.com/video/{aweme_id}"}, timeout=4)
        req_urls: dict = {}
        tried = set()
        detail = None
        end = time.time() + timeout
        while time.time() < end and detail is None:
            cdp.poll(0.15)
            while cdp.events and detail is None:
                ev = cdp.events.pop(0)
                method = ev.get("method")
                p = ev.get("params") or {}
                if method == "Network.requestWillBeSent":
                    req_urls[p.get("requestId")] = (p.get("request") or {}).get("url", "")
                elif method == "Network.loadingFinished":
                    rid = p.get("requestId")
                    url = req_urls.get(rid, "")
                    if rid in tried or "/aweme/v1/web/aweme/detail/" not in url:
                        continue
                    tried.add(rid)
                    try:
                        body_res = cdp.call("Network.getResponseBody", {"requestId": rid}, timeout=3)
                        text = body_res.get("body") or ""
                        if body_res.get("base64Encoded"):
                            text = base64.b64decode(text).decode("utf-8", "replace")
                        if '"aweme_detail"' in text and '"bit_rate"' in text:
                            parsed = json.loads(text)
                            video = ((parsed.get("aweme_detail") or {}).get("video") or {})
                            if video.get("bit_rate"):
                                detail = video
                    except Exception:
                        continue
        if detail is not None:
            _edge_log(f"已截获 detail（{len(detail.get('bit_rate') or [])} 条码率档）")
            with _EDGE_DETAIL_LOCK:
                _EDGE_DETAIL_CACHE[aweme_id] = (time.time(), detail)
                if len(_EDGE_DETAIL_CACHE) > 24:
                    for k in list(_EDGE_DETAIL_CACHE.keys())[:-24]:
                        _EDGE_DETAIL_CACHE.pop(k, None)
        else:
            detail_urls = [u for u in req_urls.values() if "/aweme/" in u]
            _edge_log(f"未截获 detail（tried={len(tried)}, events={len(cdp.events)}, aweme 请求={len(detail_urls)}）")
            if tried:
                _douyin_set_error("已打开作品页但未截获高码率详情（可能触发了抖音验证）")
            elif detail_urls:
                _douyin_set_error("作品页未返回高画质详情接口")
            else:
                _douyin_set_error("无头 Edge 页面未加载出抖音详情请求（可能网络超时）")
        return detail
    except Exception as exc:
        _edge_log(f"高画质抓取异常: {exc!r}")
        _douyin_set_error(f"无头 Edge 抓取异常：{str(exc)[:80]}")
        return None
    finally:
        try:
            if ws is not None:
                ws.close()
        except Exception:
            pass
        if proc is not None:
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=4, creationflags=0x08000000,
                    )
                    try:
                        proc.wait(timeout=2)
                    except Exception:
                        pass
                else:
                    proc.terminate()
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            _DOUYIN_EDGE_SLOT.release()
        except Exception:
            pass


def _douyin_quality_label(short_side: int) -> str:
    if short_side >= 2000:
        return "4K"
    if short_side >= 1300:
        return "2K"
    if short_side >= 950:
        return "1080P"
    if short_side >= 650:
        return "720P"
    if short_side >= 500:
        return "540P"
    return f"{short_side}P"


def _douyin_detail_options(video: dict, duration):
    """把 detail.video.bit_rate 列表整理成去重后的清晰度选项（同分辨率只留码率最高的流）。"""
    buckets: dict = {}
    for br in (video.get("bit_rate") or []):
        if not isinstance(br, dict):
            continue
        pa = br.get("play_addr") or {}
        urls = [u for u in (pa.get("url_list") or []) if isinstance(u, str) and u.startswith("http")]
        if not urls:
            continue
        try:
            w = int(pa.get("width") or 0)
            h = int(pa.get("height") or 0)
        except Exception:
            continue
        if w <= 0 or h <= 0:
            continue
        short_side = min(w, h)
        size = pa.get("data_size")
        try:
            size = int(size) if size else None
        except Exception:
            size = None
        try:
            kbps = float(br.get("bit_rate") or 0) / 1000.0
        except Exception:
            kbps = 0.0
        if kbps <= 0 and size and duration:
            kbps = size * 8 / 1000.0 / float(duration)
        if kbps <= 0:
            continue
        if not size and duration:
            size = int(kbps * 1000.0 * float(duration) / 8.0)
        cand = {
            "url": urls[0], "w": w, "h": h, "short": short_side, "kbps": kbps, "size": size,
            "is_h265": bool(br.get("is_h265")), "fps": br.get("FPS"), "gear": br.get("gear_name") or "",
        }
        key = (w, h)
        prev = buckets.get(key)
        if prev is None or (cand["kbps"], cand["size"] or 0) > (prev["kbps"], prev["size"] or 0):
            buckets[key] = cand
    if not buckets:
        return [], {}
    items = sorted(buckets.values(), key=lambda x: (x["short"], x["kbps"]), reverse=True)
    chosen = []
    seen_labels = set()
    for it in items:
        label = _douyin_quality_label(it["short"])
        if label in seen_labels:
            continue
        seen_labels.add(label)
        chosen.append(it)
        if len(chosen) >= 5:
            break
    public_opts = []
    internal: dict = {}
    for idx, it in enumerate(chosen):
        oid = f"v{idx}"
        label = _douyin_quality_label(it["short"])
        codec = "H.265/HEVC" if it["is_h265"] else "H.264"
        bits = []
        if idx == 0:
            bits.append("最高画质")
        bits.append(codec)
        try:
            f = float(it["fps"]) if it["fps"] else 0
            if f >= 45:
                bits.append(f"{int(round(f))}fps")
        except Exception:
            pass
        bits.append(f"约 {_fmt_bitrate(it['kbps'])}")
        public_opts.append({
            "id": oid, "kind": "video", "label": label,
            "note": " · ".join(bits), "ext": "mp4", "size": it["size"],
            "recommended": idx == 0, "height": it["short"],
            "bitrate_kbps": int(round(it["kbps"])),
        })
        internal[oid] = {
            "id": oid, "kind": "video", "label": label, "ext": "mp4", "size": it["size"],
            "direct_url": it["url"],
            "http_headers": {"User-Agent": DESKTOP_UA, "Referer": "https://www.douyin.com/"},
        }
    return public_opts, internal


def parse_douyin(url: str, force_refresh: bool = False) -> dict:
    final = url
    html = ""
    try:
        final, _, _, body = fetch_raw(url, ua=MOBILE_UA, timeout=15)
        html = body.decode("utf-8", "replace")
    except Exception as exc:
        raise UserError(f"打开抖音链接失败：{exc}")
    item = _douyin_router_item(html)
    aweme_id = _douyin_aweme_id(final) or _douyin_aweme_id(url)
    if item is None:
        if aweme_id:
            try:
                _, _, _, body2 = fetch_raw(
                    f"https://www.iesdouyin.com/share/video/{aweme_id}/", ua=MOBILE_UA, timeout=15
                )
                html2 = body2.decode("utf-8", "replace")
                item = _douyin_router_item(html2)
                if item is not None:
                    html = html2
            except Exception:
                pass
    if item is None:
        low = (html or "").lower()
        if "verify" in low or "captcha" in low or "slide" in low and "verify" in low:
            raise UserError("抖音分享页触发了安全验证，请稍后重试")
        raise UserError("没解析到抖音作品信息，可能作品已删除、仅自己可见，或链接不是单条作品")

    aweme_id = str(item.get("aweme_id") or aweme_id or "")
    desc = (item.get("desc") or "").strip() or "抖音作品"
    author = ((item.get("author") or {}).get("nickname") or "").strip()
    video = item.get("video") or {}
    dur_ms = video.get("duration") or 0
    duration = int(round(dur_ms / 1000)) if dur_ms else None
    stats = item.get("statistics") or {}
    play_count = stats.get("play_count") or None
    if play_count == 0:
        play_count = None
    upload_date = None
    ct = item.get("create_time")
    if isinstance(ct, (int, float)) and ct > 0:
        upload_date = time.strftime("%Y-%m-%d", time.localtime(ct))
    webpage_url = f"https://www.douyin.com/video/{aweme_id}" if aweme_id else final
    cover_url = ""
    cover_list = (video.get("cover") or {}).get("url_list") or []
    if cover_list:
        cover_url = cover_list[0]

    images = item.get("images") or []
    gallery_urls = []
    if isinstance(images, list) and images:
        for img in images:
            if not isinstance(img, dict):
                continue
            urls = img.get("url_list") or img.get("download_url_list") or []
            if urls:
                gallery_urls.append(urls[0])
    if gallery_urls:
        # 抖音图集作品
        thumb_bytes, thumb_ct = None, None
        try:
            thumb_bytes, thumb_ct = fetch_bytes(gallery_urls[0], ua=MOBILE_UA, referer="https://www.douyin.com/")
        except Exception:
            pass
        if not thumb_bytes and cover_url:
            try:
                thumb_bytes, thumb_ct = fetch_bytes(cover_url, ua=MOBILE_UA, referer="https://www.douyin.com/")
            except Exception:
                pass
        n = len(gallery_urls)
        public_opts = [{
            "id": "g0", "kind": "gallery", "label": f"图集 · {n} 张",
            "note": "ZIP 打包下载", "ext": "zip", "size": None, "recommended": True,
            "count": n,
        }]
        internal = {"g0": {"id": "g0", "kind": "gallery", "label": f"图集 · {n} 张", "ext": "zip", "urls": gallery_urls}}
        result = {
            "data": {
                "kind": "gallery",
                "url": webpage_url,
                "info": {
                    "title": desc, "uploader": author, "duration": None,
                    "upload_date": upload_date, "view_count": play_count,
                    "extractor": "抖音", "webpage_url": webpage_url,
                },
                "options": public_opts,
                "gallery_count": n,
            },
            "internal_options": internal,
            "engine": "douyin",
            "source_url": url,
            "thumb": (thumb_bytes, thumb_ct) if thumb_bytes else None,
            "gallery_urls": gallery_urls,
        }
        return result

    play_addr = video.get("play_addr") or {}
    uri = play_addr.get("uri")
    if not uri:
        raise UserError("没找到抖音视频播放地址，该作品可能不支持下载")
    tier_urls = []
    for ratio, label in DOUYIN_TIERS:
        u = f"https://aweme.snssdk.com/aweme/v1/play/?video_id={uri}&ratio={ratio}&line=0"
        tier_urls.append((ratio, label, u))

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
    # 高画质通道：先快速移动端详情接口，再用无头 Edge 兜底（超时缩短为 8s），与三档体积探测并行
    detail_fut = pool.submit(fetch_douyin_detail_best, aweme_id, 8.0, force_refresh) if aweme_id else None
    futs = {pool.submit(_douyin_probe_size, u): label for _, label, u in tier_urls}
    sizes = {}
    for fut in concurrent.futures.as_completed(futs):
        label = futs[fut]
        try:
            sizes[label] = fut.result()
        except Exception:
            sizes[label] = None

    detail_video = None
    if detail_fut is not None:
        try:
            detail_video = detail_fut.result(timeout=10.5)
        except Exception:
            detail_video = None
    pool.shutdown(wait=False)

    public_opts = []
    internal = {}
    high_quality_ok = False
    if detail_video:
        public_opts, internal = _douyin_detail_options(detail_video, duration)
        high_quality_ok = bool(public_opts)
    if not public_opts:
        # 回退：免登录 play 接口三档（最高 1080P H.264）
        for idx, (ratio, label, u) in enumerate(tier_urls):
            oid = f"v{idx}"
            size = sizes.get(label)
            is_rec = label == "1080P"
            kbps = int(round(size * 8 / 1000 / duration)) if (size and duration) else 0
            note = "无水印原片" + (f" · 约 {_fmt_bitrate(kbps)}" if kbps else "")
            public_opts.append({
                "id": oid, "kind": "video", "label": label, "note": note,
                "ext": "mp4", "size": size, "recommended": is_rec, "height": int(label[:-1]),
                "bitrate_kbps": kbps or None,
            })
            internal[oid] = {
                "id": oid, "kind": "video", "label": label, "ext": "mp4",
                "size": size, "direct_url": u,
            }
    # 原声音频（MP3 转码）：优先用最高画质那条流做音源
    best_url = internal.get("v0", {}).get("direct_url") or tier_urls[0][2]
    public_opts.append({
        "id": "a0", "kind": "audio", "label": "原声音频", "note": "MP3 · 320 kbps 转码",
        "ext": "mp3", "size": None, "recommended": False,
    })
    v0_headers = internal.get("v0", {}).get("http_headers") or {
        "User-Agent": MOBILE_UA, "Referer": "https://www.douyin.com/"}
    internal["a0"] = {
        "id": "a0", "kind": "audio", "label": "原声音频", "ext": "mp3",
        "direct_url": best_url, "extract_audio": "mp3", "http_headers": v0_headers,
    }
    # 封面
    if cover_url:
        public_opts.append({
            "id": "c0", "kind": "cover", "label": "封面图", "note": "原图 WEBP",
            "ext": "webp", "size": None, "recommended": False,
        })
        internal["c0"] = {"id": "c0", "kind": "cover", "label": "封面图", "ext": "webp", "url": cover_url}

    thumb_bytes, thumb_ct = None, None
    if cover_url:
        try:
            thumb_bytes, thumb_ct = fetch_bytes(cover_url, ua=MOBILE_UA, referer="https://www.douyin.com/")
        except Exception:
            pass

    result = {
        "data": {
            "kind": "media",
            "url": webpage_url,
            "info": {
                "title": desc, "uploader": author, "duration": duration,
                "upload_date": upload_date, "view_count": play_count,
                "extractor": "抖音", "webpage_url": webpage_url,
            },
            "options": public_opts,
            "quality_fallback": not high_quality_ok,
            "quality_fallback_reason": (
                "" if high_quality_ok else
                "高画质通道暂不可用，已回退到免登录档位（最高 1080P H.264）。"
                + (f"原因：{_DOUYIN_EDGE_LAST_ERROR}。" if _DOUYIN_EDGE_LAST_ERROR else "")
                + "可点「重试高画质」重新抓取，或检查网络/代理后重试。"
            ),
        },
        "internal_options": internal,
        "engine": "douyin",
        "source_url": url,
        "thumb": (thumb_bytes, thumb_ct) if thumb_bytes else None,
        "gallery_urls": [],
    }
    return result


# ----------------------------------------------------------------------------
# 快手单条作品解析（借鉴 KS-Downloader：移动页 SSR 状态直出无水印多档清晰度）
# ----------------------------------------------------------------------------
KUAISHOU_PHOTO_RE = re.compile(r"/(?:short-video|fw/photo|photo|playback)/([0-9A-Za-z_-]{6,})")


def is_kuaishou_url(url: str) -> bool:
    h = host_of(url)
    if not any(k in h for k in ("kuaishou.com", "kuaishou.cn", "gifshow.com", "chenzhongtech.com")):
        return False
    try:
        path = urllib.parse.urlparse(url).path or ""
    except Exception:
        path = ""
    if "/profile/" in path:
        return False
    if KUAISHOU_PHOTO_RE.search(path):
        return True
    if h.startswith("v.") and len(path.strip("/")) >= 3:
        return True
    if h in ("www.kuaishou.com", "kuaishou.com") and path.startswith("/f/") and len(path) > 4:
        return True
    return False


def _resolve_kuaishou_url(url: str) -> str:
    """短链 / 分享码跳转成短剧作品长链；拿不到作品 ID 时原样返回。"""
    if KUAISHOU_PHOTO_RE.search(urllib.parse.urlparse(url).path or ""):
        return url
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": MOBILE_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        with urllib.request.urlopen(req, timeout=12) as r:
            return r.geturl() or url
    except Exception:
        return url


def _find_kuaishou_photo(obj):
    """在快手移动页 window.INIT_STATE 的各个缓存值里找含视频信息的 photo 对象。"""
    if isinstance(obj, dict):
        p = obj.get("photo")
        if isinstance(p, dict) and (p.get("mainMvUrls") or isinstance(p.get("manifest"), dict)):
            return p
        for v in obj.values():
            hit = _find_kuaishou_photo(v)
            if hit:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = _find_kuaishou_photo(v)
            if hit:
                return hit
    return None


def _extract_kuaishou_photo(html: str):
    m = re.search(r"window\.INIT_STATE\s*=\s*(\{.*?\})\s*;?\s*</script>", html or "", re.S)
    if not m:
        return None
    try:
        state = json.loads(m.group(1))
    except Exception:
        return None
    return _find_kuaishou_photo(state)


def parse_kuaishou(url: str) -> dict:
    final_url = _resolve_kuaishou_url(url)
    pm = KUAISHOU_PHOTO_RE.search(urllib.parse.urlparse(final_url).path or "")
    if not pm:
        raise UserError("快手链接无法识别：请粘贴作品分享链接（v.kuaishou.com 或 /short-video/ 开头）")
    photo_id = pm.group(1)
    page_url = f"https://m.gifshow.com/fw/photo/{photo_id}"
    try:
        _, _, _, raw = fetch_raw(page_url, ua=MOBILE_UA, referer="https://m.kuaishou.com/", timeout=15)
    except Exception as exc:
        raise UserError(f"快手作品页打开失败：{str(exc)[:120]}")
    photo = _extract_kuaishou_photo(raw.decode("utf-8", "replace"))
    if not photo:
        raise UserError("快手作品解析失败：作品可能已删除、需要登录或触发了验证")

    caption = str(photo.get("caption") or "").strip()
    title = re.sub(r"\s+", " ", caption).strip() or f"快手作品 {photo_id}"
    if len(title) > 120:
        title = title[:120].rstrip() + "…"
    author = str(photo.get("userName") or "").strip()
    ext_params = photo.get("ext_params") if isinstance(photo.get("ext_params"), dict) else {}
    duration_ms = photo.get("duration") or ext_params.get("video") or 0
    try:
        duration = int(round(float(duration_ms) / 1000.0)) if duration_ms else None
    except Exception:
        duration = None
    ts_ms = photo.get("timestamp")
    upload_date = None
    if isinstance(ts_ms, (int, float)) and ts_ms > 0:
        try:
            upload_date = time.strftime("%Y-%m-%d", time.localtime(ts_ms / 1000.0))
        except Exception:
            upload_date = None

    reps = []
    manifest = photo.get("manifest")
    if isinstance(manifest, dict):
        for a in manifest.get("adaptationSet") or []:
            if not isinstance(a, dict):
                continue
            for r in a.get("representation") or []:
                if not isinstance(r, dict) or not (r.get("url") or r.get("backupUrl")):
                    continue
                try:
                    h = int(r.get("height") or 0)
                except Exception:
                    h = 0
                url_r = r.get("url") or (r.get("backupUrl") or [None])[0]
                if not url_r:
                    continue
                reps.append({"raw": r, "height": h, "url": url_r})

    # 同一高度优先码率最高的那档（AVC/HEVC 混合时保留画质最高的一条）
    best_by_height = {}
    fallback_reps = []
    for item in reps:
        r = item["raw"]
        if item["height"] > 0:
            br = float(r.get("avgBitrate") or r.get("maxBitrate") or 0)
            cur = best_by_height.get(item["height"])
            if cur is None or br > cur[0]:
                best_by_height[item["height"]] = (br, item)
        else:
            fallback_reps.append(item)
    ordered = [best_by_height[h][1] for h in sorted(best_by_height.keys(), reverse=True)]
    ordered += fallback_reps
    if not ordered and photo.get("mainMvUrls"):
        for it in photo.get("mainMvUrls") or []:
            if isinstance(it, dict) and it.get("url"):
                ordered.append({"raw": {"avgBitrate": None}, "height": int(photo.get("height") or 0), "url": it["url"]})
                break

    if not ordered:
        raise UserError("快手作品里没有可下载的视频（图集作品暂不支持）")

    public_opts, internal = [], {}
    for idx, item in enumerate(ordered[:6]):
        r = item["raw"]
        h = item["height"]
        oid = f"v{idx}"
        codec_raw = str(r.get("videoCodec") or "").lower()
        codec = "H.265" if "hevc" in codec_raw or "h265" in codec_raw else ("H.264" if "avc" in codec_raw or "h264" in codec_raw else "")
        try:
            kbps = int(round(float(r.get("avgBitrate") or 0)))
            if not kbps and r.get("maxBitrate"):
                kbps = int(round(float(r.get("maxBitrate")) * 0.7))
        except Exception:
            kbps = 0
        fps = r.get("frameRate") or ext_params.get("interval")
        try:
            fps_int = int(round(float(fps))) if fps else None
        except Exception:
            fps_int = None
        note_bits = [x for x in (codec, f"{kbps} kbps" if kbps else "", f"{fps_int}fps" if fps_int and fps_int >= 45 else "", str(r.get("qualityLabel") or "")) if x]
        label = _height_label(h) if h else "原始画质"
        size = r.get("fileSize")
        try:
            size = int(size) if size else None
        except Exception:
            size = None
        public_opts.append({
            "id": oid, "kind": "video", "label": label,
            "note": ("推荐 · " if idx == 0 else "") + (" · ".join(note_bits) or "视频"),
            "ext": "mp4", "size": size, "recommended": idx == 0,
            "height": h or None, "fps": fps_int, "bitrate_kbps": kbps or None,
        })
        internal[oid] = {
            "id": oid, "kind": "video", "label": label, "ext": "mp4", "size": size,
            "direct_url": item["url"],
            "http_headers": {"User-Agent": MOBILE_UA, "Referer": "https://m.gifshow.com/"},
        }

    best = ordered[0]
    if FFMPEG_EXE:
        public_opts.append({
            "id": "a_mp3", "kind": "audio", "label": "音频 · MP3",
            "note": "320 kbps 转码", "ext": "mp3", "size": best["raw"].get("fileSize") or None,
            "recommended": False,
        })
        internal["a_mp3"] = {
            "id": "a_mp3", "kind": "audio", "label": "音频 · MP3", "ext": "mp3",
            "direct_url": best["url"],
            "http_headers": {"User-Agent": MOBILE_UA, "Referer": "https://m.gifshow.com/"},
        }

    cover_url = ""
    for c in photo.get("coverUrls") or []:
        if isinstance(c, dict) and c.get("url"):
            cover_url = c["url"]
            break
    thumb_bytes, thumb_ct = None, None
    if cover_url:
        public_opts.append({
            "id": "c0", "kind": "cover", "label": "封面图", "note": "原图 JPG",
            "ext": "jpg", "size": None, "recommended": False,
        })
        internal["c0"] = {"id": "c0", "kind": "cover", "label": "封面图", "ext": "jpg", "url": cover_url}
        try:
            thumb_bytes, thumb_ct = fetch_bytes(cover_url, ua=MOBILE_UA, referer="https://m.gifshow.com/", timeout=10)
        except Exception:
            pass

    webpage_url = f"https://www.kuaishou.com/short-video/{photo_id}"
    return {
        "data": {
            "kind": "media",
            "url": webpage_url,
            "info": {
                "id": photo_id,
                "title": title, "uploader": author, "duration": duration,
                "upload_date": upload_date, "view_count": photo.get("viewCount"),
                "extractor": "快手", "webpage_url": webpage_url,
            },
            "options": public_opts,
        },
        "internal_options": internal,
        "engine": "direct",
        "source_url": webpage_url,
        "thumb": (thumb_bytes, thumb_ct) if thumb_bytes else None,
        "gallery_urls": [],
    }


# ----------------------------------------------------------------------------
# 哔哩哔哩附加信息（多 P / 弹幕）
# ----------------------------------------------------------------------------
def resolve_short_url(url: str) -> str:
    if "b23.tv" not in host_of(url):
        return url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": DESKTOP_UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.geturl() or url
    except Exception:
        return url


def bilibili_meta(url: str):
    h = host_of(url)
    if "bilibili.com" not in h and "b23.tv" not in h:
        return None
    try:
        parsed = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(parsed.query)
        has_p = "p" in q
        try:
            page_param = max(1, int(q.get("p", ["1"])[0]))
        except Exception:
            page_param = 1
        bv = BILI_BV_RE.search(url)
        av = BILI_AV_RE.search(parsed.path or "")
        if not bv and not av:
            return None
        if bv:
            api = f"https://api.bilibili.com/x/web-interface/view?bvid={bv.group(1)}"
        else:
            api = f"https://api.bilibili.com/x/web-interface/view?aid={av.group(1)}"
        _, text = fetch_text(api, ua=DESKTOP_UA, referer="https://www.bilibili.com/", timeout=10)
        j = json.loads(text)
        if j.get("code") != 0 or not isinstance(j.get("data"), dict):
            return None
        data = j["data"]
        pages = data.get("pages") or []
        if not pages:
            pages = [{
                "page": 1, "part": data.get("title") or "",
                "cid": data.get("cid"), "duration": data.get("duration") or 0,
            }]
        cur = next((x for x in pages if x.get("page") == page_param), pages[0])
        return {
            "bvid": data.get("bvid") or (bv.group(1) if bv else ""),
            "aid": data.get("aid"),
            "title": data.get("title") or "",
            "owner": (data.get("owner") or {}).get("name") or "",
            "pic": data.get("pic") or "",
            "pages": pages,
            "cur": cur,
            "has_p": has_p,
            "page_param": page_param,
            "view": data.get("stat", {}).get("view") if isinstance(data.get("stat"), dict) else None,
        }
    except Exception:
        return None


def build_bili_playlist(meta: dict, source_url: str) -> dict:
    bvid = meta.get("bvid") or ""
    entries = []
    for p in meta["pages"]:
        page = p.get("page") or (len(entries) + 1)
        part = (p.get("part") or "").strip() or f"第 {page} 集"
        entries.append({
            "index": page,
            "title": f"P{page} · {part}",
            "duration": p.get("duration") or None,
            "url": f"https://www.bilibili.com/video/{bvid}?p={page}" if bvid else source_url,
        })
    return {
        "kind": "playlist",
        "url": source_url,
        "info": {
            "title": meta["title"] or "哔哩哔哩视频",
            "uploader": meta["owner"],
            "extractor": "哔哩哔哩",
            "webpage_url": source_url,
            "view_count": meta.get("view"),
            "thumbnail": meta.get("pic") or "",
        },
        "playlist": {
            "title": meta["title"] or "合集",
            "count": len(entries),
            "entries": entries,
        },
    }


# ----------------------------------------------------------------------------
# yt-dlp 解析
# ----------------------------------------------------------------------------
def nice_error(exc) -> str:
    msg = str(exc or "")
    msg = re.sub(r"^ERROR:\s*", "", msg).strip()
    low = msg.lower()
    if "sign in" in low or "login" in low or "cookies" in low or "logged-in" in low or "members-only" in low:
        return "该内容需要登录后才能访问，可在「设置」里填写 cookies.txt 后重试"
    if "unsupported url" in low:
        return "暂不支持这个链接，请确认粘贴的是完整视频页面链接"
    if "private" in low:
        return "该作品是私密内容，无法下载"
    if "not available" in low or "removed" in low or "404" in low or "does not exist" in low:
        return "作品不存在或已被删除"
    if "timed out" in low or "timeout" in low:
        return "请求超时，请检查网络后重试"
    if "certificate verify failed" in low or "ssl" in low:
        return "访问目标网站失败：证书校验未通过（可能被网络代理或安全软件拦截）"
    if "geo" in low and "restrict" in low:
        return "该内容有地区限制，当前网络无法访问"
    if "drm" in low:
        return "该内容受 DRM 保护，暂不支持下载"
    if "no video formats" in low or "requested format is not available" in low:
        return "没有找到可用的视频格式"
    return msg[:260] or "解析失败"


def _effective_cookie_file() -> str:
    """用户指定的 cookies.txt 优先；否则用应用内置 B 站扫码登录保存的 cookie。"""
    cf = get_settings().get("cookies_file") or ""
    if cf and Path(cf).is_file():
        return cf
    if BILI_COOKIE_FILE.is_file():
        return str(BILI_COOKIE_FILE)
    return ""


def _apply_ytdlp_cookie_opts(opts: dict) -> dict:
    """Cookies 优先级：用户指定的 cookies.txt > 浏览器 Cookie > B 站扫码登录 Cookie。"""
    s = get_settings()
    cf = (s.get("cookies_file") or "").strip()
    if cf and Path(cf).expanduser().is_file():
        opts["cookiefile"] = str(Path(cf).expanduser())
        return opts
    browser = (s.get("cookies_from_browser") or "").strip().lower()
    if browser in COOKIE_BROWSERS:
        opts["cookiesfrombrowser"] = (browser, None, None, None)
        return opts
    if BILI_COOKIE_FILE.is_file():
        opts["cookiefile"] = str(BILI_COOKIE_FILE)
    return opts


def _base_ytdlp_opts() -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "windowsfilenames": True,
        "socket_timeout": 20,
        "extractor_retries": 1,
        "retries": 2,
        "noprogress": True,
    }
    _apply_ytdlp_cookie_opts(opts)
    s = get_settings()
    if s.get("proxy"):
        opts["proxy"] = s["proxy"]
    return opts


def _fsize(f: dict):
    v = f.get("filesize") or f.get("filesize_approx")
    try:
        return int(v) if v else None
    except Exception:
        return None


def _fbitrate(f: dict, duration=None) -> float:
    """单个格式的码率（kbps）：优先用 yt-dlp 的 tbr，缺失时用 大小/时长 估算。"""
    tbr = f.get("tbr")
    try:
        if tbr and float(tbr) > 0:
            return float(tbr)
    except Exception:
        pass
    size = _fsize(f)
    try:
        d = float(duration or 0)
    except Exception:
        d = 0
    if size and d > 0:
        return size * 8 / 1000 / d
    return 0.0


def _fmt_bitrate(kbps) -> str:
    try:
        v = float(kbps or 0)
    except Exception:
        return ""
    if v <= 0:
        return ""
    if v >= 1000:
        txt = f"{v / 1000:.1f}".rstrip("0").rstrip(".")
        return f"{txt} Mbps"
    return f"{int(round(v))} kbps"


def _vcodec_rank(f: dict) -> int:
    vc = (f.get("vcodec") or "").lower()
    if vc.startswith("avc1") or "h264" in vc:
        return 0
    if vc.startswith("hev1") or vc.startswith("hvc1") or "hevc" in vc:
        return 1
    if vc.startswith("av01") or "av1" in vc:
        return 2
    if vc.startswith("vp9") or vc.startswith("vp09") or vc.startswith("vp8"):
        return 3
    return 4


def _codec_label(f: dict) -> str:
    vc = (f.get("vcodec") or "").lower()
    if vc.startswith("avc1") or "h264" in vc:
        return "H.264"
    if vc.startswith("hev1") or vc.startswith("hvc1") or "hevc" in vc:
        return "HEVC"
    if vc.startswith("av01") or "av1" in vc:
        return "AV1"
    if vc.startswith("vp9") or vc.startswith("vp09"):
        return "VP9"
    return ""


def _height_label(h: int) -> str:
    if h >= 2160:
        return "4K"
    if h >= 1440:
        return "2K"
    return f"{h}P"


def _thumb_extension(url: str) -> str:
    try:
        path = urllib.parse.urlparse(url).path.lower()
        for ext in ("jpg", "jpeg", "png", "webp", "gif"):
            if path.endswith("." + ext):
                return "jpg" if ext == "jpeg" else ext
    except Exception:
        pass
    return "jpg"


def build_ytdlp_result(info: dict, source_url: str, bm: dict = None) -> dict:
    formats = info.get("formats") or []
    audios = [
        f for f in formats
        if f.get("format_id") and f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")
    ]
    audios.sort(key=lambda f: ((f.get("abr") or 0), (_fsize(f) or 0)), reverse=True)
    best_audio = audios[0] if audios else None

    vids = [f for f in formats if f.get("format_id") and f.get("vcodec") not in (None, "none")]
    vonly = [f for f in vids if f.get("acodec") in (None, "none")]
    combined = [f for f in vids if f.get("acodec") not in (None, "none")]

    public_opts = []
    internal = {}

    try:
        duration = float(info.get("duration") or 0)
    except Exception:
        duration = 0.0
    heights = sorted({int(f["height"]) for f in vids if f.get("height")}, reverse=True)
    made = 0
    recommended_height = None
    if heights:
        # 默认推荐最高可用画质（码率优先，不再把推荐压到 1080P 以下）
        recommended_height = heights[0]

    for h in heights:
        if made >= 6:
            break
        v_c = [f for f in vonly if int(f.get("height") or 0) == h]
        c_c = [f for f in combined if int(f.get("height") or 0) == h]
        use_vonly = bool(v_c) and bool(best_audio) and bool(FFMPEG_EXE)
        if use_vonly:
            # 同一分辨率下优先码率最高的流（B 站「1080P 高码率」/60fps 会排在最前），再按编码兼容性排序
            v_c.sort(key=lambda f: (-_fbitrate(f, duration), _vcodec_rank(f), -(_fsize(f) or 0)))
            vf = v_c[0]
            selector = f"{vf['format_id']}+{best_audio['format_id']}"
            v_kbps = _fbitrate(vf, duration)
            a_kbps = _fbitrate(best_audio, duration)
            total_kbps = int(round(v_kbps + a_kbps)) if v_kbps else 0
            size = (_fsize(vf) or 0) + (_fsize(best_audio) or 0) or None
            merge_ext = "mp4" if (vf.get("ext") in ("mp4", "m4v", "mov")) else None
            note_bits = [_codec_label(vf) or "", "合并音视频"]
            ext = "mp4" if merge_ext == "mp4" else (vf.get("ext") or "mp4")
        elif c_c:
            c_c.sort(key=lambda f: (-_fbitrate(f, duration), _vcodec_rank(f), 0 if f.get("ext") == "mp4" else 1))
            vf = c_c[0]
            selector = vf["format_id"]
            size = _fsize(vf)
            total_kbps = int(round(_fbitrate(vf, duration)))
            merge_ext = None
            note_bits = [_codec_label(vf) or ""]
            ext = vf.get("ext") or "mp4"
        elif v_c:
            v_c.sort(key=lambda f: (-_fbitrate(f, duration), _vcodec_rank(f)))
            vf = v_c[0]
            selector = f"{vf['format_id']}+bestaudio/best" if FFMPEG_EXE else vf["format_id"]
            size = _fsize(vf)
            total_kbps = int(round(_fbitrate(vf, duration)))
            merge_ext = "mp4" if (vf.get("ext") in ("mp4", "m4v", "mov")) else None
            note_bits = [_codec_label(vf) or "", "仅视频" if not FFMPEG_EXE else "合并音视频"]
            ext = vf.get("ext") or "mp4"
        else:
            continue
        oid = f"v{h}"
        is_rec = h == recommended_height
        fps = vf.get("fps")
        if fps and float(fps) >= 45:
            note_bits.append(f"{int(round(float(fps)))}fps")
        br_txt = _fmt_bitrate(total_kbps)
        if br_txt:
            note_bits.append(br_txt)
        note = " · ".join([x for x in note_bits if x]) or "视频"
        if is_rec:
            note = "推荐 · " + note
        fps_val = None
        try:
            fps_val = int(round(float(fps))) if fps else None
        except Exception:
            fps_val = None
        public_opts.append({
            "id": oid, "kind": "video", "label": _height_label(h),
            "note": note, "ext": ext, "size": size, "recommended": is_rec,
            "height": h, "fps": fps_val, "bitrate_kbps": total_kbps or None,
        })
        internal[oid] = {
            "id": oid, "kind": "video", "label": _height_label(h), "ext": ext,
            "size": size, "selector": selector, "merge_ext": merge_ext,
        }
        made += 1

    if not public_opts:
        ext_raw = str(info.get("extractor_key") or info.get("extractor") or "").lower()
        if not vids and ("xiaohongshu" in ext_raw or "红书" in ext_raw):
            raise UserError("这篇小红书笔记没有可下载的视频（纯图文笔记暂不支持）")
        # 兜底：站点没有提供高度信息
        vids_sorted = sorted(vids, key=lambda f: (-(_fsize(f) or 0), -(f.get("tbr") or 0)))
        if vids_sorted:
            vf = vids_sorted[0]
            selector = vf["format_id"]
            if vf.get("acodec") in (None, "none") and FFMPEG_EXE:
                selector = f"{vf['format_id']}+bestaudio/best"
            oid = "v0"
            label = vf.get("format_note") or "最佳画质"
            size = _fsize(vf)
            public_opts.append({
                "id": oid, "kind": "video", "label": label, "note": _codec_label(vf) or "视频",
                "ext": vf.get("ext") or "mp4", "size": size, "recommended": True,
            })
            internal[oid] = {
                "id": oid, "kind": "video", "label": label, "ext": vf.get("ext") or "mp4",
                "size": size, "selector": selector, "merge_ext": "mp4" if vf.get("ext") == "mp4" else None,
            }
        else:
            oid = "v0"
            public_opts.append({
                "id": oid, "kind": "video", "label": "最佳画质", "note": "自动选择",
                "ext": "mp4", "size": None, "recommended": True,
            })
            internal[oid] = {
                "id": oid, "kind": "video", "label": "最佳画质", "ext": "mp4",
                "size": None, "selector": "bestvideo*+bestaudio/best" if FFMPEG_EXE else "best",
                "merge_ext": "mp4",
            }
    else:
        # 如果前 6 个里没有推荐的（极端情况），把最高的标记为推荐
        if not any(o.get("recommended") for o in public_opts):
            public_opts[0]["recommended"] = True

    # ---- 音频选项 ----
    if best_audio:
        aext = best_audio.get("ext") or "m4a"
        abr = best_audio.get("abr")
        note = f"{int(round(abr))} kbps" if abr else "原声音频"
        public_opts.append({
            "id": "a0", "kind": "audio", "label": f"原声音频 ({aext.upper()})",
            "note": note, "ext": aext, "size": _fsize(best_audio), "recommended": False,
        })
        internal["a0"] = {
            "id": "a0", "kind": "audio", "label": f"原声音频 ({aext.upper()})", "ext": aext,
            "size": _fsize(best_audio), "selector": best_audio["format_id"],
        }
    if FFMPEG_EXE:
        public_opts.append({
            "id": "a_mp3", "kind": "audio", "label": "音频 · MP3",
            "note": "320 kbps 转码", "ext": "mp3",
            "size": _fsize(best_audio) if best_audio else None, "recommended": not best_audio,
        })
        internal["a_mp3"] = {
            "id": "a_mp3", "kind": "audio", "label": "音频 · MP3", "ext": "mp3",
            "size": _fsize(best_audio) if best_audio else None,
            "selector": best_audio["format_id"] if best_audio else "bestaudio/best",
            "extract_audio": "mp3",
        }

    # ---- 封面 ----
    thumb_url = info.get("thumbnail") or ""
    if not thumb_url:
        ths = [t for t in (info.get("thumbnails") or []) if t.get("url")]
        if ths:
            thumb_url = ths[-1]["url"]
    if thumb_url:
        cext = _thumb_extension(thumb_url)
        public_opts.append({
            "id": "c0", "kind": "cover", "label": "封面图", "note": f"原图 {cext.upper()}",
            "ext": cext, "size": None, "recommended": False,
        })
        internal["c0"] = {"id": "c0", "kind": "cover", "label": "封面图", "ext": cext, "url": thumb_url}

    # ---- 字幕 ----
    subs = info.get("subtitles") or {}
    if isinstance(subs, dict):
        langs = []
        # 优先中文
        def lang_rank(l):
            ll = l.lower()
            if ll in ("zh-hans", "zh-cn", "zh", "ai-zh"):
                return 0
            if ll.startswith("zh"):
                return 1
            return 2
        for lang in sorted(subs.keys(), key=lang_rank):
            tracks = subs.get(lang) or []
            if tracks:
                langs.append(lang)
        for i, lang in enumerate(langs[:4]):
            oid = f"sub_{i}"
            public_opts.append({
                "id": oid, "kind": "subtitle", "label": f"字幕 · {lang}",
                "note": "SRT 字幕", "ext": "srt", "size": None, "recommended": False,
            })
            internal[oid] = {
                "id": oid, "kind": "subtitle", "label": f"字幕 · {lang}", "ext": "srt",
                "subtitle_lang": lang,
            }

    # ---- B 站弹幕 ----
    if bm and bm.get("cur") and bm["cur"].get("cid"):
        cid = bm["cur"]["cid"]
        public_opts.append({
            "id": "dm", "kind": "danmaku", "label": "弹幕", "note": "XML 原文件",
            "ext": "xml", "size": None, "recommended": False,
        })
        internal["dm"] = {"id": "dm", "kind": "danmaku", "label": "弹幕", "ext": "xml", "cid": cid}

    # ---- 封面图缓存到会话 ----
    thumb_bytes, thumb_ct = None, None
    if thumb_url:
        ref = "https://www.bilibili.com/" if "hdslb.com" in thumb_url else None
        for ua_try in (DESKTOP_UA, MOBILE_UA):
            try:
                thumb_bytes, thumb_ct = fetch_bytes(thumb_url, ua=ua_try, referer=ref, timeout=8)
                break
            except Exception:
                continue

    # ---- 基本信息 ----
    title = (info.get("title") or "未命名视频").strip()
    uploader = (info.get("uploader") or info.get("channel") or info.get("creator") or "").strip()
    duration = info.get("duration")
    try:
        duration = int(round(float(duration))) if duration else None
    except Exception:
        duration = None
    upload_date = info.get("upload_date") or ""
    if isinstance(upload_date, str) and len(upload_date) == 8 and upload_date.isdigit():
        upload_date = f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}"
    else:
        upload_date = None
    view_count = info.get("view_count")
    if not view_count and bm:
        view_count = bm.get("view")
    extractor = info.get("extractor_key") or info.get("extractor") or ""
    if bm:
        extractor = "哔哩哔哩"
        if bm.get("owner") and not uploader:
            uploader = bm["owner"]
    webpage_url = info.get("webpage_url") or source_url

    return {
        "data": {
            "kind": "media",
            "url": webpage_url,
            "info": {
                "id": info.get("id") or "",
                "title": title,
                "uploader": uploader,
                "duration": duration,
                "upload_date": upload_date,
                "view_count": view_count,
                "extractor": extractor,
                "webpage_url": webpage_url,
            },
            "options": public_opts,
        },
        "internal_options": internal,
        "engine": "ytdlp",
        "source_url": source_url,
        "thumb": (thumb_bytes, thumb_ct) if thumb_bytes else None,
        "gallery_urls": [],
    }


def parse_ytdlp(url: str, bm: dict = None) -> dict:
    if yt_dlp is None:
        raise UserError("缺少 yt-dlp 依赖，请重新运行 start.bat 安装依赖")
    opts = _base_ytdlp_opts()
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except DownloadError as exc:
        raise UserError(nice_error(exc))
    except UserError:
        raise
    except Exception as exc:
        raise UserError(nice_error(exc))
    if not info:
        raise UserError("没解析到任何内容")
    if info.get("_type") == "playlist":
        entries = []
        for i, e in enumerate((info.get("entries") or [])[:60]):
            if not e:
                continue
            entries.append({
                "index": i + 1,
                "title": e.get("title") or f"第 {i + 1} 个视频",
                "duration": e.get("duration"),
                "url": e.get("webpage_url") or e.get("url") or "",
            })
        if entries:
            return {
                "kind": "playlist",
                "url": url,
                "info": {
                    "title": info.get("title") or "合集",
                    "uploader": info.get("uploader") or "",
                    "extractor": info.get("extractor_key") or info.get("extractor") or "",
                    "webpage_url": url,
                    "view_count": info.get("view_count"),
                    "thumbnail": info.get("thumbnail") or "",
                },
                "playlist": {"title": info.get("title") or "合集", "count": len(entries), "entries": entries},
            }
        raise UserError("合集里没有可解析的视频")
    if info.get("entries"):
        entries = [e for e in info["entries"] if e]
        if entries:
            info = entries[0]
    return build_ytdlp_result(info, url, bm)


def _homepage_limit() -> int:
    try:
        v = int(get_settings().get("homepage_items") or 30)
    except Exception:
        v = 30
    return max(1, min(100, v))


def _homepage_ytdlp_error(exc, hp: dict) -> str:
    msg = str(exc or "")
    low = msg.lower()
    platform = (hp or {}).get("platform") or ""
    if platform == "bilibili" and any(k in low for k in ("352", "401", "412", "rejected", "blocked", "risk")):
        return "B 站主页被风控拦截：请先在「设置 → 账号」扫码登录 B 站后再试，或稍后重试"
    if "sign in" in low or "login" in low or "cookies" in low or "logged-in" in low:
        return "该主页需要登录后查看：可在「设置 → 账号」填写 cookies.txt 后重试"
    if "unsupported url" in low:
        return "暂不支持这个主页批量解析：支持 B 站 UP 主/合集、小红书/抖音主页，以及 yt-dlp 原生频道/播放列表"
    if "blocked" in low or "412" in low or "风控" in low:
        return "目标站点拒绝访问（可能触发风控），请稍后重试或登录后再试"
    return nice_error(exc)


def _parse_homepage_ytdlp(url: str, hp: dict, limit: int) -> dict:
    if yt_dlp is None:
        raise UserError("缺少 yt-dlp 依赖，请重新安装依赖")
    opts = _base_ytdlp_opts()
    opts["noplaylist"] = False
    opts["playlistend"] = limit
    opts["extract_flat"] = "in_playlist"
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            raw = ydl.extract_info(url, download=False)
    except DownloadError as exc:
        raise UserError(_homepage_ytdlp_error(exc, hp))
    except UserError:
        raise
    except Exception as exc:
        raise UserError(_homepage_ytdlp_error(exc, hp))
    if not raw or raw.get("_type") != "playlist":
        raise UserError("没解析到可批量下载的作品列表，请确认粘贴的是主页、频道或列表链接")
    entries = []
    for e in (raw.get("entries") or []):
        if not isinstance(e, dict):
            continue
        if len(entries) >= limit:
            break
        if e.get("_type") == "playlist":
            continue
        entry_url = str(e.get("webpage_url") or e.get("url") or "").strip()
        if not entry_url.startswith("http"):
            continue
        if homepages.detect_homepage(entry_url):
            # 嵌套合集 / 列表不当作单个作品，避免重复展开
            continue
        title = str(e.get("title") or "").strip()
        if not title:
            eid = str(e.get("id") or "").strip()
            if not eid:
                m = re.search(r"/(BV[0-9A-Za-z]{4,}|av\d+)", entry_url)
                if m:
                    eid = m.group(1)
            title = f"视频 {eid}" if eid else f"作品 {len(entries) + 1}"
        entries.append({
            "index": len(entries) + 1,
            "title": title[:120],
            "duration": e.get("duration"),
            "url": entry_url,
        })
    if not entries:
        raise UserError("主页里没有可下载的作品（可能为空、需要登录，或被站点风控拦截）")
    label = hp.get("label") or "主页作品"
    raw_title = str(raw.get("title") or raw.get("uploader") or raw.get("channel") or "").strip()
    if not raw_title:
        raw_title = label
    elif raw_title.isdigit():
        raw_title = f"{label} {raw_title}"
    notice = ""
    if hp.get("platform") == "bilibili":
        notice = "B 站主页列表通过投稿接口获取，遇到风控时请先扫码登录 B 站。"
    res = homepages.make_playlist_result(
        platform=hp.get("platform") or "ytdlp",
        label=label,
        title=raw_title[:120],
        entries=entries,
        source_url=url,
        limit=limit,
        experimental=False,
        notice=notice,
    )
    uploader = str(raw.get("uploader") or raw.get("channel") or "").strip()
    if uploader:
        res["info"]["uploader"] = uploader
    thumb = str(raw.get("thumbnail") or "").strip()
    if thumb:
        res["info"]["thumbnail"] = thumb
    return res


def parse_homepage(url: str, hp: dict, progress_cb=None, cancel_event=None) -> dict:
    platform = (hp or {}).get("platform") or ""
    limit = _homepage_limit()
    if platform in ("xiaohongshu", "douyin"):
        return parse_profile_with_browser(url, hp, min(limit, 50), progress_cb=progress_cb, cancel_event=cancel_event)
    if platform == "kuaishou":
        raise UserError("快手主页批量暂不支持；快手单条作品可直接粘贴分享链接下载")
    if progress_cb:
        progress_cb({"found": 0, "limit": limit, "message": "正在获取主页列表…"})
    if cancel_event and cancel_event.is_set():
        raise HomepageCancelled()
    res = _parse_homepage_ytdlp(url, hp, limit)
    if progress_cb:
        n = len(((res or {}).get("playlist") or {}).get("entries") or [])
        progress_cb({"found": n, "limit": limit, "message": f"已获取 {n} 个作品"})
    return res


def parse_any(raw_text: str, force_refresh: bool = False) -> dict:
    url = extract_url(raw_text)
    if not url:
        raise UserError("没识别到链接，请粘贴视频链接或者 App 的分享文案")
    if len(url) > 2048:
        raise UserError("链接太长了，请检查是否粘贴完整")
    hp = homepages.detect_homepage(url)
    if not hp and homepages.is_profile_short_url(url):
        resolved = homepages.resolve_short_url(url)
        if resolved and resolved != url:
            hp2 = homepages.detect_homepage(resolved)
            if hp2:
                url, hp = resolved, hp2
    if hp:
        return decorate_playlist_result(parse_homepage(url, hp))
    if is_douyin_url(url):
        result = parse_douyin(url, force_refresh=force_refresh)
        return finish_media_session(result)
    if is_kuaishou_url(url):
        result = parse_kuaishou(url)
        return finish_media_session(result)
    bm = None
    if "bilibili.com" in host_of(url) or "b23.tv" in host_of(url):
        resolved = resolve_short_url(url)
        bm = bilibili_meta(resolved)
        if bm and len(bm["pages"]) > 1 and not bm["has_p"]:
            return decorate_playlist_result(build_bili_playlist(bm, url))
        # b23 短链解析成标准链接后再交给 yt-dlp，更稳
        if resolved and resolved != url and "bilibili.com" in host_of(resolved):
            result = parse_ytdlp(resolved, bm)
            result["source_url"] = url
            return finish_media_session(result)
    result = parse_ytdlp(url, bm)
    if isinstance(result, dict) and result.get("kind") == "playlist":
        return decorate_playlist_result(result)
    return finish_media_session(result)


MAX_BATCH_LINKS = 10
MAX_BATCH_ITEMS = 24
MAX_PLAYLIST_EXPAND = 20


def _batch_error_text(exc) -> str:
    msg = str(exc) or exc.__class__.__name__
    return msg[:260]


def parse_batch(raw_text: str, force_refresh: bool = False, progress_cb=None, cancel_event=None) -> dict:
    """多链接批量解析：一次粘贴多条链接/分享文案，逐条解析；遇到合集自动展开为分P条目。

    - 链接/结果上限来自设置（默认 10 条链接、24 条结果、合集最多展开 20 个分P）；
    - 单条失败不影响其它条目，失败项带 error 文本；
    - progress_cb 用于异步进度显示，cancel_event 用于中途取消。
    """
    urls = extract_urls(raw_text)
    if not urls:
        raise UserError("没识别到链接，请粘贴视频链接或者 App 的分享文案")
    s = get_settings()
    max_links = max(1, int(s.get("batch_links") or MAX_BATCH_LINKS))
    max_items = max(1, int(s.get("batch_items") or MAX_BATCH_ITEMS))
    truncated = False
    if len(urls) > max_links:
        urls = urls[:max_links]
        truncated = True
    total_links = len(urls)

    def work(u: str) -> list:
        try:
            res = parse_any(u, force_refresh=force_refresh)
        except Exception as exc:
            return [{"ok": False, "source_url": u, "title": u, "error": _batch_error_text(exc)}]
        if res.get("kind") == "playlist":
            pl = res.get("playlist") or {}
            entries = pl.get("entries") or []
            pl_title = pl.get("title") or (res.get("info") or {}).get("title") or "合集"
            out = []
            for e in entries[:MAX_PLAYLIST_EXPAND]:
                if cancel_event and cancel_event.is_set():
                    break
                e = e or {}
                entry_url = str(e.get("url") or "")
                e_title = str(e.get("title") or entry_url)
                try:
                    if not entry_url:
                        raise UserError("分P缺少链接")
                    sub = parse_any(entry_url, force_refresh=force_refresh)
                    if sub.get("kind") == "playlist":
                        raise UserError("嵌套合集暂不支持批量展开")
                    out.append({"ok": True, "source_url": entry_url, "entry_title": e_title,
                                "title": (sub.get("info") or {}).get("title") or e_title, "result": sub,
                                "playlist_title": pl_title, "playlist_index": e.get("index"),
                                "playlist_count": len(entries)})
                except Exception as exc:
                    out.append({"ok": False, "source_url": entry_url, "title": e_title, "error": _batch_error_text(exc)})
            if not out:
                return [{"ok": False, "source_url": u, "title": pl_title, "error": "合集里没有可解析的分P"}]
            return out
        return [{"ok": True, "source_url": u,
                 "title": (res.get("info") or {}).get("title") or u, "result": res}]

    items = []
    done = 0
    if progress_cb:
        progress_cb({"phase": "start", "total_links": total_links, "done_links": 0, "partial": 0})
    results_by_fut = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futs = [pool.submit(work, u) for u in urls]
        for fut in concurrent.futures.as_completed(futs):
            if cancel_event and cancel_event.is_set():
                for f in futs:
                    f.cancel()
                raise UserError("已取消批量解析")
            results_by_fut[fut] = fut.result()
            done += 1
            if progress_cb:
                progress_cb({"phase": "progress", "total_links": total_links, "done_links": done,
                             "partial": sum(len(results_by_fut[f]) for f in results_by_fut)})
    # 按用户原始链接顺序组装结果（as_completed 只用于进度）
    for fut in futs:
        if cancel_event and cancel_event.is_set():
            raise UserError("已取消批量解析")
        group = results_by_fut.get(fut, [])
        if len(items) + len(group) > max_items:
            group = group[:max(0, max_items - len(items))]
            truncated = True
        items.extend(group)
        if len(items) >= max_items:
            if any(results_by_fut.get(f) for f in futs[futs.index(fut) + 1:]):
                truncated = True
            break
    if cancel_event and cancel_event.is_set():
        raise UserError("已取消批量解析")
    return {
        "items": items,
        "total": len(items),
        "truncated": truncated,
        "message": f"已解析 {len(items)} 条" + ("（超出上限的部分已省略）" if truncated else ""),
    }


_batches_lock = threading.RLock()
_batches = {}
_batch_events = {}


def _public_batch_state(st: dict) -> dict:
    out = {k: v for k, v in st.items() if not k.startswith("_")}
    if out.get("status") == "running" and "items" in out:
        out = dict(out)
        out["items"] = []
    return out


def start_batch_parse(raw_text: str) -> dict:
    urls = extract_urls(raw_text)
    if not urls:
        raise UserError("没识别到链接，请粘贴视频链接或者 App 的分享文案")
    max_links = max(1, int(get_settings().get("batch_links") or MAX_BATCH_LINKS))
    bid = uuid.uuid4().hex[:12]
    ev = threading.Event()
    st = {
        "id": bid,
        "status": "running",
        "total_links": min(len(urls), max_links),
        "done_links": 0,
        "items": [],
        "total": 0,
        "truncated": len(urls) > max_links,
        "message": f"正在解析 0/{min(len(urls), max_links)}…",
        "error": None,
        "created_at": now_ts(),
    }
    with _batches_lock:
        _batches[bid] = st
        _batch_events[bid] = ev
        # 清理 30 分钟前的旧批次
        cutoff = now_ts() - 1800
        for k in [k for k, v in _batches.items() if v.get("created_at", 0) < cutoff]:
            _batches.pop(k, None)
            _batch_events.pop(k, None)

    def progress_cb(info):
        with _batches_lock:
            st = _batches.get(bid)
            if not st:
                return
            st["done_links"] = info.get("done_links", 0)
            st["total_links"] = info.get("total_links", st["total_links"])
            st["message"] = f"正在解析 {st['done_links']}/{st['total_links']} 个链接…"

    def run():
        try:
            res = parse_batch(raw_text, progress_cb=progress_cb, cancel_event=ev)
            with _batches_lock:
                st = _batches.get(bid)
                if st:
                    st.update({"status": "done", "items": res["items"], "total": res["total"],
                               "truncated": res["truncated"], "message": res["message"],
                               "done_links": st.get("total_links", 0)})
        except Exception as exc:
            with _batches_lock:
                st = _batches.get(bid)
                if st:
                    if ev.is_set() or "取消" in str(exc):
                        st["status"] = "cancelled"
                        st["error"] = "已取消批量解析"
                        st["message"] = "已取消批量解析"
                    else:
                        st["status"] = "error"
                        st["error"] = _batch_error_text(exc)
                        st["message"] = st["error"]

    threading.Thread(target=run, name=f"batch-{bid}", daemon=True).start()
    return {"batch_id": bid, "state": _public_batch_state(st)}


def get_batch_state(batch_id: str) -> dict:
    with _batches_lock:
        st = _batches.get(batch_id)
        if not st:
            raise UserError("批量解析任务不存在或已过期")
        return _public_batch_state(st)


def cancel_batch_parse(batch_id: str) -> dict:
    with _batches_lock:
        st = _batches.get(batch_id)
        if not st:
            raise UserError("批量解析任务不存在或已过期")
        ev = _batch_events.get(batch_id)
        if ev:
            ev.set()
        if st.get("status") == "running":
            st["message"] = "正在取消批量解析…"
        return _public_batch_state(st)


# ----------------------------------------------------------------------------
# 主页抓取 / 合集入队：后台任务（实时进度、取消、失败重试）
# ----------------------------------------------------------------------------
_homepage_tasks_lock = threading.RLock()
_homepage_tasks = {}
_homepage_events = {}
_playlist_tasks_lock = threading.RLock()
_playlist_tasks = {}
_playlist_events = {}


def _prune_old_tasks(store: dict, keep: int = 20) -> None:
    if len(store) <= keep:
        return
    items = sorted(store.items(), key=lambda kv: kv[1].get("created_at") or 0)
    for tid, st in items[: len(store) - keep]:
        if st.get("status") != "running":
            store.pop(tid, None)


def start_homepage_parse(raw_text: str) -> dict:
    """主页批量解析异步任务：立即返回任务 ID，前端轮询抓取数量并支持取消。"""
    url = extract_url(raw_text)
    if not url:
        raise UserError("请先输入主页链接或分享文案")
    hp = homepages.detect_homepage(url)
    if not hp and homepages.is_profile_short_url(url):
        resolved = homepages.resolve_short_url(url)
        if resolved and resolved != url:
            hp2 = homepages.detect_homepage(resolved)
            if hp2:
                url, hp = resolved, hp2
    if not hp:
        raise UserError("不是主页链接，请直接解析视频链接")
    limit = _homepage_limit()
    tid = uuid.uuid4().hex[:10]
    ev = threading.Event()
    st = {
        "id": tid, "status": "running", "found": 0, "limit": limit,
        "message": "正在准备抓取主页…", "result": None, "error": None, "created_at": now_ts(),
    }
    with _homepage_tasks_lock:
        _prune_old_tasks(_homepage_tasks)
        _homepage_tasks[tid] = st
        _homepage_events[tid] = ev

    def progress(info):
        if not isinstance(info, dict):
            return
        with _homepage_tasks_lock:
            if st.get("status") != "running":
                return
            try:
                st["found"] = int(info.get("found") or 0)
                lim = info.get("limit")
                if lim:
                    st["limit"] = int(lim)
            except Exception:
                pass
            if info.get("message"):
                st["message"] = str(info.get("message"))

    def run():
        try:
            res = parse_homepage(url, hp, progress_cb=progress, cancel_event=ev)
            res = decorate_playlist_result(res)
            with _homepage_tasks_lock:
                st["result"] = res
                st["found"] = len(((res or {}).get("playlist") or {}).get("entries") or [])
                st["status"] = "done"
                st["message"] = f"共 {st['found']} 个作品"
        except HomepageCancelled:
            with _homepage_tasks_lock:
                st["status"] = "cancelled"
                st["message"] = "已取消"
        except Exception as exc:
            with _homepage_tasks_lock:
                st["status"] = "error"
                st["error"] = _batch_error_text(exc)
                st["message"] = st["error"]
        finally:
            with _homepage_tasks_lock:
                _homepage_events.pop(tid, None)

    threading.Thread(target=run, name=f"homepage-{tid}", daemon=True).start()
    with _homepage_tasks_lock:
        return dict(st)


def get_homepage_task(task_id: str) -> dict:
    with _homepage_tasks_lock:
        st = _homepage_tasks.get(task_id)
        if not st:
            raise UserError("主页解析任务不存在或已过期")
        return dict(st)


def cancel_homepage_task(task_id: str) -> dict:
    with _homepage_tasks_lock:
        st = _homepage_tasks.get(task_id)
        if not st:
            raise UserError("主页解析任务不存在或已过期")
        ev = _homepage_events.get(task_id)
        if ev:
            ev.set()
        if st.get("status") == "running":
            st["message"] = "正在取消…"
        return dict(st)


def _preview_unique_playlist_entries(entries) -> list:
    cleaned = []
    seen = set()
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        u = str(e.get("url") or "").strip()
        if not u or u in seen:
            continue
        seen.add(u)
        cleaned.append({"url": u, "title": str(e.get("title") or u), "index": e.get("index")})
    return cleaned


def start_playlist_jobs(entries, folder: str = "", skip_downloaded: bool = True) -> dict:
    """合集/主页一键入队异步任务：逐项回传进度，可取消，返回成功/跳过/失败明细供重试。"""
    if not isinstance(entries, list):
        raise UserError("缺少合集分P列表")
    cleaned = _preview_unique_playlist_entries(entries)
    if not cleaned:
        raise UserError("合集里没有可下载的分P")
    max_jobs = int(get_settings().get("playlist_jobs") or MAX_PLAYLIST_JOBS)
    cleanup = [dict(x) for x in entries if isinstance(x, dict)]
    planned = min(len(cleaned), max_jobs)
    tid = uuid.uuid4().hex[:10]
    ev = threading.Event()
    st = {
        "id": tid, "status": "running", "done": 0, "total": planned, "current_title": "",
        "message": "正在准备入队…", "result": None, "error": None,
        "added": [], "failed": [], "skipped": [], "truncated": len(cleaned) > max_jobs,
        "created_at": now_ts(),
    }
    with _playlist_tasks_lock:
        _prune_old_tasks(_playlist_tasks)
        _playlist_tasks[tid] = st
        _playlist_events[tid] = ev

    def progress(pos, total, title, outcome):
        with _playlist_tasks_lock:
            if st.get("status") != "running":
                return
            st["done"] = int(pos)
            st["total"] = int(total)
            st["current_title"] = str(title or "")
            st["message"] = f"正在加入 {int(pos)}/{int(total)}…"

    def run():
        try:
            res = add_playlist_jobs(entries, folder=folder, skip_downloaded=skip_downloaded,
                                    progress_cb=progress, cancel_event=ev)
            with _playlist_tasks_lock:
                st["result"] = res
                st["added"] = res.get("added") or []
                st["failed"] = res.get("failed") or []
                st["skipped"] = res.get("skipped") or []
                st["total"] = res.get("total") or st["total"]
                st["truncated"] = bool(res.get("truncated"))
                st["status"] = "cancelled" if res.get("cancelled") else "done"
                st["message"] = "已取消" if res.get("cancelled") else f"已加入 {len(st['added'])} 个"
                st["done"] = len(st["added"]) + len(st["failed"]) + len(st["skipped"])
        except Exception as exc:
            with _playlist_tasks_lock:
                st["status"] = "error"
                st["error"] = _batch_error_text(exc)
                st["message"] = st["error"]
        finally:
            with _playlist_tasks_lock:
                _playlist_events.pop(tid, None)

    threading.Thread(target=run, name=f"playlist-{tid}", daemon=True).start()
    with _playlist_tasks_lock:
        return dict(st)


def get_playlist_task(task_id: str) -> dict:
    with _playlist_tasks_lock:
        st = _playlist_tasks.get(task_id)
        if not st:
            raise UserError("合集入队任务不存在或已过期")
        return dict(st)


def cancel_playlist_task(task_id: str) -> dict:
    with _playlist_tasks_lock:
        st = _playlist_tasks.get(task_id)
        if not st:
            raise UserError("合集入队任务不存在或已过期")
        ev = _playlist_events.get(task_id)
        if ev:
            ev.set()
        if st.get("status") == "running":
            st["message"] = "正在取消…"
        return dict(st)


def finish_media_session(result: dict) -> dict:
    sess = create_session({
        "engine": result["engine"],
        "source_url": result["source_url"],
        "internal_options": result["internal_options"],
        "data": result["data"],
        "thumb": result.get("thumb"),
        "gallery_urls": result.get("gallery_urls") or [],
    })
    out = dict(result["data"])
    out["sid"] = sess["sid"]
    out["has_thumb"] = bool(result.get("thumb"))
    rec = get_download_record(result.get("source_url") or out.get("url") or "", out.get("info") or {})
    out["downloaded"] = bool(rec)
    if rec:
        out["downloaded_at"] = rec.get("ts")
        out["downloaded_file"] = rec.get("filename") or ""
    return out


def decorate_playlist_result(res: dict) -> dict:
    """给合集 / 主页结果的每个条目补上「已下载」标记与计数。"""
    if not isinstance(res, dict) or res.get("kind") != "playlist":
        return res
    pl = res.get("playlist")
    if not isinstance(pl, dict):
        return res
    done = 0
    for e in pl.get("entries") or []:
        if not isinstance(e, dict):
            continue
        rec = get_download_record(e.get("url") or "")
        e["downloaded"] = bool(rec)
        if rec:
            e["downloaded_at"] = rec.get("ts")
            done += 1
    res["downloaded_count"] = done
    return res


# ----------------------------------------------------------------------------
# 任务与队列
# ----------------------------------------------------------------------------
_jobs_lock = threading.RLock()
_jobs = []
_last_save = 0.0
_payloads = {}  # job_id -> 运行所需内部数据（仅内存）
_cancel_events = {}
_manager_stop = threading.Event()
_manager_wake = threading.Event()
_dispatch_thread = None


def save_jobs(force: bool = False) -> None:
    global _last_save
    with _jobs_lock:
        t = time.time()
        if not force and t - _last_save < 1.2:
            return
        _last_save = t
        try:
            atomic_write_json(JOBS_FILE, [dict(j) for j in _jobs])
        except Exception:
            traceback.print_exc()


def public_job(job: dict) -> dict:
    j = dict(job)
    j.pop("thumb_ct", None)
    j.pop("payload", None)
    j.pop("pause_requested", None)
    j["has_thumb"] = bool(j.get("has_thumb"))
    if "thumb_url" not in j or j.get("has_thumb"):
        j["thumb_url"] = f"/api/jobthumb/{j['id']}" if j.get("has_thumb") else None
    return j


def list_jobs() -> list:
    with _jobs_lock:
        return [public_job(j) for j in _jobs]


def active_job_counts():
    """返回 (排队中数量, 下载中数量)，桌面窗口关闭前用它判断是否需要确认。"""
    with _jobs_lock:
        queued = sum(1 for j in _jobs if j.get("status") == "queued")
        running = sum(1 for j in _jobs if j.get("status") == "running")
    return queued, running


def _get_job(job_id: str):
    for j in _jobs:
        if j.get("id") == job_id:
            return j
    return None


def update_job(job_id: str, force: bool = False, **fields) -> None:
    with _jobs_lock:
        job = _get_job(job_id)
        if not job:
            return
        job.update(fields)
        save_jobs(force=force)


def load_jobs() -> None:
    """启动恢复：把上次退出时排队/下载中的任务恢复成「已暂停」，保留 .part 与 payload 等待继续。"""
    global _jobs
    loaded = []
    if JOBS_FILE.exists():
        try:
            raw = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for j in raw:
                    if isinstance(j, dict) and j.get("id"):
                        loaded.append(j)
        except Exception:
            loaded = []
    changed = False
    for j in loaded:
        payload = j.get("payload")
        if isinstance(payload, dict):
            _payloads[j["id"]] = payload
        j.pop("cancel_requested", None)
        j.pop("pause_requested", None)
        if j.get("status") in ("queued", "running"):
            j["status"] = "paused"
            j["error"] = None
            j["speed"] = None
            j["eta"] = None
            changed = True
    _jobs = loaded[-200:]
    if changed:
        save_jobs(force=True)


def add_job(sid: str, option_id: str, folder: str = "", playlist_index=None) -> dict:
    sess = get_session(sid)
    if not sess:
        raise UserError("解析结果已过期，请重新解析链接")
    internal_opts = sess.get("internal_options") or {}
    opt = internal_opts.get(option_id)
    if not opt:
        raise UserError("下载选项不存在，请重新解析")
    data = sess.get("data") or {}
    info = data.get("info") or {}
    job_id = uuid.uuid4().hex[:10]
    source_url = sess.get("source_url") or data.get("url") or ""
    archive_key = media_archive_key(source_url, info)
    already = get_download_record(key=archive_key) if archive_key else {}
    pub_opt = None
    for o in data.get("options") or []:
        if o.get("id") == option_id:
            pub_opt = dict(o)
            break
    if pub_opt is None:
        pub_opt = {k: opt.get(k) for k in ("id", "kind", "label", "note", "ext", "size")}
    has_thumb = False
    thumb_ct = None
    if sess.get("thumb"):
        b, ct = sess["thumb"]
        try:
            THUMB_DIR.mkdir(parents=True, exist_ok=True)
            (THUMB_DIR / f"{job_id}.img").write_bytes(b)
            has_thumb = True
            thumb_ct = ct
        except Exception:
            has_thumb = False
    job = {
        "id": job_id,
        "url": source_url,
        "archive_key": archive_key,
        "downloaded_before": bool(already),
        "folder": str(folder or "").strip(),
        "title": info.get("title") or "未命名视频",
        "uploader": info.get("uploader") or "",
        "extractor": info.get("extractor") or "",
        "option": pub_opt,
        "kind": opt.get("kind") or "video",
        "status": "queued",
        "progress": 0,
        "speed": None,
        "eta": None,
        "downloaded": 0,
        "total": opt.get("size"),
        "filename": None,
        "filepath": None,
        "files": [],
        "size": None,
        "error": None,
        "created_at": now_ts(),
        "started_at": None,
        "finished_at": None,
        "has_thumb": has_thumb,
        "thumb_ct": thumb_ct,
        "thumb_url": f"/api/jobthumb/{job_id}" if has_thumb else None,
    }
    payload = {
        "url": source_url,
        "archive_key": archive_key,
        "opt": dict(opt),
        "engine": sess.get("engine") or "ytdlp",
        "title": job["title"],
        "author": job["uploader"],
        "platform": platform_display_name(job["extractor"]),
        "quality": (pub_opt or {}).get("label") or "",
        "index": playlist_index,
        "folder": job["folder"],
        "gallery_urls": list(sess.get("gallery_urls") or []),
    }
    job["payload"] = payload
    with _jobs_lock:
        _jobs.append(job)
        _payloads[job_id] = payload
        save_jobs(force=True)
    _manager_wake.set()
    return public_job(job)


def add_playlist_jobs(entries, folder: str = "", skip_downloaded: bool = True, progress_cb=None,
                      cancel_event=None) -> dict:
    """合集批量：逐个分P解析并按其推荐画质（通常是最高画质）加入下载队列。

    - folder：按合集/主页标题建子文件夹；
    - skip_downloaded：默认跳过下载档案里已有的作品（单独点「查看」仍可强制下载）；
    - progress_cb / cancel_event：用于异步进度与中途取消。
    """
    if not isinstance(entries, list):
        raise UserError("缺少合集分P列表")
    cleaned = []
    seen = set()
    for idx, e in enumerate(entries):
        if not isinstance(e, dict):
            continue
        u = str(e.get("url") or "").strip()
        if not u or u in seen:
            continue
        seen.add(u)
        cleaned.append({"url": u, "title": str(e.get("title") or u), "index": e.get("index") or (idx + 1)})
    if not cleaned:
        raise UserError("合集里没有可下载的分P")
    max_jobs = int(get_settings().get("playlist_jobs") or MAX_PLAYLIST_JOBS)
    truncated = len(cleaned) > max_jobs
    cleaned = cleaned[:max_jobs]
    total = len(cleaned)
    added, failed, skipped = [], [], []
    cancelled = False
    for pos, e in enumerate(cleaned):
        if cancel_event and cancel_event.is_set():
            cancelled = True
            break
        key = media_archive_key(e["url"])
        if skip_downloaded and key and get_download_record(key=key):
            skipped.append({"title": e["title"], "url": e["url"], "reason": "已下载"})
            if progress_cb:
                progress_cb(pos + 1, total, e["title"], "skipped")
            continue
        try:
            res = parse_any(e["url"])
            if res.get("kind") == "playlist":
                raise UserError("暂不支持嵌套合集")
            rec = pick_batch_video_option(res.get("options") or [])
            if not rec:
                raise UserError("没有可下载的视频画质")
            job = add_job(res["sid"], rec["id"], folder=folder, playlist_index=e.get("index"))
            added.append({"id": job.get("id"), "title": job.get("title"), "label": rec.get("label")})
            outcome = "added"
        except Exception as exc:
            failed.append({"title": e["title"], "url": e["url"], "error": _batch_error_text(exc)})
            outcome = "failed"
        if progress_cb:
            progress_cb(pos + 1, total, e["title"], outcome)
    return {"added": added, "failed": failed, "skipped": skipped, "total": total, "truncated": truncated,
            "cancelled": cancelled}


def _option_height(opt: dict) -> int:
    try:
        h = int((opt or {}).get("height") or 0)
        if h > 0:
            return h
    except Exception:
        pass
    m = re.match(r"^\s*(\d{3,4})\s*[Pp]", str((opt or {}).get("label") or ""))
    return int(m.group(1)) if m else 0


def pick_batch_video_option(options, preset: str = None) -> dict | None:
    """按批量默认画质选视频档：best 用推荐档；1080/720 选不超过上限的最高档。"""
    vids = [o for o in (options or []) if isinstance(o, dict) and o.get("kind") == "video"]
    if not vids:
        return None
    if preset is None:
        preset = get_settings().get("batch_quality") or "best"
    limit = BATCH_QUALITY_LIMITS.get(str(preset).strip().lower(), 0)
    if limit:
        under = []
        for o in vids:
            h = _option_height(o)
            if 0 < h <= limit:
                under.append((h, o))
        if under:
            best_h = max(h for h, _ in under)
            return next(o for h, o in under if h == best_h)
    return next((o for o in vids if o.get("recommended")), vids[0])


def _pick_retry_option(data_opts: list, old_opt: dict):
    kind = (old_opt or {}).get("kind") or "video"
    label = (old_opt or {}).get("label") or ""
    cands = [o for o in (data_opts or []) if o.get("kind") == kind]
    if label:
        for o in cands:
            if o.get("label") == label:
                return o
    for o in cands:
        if o.get("recommended"):
            return o
    return cands[0] if cands else None


MAX_PLAYLIST_JOBS = 30


def retry_job(job_id: str) -> dict:
    """失败/取消的任务重试：重新解析原链接，按原选项（同类型同档位，否则推荐档）新建任务。"""
    with _jobs_lock:
        job = _get_job(job_id)
        if not job:
            raise UserError("任务不存在")
        if job.get("status") not in ("error", "cancelled"):
            raise UserError("只有失败或已取消的任务可以重试")
        url = job.get("url") or ""
        old_opt = dict(job.get("option") or {})
        old_payload = dict(job.get("payload") or {})
    if not url:
        raise UserError("任务缺少原始链接，请重新解析下载")
    res = parse_any(url)
    if res.get("kind") == "playlist":
        raise UserError("链接现在是合集，请重新解析后选择分P下载")
    opt = _pick_retry_option(res.get("options") or [], old_opt)
    if not opt:
        raise UserError("没找到可重试的可下载选项")
    new_job = add_job(res["sid"], opt["id"], folder=old_payload.get("folder") or "",
                      playlist_index=old_payload.get("index"))
    try:
        delete_job(job_id)
    except Exception:
        pass
    return new_job


def cancel_job(job_id: str) -> dict:
    with _jobs_lock:
        job = _get_job(job_id)
        if not job:
            raise UserError("任务不存在")
        if job.get("status") == "queued":
            job["status"] = "cancelled"
            job["error"] = "已取消"
            job["finished_at"] = now_ts()
            save_jobs(force=True)
            return public_job(job)
        if job.get("status") == "running":
            ev = _cancel_events.get(job_id)
            if ev:
                ev.set()
            job["cancel_requested"] = True
            job.pop("pause_requested", None)
            save_jobs(force=True)
            return public_job(job)
    raise UserError("任务已结束，无法取消")


def pause_job(job_id: str) -> dict:
    """暂停：排队中直接暂停；下载中通知 worker 保存 .part 后转为 paused。"""
    with _jobs_lock:
        job = _get_job(job_id)
        if not job:
            raise UserError("任务不存在")
        st = job.get("status")
        if st == "queued":
            job["status"] = "paused"
            job["error"] = None
            job["finished_at"] = None
            save_jobs(force=True)
            return public_job(job)
        if st == "running":
            job["pause_requested"] = True
            ev = _cancel_events.get(job_id)
            if ev:
                ev.set()
            save_jobs(force=True)
            return public_job(job)
    raise UserError("只有排队中或下载中的任务可以暂停")


def resume_job(job_id: str) -> dict:
    """继续/重新下载：沿用原任务 ID 和 temp 里的 .part 续传；没有 payload 时提示重新解析。"""
    with _jobs_lock:
        job = _get_job(job_id)
        if not job:
            raise UserError("任务不存在")
        if job.get("status") not in ("paused", "error", "cancelled"):
            raise UserError("当前状态无需继续")
        payload = job.get("payload") or _payloads.get(job_id)
        if not isinstance(payload, dict) or not payload.get("opt"):
            raise UserError("任务缺少续传数据，请点「重试下载」重新解析")
        _payloads[job_id] = payload
        job["status"] = "queued"
        job["error"] = None
        job["finished_at"] = None
        job["started_at"] = None
        job["speed"] = None
        job["eta"] = None
        job["cancel_requested"] = False
        job.pop("pause_requested", None)
        save_jobs(force=True)
    _manager_wake.set()
    return public_job(job)


def reorder_jobs(ids) -> list:
    """调整排队顺序：ids 按「越靠前越先下载」排列，未列出的排队任务保持原顺序排在后面。"""
    if not isinstance(ids, list):
        raise UserError("参数格式错误")
    with _jobs_lock:
        queued = [j for j in _jobs if j.get("status") == "queued"]
        by_id = {j["id"]: j for j in queued}
        ordered = [by_id[i] for i in ids if i in by_id]
        seen = {j["id"] for j in ordered}
        ordered += [j for j in queued if j["id"] not in seen]
        base = now_ts()
        for idx, j in enumerate(ordered):
            j["created_at"] = base + idx * 0.001
        save_jobs(force=True)
        return [public_job(j) for j in ordered]


def delete_job(job_id: str) -> None:
    with _jobs_lock:
        job = _get_job(job_id)
        if not job:
            raise UserError("任务不存在")
        if job.get("status") == "running":
            raise UserError("任务进行中，请先取消")
        _jobs.remove(job)
        _payloads.pop(job_id, None)
        save_jobs(force=True)
    try:
        tp = THUMB_DIR / f"{job_id}.img"
        if tp.exists():
            tp.unlink()
    except Exception:
        pass
    shutil.rmtree(TEMP_DIR / job_id, ignore_errors=True)


def clear_finished_jobs() -> int:
    removed = 0
    with _jobs_lock:
        keep = []
        for j in _jobs:
            if j.get("status") in ("done", "error", "cancelled"):
                removed += 1
                _payloads.pop(j["id"], None)
                try:
                    tp = THUMB_DIR / f"{j['id']}.img"
                    if tp.exists():
                        tp.unlink()
                except Exception:
                    pass
                shutil.rmtree(TEMP_DIR / j["id"], ignore_errors=True)
            else:
                keep.append(j)
        _jobs[:] = keep
        if removed:
            save_jobs(force=True)
    return removed


class JobCancelled(Exception):
    pass


def _job_template_meta(payload: dict) -> dict:
    payload = payload or {}
    idx = payload.get("index")
    idx_txt = ""
    if idx is not None:
        try:
            idx_txt = f"{int(idx):02d}"
        except Exception:
            idx_txt = str(idx)
    return {
        "title": str(payload.get("title") or ""),
        "author": str(payload.get("author") or ""),
        "platform": str(payload.get("platform") or ""),
        "quality": str(payload.get("quality") or ""),
        "date": time.strftime("%Y%m%d"),
        "index": idx_txt,
    }


def _record_download_from_job(job_id: str, payload: dict, primary: dict) -> None:
    opt = (payload or {}).get("opt") or {}
    if opt.get("kind") not in ("video", "audio", "gallery"):
        return
    key = (payload or {}).get("archive_key") or media_archive_key((payload or {}).get("url") or "")
    if not key:
        return
    with _jobs_lock:
        job = _get_job(job_id)
        title = (job or {}).get("title") or (payload or {}).get("title") or ""
    record_download(key, title, primary.get("path") or "", primary.get("size"),
                    (payload or {}).get("url") or "")


def _move_temp_to_download(job_id: str, temp_dir: Path, download_dir: Path, title_hint: str = "", payload: dict = None):
    """把临时目录里的成品移动到下载目录；支持按合集/主页建子文件夹与文件名模板。返回 (files, primary)。"""
    files = []
    candidates = [
        p for p in temp_dir.rglob("*")
        if p.is_file() and not p.name.endswith((".part", ".ytdl", ".temp", ".tmp"))
    ]
    if not candidates:
        raise RuntimeError("下载完成但没有生成文件")
    dest_dir = download_dir
    folder = str((payload or {}).get("folder") or "").strip()
    if folder and get_settings().get("organize_folders", True):
        folder_name = safe_filename(folder, max_len=80).strip(" .")
        if folder_name:
            dest_dir = download_dir / folder_name
            dest_dir.mkdir(parents=True, exist_ok=True)
    tpl = str(get_settings().get("filename_template") or "").strip()
    meta = _job_template_meta(payload or {}) if payload else {}
    # 最大的文件为主文件，其余（字幕/封面/弹幕）按名字排序
    candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
    for idx, p in enumerate(candidates):
        name = safe_filename(p.name, max_len=140)
        if idx == 0 and tpl and payload:
            stem = render_filename_template(tpl, meta, title_hint or p.stem)
            if stem:
                ext = p.suffix or ""
                if ext and stem.lower().endswith(ext.lower()):
                    stem = stem[:-len(ext)]
                name = safe_filename(stem + ext, max_len=140)
        dest = unique_dest(dest_dir, name)
        shutil.move(str(p), str(dest))
        size = dest.stat().st_size
        files.append({"name": dest.name, "path": str(dest), "size": size, "primary": idx == 0})
    primary = files[0]
    return files, primary


def _stream_to_file(url: str, dest: Path, job_id: str, cancel_event: threading.Event,
                    headers: dict = None, pct_from: float = 0, pct_to: float = 100,
                    retries: int = 3) -> int:
    """下载直链到本地文件：.part 临时文件 + 失败自动重试 + Range 断点续传。

    - 服务端支持 Range（206）时，从断点继续写，不重下已完成部分；
    - 服务端忽略 Range（200）时，自动从头覆盖重试；
    - 连接提前断开（实际字节数 < Content-Length）会被判为失败并续传，不会把半截文件当成功；
    - 4xx（链接失效/无权限）不重试，快速报错。
    """
    hdrs = {
        "User-Agent": MOBILE_UA,
        "Referer": "https://www.douyin.com/",
        "Accept": "*/*",
    }
    if headers:
        hdrs.update(headers)
    part = dest.with_name(dest.name + ".part")
    attempts = max(1, int(retries))
    last_exc = None
    try:
        limit_bps = int(get_settings().get("speed_limit_kb") or 0) * 1024
    except Exception:
        limit_bps = 0

    for attempt in range(1, attempts + 1):
        if cancel_event.is_set():
            raise DownloadCancelled("用户取消")
        existing = part.stat().st_size if part.exists() else 0
        req_headers = dict(hdrs)
        if existing > 0:
            req_headers["Range"] = f"bytes={existing}-"
        req = urllib.request.Request(url, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                status = getattr(r, "status", None) or r.getcode()
                cl = r.headers.get("Content-Length")
                total = int(cl) if cl and cl.isdigit() else None
                if existing > 0 and status == 206:
                    cr = r.headers.get("Content-Range") or ""
                    m = re.search(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", cr)
                    if m and m.group(3).isdigit():
                        total = int(m.group(3))
                    elif total is not None:
                        total = existing + total
                    start_at = existing
                    mode = "ab"
                else:
                    # 首次请求，或服务端忽略 Range 返回 200：从头写
                    start_at = 0
                    existing = 0
                    mode = "wb"
                downloaded = start_at
                with open(part, mode) as f:
                    t0 = time.time()
                    last = 0.0
                    while True:
                        if cancel_event.is_set():
                            raise DownloadCancelled("用户取消")
                        chunk = r.read(128 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        now = time.time()
                        if limit_bps > 0:
                            expected = (downloaded - start_at) / float(limit_bps)
                            elapsed = now - t0
                            if expected > elapsed:
                                if cancel_event.wait(min(5.0, expected - elapsed)):
                                    raise DownloadCancelled("用户取消")
                                continue
                        if now - last >= 0.35:
                            last = now
                            pct = pct_from + (pct_to - pct_from) * (downloaded / total if total else 0.5)
                            speed = (downloaded - start_at) / max(0.05, now - t0)
                            eta = int((total - downloaded) / speed) if total and speed > 0 else None
                            update_job(job_id, progress=min(99.0, round(pct, 1)), downloaded=downloaded,
                                       total=total or downloaded, speed=round(speed, 1), eta=eta)
                if downloaded == 0:
                    raise RuntimeError("下载到的文件为空")
                if total is not None and downloaded < total:
                    # 连接被中途掐断：保留 .part，下一轮带 Range 续传
                    raise http.client.IncompleteRead(b"", total - downloaded)
            part.replace(dest)
            return downloaded
        except DownloadCancelled:
            raise
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code == 416 and existing > 0:
                # Range 超出范围：已有的 .part 不可信，丢掉从头下
                try:
                    part.unlink()
                except OSError:
                    pass
            if exc.code in (400, 401, 403, 404, 410) or attempt >= attempts:
                break
        except Exception as exc:
            last_exc = exc
            if attempt >= attempts:
                break
        # 重试前稍等，等待过程也能响应取消
        if cancel_event.wait(min(3.0, 0.6 * attempt)):
            raise DownloadCancelled("用户取消")

    if isinstance(last_exc, urllib.error.HTTPError):
        raise RuntimeError(f"下载失败：HTTP {last_exc.code}（链接可能已失效或拒绝访问）")
    if last_exc is not None:
        raise RuntimeError(f"下载失败（已自动重试 {attempts} 次）：{last_exc}")
    raise RuntimeError("下载失败")


def run_direct_job(job_id: str, payload: dict, cancel_event: threading.Event):
    opt = payload["opt"]
    kind = opt.get("kind")
    title = payload.get("title") or "video"
    temp_dir = TEMP_DIR / job_id
    # 暂停/重启续传：保留 temp 目录里的 .part，不在这里清空
    temp_dir.mkdir(parents=True, exist_ok=True)
    download_dir = Path(get_settings()["download_dir"])

    if kind == "cover":
        url = opt.get("url") or ""
        if not url:
            raise RuntimeError("封面地址为空")
        ext = opt.get("ext") or "jpg"
        dest = temp_dir / f"{safe_filename(title)}.{ext}"
        h = (host_of(url) or "").lower()
        if "hdslb.com" in h or "bilibili.com" in h:
            hdrs = {"User-Agent": DESKTOP_UA, "Referer": "https://www.bilibili.com/"}
        elif "kuaishou" in h or "kwimgs" in h or "kwaicdn" in h or "yximgs" in h:
            hdrs = {"User-Agent": MOBILE_UA, "Referer": "https://m.gifshow.com/"}
        else:
            hdrs = {"User-Agent": MOBILE_UA, "Referer": "https://www.douyin.com/"}
        _stream_to_file(url, dest, job_id, cancel_event, headers=hdrs, pct_from=0, pct_to=95)
        if cancel_event.is_set():
            raise DownloadCancelled("用户取消")
    elif kind == "gallery":
        urls = opt.get("urls") or []
        if not urls:
            raise RuntimeError("图集为空")
        n = len(urls)
        img_paths = []
        for i, u in enumerate(urls):
            if cancel_event.is_set():
                raise DownloadCancelled("用户取消")
            path = temp_dir / f"{i + 1:02d}.jpg"
            try:
                data, ct = fetch_bytes(u, ua=MOBILE_UA, referer="https://www.douyin.com/", timeout=20, max_bytes=30 * 1024 * 1024)
                imgext = {"image/png": "png", "image/webp": "webp"}.get(ct, "jpg")
                path = temp_dir / f"{i + 1:02d}.{imgext}"
                path.write_bytes(data)
            except Exception:
                _stream_to_file(u, path, job_id, cancel_event, pct_from=i / n * 90, pct_to=(i + 1) / n * 90)
            img_paths.append(path)
            update_job(job_id, progress=round((i + 1) / n * 90, 1), downloaded=i + 1, total=n)
        zip_path = temp_dir / f"{safe_filename(title)}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for i, p in enumerate(img_paths):
                zf.write(p, arcname=f"{i + 1:02d}.{p.suffix.lstrip('.')}")
        for p in img_paths:
            try:
                p.unlink()
            except Exception:
                pass
    elif kind == "video":
        url = opt.get("direct_url") or ""
        if not url:
            raise RuntimeError("视频地址为空")
        ext = opt.get("ext") or "mp4"
        dest = temp_dir / f"{safe_filename(title)}.{ext}"
        plan = [0, 96]
        if opt.get("extract_audio") == "mp3":
            # 先下载到临时 mp4，再转 MP3
            src = temp_dir / "_source.mp4"
            _stream_to_file(url, src, job_id, cancel_event, pct_from=0, pct_to=80)
            if cancel_event.is_set():
                raise DownloadCancelled("用户取消")
            if not FFMPEG_EXE:
                raise RuntimeError("缺少 ffmpeg，无法转码 MP3")
            _extract_mp3(src, dest, job_id)
            try:
                src.unlink()
            except Exception:
                pass
        else:
            _stream_to_file(url, dest, job_id, cancel_event, headers=opt.get("http_headers"), pct_from=0, pct_to=96)
    elif kind == "audio":
        url = opt.get("direct_url") or opt.get("url") or ""
        if not url:
            raise RuntimeError("音频地址为空")
        src = temp_dir / "_source.mp4"
        _stream_to_file(url, src, job_id, cancel_event, headers=opt.get("http_headers"), pct_from=0, pct_to=78)
        if cancel_event.is_set():
            raise DownloadCancelled("用户取消")
        if not FFMPEG_EXE:
            raise RuntimeError("缺少 ffmpeg，无法转码 MP3")
        dest = temp_dir / f"{safe_filename(title)}.{opt.get('ext') or 'mp3'}"
        _extract_mp3(src, dest, job_id)
        try:
            src.unlink()
        except Exception:
            pass
    else:
        raise RuntimeError("暂不支持这种下载类型")

    if cancel_event.is_set():
        raise DownloadCancelled("用户取消")
    files, primary = _move_temp_to_download(job_id, temp_dir, download_dir, title, payload)
    update_job(
        job_id, force=True, status="done", progress=100, speed=None, eta=None,
        filename=primary["name"], filepath=primary["path"], size=primary["size"],
        files=files, finished_at=now_ts(), error=None,
    )
    _record_download_from_job(job_id, payload, primary)


def _extract_mp3(src: Path, dest: Path, job_id: str):
    update_job(job_id, progress=85, speed=None, eta=None)
    cmd = [
        FFMPEG_EXE, "-y", "-loglevel", "error", "-i", str(src),
        "-vn", "-c:a", "libmp3lame", "-b:a", "320k", str(dest),
    ]
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    if proc.returncode != 0 or not dest.exists():
        err = proc.stderr.decode("utf-8", "replace").strip()[:200]
        raise RuntimeError(f"MP3 转码失败：{err or 'ffmpeg 出错'}")
    update_job(job_id, progress=96)


def run_ytdlp_job(job_id: str, payload: dict, cancel_event: threading.Event):
    opt = payload["opt"]
    kind = opt.get("kind")
    temp_dir = TEMP_DIR / job_id
    # 续传：保留 temp 目录里已下载的分片/.part
    temp_dir.mkdir(parents=True, exist_ok=True)
    download_dir = Path(get_settings()["download_dir"])
    if yt_dlp is None:
        raise RuntimeError("缺少 yt-dlp 依赖")

    def hook(d):
        if cancel_event.is_set():
            raise DownloadCancelled("用户取消")
        st = d.get("status")
        if st == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            downloaded = d.get("downloaded_bytes") or 0
            pct = (downloaded / total * 100.0) if total else 0
            # 合并下载时第二阶段从 0 重新开始，做一个温和的递增处理
            speed = d.get("speed")
            eta = d.get("eta")
            update_job(job_id, progress=min(94.0, round(max(0.0, pct * 0.92), 1)),
                       downloaded=downloaded, total=total or downloaded,
                       speed=round(speed, 1) if speed else None, eta=eta)
        elif st == "finished":
            update_job(job_id, progress=95, speed=None, eta=None)

    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "outtmpl": {"default": "%(title).100B [%(id)s].%(ext)s"},
        "paths": {"home": str(temp_dir), "temp": str(temp_dir)},
        "progress_hooks": [hook],
        "retries": 3,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 4,
        "windowsfilenames": True,
        "overwrites": False,
        "continuedl": True,
        "trim_file_name": 120,
    }
    if FFMPEG_EXE:
        opts["ffmpeg_location"] = FFMPEG_EXE
    _apply_ytdlp_cookie_opts(opts)
    s = get_settings()
    if s.get("proxy"):
        opts["proxy"] = s["proxy"]
    if int(s.get("speed_limit_kb") or 0) > 0:
        opts["ratelimit"] = int(s["speed_limit_kb"]) * 1024

    if kind == "video":
        opts["format"] = opt.get("selector") or "best"
        if opt.get("merge_ext"):
            opts["merge_output_format"] = opt["merge_ext"]
    elif kind == "audio":
        if opt.get("extract_audio"):
            opts["format"] = opt.get("selector") or "bestaudio/best"
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": opt.get("extract_audio") or "mp3",
                "preferredquality": "320",
            }]
        else:
            opts["format"] = opt.get("selector") or "bestaudio/best"
    elif kind == "subtitle":
        opts["format"] = "bestaudio/best"
        opts["skip_download"] = True
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = False
        opts["subtitleslangs"] = [opt.get("subtitle_lang") or "zh-Hans"]
        opts["subtitlesformat"] = "srt/vtt/best"
    else:
        raise RuntimeError("暂不支持这种下载类型")

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([payload["url"]])
    except DownloadCancelled:
        raise
    except DownloadError as exc:
        msg = str(exc)
        if "cancel" in msg.lower():
            raise DownloadCancelled("用户取消")
        raise RuntimeError(nice_error(exc))
    if cancel_event.is_set():
        raise DownloadCancelled("用户取消")
    files, primary = _move_temp_to_download(job_id, temp_dir, download_dir, payload.get("title"), payload)
    update_job(
        job_id, force=True, status="done", progress=100, speed=None, eta=None,
        filename=primary["name"], filepath=primary["path"], size=primary["size"],
        files=files, finished_at=now_ts(), error=None,
    )
    _record_download_from_job(job_id, payload, primary)


def run_danmaku_job(job_id: str, payload: dict, cancel_event: threading.Event):
    opt = payload["opt"]
    cid = opt.get("cid")
    if not cid:
        raise RuntimeError("缺少弹幕 ID")
    temp_dir = TEMP_DIR / job_id
    shutil.rmtree(temp_dir, ignore_errors=True)
    temp_dir.mkdir(parents=True, exist_ok=True)
    download_dir = Path(get_settings()["download_dir"])
    url = f"https://comment.bilibili.com/{cid}.xml"
    update_job(job_id, progress=20, downloaded=0)
    _, _, _, raw = fetch_raw(url, ua=DESKTOP_UA, referer="https://www.bilibili.com/", timeout=15)
    if cancel_event.is_set():
        raise DownloadCancelled("用户取消")
    if raw and not raw.lstrip().startswith(b"<"):
        try:
            raw = zlib.decompress(raw, -zlib.MAX_WBITS)
        except Exception:
            pass
    if b"<i" not in raw[:200] and not raw.lstrip().startswith(b"<?xml"):
        raise RuntimeError("弹幕接口没有返回有效内容")
    title = payload.get("title") or "video"
    dest = temp_dir / f"{safe_filename(title)}.danmaku.xml"
    dest.write_bytes(raw)
    if cancel_event.is_set():
        raise DownloadCancelled("用户取消")
    files, primary = _move_temp_to_download(job_id, temp_dir, download_dir, title)
    update_job(
        job_id, force=True, status="done", progress=100, speed=None, eta=None,
        filename=primary["name"], filepath=primary["path"], size=primary["size"],
        files=files, finished_at=now_ts(), error=None,
    )


def _worker(job_id: str):
    with _jobs_lock:
        job0 = _get_job(job_id)
        payload = _payloads.get(job_id) or (job0.get("payload") if job0 else None) or {}
    cancel_event = _cancel_events.get(job_id) or threading.Event()
    _cancel_events[job_id] = cancel_event
    engine = payload.get("engine") or "ytdlp"
    kind = (payload.get("opt") or {}).get("kind")
    try:
        if cancel_event.is_set():
            raise DownloadCancelled("用户取消")
        if kind == "cover" or engine in ("douyin", "direct"):
            run_direct_job(job_id, payload, cancel_event)
        elif kind == "danmaku":
            run_danmaku_job(job_id, payload, cancel_event)
        else:
            run_ytdlp_job(job_id, payload, cancel_event)
    except (DownloadCancelled, JobCancelled):
        with _jobs_lock:
            job = _get_job(job_id)
            if job:
                if job.pop("pause_requested", None):
                    job["status"] = "paused"
                    job["error"] = None
                    job["finished_at"] = None
                    job["cancel_requested"] = False
                else:
                    job["status"] = "cancelled"
                    job["error"] = "已取消"
                    job["finished_at"] = now_ts()
                job["speed"] = None
                job["eta"] = None
                save_jobs(force=True)
    except Exception as exc:
        traceback.print_exc()
        with _jobs_lock:
            job = _get_job(job_id)
            if job:
                job["status"] = "error"
                job["error"] = nice_error(exc) if isinstance(exc, Exception) else str(exc)
                job["finished_at"] = now_ts()
                job["speed"] = None
                job["eta"] = None
                job["cancel_requested"] = False
                job.pop("pause_requested", None)
                save_jobs(force=True)
    finally:
        with _jobs_lock:
            job = _get_job(job_id)
            st = job.get("status") if job else None
            if st in ("done", "cancelled"):
                shutil.rmtree(TEMP_DIR / job_id, ignore_errors=True)
                _payloads.pop(job_id, None)
            # paused / error 保留 temp 里的 .part 与 payload，供跨重启继续下载
            _cancel_events.pop(job_id, None)
        _manager_wake.set()


def _dispatch_loop():
    while not _manager_stop.is_set():
        to_start = []
        with _jobs_lock:
            running = sum(1 for j in _jobs if j.get("status") == "running")
            limit = max(1, min(4, int(get_settings().get("concurrency", 2))))
            if running < limit:
                queued = sorted(
                    [j for j in _jobs if j.get("status") == "queued"],
                    key=lambda j: j.get("created_at", 0),
                )
                for j in queued[: limit - running]:
                    j["status"] = "running"
                    j["started_at"] = now_ts()
                    j["progress"] = 0
                    j["downloaded"] = 0
                    j["speed"] = None
                    j["eta"] = None
                    j["error"] = None
                    j["cancel_requested"] = False
                    j.pop("pause_requested", None)
                    jid = j["id"]
                    _cancel_events[jid] = threading.Event()
                    to_start.append(jid)
                if to_start:
                    save_jobs(force=True)
        for jid in to_start:
            t = threading.Thread(target=_worker, args=(jid,), name=f"job-{jid}", daemon=True)
            t.start()
        _manager_wake.wait(timeout=0.25)
        _manager_wake.clear()


# ----------------------------------------------------------------------------
# HTTP 服务
# ----------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = f"ShanXiaZai/{VERSION}"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # 只保留错误请求的日志，避免刷屏
        pass

    # ---------- helpers ----------
    def _send(self, status: int, body: bytes, content_type: str, extra_headers: dict = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _json(self, status: int, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, status: int, message: str):
        self._json(status, {"ok": False, "error": message})

    def _read_body_bytes(self, max_bytes: int = 4 * 1024 * 1024) -> bytes:
        """读取并缓存本次请求体。POST/PUT/DELETE 必须在分发前调用一次：
        HTTP/1.1 keep-alive 下如果某个路由（如 /api/jobs/clear）不读请求体，
        残留的 {} 会被当成下一条请求的请求行，导致后续请求返回 501。"""
        cached = getattr(self, "_body_bytes", None)
        if cached is not None:
            return cached
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length < 0:
            length = 0
        if length > max_bytes:
            raise UserError("请求内容过大")
        self._body_bytes = self.rfile.read(length) if length > 0 else b""
        return self._body_bytes

    def _read_json(self, max_bytes: int = 1024 * 1024):
        raw = self._read_body_bytes()
        if len(raw) > max_bytes:
            raise UserError("请求内容过大")
        if not raw:
            raw = b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise UserError("请求格式错误")
        return data

    def _authorized(self, path: str, q: dict) -> bool:
        """本地接口保护：随机令牌 + 同源 Origin 校验，防止本机其它网页/程序调用 /api/*。"""
        if not API_TOKEN or path == "/api/health" or not path.startswith("/api/"):
            return True
        tok = self.headers.get("X-SXD-Token") or ""
        if not tok:
            tok = (q.get("token") or [""])[0]
        if not tok or not secrets.compare_digest(str(tok), API_TOKEN):
            self._error(401, "访问令牌无效，请从闪下载应用窗口打开")
            return False
        if self.command in ("POST", "PUT", "DELETE"):
            origin = (self.headers.get("Origin") or "").strip()
            if origin and origin != "null":
                host = (self.headers.get("Host") or "").strip().lower()
                op = urllib.parse.urlparse(origin)
                if op.scheme != "http" or op.netloc.lower() != host:
                    self._error(403, "拒绝跨站请求")
                    return False
            elif origin == "null":
                self._error(403, "拒绝跨站请求")
                return False
        return True

    def _serve_file(self, path: Path, content_type: str, download_name: str = None):
        if not path.is_file():
            self._error(404, "文件不存在")
            return
        size = path.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if download_name:
            from urllib.parse import quote
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(download_name)}")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(256 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    # ---------- GET ----------
    def do_GET(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            q = urllib.parse.parse_qs(parsed.query)
            if path in ("/", "/index.html"):
                idx = STATIC_DIR / "index.html"
                if not idx.exists():
                    self._error(500, "缺少前端文件 static/index.html")
                    return
                body = idx.read_bytes()
                self._send(200, body, "text/html; charset=utf-8")
                return
            if path == "/api/app-update/status":
                self._json(200, {"ok": True, "task": _public_update_task()})
                return
            if path in ("/logo.png", "/favicon.ico"):
                logo = STATIC_DIR / "logo.png"
                if logo.is_file():
                    self._send(200, logo.read_bytes(), "image/png")
                else:
                    self._send(204, b"", "image/x-icon")
                return
            if path == "/support-wechat.png":
                qr = STATIC_DIR / "support-wechat.png"
                if qr.is_file():
                    self._send(200, qr.read_bytes(), "image/png")
                else:
                    self._send(404, b"", "text/plain; charset=utf-8")
                return
            if path == "/api/health":
                self._json(200, {
                    "ok": True, "app": APP_NAME, "version": VERSION,
                    "yt_dlp": YTDLP_VERSION, "ffmpeg": bool(FFMPEG_EXE),
                })
                return
            if not self._authorized(path, q):
                return
            if path == "/api/settings":
                self._json(200, {"ok": True, "settings": public_settings()})
                return
            if path == "/api/jobs":
                self._json(200, {"ok": True, "jobs": list_jobs()})
                return
            if path == "/api/bili/status":
                self._json(200, {"ok": True, **bili_login_status(force=("force" in q))})
                return
            if path == "/api/logs":
                self._json(200, {"ok": True, **read_app_logs()})
                return
            if path == "/api/storage":
                self._json(200, {"ok": True, **storage_summary()})
                return
            if path == "/api/clipboard":
                self._json(200, {"ok": True, "text": read_clipboard_text()})
                return
            if path == "/api/batch/status":
                bid = (q.get("id") or [""])[0]
                self._json(200, {"ok": True, **get_batch_state(bid)})
                return
            if path == "/api/homepage/status":
                tid = (q.get("id") or [""])[0]
                self._json(200, {"ok": True, "task": get_homepage_task(tid)})
                return
            if path == "/api/playlist-jobs/status":
                tid = (q.get("id") or [""])[0]
                self._json(200, {"ok": True, "task": get_playlist_task(tid)})
                return
            m = re.match(r"^/api/thumb/([a-f0-9]{6,32})$", path)
            if m:
                sess = get_session(m.group(1))
                if not sess:
                    self._error(404, "缩略图已过期")
                    return
                idx = 0
                if "i" in q:
                    try:
                        idx = int(q["i"][0])
                    except Exception:
                        idx = 0
                data = None
                ct = "image/jpeg"
                if idx > 0 or (q.get("gallery") or [""])[0] == "1":
                    urls = sess.get("gallery_urls") or []
                    if 0 <= idx < len(urls):
                        cache = sess.setdefault("gallery_cache", {})
                        if idx in cache:
                            data, ct = cache[idx]
                        else:
                            try:
                                data, ct = fetch_bytes(urls[idx], ua=MOBILE_UA, referer="https://www.douyin.com/", timeout=15)
                                cache[idx] = (data, ct)
                            except Exception:
                                data = None
                else:
                    thumb = sess.get("thumb")
                    if thumb:
                        data, ct = thumb
                if not data:
                    self._error(404, "没有封面")
                    return
                self._send(200, data, ct)
                return
            m = re.match(r"^/api/jobthumb/([a-f0-9]{6,32})$", path)
            if m:
                jid = m.group(1)
                job = None
                with _jobs_lock:
                    job = _get_job(jid)
                if not job or not job.get("has_thumb"):
                    self._error(404, "没有封面")
                    return
                tp = THUMB_DIR / f"{jid}.img"
                if not tp.is_file():
                    self._error(404, "没有封面")
                    return
                self._send(200, tp.read_bytes(), job.get("thumb_ct") or "image/jpeg")
                return
            m = re.match(r"^/api/jobs/([a-f0-9]{6,32})/file$", path)
            if m:
                jid = m.group(1)
                with _jobs_lock:
                    job = _get_job(jid)
                if not job or not job.get("filepath"):
                    self._error(404, "文件不存在")
                    return
                fp = Path(job["filepath"])
                name = job.get("filename") or fp.name
                self._serve_file(fp, "application/octet-stream", download_name=name)
                return
            self._error(404, "接口不存在")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:
            traceback.print_exc()
            try:
                self._error(500, f"服务器内部错误：{exc}")
            except Exception:
                pass

    # ---------- POST ----------
    def do_POST(self):
        try:
            self._body_bytes = None
            self._read_body_bytes()
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            q = urllib.parse.parse_qs(parsed.query)
            if not self._authorized(path, q):
                return
            if path == "/api/parse":
                data = self._read_json()
                raw = str(data.get("url") or "")
                if not raw.strip():
                    raise UserError("请先输入链接或分享文案")
                force = bool(data.get("force"))
                result = parse_any(raw, force_refresh=force)
                self._json(200, {"ok": True, **result})
                return
            if path == "/api/parse-batch":
                data = self._read_json()
                raw = str(data.get("url") or "")
                if not raw.strip():
                    raise UserError("请先输入链接或分享文案")
                res = parse_batch(raw)
                self._json(200, {"ok": True, **res})
                return
            if path == "/api/homepage/login":
                data = self._read_json()
                res = open_homepage_login(str(data.get("platform") or ""))
                self._json(200, {"ok": True, **res})
                return
            if path == "/api/batch/start":
                data = self._read_json()
                raw = str(data.get("url") or "")
                if not raw.strip():
                    raise UserError("请先输入链接或分享文案")
                res = start_batch_parse(raw)
                self._json(200, {"ok": True, **res})
                return
            if path == "/api/batch/cancel":
                data = self._read_json()
                res = cancel_batch_parse(str(data.get("id") or ""))
                self._json(200, {"ok": True, **res})
                return
            if path == "/api/homepage/start":
                data = self._read_json()
                raw = str(data.get("url") or "")
                if not raw.strip():
                    raise UserError("请先输入主页链接或分享文案")
                task = start_homepage_parse(raw)
                self._json(200, {"ok": True, "task": task})
                return
            if path == "/api/homepage/cancel":
                data = self._read_json()
                task = cancel_homepage_task(str(data.get("id") or ""))
                self._json(200, {"ok": True, "task": task})
                return
            if path == "/api/playlist-jobs/start":
                data = self._read_json()
                entries = data.get("entries")
                folder = str(data.get("folder") or "").strip()
                skip = data.get("skip_downloaded", True)
                task = start_playlist_jobs(entries, folder=folder, skip_downloaded=bool(skip))
                self._json(200, {"ok": True, "task": task})
                return
            if path == "/api/playlist-jobs/cancel":
                data = self._read_json()
                task = cancel_playlist_task(str(data.get("id") or ""))
                self._json(200, {"ok": True, "task": task})
                return
            if path == "/api/archive/clear":
                self._read_json()
                self._json(200, {"ok": True, "removed": clear_download_archive()})
                return
            if path == "/api/storage/clean":
                self._read_json()
                self._json(200, {"ok": True, **cleanup_cache_safely()})
                return
            if path == "/api/open-data-dir":
                self._read_json()
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                _open_folder(DATA_DIR)
                self._json(200, {"ok": True})
                return
            if path == "/api/bili/qr/start":
                self._read_json()
                self._json(200, {"ok": True, **bili_qr_start()})
                return
            if path == "/api/bili/qr/poll":
                data = self._read_json()
                key = str(data.get("key") or "")
                self._json(200, {"ok": True, **bili_qr_poll(key)})
                return
            if path == "/api/bili/logout":
                self._read_json()
                self._json(200, {"ok": True, **bili_logout()})
                return
            if path == "/api/app-update":
                self._read_json()
                self._json(200, {"ok": True, **check_app_update()})
                return
            if path == "/api/app-update/download":
                self._read_json()
                self._json(200, {"ok": True, "task": start_app_update_download()})
                return
            if path == "/api/app-update/cancel":
                self._read_json()
                self._json(200, {"ok": True, "task": cancel_app_update_download()})
                return
            if path == "/api/app-update/apply":
                self._read_json()
                res = apply_app_update()
                self._json(200, {"ok": True, **res})
                if res.get("restarting"):
                    threading.Thread(target=lambda: (time.sleep(1.4), os._exit(0)), daemon=True).start()
                return
            if path == "/api/app-update/open":
                self._read_json()
                webbrowser.open(f"https://github.com/{APP_REPO}/releases/latest")
                self._json(200, {"ok": True})
                return
            if path == "/api/jobs/reorder":
                data = self._read_json()
                jobs = reorder_jobs(data.get("ids"))
                self._json(200, {"ok": True, "jobs": jobs})
                return
            if path == "/api/playlist-jobs":
                data = self._read_json()
                res = add_playlist_jobs(data.get("entries"), folder=str(data.get("folder") or ""),
                                        skip_downloaded=data.get("skip_downloaded", True) is not False)
                self._json(200, {"ok": True, **res})
                return
            if path == "/api/jobs":
                data = self._read_json()
                sid = str(data.get("sid") or "")
                oid = str(data.get("option_id") or "")
                if not sid or not oid:
                    raise UserError("缺少解析结果或下载选项")
                job = add_job(sid, oid)
                self._json(200, {"ok": True, "job": job})
                return
            if path == "/api/jobs/clear":
                n = clear_finished_jobs()
                self._json(200, {"ok": True, "removed": n})
                return
            if path == "/api/update-ytdlp":
                self._read_json()
                res = update_ytdlp()
                self._json(200, {"ok": True, **res})
                return
            if path == "/api/settings":
                data = self._read_json()
                settings = update_settings(data)
                _manager_wake.set()
                self._json(200, {"ok": True, "settings": settings})
                return
            if path == "/api/open-dir":
                d = Path(get_settings()["download_dir"])
                d.mkdir(parents=True, exist_ok=True)
                _open_folder(d)
                self._json(200, {"ok": True})
                return
            if path == "/api/pick-dir":
                data = self._read_json()
                initial = str(data.get("initial") or get_settings().get("download_dir") or "")
                picked = pick_folder_native(initial)
                self._json(200, {"ok": True, "path": picked, "cancelled": not picked})
                return
            m = re.match(r"^/api/jobs/([a-f0-9]{6,32})/cancel$", path)
            if m:
                job = cancel_job(m.group(1))
                self._json(200, {"ok": True, "job": job})
                return
            m = re.match(r"^/api/jobs/([a-f0-9]{6,32})/pause$", path)
            if m:
                job = pause_job(m.group(1))
                self._json(200, {"ok": True, "job": job})
                return
            m = re.match(r"^/api/jobs/([a-f0-9]{6,32})/resume$", path)
            if m:
                job = resume_job(m.group(1))
                self._json(200, {"ok": True, "job": job})
                return
            m = re.match(r"^/api/jobs/([a-f0-9]{6,32})/retry$", path)
            if m:
                job = retry_job(m.group(1))
                self._json(200, {"ok": True, "job": job})
                return
            m = re.match(r"^/api/jobs/([a-f0-9]{6,32})/reveal$", path)
            if m:
                jid = m.group(1)
                with _jobs_lock:
                    job = _get_job(jid)
                if not job:
                    raise UserError("任务不存在")
                fp = job.get("filepath")
                if fp and Path(fp).exists():
                    _reveal_file(Path(fp))
                else:
                    d = Path(get_settings()["download_dir"])
                    d.mkdir(parents=True, exist_ok=True)
                    _open_folder(d)
                self._json(200, {"ok": True})
                return
            self._error(404, "接口不存在")
        except UserError as exc:
            self._error(400, str(exc))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:
            traceback.print_exc()
            try:
                self._error(500, f"服务器内部错误：{exc}")
            except Exception:
                pass

    # ---------- PUT ----------
    def do_PUT(self):
        try:
            self._body_bytes = None
            self._read_body_bytes()
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            q = urllib.parse.parse_qs(parsed.query)
            if not self._authorized(path, q):
                return
            if path == "/api/settings":
                data = self._read_json()
                settings = update_settings(data)
                _manager_wake.set()
                self._json(200, {"ok": True, "settings": settings})
                return
            self._error(404, "接口不存在")
        except UserError as exc:
            self._error(400, str(exc))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:
            traceback.print_exc()
            try:
                self._error(500, f"服务器内部错误：{exc}")
            except Exception:
                pass

    # ---------- DELETE ----------
    def do_DELETE(self):
        try:
            self._body_bytes = None
            self._read_body_bytes()
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            q = urllib.parse.parse_qs(parsed.query)
            if not self._authorized(path, q):
                return
            m = re.match(r"^/api/jobs/([a-f0-9]{6,32})$", path)
            if m:
                delete_job(m.group(1))
                self._json(200, {"ok": True})
                return
            self._error(404, "接口不存在")
        except UserError as exc:
            self._error(400, str(exc))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:
            traceback.print_exc()
            try:
                self._error(500, f"服务器内部错误：{exc}")
            except Exception:
                pass


def _find_owner_hwnd() -> int:
    """找到当前进程的主窗口句柄，作为文件夹选择框的 owner，让对话框贴在应用窗口前面。"""
    if os.name != "nt":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        mypid = os.getpid()
        found = []
        proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _lparam):
            if not u32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value != mypid:
                return True
            rect = wintypes.RECT()
            if u32.GetWindowRect(hwnd, ctypes.byref(rect)):
                if (rect.right - rect.left) > 400 and (rect.bottom - rect.top) > 300:
                    found.append(hwnd)
            return True

        u32.EnumWindows(proc_type(_cb), 0)
        return int(found[0]) if found else 0
    except Exception:
        return 0


def pick_folder_native(initial: str = "") -> str:
    """弹出 Windows 文件夹选择框；返回所选目录，用户取消返回空字符串。"""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        class BROWSEINFOW(ctypes.Structure):
            _fields_ = [
                ("hwndOwner", wintypes.HWND),
                ("pidlRoot", ctypes.c_void_p),
                ("pszDisplayName", wintypes.LPWSTR),
                ("lpszTitle", wintypes.LPCWSTR),
                ("ulFlags", wintypes.UINT),
                ("lpfn", ctypes.c_void_p),
                ("lParam", wintypes.LPARAM),
                ("iImage", ctypes.c_int),
            ]

        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        u32 = ctypes.windll.user32
        shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BROWSEINFOW)]
        shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
        shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR]
        shell32.SHGetPathFromIDListW.restype = wintypes.BOOL
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None

        init_path = ""
        try:
            if initial and Path(initial).expanduser().is_dir():
                init_path = str(Path(initial).expanduser())
        except Exception:
            init_path = ""
        init_buf = ctypes.create_unicode_buffer(init_path) if init_path else None

        BFFCALLBACK = ctypes.WINFUNCTYPE(
            ctypes.c_int, wintypes.HWND, wintypes.UINT, wintypes.LPARAM, wintypes.LPARAM
        )

        def _cb(hwnd, msg, _lparam, _lpdata):
            if msg == 1 and init_buf is not None:  # BFFM_INITIALIZED：定位到当前保存目录
                try:
                    u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                    u32.SendMessageW.restype = ctypes.c_ssize_t
                    addr = ctypes.cast(init_buf, ctypes.c_void_p).value
                    u32.SendMessageW(hwnd, 0x400 + 103, 1, addr)  # BFFM_SETSELECTIONW, TRUE
                except Exception:
                    pass
            return 0

        cb_ref = BFFCALLBACK(_cb)
        display = ctypes.create_unicode_buffer(260)
        bi = BROWSEINFOW()
        bi.hwndOwner = _find_owner_hwnd() or None
        bi.pidlRoot = None
        bi.pszDisplayName = ctypes.cast(display, wintypes.LPWSTR)
        bi.lpszTitle = "选择保存目录"
        bi.ulFlags = 0x0001 | 0x0040 | 0x0010  # RETURNONLYFSDIRS | NEWDIALOGSTYLE | EDITBOX
        bi.lpfn = ctypes.cast(cb_ref, ctypes.c_void_p)
        bi.lParam = 0
        bi.iImage = 0

        pidl = None
        ole32.CoInitialize(None)
        try:
            pidl = shell32.SHBrowseForFolderW(ctypes.byref(bi))
            if not pidl:
                return ""
            buf = ctypes.create_unicode_buffer(1024)
            if not shell32.SHGetPathFromIDListW(pidl, buf):
                return ""
            return buf.value
        finally:
            if pidl:
                ole32.CoTaskMemFree(pidl)
            ole32.CoUninitialize()
    except Exception:
        traceback.print_exc()
        return ""


def _open_folder(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        pass


def _reveal_file(path: Path) -> None:
    try:
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", str(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path.parent)])
    except Exception:
        pass


def cleanup_temp_all() -> None:
    try:
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        for p in TEMP_DIR.iterdir():
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    p.unlink()
                except Exception:
                    pass
    except Exception:
        pass


def cleanup_orphan_temps() -> None:
    """只清理没有对应可恢复任务的临时目录；paused/error 任务的 .part 保留用于跨重启续传。"""
    try:
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        with _jobs_lock:
            keep = {j["id"] for j in _jobs if j.get("status") in ("paused", "queued", "running", "error")}
        for p in TEMP_DIR.iterdir():
            if p.is_dir() and p.name in keep:
                continue
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    p.unlink()
                except Exception:
                    pass
    except Exception:
        pass


def _path_usage(path: Path) -> tuple[int, int]:
    total = 0
    files = 0
    try:
        if path.is_file():
            return path.stat().st_size, 1
        if not path.is_dir():
            return 0, 0
        for dp, _dns, fns in os.walk(path):
            for fn in fns:
                try:
                    total += os.stat(os.path.join(dp, fn)).st_size
                    files += 1
                except OSError:
                    pass
    except OSError:
        pass
    return total, files


def storage_summary() -> dict:
    temp_bytes, temp_files = _path_usage(TEMP_DIR)
    thumb_bytes, thumb_files = _path_usage(THUMB_DIR)
    update_bytes, update_files = _path_usage(UPDATE_DIR)
    total_bytes = temp_bytes + thumb_bytes + update_bytes
    return {
        "data_dir": str(DATA_DIR),
        "temp_dir": str(TEMP_DIR),
        "temp_bytes": temp_bytes, "temp_files": temp_files,
        "thumb_bytes": thumb_bytes, "thumb_files": thumb_files,
        "update_bytes": update_bytes, "update_files": update_files,
        "total_bytes": total_bytes, "total_files": temp_files + thumb_files + update_files,
    }


def cleanup_cache_safely() -> dict:
    """清理无主临时目录/缩略图与旧更新包；保留活动或可续传任务、现用缩略图和当前更新包。"""
    before = storage_summary()
    cleanup_orphan_temps()
    with _jobs_lock:
        keep_ids = {j["id"] for j in _jobs if isinstance(j, dict) and j.get("id")}
    try:
        if THUMB_DIR.is_dir():
            for p in THUMB_DIR.iterdir():
                if p.is_file() and p.stem not in keep_ids:
                    try:
                        p.unlink()
                    except OSError:
                        pass
    except OSError:
        pass
    keep_update = set()
    try:
        task = _update_task or {}
        if task.get("status") in ("downloading", "verifying", "ready", "applying") and task.get("path"):
            ap = Path(task["path"])
            keep_update = {ap.name, ap.name + ".part"}
    except Exception:
        keep_update = set()
    try:
        if UPDATE_DIR.is_dir():
            for p in UPDATE_DIR.iterdir():
                if p.is_file() and p.name not in keep_update and p.suffix.lower() in (".zip", ".part"):
                    try:
                        p.unlink()
                    except OSError:
                        pass
    except OSError:
        pass
    after = storage_summary()
    return {
        "freed_bytes": max(0, int(before["total_bytes"]) - int(after["total_bytes"])),
        "before_bytes": before["total_bytes"],
        "after_bytes": after["total_bytes"],
        "storage": after,
    }


class ApiServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def _already_running(host: str, port: int) -> bool:
    try:
        req = urllib.request.Request(f"http://{host}:{port}/api/health")
        with DIRECT_OPENER.open(req, timeout=1.5) as r:
            j = json.loads(r.read().decode("utf-8"))
            return bool(j.get("ok")) and j.get("app") == APP_NAME
    except Exception:
        return False


def bootstrap() -> None:
    """初始化数据/配置/任务队列并启动调度线程（桌面窗口版与命令行版共用）。"""
    global _dispatch_thread, API_TOKEN
    load_settings()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    if "SXD_API_TOKEN" in os.environ:
        API_TOKEN = os.environ.get("SXD_API_TOKEN") or ""
    else:
        API_TOKEN = secrets.token_urlsafe(24)
    load_jobs()
    cleanup_orphan_temps()
    _manager_stop.clear()
    if _dispatch_thread is None or not _dispatch_thread.is_alive():
        _dispatch_thread = threading.Thread(target=_dispatch_loop, name="dispatcher", daemon=True)
        _dispatch_thread.start()


def start_server(host: str, port: int) -> ApiServer:
    httpd = ApiServer((host, port), Handler)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
    return httpd


def stop_server(httpd) -> None:
    _manager_stop.set()
    _manager_wake.set()
    try:
        httpd.shutdown()
        httpd.server_close()
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {VERSION}")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    bootstrap()

    base_url = f"http://{args.host}:{args.port}/"
    url = base_url + (f"?token={urllib.parse.quote(API_TOKEN)}" if API_TOKEN else "")
    try:
        server = ApiServer((args.host, args.port), Handler)
    except OSError as exc:
        if _already_running(args.host, args.port):
            print(f"[{APP_NAME}] 已经在运行：{base_url}")
            if not args.no_browser:
                webbrowser.open(base_url)
            return
        print(f"[{APP_NAME}] 端口 {args.port} 启动失败：{exc}")
        print(f"[{APP_NAME}] 可能被其他程序占用，请换一个端口：python server.py --port 8766")
        sys.exit(1)

    print("=" * 52)
    print(f"  {APP_NAME} {VERSION}")
    print(f"  本地地址：{url}")
    print(f"  保存目录：{get_settings()['download_dir']}")
    print(f"  yt-dlp：{YTDLP_VERSION}  ffmpeg：{'OK' if FFMPEG_EXE else '缺失'}")
    print("  关闭窗口或按 Ctrl+C 退出")
    print("=" * 52, flush=True)

    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(0.4), webbrowser.open(url)), daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n正在退出…")
    finally:
        _manager_stop.set()
        _manager_wake.set()
        server.server_close()


if __name__ == "__main__":
    main()