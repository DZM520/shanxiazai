# -*- coding: utf-8 -*-
"""闪下载 2.0 · 桌面窗口入口

运行方式：
    python app.py                 # 开发模式（项目 venv）
    dist\\闪下载\\闪下载.exe   # 打包后的本地桌面应用

职责：
    1. 单实例检查（重复双击时把已有窗口切回前台）
    2. 在本机 127.0.0.1 启动 server.py 的本地服务（只监听回环地址）
    3. 用 pywebview（Windows 上为 Edge WebView2）打开原生窗口
    4. 关闭窗口时停止本地服务
"""
from __future__ import annotations

import ctypes
import html as _html
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

import server

APP_TITLE = server.APP_NAME
MUTEX_NAME = "Local\\ShanXiaZai_2_Desktop_SingleInstance"
HOST = "127.0.0.1"
PREFERRED_PORT = 8765
ERROR_ALREADY_EXISTS = 183


# ---------------------------------------------------------------------------
# 日志：windowed exe 没有控制台，统一写到数据目录 logs/app.log
# ---------------------------------------------------------------------------
_LOG_PATH: Path | None = None


def setup_logging() -> None:
    global _LOG_PATH
    try:
        log_dir = server.DATA_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        _LOG_PATH = log_dir / "app.log"
        if _LOG_PATH.exists() and _LOG_PATH.stat().st_size > 2 * 1024 * 1024:
            try:
                _LOG_PATH.replace(_LOG_PATH.with_suffix(".old.log"))
            except OSError:
                pass
        fh = open(_LOG_PATH, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = fh
        if sys.stderr is None:
            sys.stderr = fh
    except Exception:
        _LOG_PATH = None


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Windows 小工具：单实例 / 提示框 / 切回已有窗口
# ---------------------------------------------------------------------------
def acquire_mutex():
    """返回 (ok, handle)。非 Windows 直接放行。"""
    if os.name != "nt":
        return True, None
    try:
        k32 = ctypes.windll.kernel32
        handle = k32.CreateMutexW(None, False, MUTEX_NAME)
        if k32.GetLastError() == ERROR_ALREADY_EXISTS:
            if handle:
                k32.CloseHandle(handle)
            return False, None
        return True, handle
    except Exception:
        return True, None


def focus_existing_window() -> bool:
    """按标题包含「闪下载」找到已有主窗口并切回前台。"""
    if os.name != "nt":
        return False
    try:
        u32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(hwnd, lparam):
            if not u32.IsWindowVisible(hwnd):
                return True
            n = u32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            if APP_TITLE in title and "闪下载" in title:
                cls = ctypes.create_unicode_buffer(64)
                u32.GetClassNameW(hwnd, cls, 64)
                # 只认浏览器/应用主窗口，避免命中文件夹窗口等
                if cls.value.lower() in ("windowsforms10.window.8.app.0.141b42a_r6_ad1",) or "webview" in cls.value.lower() or cls.value.startswith("WindowsForms"):
                    found.append(hwnd)
            return True

        u32.EnumWindows(_cb, 0)
        hwnd = found[0] if found else u32.FindWindowW(None, APP_TITLE)
        if not hwnd:
            return False
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        u32.ShowWindow(hwnd, 5)      # SW_SHOW
        u32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def show_message(text: str, title: str = APP_TITLE, error: bool = False) -> None:
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 if error else 0x40)
            return
        except Exception:
            pass
    log(f"{title}: {text}")


def notify_already_running() -> None:
    if focus_existing_window():
        log("已有实例在运行，已切回原窗口")
        return
    log("已有实例在运行（未找到窗口句柄）")
    show_message("闪下载已经在运行，请查看任务栏中的窗口。")


# ---------------------------------------------------------------------------
# 端口选择
# ---------------------------------------------------------------------------
def pick_port(preferred: int = PREFERRED_PORT, tries: int = 20) -> int:
    for port in range(preferred, preferred + tries):
        if server._already_running(HOST, port):
            # 端口上是别的闪下载服务（例如开发调试中的命令行服务），避开它
            continue
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind((HOST, port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    raise RuntimeError(f"端口 {preferred}-{preferred + tries - 1} 都被占用，无法启动本地服务")


def _icon_path() -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    p = base / "assets" / "app.ico"
    return str(p) if p.is_file() else ""


class DesktopApi:
    """暴露给页面 JS 的桌面能力（window.pywebview.api.xxx）。"""

    def __init__(self):
        # 注意：不能叫 self.window。pywebview 的 inject_pywebview 会递归扫描
        # js_api 上所有非下划线属性，若暴露 window 就会深入 Window/native 对象图，
        # 触发 COM 跨线程异常与无限递归，导致启动卡顿甚至窗口“未响应”。
        self._window = None

    def choose_folder(self, initial: str = "") -> str:
        """用系统原生的现代文件夹选择框选目录，返回所选路径；取消返回空串。"""
        import webview

        try:
            if self._window is None:
                return ""
            start = str(initial or "")
            if start and not os.path.isdir(start):
                start = ""
            dialog_type = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
            if dialog_type is None:
                dialog_type = getattr(webview, "FOLDER_DIALOG", 20)
            res = self._window.create_file_dialog(dialog_type, directory=start)
            if not res:
                return ""
            if isinstance(res, (list, tuple)):
                return str(res[0]) if res else ""
            return str(res)
        except Exception:
            log("choose_folder 失败:\n" + traceback.format_exc())
            return ""

    def notify(self, title: str = "下载完成", message: str = "") -> bool:
        """任务完成时的系统通知：Windows 弹出 Toast + 提示音；失败静默回退。"""
        if os.name != "nt":
            return False
        try:
            ctypes.windll.user32.MessageBeep(0x40)
        except Exception:
            pass
        try:
            t = _html.escape(str(title or "闪下载")[:80])
            m = _html.escape(str(message or "")[:240])
            ps = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
                "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
                "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument;"
                f'$xml.LoadXml(\'<toast><visual><binding template="ToastGeneric"><text>{t}</text><text>{m}</text></binding></visual></toast>\');'
                "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml;"
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('闪下载').Show($toast)"
            )
            subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
            )
            return True
        except Exception:
            log("系统通知失败:\n" + traceback.format_exc())
            return False

    def get_settings(self) -> dict:
        return server.public_settings()


# ---------------------------------------------------------------------------
# 桌面窗口
# ---------------------------------------------------------------------------
def make_closing_guard():
    """返回 pywebview closing 回调：有下载任务时先确认，返回 False 表示取消关闭。"""
    MB_YESNO = 0x4
    MB_ICONWARNING = 0x30
    MB_DEFBUTTON2 = 0x100  # 默认焦点在「否」，避免误按回车退出
    IDYES = 6

    def on_closing():
        try:
            queued, running = server.active_job_counts()
            active = queued + running
            if active <= 0:
                return None
            test_action = os.environ.get("SXD_TEST_CLOSE_ACTION", "")
            if test_action == "cancel":
                return False
            if test_action == "allow":
                return None
            if running:
                detail = f"有 {running} 个任务正在下载" + (f"，另有 {queued} 个排队中" if queued else "")
            else:
                detail = f"有 {queued} 个任务正在排队等待下载"
            msg = f"{detail}。\n\n退出会暂停下载，下次打开会保留进度，点「继续」即可续传。\n确定要退出吗？"
            res = ctypes.windll.user32.MessageBoxW(None, msg, APP_TITLE, MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2)
            if res == IDYES:
                return None
            return False
        except Exception:
            log("关闭确认失败:\n" + traceback.format_exc())
            return None

    return on_closing


def _start_tray(window):
    """最小化到托盘：用 pystray 在后台放一个托盘图标，右键可显示窗口或退出。失败返回 None。"""
    if os.name != "nt":
        return None
    try:
        import pystray
        from PIL import Image
        ico = _icon_path()
        if not ico or not os.path.isfile(ico):
            return None

        def on_show(_icon=None, _item=None):
            try:
                window.show()
                window.restore()
            except Exception:
                pass

        def on_quit(icon, _item=None):
            try:
                icon.stop()
            except Exception:
                pass
            try:
                window.destroy()
            except Exception:
                pass

        image = Image.open(ico)
        menu = pystray.Menu(
            pystray.MenuItem("显示主窗口", on_show, default=True),
            pystray.MenuItem("退出闪下载", on_quit),
        )
        icon = pystray.Icon("shanxiazai", image, APP_TITLE, menu)
        threading.Thread(target=icon.run, name="tray-icon", daemon=True).start()
        ev = getattr(window.events, "minimized", None)
        if ev is not None:
            ev += lambda: window.hide()
        return icon
    except Exception:
        log("启动托盘图标失败（忽略，不影响使用）:\n" + traceback.format_exc())
        return None


def run_window(url: str) -> int:
    try:
        import webview
    except Exception as exc:
        log("pywebview 导入失败:\n" + traceback.format_exc())
        show_message(f"缺少桌面窗口组件，无法打开窗口。\n\n{exc}", error=True)
        return 1

    api = DesktopApi()
    window = webview.create_window(
        APP_TITLE,
        url,
        width=1240,
        height=840,
        min_size=(980, 640),
        background_color="#F4F2ED",
        text_select=True,
        confirm_close=False,
        easy_drag=False,
        js_api=api,
    )
    api._window = window
    window.events.closing += make_closing_guard()

    tray_icon = None
    if server.get_settings().get("minimize_to_tray"):
        tray_icon = _start_tray(window)

    safe_url = url.split("?", 1)[0]
    started = False
    last_exc = None
    for gui in ("edgechromium", "mshtml"):
        try:
            log(f"启动桌面窗口 gui={gui} base={safe_url}")
            webview.start(gui=gui, icon=_icon_path() or None, debug=os.environ.get("SXD_DEBUG") == "1")
            started = True
            break
        except Exception as exc:
            last_exc = exc
            log(f"gui={gui} 启动失败:\n{traceback.format_exc()}")
            # 如果窗口其实已经创建并正常退出（关闭窗口），pywebview 不会再抛异常；
            # 抛异常通常代表 WebView2 Runtime 缺失或初始化失败，换 mshtml 兜底。
    if tray_icon is not None:
        try:
            tray_icon.stop()
        except Exception:
            pass
    if not started and last_exc is not None:
        show_message(
            "窗口启动失败。请确认系统已安装 Microsoft Edge WebView2 Runtime 后重试。\n\n"
            f"{last_exc}",
            error=True,
        )
        return 1
    return 0


def main() -> int:
    setup_logging()
    log("=" * 46)
    log(f"{server.APP_NAME} {server.VERSION} desktop starting (frozen={server.FROZEN}, pid={os.getpid()})")

    ok, mutex_handle = acquire_mutex()
    if not ok:
        notify_already_running()
        return 0

    httpd = None
    try:
        server.bootstrap()
        port = pick_port()
        httpd = server.start_server(HOST, port)
        url = f"http://{HOST}:{port}/"
        if server.API_TOKEN:
            import urllib.parse
            url += "?token=" + urllib.parse.quote(server.API_TOKEN)
        log(f"本地服务已启动：http://{HOST}:{port}/ (token 已启用)")
        log(f"数据目录：{server.DATA_DIR}")
        log(f"下载目录：{server.get_settings().get('download_dir')}")
        code = run_window(url)
        return code
    except Exception:
        log("启动失败:\n" + traceback.format_exc())
        show_message("闪下载启动失败，详细信息已写入日志：\n" + (str(_LOG_PATH) if _LOG_PATH else "（日志不可用）"), error=True)
        return 1
    finally:
        if httpd is not None:
            try:
                server.stop_server(httpd)
            except Exception:
                log("停止服务时出错:\n" + traceback.format_exc())
        log("desktop exited")
        if mutex_handle and os.name == "nt":
            try:
                ctypes.windll.kernel32.CloseHandle(mutex_handle)
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())