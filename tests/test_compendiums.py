# -*- coding: utf-8 -*-
"""Study Pack 合订本：索引、上传、多 PDF 装订书签、精选汇编与安全读取。"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from _demo_support import copy_demo, load_json  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.web.page import combined_page_source  # noqa: E402

PAGE = combined_page_source()
from src.web.server import create_web_server  # noqa: E402

from plugins.study_pack import compendiums, notes  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
NODE = shutil.which("node")

try:
    from pypdf import PdfReader  # noqa: F401,E402
    HAVE_PYPDF = True
except ImportError:  # pragma: no cover - 可选增强依赖未安装
    HAVE_PYPDF = False
try:
    from reportlab.pdfgen import canvas  # noqa: F401,E402
    HAVE_REPORTLAB = True
except ImportError:  # pragma: no cover - 可选增强依赖未安装
    HAVE_REPORTLAB = False

HAVE_PDF = HAVE_PYPDF and HAVE_REPORTLAB
SKIP_PDF = "未安装 pypdf / reportlab（requirements.txt 可选增强依赖）"


def make_pdf(path: Path, pages: int, label: str) -> Path:
    from reportlab.pdfgen import canvas as pdf_canvas
    c = pdf_canvas.Canvas(str(path))
    for index in range(pages):
        c.drawString(72, 720, f"{label} page {index + 1}")
        c.showPage()
    c.save()
    return path


@unittest.skipUnless(HAVE_PDF, SKIP_PDF)
class CompendiumCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)
        self.slug = "calculus-1"

    def _upload(self, name: str, pages: int, title: str,
                kind: str = "compilation") -> dict:
        source = make_pdf(self.tmp / (name + ".pdf"), pages, name)
        return compendiums.upload_pdf(
            self.workspace, self.slug, filename=name + ".pdf",
            title=title, kind=kind, data=source.read_bytes())

    def test_upload_registers_index_and_supports_delete(self) -> None:
        entry = self._upload("upload-a", 2, "本地上传示例")
        self.assertEqual(entry["kind"], "compilation")
        self.assertEqual(entry["source"], "uploaded")
        self.assertEqual(entry["page_count"], 2)
        self.assertTrue(entry["deletable"])
        self.assertTrue(entry["pdf_url"].startswith("/api/file?"))
        index = load_json(compendiums.index_path(self.workspace))
        self.assertEqual(index["schema_version"], "1.0")
        self.assertEqual(index["entries"][0]["id"], entry["id"])
        rows = compendiums.list_entries(self.workspace, self.slug)
        self.assertEqual([row["title"] for row in rows], ["本地上传示例"])
        file_path = self.wb / index["entries"][0]["file_path"]
        self.assertTrue(file_path.is_file())
        compendiums.delete_entry(self.workspace, self.slug, entry["id"])
        self.assertEqual(compendiums.list_entries(self.workspace, self.slug), [])
        self.assertFalse(file_path.exists())

    def test_exercise_compilation_badge(self) -> None:
        exercise = self._upload("course-exercises", 1, "课程习题_期末合订本",
                                kind="compilation")
        self.assertEqual(exercise["kind"], "compilation")
        self.assertEqual(exercise["kind_label"], "习题汇编")
        normal = self._upload("course-recite", 1, "核心考点与背诵汇编",
                              kind="compilation")
        self.assertEqual(normal["kind_label"], "背诵 / 讲义汇编")
        rows = compendiums.list_entries(self.workspace, self.slug)
        labels = {row["title"]: row["kind_label"] for row in rows}
        self.assertEqual(labels["课程习题_期末合订本"], "习题汇编")

    def test_bind_pdfs_writes_clickable_outline(self) -> None:
        first = self._upload("bind-a", 2, "分册甲")
        second = self._upload("bind-b", 1, "分册乙")
        result = compendiums.bind_pdfs(
            self.workspace, self.slug, title="测试合订本", kind="compendium",
            sources=[{"type": "entry", "id": first["id"]},
                     {"type": "entry", "id": second["id"]}])
        self.assertEqual(result["page_count"], 3)
        entry = result["entry"]
        self.assertEqual(entry["kind"], "compendium")
        self.assertEqual(entry["source"], "bound")
        self.assertEqual(entry["page_count"], 3)
        self.assertEqual([row["pages"] for row in entry["merged_files"]], [2, 1])
        reader = PdfReader(str(self.wb / compendiums.load_index(
            self.workspace)["entries"][-1]["file_path"]))
        self.assertEqual(len(reader.pages), 3)
        titles = [str(item.title) for item in reader.outline]
        self.assertEqual(titles, ["分册甲", "分册乙"])
        with self.assertRaises(compendiums.CompendiumError):
            compendiums.bind_pdfs(
                self.workspace, self.slug, title="只有一份", kind="compendium",
                sources=[{"type": "entry", "id": first["id"]}])

    def test_build_compilation_filters_and_outline(self) -> None:
        result = compendiums.build_compilation(
            self.workspace, self.slug, title="红黄精选",
            lecture_stems=[], statuses=["red", "yellow"], kinds=[])
        self.assertGreater(result["brick_count"], 0)
        self.assertGreaterEqual(result["page_count"], 1)
        entry = result["entry"]
        self.assertEqual(entry["kind"], "compilation")
        self.assertEqual(entry["source"], "generated")
        data = notes.notes_view(self.workspace)
        course = next(row for row in data["courses"]
                      if row["slug"] == self.slug)
        stem = course["lectures"][0]["stem"]
        single = compendiums.build_compilation(
            self.workspace, self.slug, title="单讲精选",
            lecture_stems=[stem], statuses=[], kinds=[])
        self.assertEqual(single["lecture_count"], 1)
        index = compendiums.load_index(self.workspace)
        path = self.wb / next(row["file_path"] for row in index["entries"]
                              if row["id"] == single["entry"]["id"])
        reader = PdfReader(str(path))
        self.assertGreaterEqual(len(reader.pages), 1)
        self.assertTrue(reader.outline)

    def test_upload_validation(self) -> None:
        with self.assertRaises(compendiums.CompendiumError):
            compendiums.upload_pdf(
                self.workspace, self.slug, filename="bad.pdf", title="",
                kind="compendium", data=b"not a pdf")
        with self.assertRaises(compendiums.CompendiumError):
            compendiums.upload_pdf(
                self.workspace, self.slug, filename="x.pdf", title="",
                kind="unknown",
                data=make_pdf(self.tmp / "x.pdf", 1, "x").read_bytes())
        with patch.object(compendiums, "MAX_UPLOAD_BYTES", 8):
            with self.assertRaises(compendiums.CompendiumError):
                compendiums.upload_pdf(
                    self.workspace, self.slug, filename="big.pdf", title="",
                    kind="compendium",
                    data=make_pdf(self.tmp / "big.pdf", 1, "big").read_bytes())

    def test_traversal_entries_are_not_listed_or_deleted(self) -> None:
        payload = {
            "schema_version": "1.0",
            "entries": [{
                "id": "cp-bad", "space_id": self.slug, "title": "越界",
                "kind": "compendium", "source": "uploaded",
                "file_path": "courses/calculus-1/course_meta.json",
                "page_count": 1, "size_bytes": 1, "updated_at": "",
            }],
        }
        path = compendiums.index_path(self.workspace)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False),
                        encoding="utf-8")
        self.assertEqual(compendiums.list_entries(self.workspace, self.slug), [])
        with self.assertRaises(compendiums.CompendiumError):
            compendiums.delete_entry(self.workspace, self.slug, "cp-bad")


@unittest.skipUnless(HAVE_PDF, SKIP_PDF)
class CompendiumWebTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=self.server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return response.status, response.read()

    def _post_json(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read())

    def _post_pdf(self, path: str, payload: bytes, content_type: str):
        request = urllib.request.Request(
            self.base + path, data=payload,
            headers={"Content-Type": content_type}, method="POST")
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read())

    def test_binary_upload_preview_and_safe_root(self) -> None:
        from urllib.parse import urlencode
        pdf = make_pdf(self.tmp / "upload.pdf", 2, "web")
        query = urlencode({"course": "calculus-1", "filename": "upload.pdf",
                           "title": "网页上传", "kind": "compendium"})
        status, data = self._post_pdf(
            "/api/compendiums/upload?" + query,
            pdf.read_bytes(), "application/pdf")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        entry = data["entry"]
        self.assertEqual(entry["page_count"], 2)
        status, body = self._get(entry["pdf_url"])
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b"%PDF-"))
        listing = json.loads(self._get(
            "/api/compendiums?course=calculus-1")[1])
        self.assertEqual(listing["entries"][0]["id"], entry["id"])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/file?course=calculus-1&root=compendiums"
                      "&source=&path=../course_meta.json")
        self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post_pdf(
                "/api/compendiums/upload?course=calculus-1",
                pdf.read_bytes(), "application/octet-stream")
        self.assertEqual(ctx.exception.code, 400)
        deleted = self._post_json(
            "/api/compendiums/delete",
            {"course": "calculus-1", "id": entry["id"]})[1]
        self.assertTrue(deleted["ok"])


class CompendiumPageWiringTests(unittest.TestCase):
    def test_host_and_plugin_surfaces(self) -> None:
        notes_js = (ROOT / "registry" / "bundles" / "study_pack" / "web"
                    / "notes.js").read_text(encoding="utf-8")
        for token in ("合订本与资料汇编", "📚 一键合订", "+ 上传 PDF",
                      "nt-kind-", "/api/compendiums/bind",
                      "/api/compendiums/build", "/api/compendiums/upload",
                      "/api/compendiums/delete", "页数", "nt-page-go",
                      "自建合订", "本地上传"):
            self.assertIn(token, notes_js, token)
        for token in ("nt-compendiums", "nt-comp-card", "nt-kind-comp",
                      "nt-kind-sheet", "nt-kind-compil", "nt-modal-mask",
                      "nt-src-grid", "nt-picked-row"):
            self.assertIn(token, PAGE, token)
        manifest = load_json(ROOT / "registry" / "bundles" / "study_pack"
                             / "plugin.json")
        routes = {entry["path"]: entry for entry in manifest["api_handlers"]}
        self.assertTrue(routes["/api/compendiums/upload"]["binary"])
        for path in ("/api/compendiums", "/api/compendiums/bind",
                     "/api/compendiums/build", "/api/compendiums/delete"):
            self.assertIn(path, routes)
        self.assertEqual(manifest["version"], "2.3.0")


@unittest.skipUnless(NODE, "node 未安装，跳过 JS 语法用例")
class CompendiumJsSyntaxTests(unittest.TestCase):
    def test_node_check_notes(self) -> None:
        notes_js = (ROOT / "registry" / "bundles" / "study_pack" / "web"
                    / "notes.js")
        result = subprocess.run([NODE, "--check", str(notes_js)],
                                capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        match = re.search(r"<script>\n(.*?)\n</script>", PAGE, re.S)
        self.assertIsNotNone(match)
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        page_js = tmp / "page_inline.js"
        page_js.write_text(match.group(1), encoding="utf-8", newline="\n")
        result = subprocess.run([NODE, "--check", str(page_js)],
                                capture_output=True, text=True, timeout=60,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(HAVE_PDF, SKIP_PDF)
class CompendiumFilterAndNoAnswerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)
        self.slug = "calculus-1"
        # 在演示工作区注入一条含解析的 example 砖块，不触碰任何上游文件
        bricks_dir = self.wb / "courses" / self.slug / "bricks"
        (bricks_dir / "2026-09-21_examples.bricks.json").write_text(
            json.dumps({
                "schema_version": "1.0",
                "source_file": "examples.md",
                "lecture_stem": "2026-09-07_limits",
                "date": "2026-09-07",
                "brick_count": 1,
                "bricks": [{
                    "brick_id": "2026-09-07_limits#b999",
                    "lecture_stem": "2026-09-07_limits",
                    "date": "2026-09-07",
                    "section": "例题练习",
                    "kind": "example",
                    "title": "经典极限求值题",
                    "body_md": (
                        "求极限题干表达式。\n\n"
                        "**解答**：\n"
                        "这里包含 answer 剧透过程与最终提示。"
                    ),
                }],
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        from plugins.study_pack.bricks.library import build_library
        build_library(self.workspace, self.slug)

    def _pdf_text(self, rel_path: str) -> str:
        reader = PdfReader(str(self.wb / rel_path))
        return "\n".join((page.extract_text() or "") for page in reader.pages)

    def test_include_answers_and_only_kinds_and_upstream_tex_untouched(self) -> None:
        tex_file = (self.wb.parent / "demo_upstream" / "core_output"
                    / "CALC" / "2026-09-07_limits" / "limits.tex")
        tex_mtime_before = tex_file.stat().st_mtime_ns

        with_ans = compendiums.build_compilation(
            self.workspace, self.slug, title="完整汇编",
            lecture_stems=[], statuses=[], kinds=[],
            include_answers=True)
        self.assertTrue(with_ans["ok"])
        self.assertNotIn("_no_ans", with_ans["entry"]["file_name"])
        self.assertIn("answer", self._pdf_text(with_ans["entry"]["file_path"]).lower())

        no_ans = compendiums.build_compilation(
            self.workspace, self.slug, title="无答案刷题版",
            lecture_stems=[], statuses=[], kinds=[],
            include_answers=False, only_kinds=["example"])
        self.assertTrue(no_ans["ok"])
        self.assertIn("compilation_no_ans", no_ans["entry"]["file_name"])
        self.assertEqual(no_ans["entry"]["original_name"], "_no_ans.pdf")
        no_ans_text = self._pdf_text(no_ans["entry"]["file_path"])
        self.assertNotIn("answer", no_ans_text.lower())
        self.assertNotIn("剧透过程", no_ans_text)
        self.assertIn("经典极限求值题", no_ans_text)

        filtered = compendiums.build_compilation(
            self.workspace, self.slug, title="定理与易错浓缩",
            lecture_stems=[], statuses=[], kinds=[],
            include_answers=False, only_kinds=["theorem", "pitfall"])
        self.assertTrue(filtered["ok"])
        filtered_text = self._pdf_text(filtered["entry"]["file_path"])
        self.assertIn("夹逼定理", filtered_text)
        self.assertIn("链式法则易错点", filtered_text)
        self.assertNotIn("【例题】", filtered_text)
        self.assertNotIn("【定义】", filtered_text)
        self.assertNotIn("经典极限求值题", filtered_text)

        # 上游 .tex 文件 mtime 严禁改动
        self.assertEqual(tex_file.stat().st_mtime_ns, tex_mtime_before)

        # 前端入口标记检查
        notes_js = (ROOT / "registry" / "bundles" / "study_pack" / "web"
                    / "notes.js").read_text(encoding="utf-8")
        for token in ("nt-smart-answers", "nt-smart-kind-chips",
                      "答案随题", "答案放附录", "不带答案",
                      "answer_placement", "include_answers", "only_kinds"):
            self.assertIn(token, notes_js, token)

    def test_answer_placement_appendix_and_legacy_compat(self) -> None:
        app = compendiums.build_compilation(
            self.workspace, self.slug, title="附录测试汇编",
            lecture_stems=[], statuses=[], kinds=[],
            answer_placement="appendix", only_kinds=["example"])
        self.assertTrue(app["ok"])
        self.assertEqual(app["answer_placement"], "appendix")
        self.assertTrue(app["include_answers"])
        self.assertIn("compilation_appendix", app["entry"]["file_name"])
        self.assertTrue(app["entry"].get("html_url"))
        html_path = (self.wb / app["entry"]["file_path"]).with_suffix(".html")
        html_text = html_path.read_text(encoding="utf-8")
        self.assertIn("参考答案与解析附录", html_text)
        main_part, app_part = html_text.split("参考答案与解析附录", 1)
        self.assertIn("经典极限求值题", main_part)
        self.assertNotIn("剧透过程", main_part)
        self.assertIn("剧透过程", app_part)
        pdf_text = self._pdf_text(app["entry"]["file_path"])
        self.assertIn("参考答案与解析附录", pdf_text)
        self.assertIn("经典极限求值题", pdf_text)
        self.assertIn("剧透过程", pdf_text)

        # 旧参数 include_answers=False 自动映射为 none
        legacy = compendiums.build_compilation(
            self.workspace, self.slug, title="旧参兼容版",
            lecture_stems=[], statuses=[], kinds=[],
            include_answers=False, only_kinds=["example"])
        self.assertEqual(legacy["answer_placement"], "none")
        self.assertFalse(legacy["include_answers"])


class MultiLectureZipExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = copy_demo(self.tmp)
        self.workspace = Workspace.open(self.wb)
        self.slug = "calculus-1"
        binding = self.workspace.binding(self.slug)
        src = binding.sources[0]
        from src.common.workspace import resolve_source_root
        src_root = resolve_source_root(src, self.workspace.root)
        sessions = load_json(self.workspace.paths(self.slug)["sessions_index"])
        entry = next(s for s in sessions["sessions"]
                     if s.get("session_id") == "2026-09-07_limits")
        md_file = (src_root / entry["notes_markdown"]).resolve()
        lec_dir = md_file.parent
        # 为第一讲添加图片引用（真实存在图片 + 缺失图片），并写入 transcript.md
        img_dir = lec_dir / "imgs"
        img_dir.mkdir(parents=True, exist_ok=True)
        (img_dir / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\nDEMO_PNG")
        orig = md_file.read_text(encoding="utf-8")
        md_file.write_text(
            orig + "\n\n![示意图](imgs/chart.png)\n"
            "![缺失图](imgs/missing.png)\n"
            "![越界图](../outside/secret.png)\n",
            encoding="utf-8",
        )
        outside = lec_dir.parent / "outside"
        outside.mkdir(parents=True, exist_ok=True)
        (outside / "secret.png").write_bytes(b"SECRET_OUTSIDE_BYTES")
        tx_file = lec_dir / "transcript.md"
        tx_file.write_text("# 原文稿\n[00:12] 演示时间戳内容\n", encoding="utf-8")

    def test_export_lectures_zip_assets_transcript_and_traversal(self) -> None:
        import zipfile
        import io
        from plugins.study_pack import routes as sp_routes

        data, filename, meta = compendiums.export_lectures_zip(
            self.workspace, self.slug,
            stems=["2026-09-07_limits"], include_transcript=True)
        self.assertEqual(filename, "calculus-1_lectures.zip")
        self.assertEqual(meta["exported_lectures"], 1)
        self.assertEqual(meta["assets_count"], 1)
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("2026-09-07_limits.md", names)
            self.assertIn("transcripts/2026-09-07_limits.md", names)
            self.assertIn("README.md", names)
            asset_names = [n for n in names if n.startswith("assets/")]
            self.assertEqual(len(asset_names), 1)
            md_out = zf.read("2026-09-07_limits.md").decode("utf-8")
            self.assertIn(f"![示意图]({asset_names[0]})", md_out)
            self.assertIn("imgs/missing.png", md_out)
            self.assertNotIn("SECRET_OUTSIDE_BYTES", b"".join(zf.read(n) for n in zf.namelist()).decode("utf-8", errors="ignore"))
            readme = zf.read("README.md").decode("utf-8")
            self.assertIn("缺失", readme)
            self.assertEqual(zf.read(asset_names[0]), b"\x89PNG\r\n\x1a\nDEMO_PNG")

        # 路径越界拦截
        with self.assertRaises(compendiums.CompendiumError):
            compendiums.export_lectures_zip(
                self.workspace, self.slug, stems=["../secret"])

        # HTTP /api/notes/export_zip 路由端到端验证
        server = create_web_server(self.wb, host="localhost", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://{LOOPBACK}:{server.server_address[1]}"
        with urllib.request.urlopen(
            base + "/api/notes/export_zip?course=calculus-1"
            "&stems=2026-09-07_limits&include_transcript=1", timeout=30
        ) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Content-Type"), "application/zip")
            cd = resp.headers.get("Content-Disposition") or ""
            self.assertIn('filename="calculus-1_lectures.zip"', cd)
            self.assertIn("filename*=UTF-8''", cd)
            raw_zip = resp.read()
        with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
            self.assertIn("2026-09-07_limits.md", zf.namelist())
            self.assertIn("transcripts/2026-09-07_limits.md", zf.namelist())


if __name__ == "__main__":
    unittest.main()
