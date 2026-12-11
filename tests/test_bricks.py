# -*- coding: utf-8 -*-
"""确定性切砖、检索、SRS 调度与费曼自检钩子。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json, snapshot  # noqa: E402
from src.bricks import (  # noqa: E402
    build_lecture_payload,
    build_library,
    daily_sprint,
    feynman_check,
    find_brick,
    load_library,
    schedule_review,
    search_bricks,
    semantic_complete,
)
from src.common.workspace import Workspace  # noqa: E402


class SplitterTests(unittest.TestCase):
    def test_structural_rules(self) -> None:
        text = """# 演示

> 跳过普通引用块

## 1. 定义与定理

**定义（演示）**：这是一个定义。

**定理**：这是一个定理。

### 1.1 易错点

注意：这里容易出错。

```python
print("hi")
```

## 2. 小结

- 要点一
- 要点二
"""
        payload = build_lecture_payload(
            text, lecture_stem="demo", date="2026-09-01")
        kinds = [brick["kind"] for brick in payload["bricks"]]
        self.assertIn("definition", kinds)
        self.assertIn("theorem", kinds)
        self.assertIn("pitfall", kinds)
        self.assertIn("code", kinds)
        self.assertEqual(payload["brick_count"], len(payload["bricks"]))
        first = payload["bricks"][0]
        self.assertTrue(first["brick_id"].startswith("demo#b"))
        self.assertNotIn("跳过普通引用块", first["body_md"])
        code = next(brick for brick in payload["bricks"]
                    if brick["kind"] == "code")
        self.assertIn("lstlisting", code["body_tex"])


class BuildLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)
        self.course_dir = self.wb / "courses" / "calculus-1"

    def test_build_is_deterministic_and_read_only(self) -> None:
        upstream = self.tmp / "demo_upstream"
        before = snapshot(upstream)
        report = build_library(self.workspace, "calculus-1")
        after = snapshot(upstream)
        self.assertEqual(before, after, "切砖必须保持上游只读")
        self.assertTrue(report["ok"])
        self.assertEqual(report["counts"]["lectures"], 3)
        self.assertEqual(
            report["counts"]["bricks"],
            sum(item["brick_count"] for item in report["built"]))
        for item in report["built"]:
            target = Path(item["target"])
            self.assertTrue(target.is_file())
            payload = load_json(target)
            for key in ("schema_version", "source_file", "lecture_stem",
                        "date", "brick_count", "bricks"):
                self.assertIn(key, payload)
            self.assertEqual(payload["brick_count"], len(payload["bricks"]))
            for brick in payload["bricks"]:
                self.assertTrue(brick["brick_id"].startswith(
                    payload["lecture_stem"] + "#b"))

        first_bytes = {
            path.name: path.read_bytes()
            for path in (self.course_dir / "bricks").glob("*.bricks.json")
            if path.name != "bricks_index.json"}
        build_library(self.workspace, "calculus-1")
        second_bytes = {
            path.name: path.read_bytes()
            for path in (self.course_dir / "bricks").glob("*.bricks.json")
            if path.name != "bricks_index.json"}
        self.assertEqual(first_bytes, second_bytes, "切砖结果必须可复现")

        index = load_json(self.course_dir / "bricks" / "bricks_index.json")
        self.assertEqual(index["counts"]["bricks"], report["counts"]["bricks"])
        recitation = next(lecture for lecture in index["lectures"]
                          if lecture["source_kind"] == "recitation")
        self.assertEqual(recitation["date"], "2026-09-10")
        self.assertIn("复习课", recitation["title"])

    def test_search_filters(self) -> None:
        build_library(self.workspace, "calculus-1")
        hits = search_bricks(self.course_dir, "极限")
        self.assertTrue(hits)
        self.assertTrue(any("极限" in hit["title"] or
                            "极限" in hit["section"] for hit in hits))
        theorems = search_bricks(self.course_dir, "", kind="定理", limit=50)
        self.assertTrue(theorems)
        self.assertTrue(all(hit["kind"] == "theorem" for hit in theorems))
        pitfall = search_bricks(self.course_dir, "", kind="pitfall",
                                section="易错", limit=5)
        self.assertTrue(pitfall)
        self.assertLessEqual(len(search_bricks(self.course_dir, "极限",
                                               limit=1)), 1)

    def test_sprint_and_review(self) -> None:
        build_library(self.workspace, "calculus-1")
        sprint = daily_sprint(self.course_dir, limit=5)
        self.assertTrue(sprint["ok"])
        self.assertLessEqual(len(sprint["items"]), 5)
        self.assertEqual(sprint["items"][0]["status"], "red")
        self.assertIn("mastery_counts", sprint)

        mastery_path = self.course_dir / "mastery.json"
        record = schedule_review(mastery_path, "2026-09-07_limits#b001",
                                 "good", course_id="calculus-1")
        self.assertEqual(record["status"], "green")
        self.assertTrue(record["due_at"])
        saved = load_json(mastery_path)
        self.assertEqual(
            saved["bricks"]["2026-09-07_limits#b001"]["status"], "green")
        again = schedule_review(mastery_path, "2026-09-07_limits#b001",
                                "again", course_id="calculus-1")
        self.assertEqual(again["status"], "red")
        self.assertLess(float(again["ease_factor"]),
                        float(record["ease_factor"]))


class FeynmanHookTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)
        build_library(self.workspace, "calculus-1")
        self.course_dir = self.wb / "courses" / "calculus-1"
        self.brick = find_brick(self.course_dir, "2026-09-07_limits#b002")
        self.assertIsNotNone(self.brick)

    def test_local_rules(self) -> None:
        short = feynman_check(self.brick, "不会")
        self.assertEqual(short["rating"], "again")
        self.assertEqual(short["source"], "local")
        explanation = ("对任意 epsilon 大于 0，存在 delta 大于 0，"
                       "当 x 与 a 的距离小于 delta 时，函数值与极限的差小于 epsilon。")
        result = feynman_check(self.brick, explanation)
        self.assertIn(result["rating"], ("hard", "good"))
        self.assertTrue(result["matched_terms"])

    def test_llm_stub_and_failure_fallback(self) -> None:
        class StubLLM:
            def complete(self, prompt: str, *, system: str = "") -> str:
                return '{"rating":"good","feedback":"解释到位","missing":[]}'

        class BrokenLLM:
            def complete(self, prompt: str, *, system: str = "") -> str:
                raise RuntimeError("no llm")

        llm_result = feynman_check(self.brick, "任意解释内容足够长即可。",
                                   llm=StubLLM())
        self.assertEqual(llm_result["source"], "llm")
        self.assertEqual(llm_result["rating"], "good")
        fallback = feynman_check(self.brick, "任意解释内容足够长即可。",
                                 llm=BrokenLLM())
        self.assertEqual(fallback["source"], "local")
        self.assertIn("llm_error", fallback)
        library = load_library(self.course_dir)
        semantic = semantic_complete("极限", library["bricks"], limit=2)
        self.assertTrue(semantic)
        with_error = semantic_complete("极限", library["bricks"],
                                       llm=BrokenLLM(), limit=2)
        self.assertTrue(with_error)
        self.assertIn("llm_error", with_error[0])


class BricksCliTests(unittest.TestCase):
    def test_cli_build_and_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wb = copy_demo(Path(tmp))
            build_cp = subprocess.run(
                [sys.executable, "-m", "src.bricks", "build",
                 "--data-dir", str(wb), "--course", "calculus-1", "--json"],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            self.assertEqual(build_cp.returncode, 0, build_cp.stderr)
            payload = json.loads(build_cp.stdout)
            self.assertTrue(payload["ok"])
            search_cp = subprocess.run(
                [sys.executable, "-m", "src.bricks", "search",
                 "--data-dir", str(wb), "--course", "calculus-1",
                 "--query", "极限", "--limit", "3", "--json"],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            self.assertEqual(search_cp.returncode, 0, search_cp.stderr)
            hits = json.loads(search_cp.stdout)["hits"]
            self.assertTrue(hits)
            self.assertLessEqual(len(hits), 3)


if __name__ == "__main__":
    unittest.main()
