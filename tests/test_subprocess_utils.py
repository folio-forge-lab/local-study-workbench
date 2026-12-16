# -*- coding: utf-8 -*-
"""Windows 静默子进程参数与 AI CLI 调用静默化测试。"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from src.common import desktop_launcher  # noqa: E402
from src.common import subprocess_utils  # noqa: E402
from src.common.llm import CliChatLLM  # noqa: E402

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010
STARTF_USESHOWWINDOW = 0x00000001


class FakeStartupInfo:
    def __init__(self, flags: int = 0, show: int = 3) -> None:
        self.dwFlags = flags
        self.wShowWindow = show


class SubprocessUtilsTests(unittest.TestCase):
    def test_windows_helper_merges_flags_and_sets_hidden_startupinfo(self) -> None:
        with patch.object(subprocess_utils.os, "name", "nt"):
            kwargs = subprocess_utils.silent_subprocess_kwargs(
                CREATE_NEW_CONSOLE | 0x200, startupinfo=FakeStartupInfo(0x40))
        self.assertTrue(kwargs["creationflags"] & CREATE_NO_WINDOW)
        self.assertFalse(kwargs["creationflags"] & CREATE_NEW_CONSOLE)
        self.assertTrue(kwargs["creationflags"] & 0x200)
        info = kwargs["startupinfo"]
        self.assertTrue(info.dwFlags & STARTF_USESHOWWINDOW)
        self.assertTrue(info.dwFlags & 0x40)
        self.assertEqual(info.wShowWindow, 0)

    def test_windows_helper_creates_startupinfo_when_omitted(self) -> None:
        with patch.object(subprocess_utils.os, "name", "nt"):
            kwargs = subprocess_utils.silent_subprocess_kwargs()
        info = kwargs["startupinfo"]
        self.assertTrue(info.dwFlags & STARTF_USESHOWWINDOW)
        self.assertEqual(info.wShowWindow, 0)
        self.assertTrue(kwargs["creationflags"] & CREATE_NO_WINDOW)

    def test_non_windows_returns_empty_kwargs(self) -> None:
        with patch.object(subprocess_utils.os, "name", "posix"):
            self.assertEqual(subprocess_utils.silent_subprocess_kwargs(0x10), {})

    @unittest.skipUnless(os.name == "nt", "Windows 专属参数")
    def test_real_windows_constants(self) -> None:
        kwargs = subprocess_utils.silent_subprocess_kwargs()
        self.assertIsInstance(kwargs["startupinfo"], subprocess.STARTUPINFO)
        self.assertEqual(kwargs["startupinfo"].wShowWindow, subprocess.SW_HIDE)
        self.assertIn(subprocess.CREATE_NO_WINDOW | 0x200,
                      (kwargs["creationflags"],
                       subprocess_utils.silent_subprocess_kwargs(0x200)["creationflags"]))

    def test_cli_chat_llm_passes_silent_kwargs(self) -> None:
        captured = {}

        def fake_run(argv, **kwargs):
            captured["argv"] = argv
            captured.update(kwargs)
            return subprocess.CompletedProcess(argv, 0, stdout=b"OK", stderr=b"")

        client = CliChatLLM({"cli": {"command": ["fake-llm-cli"], "timeout": 10}})
        with patch("src.common.llm.subprocess.run", side_effect=fake_run):
            reply = client.complete("你好")
        self.assertEqual(reply, "OK")
        if os.name == "nt":
            self.assertTrue(captured["creationflags"] & CREATE_NO_WINDOW)
            self.assertEqual(captured["startupinfo"].wShowWindow, 0)
            self.assertTrue(captured["startupinfo"].dwFlags
                            & STARTF_USESHOWWINDOW)
        else:
            self.assertNotIn("startupinfo", captured)

    @unittest.skipUnless(os.name == "nt", "Windows 专属参数")
    def test_desktop_launcher_spawn_kwargs_are_hidden(self) -> None:
        kwargs = desktop_launcher._spawn_kwargs()
        self.assertTrue(kwargs["creationflags"] & CREATE_NO_WINDOW)
        self.assertEqual(kwargs["startupinfo"].wShowWindow, 0)
        self.assertTrue(kwargs["startupinfo"].dwFlags
                        & STARTF_USESHOWWINDOW)


if __name__ == "__main__":
    unittest.main(verbosity=2)
