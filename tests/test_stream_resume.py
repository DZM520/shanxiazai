# -*- coding: utf-8 -*-
"""直链下载：断线自动重试 + Range 断点续传验证。

运行：.venv\\Scripts\\python.exe -m unittest tests.test_stream_resume -v
"""
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("SXD_QUIET", "1")
import server  # noqa: E402

DATA = (b"0123456789abcdef" * 65536)  # 1 MiB
DROP_BYTES = 180 * 1024


class FlakyState:
    def __init__(self, support_range=True, drops=2):
        self.support_range = support_range
        self.drops_left = drops
        self.requests = []
        self.bytes_sent = 0


def make_handler(state: FlakyState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            return

        def do_GET(self):
            rng = self.headers.get("Range") or ""
            start = 0
            if state.support_range and rng.startswith("bytes="):
                try:
                    start = int(rng[len("bytes="):].split("-")[0])
                except ValueError:
                    start = 0
            end = len(DATA)
            state.requests.append((start, rng))
            if start > 0 and state.support_range:
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end - 1}/{len(DATA)}")
            else:
                start = 0
                self.send_response(200)
            self.send_header("Content-Length", str(end - start))
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()

            # 先正常返回一段，然后中途断开连接（模拟网络抖动）
            if state.drops_left > 0:
                state.drops_left -= 1
                cut = min(end, start + DROP_BYTES)
                body = DATA[start:cut]
                self.wfile.write(body)
                self.wfile.flush()
                state.bytes_sent += len(body)
                try:
                    self.connection.shutdown(2)
                except OSError:
                    pass
                self.close_connection = True
                return
            body = DATA[start:end]
            self.wfile.write(body)
            self.wfile.flush()
            state.bytes_sent += len(body)

    return Handler


class StreamResumeTest(unittest.TestCase):
    def _run(self, support_range=True, drops=2):
        state = FlakyState(support_range=support_range, drops=drops)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        tmp = Path(tempfile.mkdtemp(prefix="sxd_resume_"))
        dest = tmp / "out.bin"
        job_id = f"test-{os.getpid()}-{id(state)}"
        with server._jobs_lock:
            server._jobs.append({"id": job_id, "status": "running", "progress": 0})
        try:
            ev = threading.Event()
            size = server._stream_to_file(
                f"http://127.0.0.1:{srv.server_address[1]}/file", dest, job_id, ev,
                headers={"User-Agent": "test"}, pct_from=0, pct_to=96,
            )
        finally:
            srv.shutdown()
            srv.server_close()
            with server._jobs_lock:
                server._jobs[:] = [j for j in server._jobs if j.get("id") != job_id]
        return state, dest, size

    def test_resume_with_range(self):
        state, dest, size = self._run(support_range=True, drops=2)
        self.assertEqual(size, len(DATA))
        self.assertEqual(dest.read_bytes(), DATA)
        self.assertEqual(len(state.requests), 3)
        self.assertTrue(state.requests[1][1].startswith("bytes=184320-"), state.requests)
        self.assertFalse(dest.with_name(dest.name + ".part").exists())

    def test_retry_when_server_ignores_range(self):
        state, dest, size = self._run(support_range=False, drops=1)
        self.assertEqual(size, len(DATA))
        self.assertEqual(dest.read_bytes(), DATA)
        self.assertEqual(len(state.requests), 2)

    def test_cancel_keeps_part_for_resume(self):
        # 取消不应被当作网络错误重试
        class SlowHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                return

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(DATA)))
                self.end_headers()
                self.wfile.write(DATA[:100000])
                self.wfile.flush()
                import time
                time.sleep(1.5)

        slow = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
        threading.Thread(target=slow.serve_forever, daemon=True).start()
        tmp = Path(tempfile.mkdtemp(prefix="sxd_resume_cancel_"))
        dest = tmp / "out.bin"
        job_id = f"test-cancel-{os.getpid()}"
        import time
        ev = threading.Event()
        threading.Timer(0.3, ev.set).start()
        with self.assertRaises(Exception) as cm:
            server._stream_to_file(f"http://127.0.0.1:{slow.server_address[1]}/file", dest, job_id, ev,
                                   headers={}, pct_from=0, pct_to=100)
        slow.shutdown()
        slow.server_close()
        self.assertIn("取消", str(cm.exception))
        self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)