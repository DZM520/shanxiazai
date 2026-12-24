#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""闪下载 2.0 — 本地视频解析下载器

设计借鉴（仅思路，代码全部自研）：
- metube：持久化任务队列 + 可配置并发数 + 可配置保存目录
- cobalt：极简「粘贴链接 → 选择 → 下载」交互与清晰的错误提示
- Douyin_TikTok_Download_API：分享文案里提取链接、抖音无水印/图集解析思路
- BiliDown / Bili23-Downloader：B 站多 P 列表、字幕、弹幕下载
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import hashlib
import http.client
import importlib.util
import json
import os
import re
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

APP_NAME = "闪下载"
VERSION = "2.0.0"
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
}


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
    return {
        "download_dir": s["download_dir"],
        "concurrency": s["concurrency"],
        "cookies_file": s["cookies_file"],
        "disk_free": free,
        "version": VERSION,
        "yt_dlp": YTDLP_VERSION,
        "ffmpeg": bool(FFMPEG_EXE),
    }


def update_settings(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise UserError("参数格式错误")
    with _settings_lock:
        new_dir = _settings["download_dir"]
        new_conc = _settings["concurrency"]
        new_cookies = _settings["cookies_file"]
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
            new_dir = str(p)
        if "concurrency" in payload:
            try:
                c = int(payload.get("concurrency"))
            except Exception:
                raise UserError("同时下载数无效")
            if not 1 <= c <= 4:
                raise UserError("同时下载数需在 1–4 之间")
            new_conc = c
        if "cookies_file" in payload:
            cf = str(payload.get("cookies_file") or "").strip()
            if cf:
                cp = Path(cf).expanduser()
                if not cp.is_file():
                    raise UserError("cookies.txt 文件不存在，请检查路径")
                cf = str(cp)
            new_cookies = cf
        _settings["download_dir"] = new_dir
        _settings["concurrency"] = new_conc
        _settings["cookies_file"] = new_cookies
        try:
            atomic_write_json(SETTINGS_FILE, dict(_settings))
        except Exception:
            traceback.print_exc()
    return public_settings()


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


def fetch_douyin_detail_browser(aweme_id: str, timeout: float = 11.0, force_refresh: bool = False):
    """打开抖音作品页（无头 Edge，复用本机 Cookie），截获 /aweme/v1/web/aweme/detail/ 的 JSON。

    返回 aweme_detail.video（含 bit_rate 多档码率列表）；失败返回 None，由调用方回退。
    force_refresh=True 时忽略内存缓存，强制重新抓一次（供前端「重试高画质」按钮用）。
    """
    if os.name != "nt" or not aweme_id or not _HAS_WEBSOCKET:
        if os.name == "nt" and not _HAS_WEBSOCKET:
            _edge_log("websocket-client 不可用，跳过高画质抓取")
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
        return None
    if not _DOUYIN_EDGE_SLOT.acquire(timeout=max(0.5, timeout)):
        _edge_log("等待 Edge 槽位超时")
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
        return detail
    except Exception as exc:
        _edge_log(f"高画质抓取异常: {exc!r}")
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
    # 后台用无头 Edge 取带签名的详情（含 2K/1080P/720P 多档码率），与三档体积探测并行
    detail_fut = pool.submit(fetch_douyin_detail_browser, aweme_id, 11.0, force_refresh) if aweme_id else None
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
            detail_video = detail_fut.result(timeout=14.0)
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
                "高画质通道暂不可用，已回退到免登录档位（最高 1080P H.264）。可点「重试高画质」重新抓取。"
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
    cf = get_settings().get("cookies_file") or ""
    if cf and Path(cf).is_file():
        opts["cookiefile"] = cf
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


def parse_any(raw_text: str, force_refresh: bool = False) -> dict:
    url = extract_url(raw_text)
    if not url:
        raise UserError("没识别到链接，请粘贴视频链接或者 App 的分享文案")
    if len(url) > 2048:
        raise UserError("链接太长了，请检查是否粘贴完整")
    if is_douyin_url(url):
        result = parse_douyin(url, force_refresh=force_refresh)
        return finish_media_session(result)
    bm = None
    if "bilibili.com" in host_of(url) or "b23.tv" in host_of(url):
        resolved = resolve_short_url(url)
        bm = bilibili_meta(resolved)
        if bm and len(bm["pages"]) > 1 and not bm["has_p"]:
            return build_bili_playlist(bm, url)
        # b23 短链解析成标准链接后再交给 yt-dlp，更稳
        if resolved and resolved != url and "bilibili.com" in host_of(resolved):
            result = parse_ytdlp(resolved, bm)
            result["source_url"] = url
            return finish_media_session(result)
    result = parse_ytdlp(url, bm)
    if isinstance(result, dict) and result.get("kind") == "playlist":
        return result
    return finish_media_session(result)


MAX_BATCH_LINKS = 10
MAX_BATCH_ITEMS = 24
MAX_PLAYLIST_EXPAND = 20


def _batch_error_text(exc) -> str:
    msg = str(exc) or exc.__class__.__name__
    return msg[:260]


def parse_batch(raw_text: str, force_refresh: bool = False) -> dict:
    """多链接批量解析：一次粘贴多条链接/分享文案，逐条解析；遇到合集自动展开为分P条目。

    - 最多接受 MAX_BATCH_LINKS 条链接，展开后最多返回 MAX_BATCH_ITEMS 条结果；
    - 单条失败不影响其它条目，失败项带 error 文本；
    - 所有成功项都带有独立 sid，前端可直接用 /api/jobs 入队。
    """
    urls = extract_urls(raw_text)
    if not urls:
        raise UserError("没识别到链接，请粘贴视频链接或者 App 的分享文案")
    truncated = False
    if len(urls) > MAX_BATCH_LINKS:
        urls = urls[:MAX_BATCH_LINKS]
        truncated = True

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
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        for group in pool.map(work, urls):
            items.extend(group)
    if len(items) > MAX_BATCH_ITEMS:
        items = items[:MAX_BATCH_ITEMS]
        truncated = True
    return {
        "items": items,
        "total": len(items),
        "truncated": truncated,
        "message": f"已解析 {len(items)} 条" + ("（超出上限的部分已省略）" if truncated else ""),
    }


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
    return out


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
    # 重启后，未完成的任务标记为中断
    changed = False
    for j in loaded:
        if j.get("status") in ("queued", "running"):
            j["status"] = "error"
            j["error"] = "服务重启，任务已中断，请重新下载"
            j["finished_at"] = j.get("finished_at") or now_ts()
            changed = True
        j.pop("cancel_requested", None)
    _jobs = loaded[-200:]
    if changed:
        save_jobs(force=True)


def add_job(sid: str, option_id: str) -> dict:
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
        "url": sess.get("source_url") or data.get("url") or "",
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
    with _jobs_lock:
        _jobs.append(job)
        _payloads[job_id] = {
            "url": sess.get("source_url") or data.get("url") or "",
            "opt": dict(opt),
            "engine": sess.get("engine") or "ytdlp",
            "title": job["title"],
            "gallery_urls": list(sess.get("gallery_urls") or []),
        }
        save_jobs(force=True)
    _manager_wake.set()
    return public_job(job)


MAX_PLAYLIST_JOBS = 30


def add_playlist_jobs(entries) -> dict:
    """合集批量：逐个分P解析并按其推荐画质（通常是最高画质）加入下载队列。"""
    if not isinstance(entries, list):
        raise UserError("缺少合集分P列表")
    cleaned = []
    seen = set()
    for e in entries:
        if not isinstance(e, dict):
            continue
        u = str(e.get("url") or "").strip()
        if not u or u in seen:
            continue
        seen.add(u)
        cleaned.append({"url": u, "title": str(e.get("title") or u)})
    if not cleaned:
        raise UserError("合集里没有可下载的分P")
    truncated = len(cleaned) > MAX_PLAYLIST_JOBS
    cleaned = cleaned[:MAX_PLAYLIST_JOBS]
    added, failed = [], []
    for e in cleaned:
        try:
            res = parse_any(e["url"])
            if res.get("kind") == "playlist":
                raise UserError("暂不支持嵌套合集")
            opts = [o for o in (res.get("options") or []) if o.get("kind") == "video"]
            rec = next((o for o in opts if o.get("recommended")), opts[0] if opts else None)
            if not rec:
                raise UserError("没有可下载的视频画质")
            job = add_job(res["sid"], rec["id"])
            added.append({"id": job.get("id"), "title": job.get("title"), "label": rec.get("label")})
        except Exception as exc:
            failed.append({"title": e["title"], "url": e["url"], "error": _batch_error_text(exc)})
    return {"added": added, "failed": failed, "total": len(cleaned), "truncated": truncated}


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
    if not url:
        raise UserError("任务缺少原始链接，请重新解析下载")
    res = parse_any(url)
    if res.get("kind") == "playlist":
        raise UserError("链接现在是合集，请重新解析后选择分P下载")
    opt = _pick_retry_option(res.get("options") or [], old_opt)
    if not opt:
        raise UserError("没找到可重试的可下载选项")
    new_job = add_job(res["sid"], opt["id"])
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
            _payloads.pop(job_id, None)
            save_jobs(force=True)
            return public_job(job)
        if job.get("status") == "running":
            ev = _cancel_events.get(job_id)
            if ev:
                ev.set()
            job["cancel_requested"] = True
            save_jobs(force=True)
            return public_job(job)
    raise UserError("任务已结束，无法取消")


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


def _move_temp_to_download(job_id: str, temp_dir: Path, download_dir: Path, title_hint: str = ""):
    """把临时目录里的成品移动到下载目录。返回 (files, primary)。"""
    files = []
    candidates = [
        p for p in temp_dir.rglob("*")
        if p.is_file() and not p.name.endswith((".part", ".ytdl", ".temp", ".tmp"))
    ]
    if not candidates:
        raise RuntimeError("下载完成但没有生成文件")
    # 最大的文件为主文件，其余（字幕/封面/弹幕）按名字排序
    candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
    for idx, p in enumerate(candidates):
        name = safe_filename(p.name, max_len=140)
        dest = unique_dest(download_dir, name)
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
    shutil.rmtree(temp_dir, ignore_errors=True)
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
    files, primary = _move_temp_to_download(job_id, temp_dir, download_dir, title)
    update_job(
        job_id, force=True, status="done", progress=100, speed=None, eta=None,
        filename=primary["name"], filepath=primary["path"], size=primary["size"],
        files=files, finished_at=now_ts(), error=None,
    )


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
    shutil.rmtree(temp_dir, ignore_errors=True)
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
        "overwrites": True,
        "trim_file_name": 120,
    }
    if FFMPEG_EXE:
        opts["ffmpeg_location"] = FFMPEG_EXE
    cf = get_settings().get("cookies_file") or ""
    if cf and Path(cf).is_file():
        opts["cookiefile"] = cf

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
    files, primary = _move_temp_to_download(job_id, temp_dir, download_dir, payload.get("title"))
    update_job(
        job_id, force=True, status="done", progress=100, speed=None, eta=None,
        filename=primary["name"], filepath=primary["path"], size=primary["size"],
        files=files, finished_at=now_ts(), error=None,
    )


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
    payload = _payloads.get(job_id) or {}
    cancel_event = _cancel_events.get(job_id) or threading.Event()
    _cancel_events[job_id] = cancel_event
    engine = payload.get("engine") or "ytdlp"
    kind = (payload.get("opt") or {}).get("kind")
    try:
        if cancel_event.is_set():
            raise DownloadCancelled("用户取消")
        if kind == "cover" or engine == "douyin":
            run_direct_job(job_id, payload, cancel_event)
        elif kind == "danmaku":
            run_danmaku_job(job_id, payload, cancel_event)
        else:
            run_ytdlp_job(job_id, payload, cancel_event)
    except (DownloadCancelled, JobCancelled):
        with _jobs_lock:
            job = _get_job(job_id)
            if job:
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
                save_jobs(force=True)
    finally:
        shutil.rmtree(TEMP_DIR / job_id, ignore_errors=True)
        with _jobs_lock:
            _payloads.pop(job_id, None)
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
    server_version = "ShanXiaZai/2.0"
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
            if path in ("/logo.png", "/favicon.ico"):
                logo = STATIC_DIR / "logo.png"
                if logo.is_file():
                    self._send(200, logo.read_bytes(), "image/png")
                else:
                    self._send(204, b"", "image/x-icon")
                return
            if path == "/api/health":
                self._json(200, {
                    "ok": True, "app": APP_NAME, "version": VERSION,
                    "yt_dlp": YTDLP_VERSION, "ffmpeg": bool(FFMPEG_EXE),
                })
                return
            if path == "/api/settings":
                self._json(200, {"ok": True, "settings": public_settings()})
                return
            if path == "/api/jobs":
                self._json(200, {"ok": True, "jobs": list_jobs()})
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
            if path == "/api/playlist-jobs":
                data = self._read_json()
                res = add_playlist_jobs(data.get("entries"))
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


class ApiServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def _already_running(host: str, port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=1.5) as r:
            j = json.loads(r.read().decode("utf-8"))
            return bool(j.get("ok")) and j.get("app") == APP_NAME
    except Exception:
        return False


def bootstrap() -> None:
    """初始化数据/配置/任务队列并启动调度线程（桌面窗口版与命令行版共用）。"""
    global _dispatch_thread
    load_settings()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    cleanup_temp_all()
    load_jobs()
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

    url = f"http://{args.host}:{args.port}/"
    try:
        server = ApiServer((args.host, args.port), Handler)
    except OSError as exc:
        if _already_running(args.host, args.port):
            print(f"[{APP_NAME}] 已经在运行：{url}")
            if not args.no_browser:
                webbrowser.open(url)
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