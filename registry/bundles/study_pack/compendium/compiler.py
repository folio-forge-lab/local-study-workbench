# -*- coding: utf-8 -*-
"""速查表编译器：筛选 -> 渲染 -> 临时目录编译 -> 原子覆盖 -> 同步。"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from ..bricks.library import BricksError, load_library, normalize_kind_filter
from ..bricks.mastery import load_mastery
from src.common.atomic import atomic_write_bytes, atomic_write_text
from src.common.subprocess_utils import silent_subprocess_kwargs
from src.common.workspace import Workspace, now_iso, resolve_source_root
from .render import KIND_LABELS, STATUS_LABELS, render_markdown, render_tex

SCHEMA_VERSION = "1.0"
Compiler = Callable[[Path, Path, int], dict]


class CompendiumError(RuntimeError):
    pass


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def output_names(slug: str) -> dict[str, str]:
    return {
        "markdown": f"{slug}_cheatsheet.md",
        "tex": f"{slug}_cheatsheet.tex",
        "pdf": f"{slug}_cheatsheet.pdf",
        "weak_markdown": f"{slug}_weak_pack.md",
        "weak_tex": f"{slug}_weak_pack.tex",
        "weak_pdf": f"{slug}_weak_pack.pdf",
    }


def load_compendium_context(workspace: Workspace, slug: str,
                            ) -> dict[str, Any]:
    """只读读取上游 compendium_manifest.json，用于讲次排序与来源标注。"""
    binding = workspace.binding(slug)
    source_map = {source.source_id: source for source in binding.sources}
    sessions_path = workspace.paths(slug)["sessions_index"]
    data = _read_json(sessions_path)
    lecture_order: dict[str, int] = {}
    contexts: list[dict[str, Any]] = []
    counter = 0
    for report in data.get("sources") or []:
        if not isinstance(report, dict):
            continue
        compendium = report.get("compendium")
        source_id = str(report.get("source_id") or "")
        source = source_map.get(source_id)
        if not isinstance(compendium, dict) or source is None:
            continue
        rel = str(compendium.get("manifest_path") or "").strip()
        if not rel:
            continue
        root = resolve_source_root(source, workspace.root)
        manifest_path = (root / rel).resolve()
        try:
            manifest_path.relative_to(root.resolve())
        except ValueError:
            continue
        if not manifest_path.is_file():
            continue
        manifest = _read_json(manifest_path)
        lectures = [item for item in manifest.get("lectures") or []
                    if isinstance(item, dict)]
        for lecture in lectures:
            session_id = str(lecture.get("session_id") or "").strip()
            if session_id and session_id not in lecture_order:
                lecture_order[session_id] = counter
                counter += 1
        contexts.append({
            "source_id": source_id,
            "prefix": str(manifest.get("prefix") or source.prefix),
            "generated_at": str(manifest.get("generated_at") or ""),
            "lecture_count": len(lectures),
            "manifest_path": str(manifest_path),
        })
    return {"contexts": contexts, "lecture_order": lecture_order}


def _wrong_brick_ids(paths: dict[str, Path]) -> set[str]:
    wrong_items = _read_json(paths["wrong_book"]).get("items") or []
    wrong_questions = {
        str(item.get("question_id")) for item in wrong_items
        if isinstance(item, dict) and item.get("question_id")}
    if not wrong_questions:
        return set()
    questions = _read_json(paths["question_bank"]).get("questions") or []
    linked: set[str] = set()
    for question in questions:
        if not isinstance(question, dict):
            continue
        if str(question.get("question_id")) not in wrong_questions:
            continue
        linked.update(str(item) for item in question.get("brick_ids") or []
                      if str(item).strip())
    return linked


def _select_items(library: dict[str, Any], mastery: Any, allowed_kinds: set[str],
                  weak_only: bool, wrong_ids: set[str],
                  lecture_order: dict[str, int]) -> list[dict[str, Any]]:
    lectures = {lecture.get("lecture_stem"): lecture
                for lecture in library["index"].get("lectures") or []}
    items: list[dict[str, Any]] = []
    for position, brick in enumerate(library["bricks"]):
        kind = str(brick.get("kind") or "").casefold()
        if allowed_kinds and kind not in allowed_kinds:
            continue
        brick_id = str(brick.get("brick_id") or "")
        record = mastery.bricks.get(brick_id)
        status = record.status if record else ""
        weak = status in ("red", "yellow") or brick_id in wrong_ids
        if weak_only and not weak:
            continue
        stem = str(brick.get("lecture_stem") or "")
        lecture = lectures.get(stem) or {}
        items.append({
            "brick": brick,
            "status": status,
            "weak": weak,
            "lecture_title": str(lecture.get("title") or stem),
            "lecture_date": str(lecture.get("date") or brick.get("date") or ""),
            "order": (lecture_order.get(stem, 10 ** 6), position),
        })
    items.sort(key=lambda item: item["order"])
    return items


def _resolve_engine(workspace: Workspace, explicit: str | None) -> str:
    if explicit is not None:
        return str(explicit).strip()
    tex_cfg = workspace.workspace.get("tex")
    if isinstance(tex_cfg, dict):
        configured = str(tex_cfg.get("xelatex") or "").strip()
        if configured:
            return configured
    return shutil.which("xelatex") or ""


def _run_xelatex(tex_path: Path, engine: str, timeout: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(
            prefix=".cheatsheet-", dir=str(tex_path.parent)) as tmp:
        work = Path(tmp)
        local = work / tex_path.name
        shutil.copyfile(tex_path, local)
        log_text = ""
        for _round in (1, 2):
            completed = subprocess.run(
                [engine, "-interaction=nonstopmode", "-halt-on-error",
                 "-output-directory", str(work), str(local)],
                cwd=str(work), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout,
                **silent_subprocess_kwargs())
            log_text = (completed.stdout or "") + (completed.stderr or "")
            if completed.returncode != 0:
                return {"ok": False, "status": "compile_failed",
                        "pdf_bytes": b"", "log_tail": log_text[-3000:]}
        pdf = work / (tex_path.stem + ".pdf")
        if not pdf.is_file() or pdf.stat().st_size <= 0:
            return {"ok": False, "status": "compile_failed",
                    "pdf_bytes": b"", "log_tail": log_text[-3000:]}
        return {"ok": True, "status": "ok",
                "pdf_bytes": pdf.read_bytes(), "log_tail": log_text[-3000:]}


def _run_custom_compiler(tex_path: Path, compiler: Compiler,
                         timeout: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(
            prefix=".cheatsheet-", dir=str(tex_path.parent)) as tmp:
        work = Path(tmp)
        local = work / tex_path.name
        shutil.copyfile(tex_path, local)
        result = compiler(local, work, timeout)
        result = result if isinstance(result, dict) else {}
        pdf = Path(str(result.get("pdf_path") or work / (tex_path.stem + ".pdf")))
        if result.get("ok") and pdf.is_file() and pdf.stat().st_size > 0:
            return {"ok": True, "status": "ok", "pdf_bytes": pdf.read_bytes(),
                    "log_tail": str(result.get("log") or "")[-3000:]}
        return {"ok": False, "status": "compile_failed", "pdf_bytes": b"",
                "log_tail": str(result.get("log") or result.get("error")
                                or "编译失败")[-3000:]}


def _compile(tex_path: Path, *, engine: str, compiler: Compiler | None,
             timeout: int) -> dict[str, Any]:
    if compiler is None:
        if not engine:
            return {"ok": False, "status": "missing_xelatex", "pdf_bytes": b"",
                    "log_tail": ""}
        try:
            return _run_xelatex(tex_path, engine, timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"ok": False, "status": "compile_failed", "pdf_bytes": b"",
                    "log_tail": f"{type(exc).__name__}: {exc}"}
    try:
        return _run_custom_compiler(tex_path, compiler, timeout)
    except Exception as exc:  # noqa: BLE001 - 编译器异常不阻断 Markdown 交付
        return {"ok": False, "status": "compile_failed", "pdf_bytes": b"",
                "log_tail": f"{type(exc).__name__}: {exc}"}


def _sync_pdf(workspace: Workspace, pdf_path: Path) -> dict[str, str] | None:
    raw = str(workspace.workspace.get("sync_dir") or "").strip()
    if not raw or not pdf_path.is_file():
        return None
    target_dir = Path(raw).expanduser()
    if not target_dir.is_absolute():
        target_dir = (workspace.root / target_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / pdf_path.name
    atomic_write_bytes(target, pdf_path.read_bytes())
    return {"source": str(pdf_path), "target": str(target)}


def _publish(tex_path: Path, pdf_path: Path, *, engine: str,
             compiler: Compiler | None, timeout: int) -> dict[str, Any]:
    result = _compile(tex_path, engine=engine, compiler=compiler,
                      timeout=timeout)
    if result["ok"]:
        atomic_write_bytes(pdf_path, result["pdf_bytes"])
        return {"status": "ok", "preserved_previous_pdf": False,
                "log_tail": result.get("log_tail", "")}
    return {"status": result["status"],
            "preserved_previous_pdf": pdf_path.is_file(),
            "log_tail": result.get("log_tail", "")}


def build_cheatsheet(*, data_dir: str | Path | None = None, course: str,
                     only_kinds: list[str] | tuple[str, ...] = (),
                     weak_only: bool = False, build_pdf: bool = True,
                     compiler: Compiler | None = None,
                     xelatex: str | None = None,
                     timeout: int = 600,
                     generated_at: str | None = None) -> dict[str, Any]:
    workspace = Workspace.open(data_dir)
    binding = workspace.binding(course)
    slug = binding.course_slug
    paths = workspace.paths(slug)
    course_dir = workspace.course_dir(slug)
    library = load_library(course_dir)
    mastery = load_mastery(paths["mastery"])
    wrong_ids = _wrong_brick_ids(paths)
    context = load_compendium_context(workspace, slug)
    allowed = normalize_kind_filter(",".join(only_kinds)) if only_kinds else set()

    items = _select_items(library, mastery, allowed, weak_only, wrong_ids,
                          context["lecture_order"])
    if not items:
        raise CompendiumError(
            f"课程 {slug} 没有匹配的知识砖（可以调整筛选条件，"
            "或先在「空间与资料」导入 / 生成笔记）。")
    weak_items = [item for item in items if item["weak"]]

    stamp = generated_at or now_iso()
    display_name = binding.display_name or slug
    filters_text = []
    if allowed:
        filters_text.append("类型=" + ",".join(sorted(allowed)))
    if weak_only:
        filters_text.append("仅薄弱")
    filters_label = "；".join(filters_text) or "全部砖块"

    names = output_names(slug)
    out_dir = paths["cheatsheets_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []

    md_text = render_markdown(
        display_name, slug, items, suffix="浓缩速查",
        filters_text=filters_label, generated_at=stamp)
    subtitle = (f"生成 {stamp} · {filters_label} · "
                f"{len(items)} 块 / {library['index'].get('counts', {}).get('lectures', 0)} 讲")
    tex_text = render_tex(display_name, items, suffix="浓缩速查",
                          subtitle=subtitle, warnings=warnings)
    md_path = out_dir / names["markdown"]
    tex_path = out_dir / names["tex"]
    atomic_write_text(md_path, md_text)
    atomic_write_text(tex_path, tex_text)

    weak_md_path = None
    weak_tex_path = None
    if weak_items:
        weak_md = render_markdown(
            display_name, slug, weak_items, suffix="薄弱点汇编",
            filters_text=filters_label + "；薄弱砖块", generated_at=stamp)
        weak_subtitle = (f"生成 {stamp} · 薄弱砖块 {len(weak_items)} 块")
        weak_tex = render_tex(display_name, weak_items, suffix="薄弱点汇编",
                              subtitle=weak_subtitle, warnings=warnings)
        weak_md_path = out_dir / names["weak_markdown"]
        weak_tex_path = out_dir / names["weak_tex"]
        atomic_write_text(weak_md_path, weak_md)
        atomic_write_text(weak_tex_path, weak_tex)

    engine = _resolve_engine(workspace, xelatex)
    pdf_path = out_dir / names["pdf"]
    pdf_status: dict[str, Any]
    if build_pdf:
        pdf_status = _publish(tex_path, pdf_path, engine=engine,
                              compiler=compiler, timeout=timeout)
        if pdf_status["status"] not in ("ok", "skipped"):
            warnings.append(
                f"速查表 PDF 未更新（{pdf_status['status']}）；"
                "已保留原有可用 PDF（如有），Markdown 降级版已写出。")
    else:
        pdf_status = {"status": "skipped", "preserved_previous_pdf": pdf_path.is_file(),
                      "log_tail": ""}

    weak_pdf_status: dict[str, Any] | None = None
    weak_pdf_path = out_dir / names["weak_pdf"]
    if weak_tex_path is not None:
        if build_pdf:
            weak_pdf_status = _publish(weak_tex_path, weak_pdf_path,
                                       engine=engine, compiler=compiler,
                                       timeout=timeout)
            if weak_pdf_status["status"] not in ("ok", "skipped"):
                warnings.append(
                    f"薄弱点汇编 PDF 未更新（{weak_pdf_status['status']}）；"
                    "已保留原有可用 PDF（如有）。")
        else:
            weak_pdf_status = {"status": "skipped",
                               "preserved_previous_pdf": weak_pdf_path.is_file(),
                               "log_tail": ""}

    sync_entries: list[dict[str, str]] = []
    for candidate in (pdf_path, weak_pdf_path):
        if candidate.is_file():
            entry = _sync_pdf(workspace, candidate)
            if entry:
                sync_entries.append(entry)

    return {
        "ok": True,
        "task": "compendium-build",
        "course_slug": slug,
        "generated_at": stamp,
        "filters": {"only_kinds": sorted(allowed), "weak_only": weak_only},
        "counts": {"bricks": len(items), "weak_bricks": len(weak_items)},
        "outputs": {
            "markdown": str(md_path),
            "tex": str(tex_path),
            "pdf": str(pdf_path) if pdf_path.is_file() else "",
            "weak_markdown": str(weak_md_path) if weak_md_path else "",
            "weak_tex": str(weak_tex_path) if weak_tex_path else "",
            "weak_pdf": str(weak_pdf_path) if weak_pdf_path.is_file() else "",
        },
        "pdf": pdf_status,
        "weak_pdf": weak_pdf_status,
        "compendium": context["contexts"],
        "sync": sync_entries,
        "warnings": warnings,
    }
