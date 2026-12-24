"""关闭窗口保护：有排队/下载中任务时先确认，默认焦点在「否」。"""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

import app


class ClosingGuardTests(unittest.TestCase):
    def _guard(self, counts, mb_result=7, env_action=None):
        mbox = mock.Mock(return_value=mb_result)
        fake_windll = SimpleNamespace(user32=SimpleNamespace(MessageBoxW=mbox))
        env = dict(os.environ)
        env.pop("SXD_TEST_CLOSE_ACTION", None)
        if env_action is not None:
            env["SXD_TEST_CLOSE_ACTION"] = env_action
        with mock.patch.object(app.server, "active_job_counts", return_value=counts), \
                mock.patch.object(app.ctypes, "windll", fake_windll), \
                mock.patch.dict(os.environ, env, clear=True):
            guard = app.make_closing_guard()
            result = guard()
        return result, mbox

    def test_idle_closes_without_prompt(self):
        result, mbox = self._guard((0, 0))
        self.assertIsNone(result)
        mbox.assert_not_called()

    def test_active_prompt_no_keeps_window_open(self):
        result, mbox = self._guard((1, 1), mb_result=7)  # IDNO
        self.assertIs(result, False)
        mbox.assert_called_once()
        args = mbox.call_args[0]
        self.assertIn("有 1 个任务正在下载，另有 1 个排队中", args[1])
        # MB_YESNO=0x4 | MB_ICONWARNING=0x30 | MB_DEFBUTTON2=0x100
        self.assertEqual(args[3], 0x4 | 0x30 | 0x100)

    def test_active_prompt_yes_closes(self):
        result, mbox = self._guard((2, 0), mb_result=6)  # queued=2, running=0 → IDYES
        self.assertIsNone(result)
        mbox.assert_called_once()
        self.assertIn("有 2 个任务正在排队等待下载", mbox.call_args[0][1])

    def test_env_overrides(self):
        r1, m1 = self._guard((1, 0), env_action="cancel")
        r2, m2 = self._guard((1, 0), env_action="allow")
        self.assertIs(r1, False)
        self.assertIsNone(r2)
        m1.assert_not_called()
        m2.assert_not_called()


if __name__ == "__main__":
    unittest.main()