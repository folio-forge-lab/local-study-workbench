# -*- coding: utf-8 -*-
"""LLM CLI 桥接元数据解析回归：非 0 退出也剥离 __LLM_META__ 并给出简洁中文提示。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(ROOT))

from src.common.llm import CliChatLLM, LLMError  # noqa: E402


def _write_script(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path


class CliChatMetaTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_nonzero_exit_strips_meta_and_translates_busy(self):
        script = _write_script(self.tmp / "fake_busy.py", (
            "import sys, json\n"
            "sys.stderr.write('[qodercn] busy（qoder_busy.lock 被另一个 Qoder 任务占用）\\r\\n')\n"
            "sys.stderr.write('[codex] timeout 超过 60 秒无响应\\r\\n')\n"
            "payload = {'stage': 'none', 'model': 'none', 'fallback_used': True,"
            " 'latency_ms': 77000, 'tokens': None}\n"
            "sys.stderr.write('__LLM_META__ ' + json.dumps(payload, ensure_ascii=False) + '\\n')\n"
            "sys.stderr.write('本机 CLI 桥不可用：qodercn 与 codex 都没有给出有效答复。\\n')\n"
            "sys.exit(1)\n"))
        client = CliChatLLM({"cli": {"command": [sys.executable, str(script)],
                                     "timeout": 15}})
        with self.assertRaises(LLMError) as ctx:
            client.complete("hello")
        message = str(ctx.exception)
        self.assertNotIn("__LLM_META__", message)
        self.assertNotIn("fallback_used", message)
        self.assertIn("正忙", message)
        meta = client.last_meta
        self.assertEqual(meta["stage"], "none")
        self.assertEqual(meta["model"], "none")
        self.assertTrue(meta["fallback_used"])
        self.assertNotIn("__LLM_META__", str(meta.get("error") or ""))

    def test_timeout_detail_translates_to_chinese_hint(self):
        script = _write_script(self.tmp / "fake_timeout.py", (
            "import sys\n"
            "sys.stderr.write('[codex] timeout 超过 60 秒无响应\\n')\n"
            "__import__('json')\n"
            "sys.exit(1)\n"))
        client = CliChatLLM({"cli": {"command": [sys.executable, str(script)],
                                     "timeout": 15}})
        with self.assertRaises(LLMError) as ctx:
            client.complete("hello")
        self.assertIn("超时", str(ctx.exception))

    def test_success_preserves_stage_model_fallback(self):
        script = _write_script(self.tmp / "fake_ok.py", (
            "import sys, json\n"
            "payload = {'stage': 'qodercn', 'model': 'qodercn-primary',"
            " 'fallback_used': True, 'latency_ms': 1234, 'tokens': None}\n"
            "sys.stderr.write('__LLM_META__ ' + json.dumps(payload, ensure_ascii=False) + '\\n')\n"
            "sys.stdout.write('OK-REPLY')\n"))
        client = CliChatLLM({"cli": {"command": [sys.executable, str(script)],
                                     "timeout": 15}})
        self.assertEqual(client.complete("hi"), "OK-REPLY")
        self.assertEqual(client.last_meta["stage"], "qodercn")
        self.assertEqual(client.last_meta["model"], "qodercn-primary")
        self.assertTrue(client.last_meta["fallback_used"])

    def test_process_timeout_sets_stage(self):
        script = _write_script(self.tmp / "fake_slow.py",
                               "import time\ntime.sleep(5)\n")
        client = CliChatLLM({"cli": {"command": [sys.executable, str(script)],
                                     "timeout": 1}})
        with self.assertRaises(LLMError) as ctx:
            client.complete("hi")
        self.assertIn("超时", str(ctx.exception))
        self.assertEqual(client.last_meta["stage"], "timeout")


if __name__ == "__main__":
    unittest.main()
