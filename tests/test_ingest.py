# -*- coding: utf-8 -*-
"""入库管线：init-course、双布局只读扫描、题库导入与 FTS5 检索。"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.common.workspace import (  # noqa: E402
    Workspace,
    WorkspaceError,
    resolve_data_dir,
    write_sessions_index,
)
from src.contracts import (  # noqa: E402
    ContractError,
    SessionIndexEntry,
    UpstreamSource,
    load_course_bindings,
    load_kp_sources,
    load_mastery,
    load_question_bank,
)
from src.ingest import (  # noqa: E402
    IngestError, import_questions, init_course, parse_json_questions)
from src.ingest.fts import search  # noqa: E402


def _make_core_output(base: Path, prefix: str = "AAA",
                      session: str = "2026-09-01_intro",
                      title: str = "演示导论",
                      lecture_date: str = "2026-09-01",
                      section: str = "1-1") -> Path:
    session_dir = base / "core_output" / prefix / session
    session_dir.mkdir(parents=True)
    (session_dir / "notes.md").write_text(
        f"# {title}\n\nepsilon-delta 示例内容。\n", encoding="utf-8")
    (session_dir / "notes.tex").write_text(
        "\\documentclass{article}\\begin{document}demo\\end{document}\n",
        encoding="utf-8")
    manifest = {
        "schema_version": "1.0",
        "pipeline": "local_study_core",
        "pipeline_version": "0.1",
        "generated_at": f"{lecture_date}T21:00:00+08:00",
        "session": {
            "session_id": session,
            "title": title,
            "lecture_date": lecture_date,
            "section": section,
            "domain": "math",
            "notes_prefix": prefix,
            "media_kind": "video",
        },
        "artifacts": {
            "notes_markdown": {"path": "notes.md", "sha256": "a" * 64,
                               "size_bytes": 10},
            "notes_tex": {"path": "notes.tex", "sha256": "b" * 64,
                          "size_bytes": 10},
            "notes_pdf": None,
        },
        "compile": {
            "status": "ok", "pdf_present": False, "pdf_bytes": 0,
            "rounds": 1, "log_fatal": False, "warnings": ["demo warning"],
        },
    }
    (session_dir / "session_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    comp_dir = base / "core_output" / prefix / "_compendium"
    comp_dir.mkdir()
    (comp_dir / "compendium.md").write_text("# 合订本\n", encoding="utf-8")
    compendium = {
        "schema_version": "1.0",
        "pipeline_version": "0.1",
        "prefix": prefix,
        "generated_at": "2026-09-02T20:00:00+08:00",
        "lectures": [
            {"order": 1, "session_id": session,
             "lecture_date": lecture_date, "title": title,
             "markdown": f"../{session}/notes.md", "tex": None},
        ],
        "outputs": {"markdown": f"{prefix}_compendium.md", "tex": None,
                    "pdf": f"{prefix}_compendium.pdf",
                    "log": f"{prefix}_compendium.log",
                    "manifest": "compendium_manifest.json"},
        "tex_generated": False,
        "compile": {"status": "skipped", "pdf_present": False,
                    "pdf_bytes": 0, "rounds": 0, "log_fatal": False,
                    "warnings": []},
        "warnings": [],
    }
    (comp_dir / "compendium_manifest.json").write_text(
        json.dumps(compendium, ensure_ascii=False, indent=2), encoding="utf-8")
    return session_dir


def _make_flat(base: Path) -> Path:
    flat = base / "flat_notes"
    flat.mkdir(parents=True)
    stem = "REC_2026-09-02_第1节_复习课"
    (flat / f"{stem}.md").write_text("# 复习课\n\nflat note\n", encoding="utf-8")
    (flat / f"{stem}.tex").write_text("tex\n", encoding="utf-8")
    (flat / f"{stem}.bricks.json").write_text(
        json.dumps({"schema_version": "1.0", "bricks": [],
                    "brick_count": 0}), encoding="utf-8")
    return flat


def _snapshot(root: Path) -> dict[str, tuple[int, str]]:
    snapshot: dict[str, tuple[int, str]] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            snapshot[rel] = (path.stat().st_mtime_ns,
                             hashlib.sha256(path.read_bytes()).hexdigest())
    return snapshot


def _sources(upstream: Path) -> list[UpstreamSource]:
    return [
        UpstreamSource(source_id="calc-lecture", kind="lecture",
                       layout="core_output",
                       root=str(upstream / "core_output"), prefix="AAA"),
        UpstreamSource(source_id="calc-recitation", kind="recitation",
                       layout="flat_dir", root=str(upstream / "flat_notes")),
    ]


class WorkspaceResolveTests(unittest.TestCase):
    def test_cli_value_wins_over_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = resolve_data_dir(Path(tmp))
            self.assertEqual(path, Path(tmp).resolve())


class InitCourseTests(unittest.TestCase):
    def test_init_creates_layout_and_registers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            upstream = temp / "upstream"
            _make_core_output(upstream)
            _make_flat(upstream)
            data_dir = temp / "wb"
            result = init_course(
                data_dir=data_dir, slug="calculus-1", name="Calc Demo",
                domain="math", sources=_sources(upstream),
                textbook_title="Demo Book", textbook_page_offset=12,
                exam_date="2027-01-08")
            self.assertTrue(result["ok"])
            course_dir = data_dir / "courses" / "calculus-1"
            for rel in (
                "course_meta.json", "sessions_index.json", "mastery.json",
                "bricks/bricks_index.json",
                "knowledge_map/kp_sources.json",
                "bank/question_bank.json", "bank/wrong_book.json",
                "cheatsheets",
            ):
                self.assertTrue((course_dir / rel).exists(), rel)
            meta = json.loads((course_dir / "course_meta.json")
                              .read_text(encoding="utf-8"))
            self.assertEqual(len(meta["sources"]), 2)
            self.assertEqual(meta["textbook"]["page_offset"], 12)
            bindings = load_course_bindings(data_dir / "courses.json")
            self.assertEqual([b.course_slug for b in bindings], ["calculus-1"])
            kp_map = load_kp_sources(course_dir / "knowledge_map" / "kp_sources.json")
            self.assertEqual(kp_map.textbook_page_offset, 12)
            self.assertEqual(len(kp_map.sources["bindings"]), 2)
            load_mastery(course_dir / "mastery.json")

            again = init_course(
                data_dir=data_dir, slug="calculus-1", name="Calc Demo",
                domain="math", sources=_sources(upstream),
                textbook_title="Demo Book", textbook_page_offset=12)
            self.assertFalse(again["created"])
            bindings = load_course_bindings(data_dir / "courses.json")
            self.assertEqual(len(bindings), 1)

    def test_init_rejects_bad_slug(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            with self.assertRaises((ContractError, IngestError, WorkspaceError)):
                init_course(
                    data_dir=temp / "wb", slug="../evil", name="Bad",
                    sources=[UpstreamSource(source_id="s", kind="lecture",
                                            layout="core_output",
                                            root=str(temp), prefix="P")])

    def test_init_requires_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ContractError):
                init_course(data_dir=Path(tmp) / "wb", slug="empty-course",
                            name="No Source")


class SessionsScanTests(unittest.TestCase):
    def test_scan_dual_layout_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            upstream = temp / "upstream"
            _make_core_output(upstream)
            _make_flat(upstream)
            before = _snapshot(upstream)
            data_dir = temp / "wb"
            init_course(data_dir=data_dir, slug="calculus-1", name="Calc Demo",
                        sources=_sources(upstream))

            workspace = Workspace.open(data_dir)
            path, payload = write_sessions_index(workspace, "calculus-1")
            after = _snapshot(upstream)
            self.assertEqual(before, after, "扫描必须保持上游只读")
            self.assertEqual(payload["counts"]["total"], 2)

            sessions = {entry["source_kind"]: entry for entry in payload["sessions"]}
            lecture = sessions["lecture"]
            self.assertEqual(lecture["layout"], "core_output")
            self.assertEqual(lecture["manifest_path"],
                             "AAA/2026-09-01_intro/session_manifest.json")
            self.assertEqual(lecture["notes_markdown"],
                             "AAA/2026-09-01_intro/notes.md")
            self.assertEqual(lecture["status"], "ok")
            self.assertIn("demo warning", lecture["warnings"])
            self.assertEqual(len(lecture["manifest_sha256"]), 64)

            recitation = sessions["recitation"]
            self.assertEqual(recitation["layout"], "flat_dir")
            self.assertEqual(recitation["lecture_date"], "2026-09-02")
            self.assertEqual(recitation["section"], "第1节")
            self.assertEqual(recitation["title"], "复习课")
            self.assertTrue(recitation["bricks_file"].endswith(".bricks.json"))

            core_report = next(source for source in payload["sources"]
                               if source["source_id"] == "calc-lecture")
            self.assertIsNotNone(core_report["compendium"])
            self.assertEqual(core_report["compendium"]["lecture_count"], 1)

            for item in payload["sessions"]:
                SessionIndexEntry.from_dict(item).validate()
            persisted = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(persisted["counts"]["total"], 2)

    def test_missing_upstream_records_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            data_dir = temp / "wb"
            init_course(
                data_dir=data_dir, slug="ghost", name="Ghost",
                sources=[UpstreamSource(
                    source_id="ghost-src", kind="lecture",
                    layout="core_output", root=str(temp / "missing"),
                    prefix="GHOST")])
            payload = json.loads(
                (data_dir / "courses" / "ghost" / "sessions_index.json")
                .read_text(encoding="utf-8"))
            self.assertEqual(payload["counts"]["total"], 0)
            self.assertTrue(payload["warnings"])

    def test_multi_prefix_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            upstream = temp / "upstream"
            _make_core_output(upstream, prefix="AAA")
            _make_core_output(
                upstream, prefix="BBB", session="2026-09-03_recitation",
                title="习题课讲义", lecture_date="2026-09-03", section="R-1")
            data_dir = temp / "wb"
            init_course(
                data_dir=data_dir, slug="multi-prefix", name="Multi Prefix",
                sources=[
                    UpstreamSource(
                        source_id="multi-lecture", kind="lecture",
                        layout="core_output",
                        root=str(upstream / "core_output"), prefix="AAA"),
                    UpstreamSource(
                        source_id="multi-recitation", kind="recitation",
                        layout="core_output",
                        root=str(upstream / "core_output"), prefix="BBB"),
                ])
            payload = json.loads(
                (data_dir / "courses" / "multi-prefix" / "sessions_index.json")
                .read_text(encoding="utf-8"))
            self.assertEqual(payload["counts"]["total"], 2)
            self.assertEqual(payload["counts"]["by_source"], {
                "multi-lecture": 1, "multi-recitation": 1})
            self.assertEqual([item["prefix"] for item in payload["sources"]],
                             ["AAA", "BBB"])
            self.assertEqual(
                [item["session_id"] for item in payload["sessions"]],
                ["2026-09-01_intro", "2026-09-03_recitation"])
            compendiums = [item["compendium"] is not None
                           for item in payload["sources"]]
            self.assertEqual(compendiums, [True, True])


MD_FIXTURE = """# 测试题集

## 题目 1：epsilon 证明
tags: limits, epsilon-delta
difficulty: 2

用 epsilon-delta 定义证明极限。

### 答案

取 delta 即可完成证明。

### 提示 1

先展开绝对值。

### 提示 2

做代数放缩。

### 提示 3

回代验证量词。

## 题目 2：夹逼定理
difficulty: 3

用夹逼定理证明振荡序列的极限为 0。

### 答案

两端极限都为 0，故由夹逼定理得证。

### 提示 1
利用有界性。
### 提示 2
两边同除以 n。
### 提示 3
直接夹逼。
"""


class QuestionImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.temp = Path(self._tmp.name)
        self.data_dir = self.temp / "wb"
        self._init_dummy_course("calculus-1")
        self.bank_path = (self.data_dir / "courses" / "calculus-1"
                          / "bank" / "question_bank.json")
        self.fts_path = (self.data_dir / "courses" / "calculus-1"
                         / "bank" / "kb_fts.sqlite")

    def _init_dummy_course(self, slug: str) -> None:
        init_course(
            data_dir=self.data_dir, slug=slug, name="Demo Course",
            sources=[UpstreamSource(
                source_id="demo-src", kind="lecture", layout="core_output",
                root=str(self.temp / "nonexistent"), prefix="DEMO")])

    def test_import_markdown_and_search(self) -> None:
        source = self.temp / "drills.md"
        source.write_text(MD_FIXTURE, encoding="utf-8")
        result = import_questions(
            data_dir=self.data_dir, course="calculus-1", inputs=[source])
        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(result["bank_count"], 2)
        self.assertEqual(result["fts"]["indexed"], 2)

        bank = load_question_bank(self.bank_path)
        self.assertEqual([q.question_id for q in bank.questions],
                         ["q-0001", "q-0002"])
        first = bank.questions[0]
        self.assertEqual(first.tags, ["limits", "epsilon-delta"])
        self.assertEqual(first.difficulty, 2)
        self.assertEqual(len(first.hints), 3)
        self.assertTrue(all(first.hints))
        self.assertIn("delta", first.answer_md)

        hits = search(self.fts_path, "epsilon")
        self.assertIn("q-0001", [hit["question_id"] for hit in hits])
        cjk_hits = search(self.fts_path, "夹逼定")
        self.assertIn("q-0002", [hit["question_id"] for hit in cjk_hits])

        # Windows 上若 sqlite 连接未关闭，unlink 会抛 WinError 32。
        self.fts_path.unlink()
        self.assertFalse(self.fts_path.exists())

    def test_import_json_replace_and_skip(self) -> None:
        json_source = self.temp / "bank.json"
        payload = [
            {
                "id": "custom-1",
                "title": "JSON 题",
                "stem": "binary search 的时间复杂度",
                "answer": "O(log n)",
                "hints": ["取中点", "折半", "写出递推式"],
                "tags": "algorithms, search",
                "difficulty": 2,
            },
            {
                "title": "坏题",
                "stem": "",
            },
        ]
        json_source.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        result = import_questions(
            data_dir=self.data_dir, course="calculus-1", inputs=[json_source])
        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["skipped"], 1)
        bank = load_question_bank(self.bank_path)
        self.assertEqual(bank.questions[0].question_id, "custom-1")
        self.assertEqual(bank.questions[0].tags, ["algorithms", "search"])

        result = import_questions(
            data_dir=self.data_dir, course="calculus-1", inputs=[json_source])
        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["skipped"], 2)

        payload[0]["stem"] = "binary search 的均摊复杂度"
        json_source.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        result = import_questions(
            data_dir=self.data_dir, course="calculus-1",
            inputs=[json_source], replace=True)
        self.assertEqual(result["imported"], 1)
        bank = load_question_bank(self.bank_path)
        self.assertIn("均摊", bank.questions[0].stem_md)

    def test_import_requires_initialized_course(self) -> None:
        source = self.temp / "q.md"
        source.write_text("## 题目 1：x\n\n题干\n", encoding="utf-8")
        with self.assertRaises(WorkspaceError):
            import_questions(data_dir=self.data_dir, course="no-such-course",
                             inputs=[source])

    def test_import_json_empty_hints_store_empty_list(self) -> None:
        json_source = self.temp / "empty_hints.json"
        payload = {"questions": [
            {"question_id": "empty-1", "title": "全空占位",
             "stem_md": "题干", "hints": ["None", " none ", "", None]},
            {"question_id": "empty-2", "title": "hint 字段全空",
             "stem_md": "题干", "hint1": None, "hint2": "  ", "hint3": "None"},
            {"question_id": "mixed-1", "title": "混合",
             "stem_md": "题干", "hints": [None, "先画图", "none", ""]},
        ]}
        json_source.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        result = import_questions(
            data_dir=self.data_dir, course="calculus-1", inputs=[json_source])
        self.assertEqual(result["imported"], 3)
        raw = json.loads(self.bank_path.read_text(encoding="utf-8"))
        by_id = {item["question_id"]: item for item in raw["questions"]}
        self.assertEqual(by_id["empty-1"]["hints"], [])
        self.assertEqual(by_id["empty-2"]["hints"], [])
        self.assertEqual(by_id["mixed-1"]["hints"], ["先画图", "", ""])


class QuestionHintCleaningTests(unittest.TestCase):
    def test_all_empty_hints_return_empty_list(self) -> None:
        payload = {"questions": [
            {"title": "全占位", "stem_md": "题干",
             "hints": ["None", " none ", "", None]},
            {"title": "无 hints 字段", "stem_md": "题干"},
            {"title": "hint1..3 全空", "stem_md": "题干",
             "hint1": None, "hint2": "  ", "hint3": "None"},
        ]}
        parsed = parse_json_questions(json.dumps(payload, ensure_ascii=False))
        self.assertEqual([item.hints for item in parsed], [[], [], []])

    def test_mixed_none_keeps_real_hints(self) -> None:
        payload = {"questions": [
            {"title": "混合", "stem_md": "题干",
             "hints": [None, "第一步", "none", " ", "第二步"]},
            {"title": "hint 字段混合", "stem_md": "题干",
             "hint1": "None", "hint2": "真实提示", "hint3": ""},
        ]}
        parsed = parse_json_questions(json.dumps(payload, ensure_ascii=False))
        self.assertEqual(parsed[0].hints, ["第一步", "第二步"])
        self.assertEqual(parsed[1].hints, ["真实提示"])

    def test_normal_three_hints_preserved(self) -> None:
        payload = {"questions": [
            {"title": "正常", "stem_md": "题干",
             "hints": ["第一层", "第二层", "第三层"]},
            {"title": "正常 hint 字段", "stem_md": "题干",
             "hint1": "一", "hint2": "二", "hint3": "三"},
        ]}
        parsed = parse_json_questions(json.dumps(payload, ensure_ascii=False))
        self.assertEqual(parsed[0].hints, ["第一层", "第二层", "第三层"])
        self.assertEqual(parsed[1].hints, ["一", "二", "三"])


class CliTests(unittest.TestCase):
    def test_cli_init_and_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            data_dir = temp / "wb"
            source_spec = ("source_id=cli-src;kind=lecture;layout=core_output;"
                           "root=none;prefix=CLI")
            init_cp = subprocess.run(
                [sys.executable, "-m", "src.ingest", "init-course",
                 "--data-dir", str(data_dir), "--slug", "cli-course",
                 "--name", "CLI Demo", "--source", source_spec, "--json"],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            self.assertEqual(init_cp.returncode, 0, init_cp.stderr)
            payload = json.loads(init_cp.stdout)
            self.assertTrue(payload["ok"])

            question_file = temp / "q.md"
            question_file.write_text(
                "## 题目 1：命令行导入\n\n用 epsilon 证明。\n\n"
                "### 答案\n\n略。\n", encoding="utf-8")
            import_cp = subprocess.run(
                [sys.executable, "-m", "src.ingest", "import-questions",
                 "--data-dir", str(data_dir), "--course", "cli-course",
                 "--input", str(question_file), "--json"],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            self.assertEqual(import_cp.returncode, 0, import_cp.stderr)
            result = json.loads(import_cp.stdout)
            self.assertEqual(result["imported"], 1)
            self.assertTrue(
                (data_dir / "courses" / "cli-course" / "bank"
                 / "kb_fts.sqlite").is_file())

    def test_cli_bad_source_spec(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp = subprocess.run(
                [sys.executable, "-m", "src.ingest", "init-course",
                 "--data-dir", tmp, "--slug", "cli-course", "--name", "CLI",
                 "--source", "not-a-kv-spec"],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            self.assertEqual(cp.returncode, 2)


if __name__ == "__main__":
    unittest.main()
