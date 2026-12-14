# -*- coding: utf-8 -*-
"""BridgeRouter 前端调度器的竞速与熔断单元测试（通过 Node 执行）。"""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tests" / "bridge_router.test.js"


class BridgeRouterJsTests(unittest.TestCase):
    def test_bridge_router_node_suite(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node 不可用，跳过 BridgeRouter JS 单元测试")
        completed = subprocess.run(
            [node, str(SCRIPT)], cwd=str(ROOT), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(completed.returncode, 0,
                         completed.stdout + "\n" + completed.stderr)
        self.assertIn("11/11 passed", completed.stdout)


if __name__ == "__main__":
    unittest.main()
