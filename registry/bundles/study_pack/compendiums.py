# -*- coding: utf-8 -*-
"""合订本与资料汇编：索引、上传、多 PDF 装订与知识砖精选汇编。

存储约定：

* 索引：``<工作区>/plugin_data/study_pack/compendiums.json``
* 文件：``<课程空间目录>/compendiums/``（学期布局下为
  ``courses/<semester>/<space_id>/compendiums/``）
* 只读预览统一走宿主 ``/api/file?root=compendiums``，路径白名单与目录
  穿越校验由宿主完成。

PDF 合并 / 生成依赖可选增强包 ``pypdf`` 与 ``reportlab``；缺失时给出
明确安装提示，主链路（阅读、复习、考试）不受影响。
"""
from __future__ import annotations

import html
import io
import json
import os
import re
import secrets
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote, unquote

from src.common.atomic import atomic_write_json, atomic_write_text
from src.common.locking import FileLock
from src.common.workspace import Workspace, resolve_source_root
from .bricks.library import load_library
from .bricks.mastery import load_mastery
from .export_html import (
    build_document_html,
    compile_html_to_pdf,
    find_browser_pdf_binary,
    markdown_to_html,
)

SCHEMA_VERSION = "1.0"
INDEX_REL = Path("plugin_data") / "study_pack" / "compendiums.json"
KIND_LABELS = {
    "compendium": "完整合订本",
    "cheatsheet": "精简速查表",
    "compilation": "背诵 / 讲义汇编",
}
EXERCISE_LABEL = "习题汇编"
EXERCISE_HINTS = ("习题",)
SOURCE_LABELS = {
    "uploaded": "本地上传",
    "bound": "自建合订",
    "generated": "智能汇编",
    "synced": "同步入库",
}
KINDS = tuple(KIND_LABELS)
SOURCES = tuple(SOURCE_LABELS)
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
MAX_MERGE_SOURCES = 40
MAX_BUILD_BRICKS = 300
MAX_TEXT_CHARS = 1200
KIND_ORDER = {"compendium": 0, "cheatsheet": 1, "compilation": 2}
STATUS_FILTERS = ("red", "yellow", "green", "unrated")
KIND_FILTERS = ("definition", "theorem", "method", "example", "pitfall",
                "code", "note", "analysis")
BRICK_LABELS = {
    "definition": "定义", "theorem": "定理", "method": "方法",
    "example": "例题", "pitfall": "易错", "code": "代码",
    "note": "笔记", "analysis": "分析",
}
STATUS_LABELS = {"red": "红", "yellow": "黄", "green": "绿", "": "未评"}
ANSWER_PLACEMENTS = ("inline", "appendix", "none")
ANSWER_PLACEMENT_LABELS = {
    "inline": "答案随题",
    "appendix": "答案放附录",
    "none": "不带答案",
}


class CompendiumError(RuntimeError):
    """合订本操作失败（消息可直接展示给用户）。"""


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _require_pdf_backend():
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        raise CompendiumError(
            "缺少 PDF 处理依赖：请在仓库根运行 "
            "`python -m pip install -r requirements.txt`（pypdf）。") from None
    return PdfReader, PdfWriter


def _require_reportlab():
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.platypus import (
            BaseDocTemplate,
            Frame,
            PageTemplate,
            Paragraph,
            Spacer,
        )
    except ImportError:
        raise CompendiumError(
            "缺少 PDF 生成依赖：请在仓库根运行 "
            "`python -m pip install -r requirements.txt`（reportlab）。"
        ) from None
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return {
        "A4": A4, "ParagraphStyle": ParagraphStyle, "mm": mm,
        "Paragraph": Paragraph, "Spacer": Spacer,
        "BaseDocTemplate": BaseDocTemplate, "PageTemplate": PageTemplate,
        "Frame": Frame,
    }


# ------------------------------------------------------------ 索引读写 ----
def index_path(workspace: Workspace) -> Path:
    return Path(workspace.root) / INDEX_REL


def compendium_dir(workspace: Workspace, slug: str) -> Path:
    return workspace.course_dir(slug) / "compendiums"


def _normalize_entry(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    entry_id = str(raw.get("id") or "").strip()
    space_id = str(raw.get("space_id") or "").strip()
    file_path = str(raw.get("file_path") or "").replace("\\", "/").strip()
    kind = str(raw.get("kind") or "").strip().lower()
    source = str(raw.get("source") or "").strip().lower()
    if not entry_id or not space_id or not file_path or kind not in KINDS \
            or source not in SOURCES:
        return None
    try:
        page_count = max(0, int(raw.get("page_count") or 0))
        size_bytes = max(0, int(raw.get("size_bytes") or 0))
    except (TypeError, ValueError):
        return None
    return {
        "id": entry_id,
        "space_id": space_id,
        "title": str(raw.get("title") or "未命名资料")[:200],
        "kind": kind,
        "source": source,
        "file_path": file_path,
        "page_count": page_count,
        "size_bytes": size_bytes,
        "updated_at": str(raw.get("updated_at") or ""),
        "original_name": str(raw.get("original_name") or "")[:200],
    }


def load_index(workspace: Workspace) -> dict[str, Any]:
    payload = _read_json(index_path(workspace), {})
    entries = []
    for raw in (payload.get("entries") if isinstance(payload, dict) else []) or []:
        entry = _normalize_entry(raw)
        if entry is not None:
            entries.append(entry)
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": str(payload.get("updated_at") or "")
        if isinstance(payload, dict) else "",
        "entries": entries,
    }


def save_index(workspace: Workspace, index: dict[str, Any]) -> None:
    path = index_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="study-compendiums", timeout=10.0):
        atomic_write_json(path, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "entries": index.get("entries") or [],
        })


def _pdf_url(binding_slug: str, rel_name: str) -> str:
    return "/api/file?course=%s&root=compendiums&source=&path=%s" % (
        quote(binding_slug, safe=""), quote(rel_name, safe=""))


def _kind_label(entry: dict[str, Any]) -> str:
    """汇编类资料按文件名拆出「习题汇编」语义徽章，不改变持久化 kind。"""
    if entry["kind"] == "compilation":
        haystack = " ".join((entry["title"], entry["original_name"],
                             entry["file_path"]))
        if any(token in haystack for token in EXERCISE_HINTS):
            return EXERCISE_LABEL
    return KIND_LABELS[entry["kind"]]


def _view_entry(workspace: Workspace, binding, entry: dict[str, Any]
                ) -> dict[str, Any] | None:
    base = compendium_dir(workspace, binding.course_slug).resolve()
    path = (Path(workspace.root) / entry["file_path"]).resolve()
    try:
        path.relative_to(base)
    except ValueError:
        return None
    if not path.is_file():
        return None
    row = dict(entry)
    row["kind_label"] = _kind_label(entry)
    row["source_label"] = SOURCE_LABELS[entry["source"]]
    row["file_name"] = path.name
    row["pdf_url"] = _pdf_url(binding.course_slug, path.name)
    html_sibling = path.with_suffix(".html")
    if html_sibling.is_file():
        row["html_url"] = _pdf_url(binding.course_slug, html_sibling.name)
    row["deletable"] = entry["source"] in ("uploaded", "bound", "generated")
    return row


def list_entries(workspace: Workspace, slug: str | None = None
                 ) -> list[dict[str, Any]]:
    index = load_index(workspace)
    wanted = str(slug or "").strip()
    bindings = {binding.course_slug: binding for binding in workspace.courses}
    rows = []
    for entry in index["entries"]:
        if wanted and entry["space_id"] != wanted:
            continue
        binding = bindings.get(entry["space_id"])
        if binding is None:
            continue
        row = _view_entry(workspace, binding, entry)
        if row is not None:
            rows.append(row)
    rows.sort(key=lambda row: (KIND_ORDER.get(row["kind"], 9),
                               str(row.get("updated_at") or ""),
                               row["title"]))
    return rows


# ------------------------------------------------------------ 路径解析 ----
def _safe_entry_path(workspace: Workspace, binding, entry_id: str) -> Path:
    wanted = str(entry_id or "").strip()
    index = load_index(workspace)
    entry = next((row for row in index["entries"]
                  if row["id"] == wanted and row["space_id"] == binding.course_slug),
                 None)
    if entry is None:
        raise CompendiumError("未找到对应的合订本条目。")
    base = compendium_dir(workspace, binding.course_slug).resolve()
    path = (Path(workspace.root) / entry["file_path"]).resolve()
    try:
        path.relative_to(base)
    except ValueError:
        raise CompendiumError("资料路径越界，已拒绝访问。") from None
    if not path.is_file() or path.suffix.lower() != ".pdf":
        raise CompendiumError("资料文件不存在或不是 PDF。")
    return path


def _lecture_pdf(workspace: Workspace, binding, stem: str
                 ) -> tuple[Path, str]:
    sessions = _read_json(
        workspace.paths(binding.course_slug)["sessions_index"], {})
    entry = next((row for row in sessions.get("sessions") or []
                  if isinstance(row, dict)
                  and str(row.get("session_id") or "") == str(stem or "")),
                 None)
    if entry is None:
        raise CompendiumError(f"未找到讲次：{stem}")
    rel = str(entry.get("notes_pdf") or "").strip()
    source_id = str(entry.get("source_id") or "")
    if not rel:
        raise CompendiumError(f"讲次没有 compiled PDF：{stem}")
    source = next((item for item in binding.sources
                   if item.source_id == source_id), None)
    if source is None:
        raise CompendiumError(f"讲次没有可用的上游来源：{stem}")
    root = resolve_source_root(source, workspace.root).resolve()
    path = (root / rel).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        raise CompendiumError("讲次 PDF 路径越界，已拒绝访问。") from None
    if not path.is_file() or path.suffix.lower() != ".pdf":
        raise CompendiumError(f"讲次 PDF 不存在：{stem}")
    return path, str(entry.get("title") or stem)


def _resolve_source(workspace: Workspace, binding, source: Any
                    ) -> tuple[Path, str]:
    source = source if isinstance(source, dict) else {}
    kind = str(source.get("type") or "").strip().lower()
    label = str(source.get("label") or "").strip()[:120]
    if kind == "lecture":
        path, title = _lecture_pdf(workspace, binding,
                                   str(source.get("stem") or ""))
        return path, label or title
    if kind in ("entry", "uploaded", "bound", "generated"):
        entry_id = str(source.get("id") or "").strip()
        index = load_index(workspace)
        entry = next((row for row in index["entries"]
                      if row["id"] == entry_id
                      and row["space_id"] == binding.course_slug), None)
        path = _safe_entry_path(workspace, binding, entry_id)
        title = entry["title"] if entry else path.stem
        return path, label or title
    raise CompendiumError(f"不支持的合订来源类型：{kind or '空'}")


# ------------------------------------------------------------ 写盘工具 ----
def _unique_name(prefix: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{prefix}-{stamp}-{secrets.token_hex(3)}.pdf"


def _register(workspace: Workspace, binding, *, title: str, kind: str,
              source: str, path: Path, page_count: int,
              original_name: str = "") -> dict[str, Any]:
    base = compendium_dir(workspace, binding.course_slug).resolve()
    rel = path.resolve().relative_to(Path(workspace.root).resolve()).as_posix()
    try:
        path.resolve().relative_to(base)
    except ValueError:
        raise CompendiumError("生成文件不在课程合订本目录内。") from None
    entry = {
        "id": "cp-" + secrets.token_hex(6),
        "space_id": binding.course_slug,
        "title": str(title or path.stem).strip()[:200] or path.stem,
        "kind": kind,
        "source": source,
        "file_path": rel,
        "page_count": max(0, int(page_count)),
        "size_bytes": path.stat().st_size,
        "updated_at": _stamp(),
        "original_name": str(original_name or "")[:200],
    }
    index = load_index(workspace)
    index["entries"].append(entry)
    save_index(workspace, index)
    row = _view_entry(workspace, binding, entry)
    if row is None:
        raise CompendiumError("登记后索引校验失败。")
    return row


def _page_count(path: Path) -> int:
    PdfReader, _ = _require_pdf_backend()
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:  # noqa: BLE001 - 加密 PDF 直接拒绝
                raise CompendiumError("PDF 已加密，无法处理。") from None
        return len(reader.pages)
    except CompendiumError:
        raise
    except Exception as exc:  # noqa: BLE001 - pypdf 解析异常统一提示
        raise CompendiumError(f"PDF 解析失败：{exc}") from None


# ------------------------------------------------------------ 上传登记 ----
def upload_pdf(workspace: Workspace, slug: str, *, filename: str, title: str,
               kind: str, data: bytes) -> dict[str, Any]:
    binding = workspace.binding(slug)
    kind = str(kind or "compendium").strip().lower()
    if kind not in KINDS:
        raise CompendiumError("资料分类只支持 compendium / cheatsheet / compilation。")
    if not data:
        raise CompendiumError("上传内容为空。")
    if len(data) > MAX_UPLOAD_BYTES:
        raise CompendiumError("PDF 超过 64 MB 上限。")
    if not data[:5].startswith(b"%PDF-"):
        raise CompendiumError("文件不是有效的 PDF（缺少 %PDF- 文件头）。")
    safe_stem = re.sub(r"[\\/:*?\"<>|\x00]", "_",
                       Path(str(filename or "upload.pdf")).name)[:80]
    out_dir = compendium_dir(workspace, binding.course_slug)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / _unique_name("upload")
    target.write_bytes(data)
    try:
        pages = _page_count(target)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return _register(workspace, binding,
                     title=(title or Path(safe_stem).stem),
                     kind=kind, source="uploaded", path=target,
                     page_count=pages, original_name=safe_stem)


# ------------------------------------------------------------ 合并装订 ----
def bind_pdfs(workspace: Workspace, slug: str, *, title: str, kind: str,
              sources: Iterable[Any]) -> dict[str, Any]:
    binding = workspace.binding(slug)
    kind = str(kind or "compendium").strip().lower()
    if kind not in KINDS:
        raise CompendiumError("资料分类只支持 compendium / cheatsheet / compilation。")
    sources = list(sources or [])
    if len(sources) < 2:
        raise CompendiumError("至少选择 2 份 PDF 才能装订为合订本。")
    if len(sources) > MAX_MERGE_SOURCES:
        raise CompendiumError(f"单次装订最多 {MAX_MERGE_SOURCES} 份 PDF。")
    PdfReader, PdfWriter = _require_pdf_backend()
    resolved = []
    for source in sources:
        path, label = _resolve_source(workspace, binding, source)
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                reader.decrypt("")
            pages = len(reader.pages)
        except Exception as exc:  # noqa: BLE001
            raise CompendiumError(
                f"读取 PDF 失败：{path.name}（{exc}）") from None
        resolved.append((path, label, reader, pages))
    writer = PdfWriter()
    cursor = 0
    total = 0
    for path, label, reader, pages in resolved:
        for page in reader.pages:
            writer.add_page(page)
        writer.add_outline_item(str(label or path.stem), cursor)
        cursor += pages
        total += pages
    if total <= 0:
        raise CompendiumError("所选 PDF 没有可装订的页面。")
    out_dir = compendium_dir(workspace, binding.course_slug)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / _unique_name("bound")
    handle = tempfile.NamedTemporaryFile(
        prefix="bind-", suffix=".pdf", dir=str(out_dir), delete=False)
    temp_path = Path(handle.name)
    handle.close()
    try:
        with temp_path.open("wb") as stream:
            writer.write(stream)
        os.replace(temp_path, target)
    finally:
        temp_path.unlink(missing_ok=True)
    row = _register(workspace, binding,
                    title=title or "自建合订本", kind=kind, source="bound",
                    path=target, page_count=total)
    row["merged_files"] = [{"title": label, "path": path.name,
                            "pages": pages}
                           for path, label, _reader, pages in resolved]
    return {"ok": True, "entry": row, "page_count": total,
            "source_count": len(resolved)}


# ------------------------------------------------------ 知识砖精选汇编 ----
def _escape_xml(text: str) -> str:
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


_SPOILER_HEAD_RE = re.compile(
    r"^\s*(?:#{1,6}\s*|\*{1,2}|【|\[)?\s*"
    r"(?:标准答案|参考答案|参考解答|详细解析|解题思路|解答与解析|答案|解答|解析|提示|思路|"
    r"易错提示|易错点|Spoiler|Answer|Solution|Explanation|Hint)s?"
    r"\s*(?:\*{1,2}|】|\])?\s*(?:[:：]|$)",
    re.I,
)
_INLINE_SPOILER_RE = re.compile(
    r"(?:（|\(|\[)?\s*(?:答案|解答|解析|提示|answer|solution|hint)\s*[:：][^）\)\]\n]*(?:）|\)|\])?",
    re.I,
)


def _strip_answer_sections(text: str) -> str:
    """在无答案刷题模式下剥离解析/解答/提示/answer 剧透，保留题干。"""
    raw = str(text or "").replace("\r\n", "\n")
    kept: list[str] = []
    skipping = False
    for line in raw.split("\n"):
        stripped = line.strip()
        if _SPOILER_HEAD_RE.match(stripped):
            skipping = True
            continue
        if skipping:
            if re.match(r"^\s*#{1,3}\s+", line) and not _SPOILER_HEAD_RE.match(stripped):
                skipping = False
            else:
                continue
        cleaned = _INLINE_SPOILER_RE.sub("", line).strip()
        if cleaned:
            kept.append(cleaned)
    return "\n".join(kept).strip()


def _resolve_answer_placement(include_answers: bool,
                              answer_placement: str | None) -> str:
    if answer_placement is None or not str(answer_placement).strip():
        return "inline" if include_answers else "none"
    mode = str(answer_placement).strip().lower()
    if mode not in ANSWER_PLACEMENTS:
        raise CompendiumError("answer_placement 只支持 inline / appendix / none。")
    return mode


def _split_brick_stem_and_solution(brick: dict[str, Any]) -> tuple[str, str]:
    """将砖块拆分为（题干正文, 参考解答/提示），供无答案与卷末附录使用。"""
    source = str(brick.get("body_md") or brick.get("question_md")
                 or brick.get("prompt") or "").replace("\r\n", "\n")
    stem_lines: list[str] = []
    sol_lines: list[str] = []
    skipping = False
    for line in source.split("\n"):
        stripped = line.strip()
        if _SPOILER_HEAD_RE.match(stripped):
            skipping = True
            sol_lines.append(line)
            continue
        if skipping:
            if re.match(r"^\s*#{1,3}\s+", line) and not _SPOILER_HEAD_RE.match(stripped):
                skipping = False
            else:
                sol_lines.append(line)
                continue
        for hit in _INLINE_SPOILER_RE.finditer(line):
            sol_lines.append(hit.group(0).strip())
        cleaned = _INLINE_SPOILER_RE.sub("", line).strip()
        if cleaned:
            stem_lines.append(cleaned)
    extra_parts: list[str] = []
    sol_text = "\n".join(sol_lines).strip()
    if sol_text:
        extra_parts.append(sol_text)
    if isinstance(brick.get("hints"), list):
        hints = [str(h).strip() for h in brick["hints"] if str(h).strip()]
        if hints:
            extra_parts.append("**分步提示**：\n" + "\n".join(f"- {h}" for h in hints))
    if str(brick.get("answer_md") or "").strip():
        extra_parts.append(str(brick["answer_md"]).strip())
    return "\n".join(stem_lines).strip(), "\n\n".join(extra_parts).strip()


def _brick_compilation_body(brick: dict[str, Any], *,
                            include_answers: bool = True) -> str:
    source = str(brick.get("body_md") or brick.get("question_md")
                 or brick.get("prompt") or "")
    if not include_answers:
        stripped = _strip_answer_sections(source)
        plain = _plain_markdown(stripped)
        if str(brick.get("kind") or "").lower() == "example":
            note = "［作答留白：请独立推导后核对解析］"
            return (plain + "\n" + note).strip() if plain else note
        return plain
    return _plain_markdown(source)


def _render_compilation_html(
    summary: dict[str, Any], *, doc_title: str, display_name: str,
    brick_count: int, filters: list[str], placement: str,
    local_file_uris: bool = False, print_mode: bool = False,
) -> tuple[str, list[str]]:
    meta_parts = [
        f"{display_name} · {len(summary)} 个讲次 · {brick_count} 块知识砖",
        f"生成时间：{_stamp()}",
    ]
    if filters:
        meta_parts.append("筛选：" + "；".join(filters))
    sections_html: list[str] = []
    outline_titles: list[str] = []
    appendix_items: list[tuple[int, dict[str, Any], str, str]] = []
    seq = 0
    for outline_idx, (_stem, group) in enumerate(summary.items(), 1):
        date_text = f" · {group['date']}" if group["date"] else ""
        lec_heading = f"{group['title']}{date_text}"
        outline_titles.append(f"{outline_idx:02d} {group['title']}")
        sections_html.append(
            f'<h2 class="section-hd">{html.escape(lec_heading)}</h2>'
        )
        for brick in group["bricks"]:
            seq += 1
            kind_label = BRICK_LABELS.get(str(brick.get("kind") or ""), "知识砖")
            status = STATUS_LABELS.get(str(brick.get("_status") or ""), "未评")
            item_title = (
                f"{seq}. 【{kind_label}】{brick.get('title') or '未命名'}"
                f"（掌握度：{status}）"
            )
            source = str(brick.get("body_md") or brick.get("question_md")
                         or brick.get("prompt") or "")
            if placement == "inline":
                body_html = markdown_to_html(source)
            else:
                stem_md, sol_md = _split_brick_stem_and_solution(brick)
                body_html = markdown_to_html(stem_md)
                if str(brick.get("kind") or "").lower() == "example":
                    body_html += (
                        '<div class="blank-box">［作答留白：请独立推导后'
                        + ("核对文末附录解析" if placement == "appendix" else "核对解析")
                        + "］</div>"
                    )
                if placement == "appendix" and sol_md:
                    appendix_items.append(
                        (seq, brick, str(group["title"]), sol_md))
            sections_html.append(
                '<section class="item-card">'
                f'<div class="item-title">{html.escape(item_title)}</div>'
                f'<div class="item-stem">{body_html}</div>'
                "</section>"
            )
    if placement == "appendix":
        outline_titles.append("参考答案与解析附录")
        sections_html.append(
            '<h2 class="section-hd appendix-break">参考答案与解析附录</h2>'
        )
        if not appendix_items:
            sections_html.append(
                '<p class="meta">当前筛选结果中没有可附带的参考解答或提示。</p>'
            )
        else:
            for num, brick, lec_title, sol_md in appendix_items:
                kind_label = BRICK_LABELS.get(
                    str(brick.get("kind") or ""), "知识砖")
                app_title = (
                    f"第 {num} 题 · 【{kind_label}】"
                    f"{brick.get('title') or '未命名'}（来源：{lec_title}）"
                )
                sections_html.append(
                    '<section class="item-card">'
                    f'<div class="item-title">{html.escape(app_title)}</div>'
                    '<div class="item-subblock answer">'
                    + markdown_to_html(sol_md)
                    + "</div></section>"
                )
    doc_html = build_document_html(
        title=doc_title,
        meta_lines=meta_parts,
        body_html="\n".join(sections_html),
        local_file_uris=local_file_uris,
        print_mode=print_mode,
    )
    return doc_html, outline_titles


def _attach_pdf_outline(pdf_path: Path, outline_titles: list[str]) -> None:
    """为浏览器打印生成的汇编 PDF 补充讲次与附录书签，确保 reader.outline 非空。"""
    if not outline_titles:
        return
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        return
    try:
        reader = PdfReader(str(pdf_path))
        if reader.outline or not reader.pages:
            return
        writer = PdfWriter()
        writer.append(reader)
        total_pages = len(reader.pages)
        count = len(outline_titles)
        for idx, title in enumerate(outline_titles):
            page_idx = min(total_pages - 1, (idx * total_pages) // max(1, count))
            writer.add_outline_item(str(title), page_idx)
        tmp = pdf_path.with_name(pdf_path.name + ".outline.tmp")
        with tmp.open("wb") as stream:
            writer.write(stream)
        os.replace(tmp, pdf_path)
    except Exception:  # noqa: BLE001 - 书签补充失败不影响主体 PDF
        pass


def _normalize_only_kinds(only_kinds: Iterable[str] | None,
                          kinds: Iterable[str] | None) -> list[str]:
    base = [str(item).strip().lower() for item in (kinds or [])
            if str(item).strip()]
    if only_kinds is None:
        return base
    if isinstance(only_kinds, str):
        only_list = [part.strip().lower() for part in only_kinds.split(",")
                     if part.strip()]
    else:
        only_list = [str(item).strip().lower() for item in only_kinds
                     if str(item).strip()]
    if not only_list:
        return base
    invalid = set(only_list) - set(KIND_FILTERS)
    if invalid:
        raise CompendiumError("知识砖类型不受支持。")
    if base:
        inter = [k for k in only_list if k in set(base)]
        return inter or only_list
    return only_list


def _plain_markdown(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    raw = str(text or "")[:limit]
    raw = re.sub(r"```.*?```", " ", raw, flags=re.S)
    raw = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", raw)
    raw = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1（\2）", raw)
    raw = re.sub(r"^\s{0,3}#{1,6}\s*", "", raw, flags=re.M)
    raw = re.sub(r"[*_`>]+", "", raw)
    raw = re.sub(r"\n{3,}", "\n\n", raw)
    return raw.strip()


def _select_bricks(workspace: Workspace, binding, *,
                   lecture_stems: Iterable[str],
                   statuses: Iterable[str],
                   kinds: Iterable[str]) -> tuple[list[dict[str, Any]],
                                                  list[str]]:
    library = load_library(workspace.course_dir(binding.course_slug))
    mastery = load_mastery(workspace.paths(binding.course_slug)["mastery"])
    wanted_stems = {str(item).strip() for item in lecture_stems or []
                    if str(item).strip()}
    wanted_status = {str(item).strip().lower() for item in statuses or []
                     if str(item).strip()}
    wanted_kinds = {str(item).strip().lower() for item in kinds or []
                    if str(item).strip()}
    warnings: list[str] = []
    if wanted_status - set(STATUS_FILTERS):
        raise CompendiumError("掌握状态只支持 red / yellow / green / unrated。")
    if wanted_kinds - set(KIND_FILTERS):
        raise CompendiumError("知识砖类型不受支持。")
    selected: list[dict[str, Any]] = []
    for brick in library["bricks"]:
        stem = str(brick.get("lecture_stem") or "")
        if wanted_stems and stem not in wanted_stems:
            continue
        if wanted_kinds and str(brick.get("kind") or "").lower() not in wanted_kinds:
            continue
        record = mastery.bricks.get(str(brick.get("brick_id") or ""))
        status = str(getattr(record, "status", "") or "")
        if wanted_status:
            normalized = status or "unrated"
            if normalized not in wanted_status:
                continue
        row = dict(brick)
        row["_status"] = status
        selected.append(row)
    if not selected:
        raise CompendiumError("没有匹配的知识砖；请调整讲次或掌握状态筛选。")
    if len(selected) > MAX_BUILD_BRICKS:
        warnings.append(f"精选数量超过 {MAX_BUILD_BRICKS} 条，已截取前 "
                        f"{MAX_BUILD_BRICKS} 条。")
        selected = selected[:MAX_BUILD_BRICKS]
    return selected, warnings


def _outline_doc_class(BaseDocTemplate):
    class OutlineDoc(BaseDocTemplate):
        def afterFlowable(self, flowable):
            key = getattr(flowable, "_outline_key", "")
            if key:
                self.canv.bookmarkPage(key)
                self.canv.addOutlineEntry(
                    getattr(flowable, "_outline_title", key), key, 0, False)
    return OutlineDoc


def build_compilation(workspace: Workspace, slug: str, *, title: str,
                      lecture_stems: Iterable[str],
                      statuses: Iterable[str],
                      kinds: Iterable[str],
                      include_answers: bool = True,
                      only_kinds: Iterable[str] | None = None,
                      answer_placement: str | None = None,
                      force_backend: str | None = None,
                      browser_bin: str | None = None
                      ) -> dict[str, Any]:
    binding = workspace.binding(slug)
    placement = _resolve_answer_placement(bool(include_answers), answer_placement)
    effective_include_answers = placement != "none"
    effective_kinds = _normalize_only_kinds(only_kinds, kinds)
    bricks, warnings = _select_bricks(
        workspace, binding, lecture_stems=lecture_stems,
        statuses=statuses, kinds=effective_kinds)

    summary: dict[str, Any] = {}
    for brick in bricks:
        key = str(brick.get("lecture_stem") or "")
        entry = summary.setdefault(key, {
            "title": str(brick.get("lecture_title") or key),
            "date": str(brick.get("date") or ""),
            "bricks": [],
        })
        entry["bricks"].append(brick)

    display_name = binding.display_name or binding.course_slug
    filters = []
    if lecture_stems:
        filters.append(f"讲次 {len(set(lecture_stems))} 个")
    if statuses:
        filters.append("掌握度 " + ",".join(
            STATUS_LABELS.get(item, item) for item in statuses))
    if effective_kinds:
        filters.append("类型 " + ",".join(
            BRICK_LABELS.get(item, item) for item in effective_kinds))
    if placement == "none":
        filters.append("无答案刷题版")
    elif placement == "appendix":
        filters.append("答案放附录")

    out_dir = compendium_dir(workspace, binding.course_slug)
    out_dir.mkdir(parents=True, exist_ok=True)
    if placement == "none":
        name_prefix, orig_suffix = "compilation_no_ans", "_no_ans.pdf"
        default_suffix = "（无答案刷题版）"
    elif placement == "appendix":
        name_prefix, orig_suffix = "compilation_appendix", "_appendix.pdf"
        default_suffix = "（答案附录版）"
    else:
        name_prefix, orig_suffix = "compilation", ""
        default_suffix = ""
    target = out_dir / _unique_name(name_prefix)
    doc_title = title or f"{display_name} · 考前精选汇编{default_suffix}"

    view_html, outline_titles = _render_compilation_html(
        summary, doc_title=doc_title, display_name=display_name,
        brick_count=len(bricks), filters=filters, placement=placement,
        local_file_uris=False, print_mode=False)
    html_target = target.with_suffix(".html")
    atomic_write_text(html_target, view_html)

    pdf_backend = "none"
    if force_backend in (None, "browser_katex"):
        exe = browser_bin or find_browser_pdf_binary()
        if exe:
            print_html, outline_titles = _render_compilation_html(
                summary, doc_title=doc_title, display_name=display_name,
                brick_count=len(bricks), filters=filters, placement=placement,
                local_file_uris=True, print_mode=True)
            if compile_html_to_pdf(print_html, target, browser_bin=exe):
                _attach_pdf_outline(target, outline_titles)
                pdf_backend = "browser_katex"

    if pdf_backend == "none":
        lib = _require_reportlab()
        A4 = lib["A4"]
        mm = lib["mm"]
        Paragraph = lib["Paragraph"]
        Spacer = lib["Spacer"]
        OutlineDoc = _outline_doc_class(lib["BaseDocTemplate"])

        title_style = lib["ParagraphStyle"](
            "title", fontName="STSong-Light", fontSize=20, leading=28,
            spaceAfter=10, wordWrap="CJK")
        meta_style = lib["ParagraphStyle"](
            "meta", fontName="STSong-Light", fontSize=9.5, leading=15,
            textColor="#475569", wordWrap="CJK")
        h2_style = lib["ParagraphStyle"](
            "h2", fontName="STSong-Light", fontSize=13.5, leading=21,
            spaceBefore=8, spaceAfter=6, wordWrap="CJK")
        body_style = lib["ParagraphStyle"](
            "body", fontName="STSong-Light", fontSize=10, leading=16,
            spaceAfter=4, wordWrap="CJK")

        temp = out_dir / ("build-" + secrets.token_hex(4) + ".pdf")

        def footer(canvas, doc):
            canvas.setFont("STSong-Light", 8)
            canvas.setFillColorRGB(0.45, 0.45, 0.5)
            canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, f"第 {doc.page} 页")

        doc = OutlineDoc(
            str(temp), pagesize=A4,
            leftMargin=16 * mm, rightMargin=16 * mm,
            topMargin=16 * mm, bottomMargin=16 * mm,
            title=doc_title,
            author="FolioForge Study Pack")
        frame = lib["Frame"](doc.leftMargin, doc.bottomMargin,
                             doc.width, doc.height, id="body-frame")
        doc.addPageTemplates([lib["PageTemplate"](
            id="body", frames=[frame], onPage=footer)])
        story = [
            Paragraph(_escape_xml(doc_title), title_style),
            Paragraph(_escape_xml(
                f"{display_name} · {len(summary)} 个讲次 · {len(bricks)} 块知识砖"
                + ("；" + "；".join(filters) if filters else "")),
                meta_style),
            Paragraph(_escape_xml("生成时间：" + _stamp()), meta_style),
            Spacer(1, 10),
        ]
        outline_index = 0
        appendix_entries: list[tuple[int, dict[str, Any], str, str]] = []
        seq_rl = 0
        for _lecture_stem, group in summary.items():
            outline_index += 1
            marker = Spacer(1, 2)
            marker._outline_key = f"lec-{outline_index}"
            marker._outline_title = (f"{outline_index:02d} "
                                     + str(group["title"]))
            story.append(marker)
            date_text = f" · {group['date']}" if group["date"] else ""
            story.append(Paragraph(
                _escape_xml(str(group["title"]) + date_text), h2_style))
            for brick in group["bricks"]:
                seq_rl += 1
                kind_label = BRICK_LABELS.get(
                    str(brick.get("kind") or ""), "知识砖")
                status = STATUS_LABELS.get(str(brick.get("_status") or ""), "未评")
                prefix = f"{seq_rl}. " if placement == "appendix" else ""
                story.append(Paragraph(
                    _escape_xml(f"{prefix}【{kind_label}】{brick.get('title') or '未命名'}"
                                f"（掌握度：{status}）"), body_style))
                if placement == "inline":
                    body = _brick_compilation_body(brick, include_answers=True)
                elif placement == "none":
                    body = _brick_compilation_body(brick, include_answers=False)
                else:
                    body = _brick_compilation_body(brick, include_answers=False)
                    _stem, sol_md = _split_brick_stem_and_solution(brick)
                    if sol_md:
                        appendix_entries.append(
                            (seq_rl, brick, str(group["title"]), sol_md))
                if body:
                    story.append(Paragraph(
                        _escape_xml(body).replace("\n", "<br/>"), body_style))
            story.append(Spacer(1, 6))
        if placement == "appendix":
            app_marker = Spacer(1, 6)
            app_marker._outline_key = "appendix-answers"
            app_marker._outline_title = "参考答案与解析附录"
            story.append(app_marker)
            story.append(Paragraph(_escape_xml("参考答案与解析附录"), h2_style))
            for num, brick, lec_title, sol_md in appendix_entries:
                kind_label = BRICK_LABELS.get(
                    str(brick.get("kind") or ""), "知识砖")
                story.append(Paragraph(
                    _escape_xml(f"第 {num} 题 · 【{kind_label}】{brick.get('title') or '未命名'}"
                                f"（来源：{lec_title}）"), body_style))
                plain_sol = _plain_markdown(sol_md)
                if plain_sol:
                    story.append(Paragraph(
                        _escape_xml(plain_sol).replace("\n", "<br/>"),
                        body_style))
        try:
            doc.build(story)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        pdf_backend = "reportlab"

    pages = _page_count(target)
    row = _register(workspace, binding,
                    title=doc_title,
                    kind="compilation", source="generated", path=target,
                    page_count=pages, original_name=orig_suffix)
    return {"ok": True, "entry": row, "page_count": pages,
            "brick_count": len(bricks), "lecture_count": len(summary),
            "include_answers": effective_include_answers,
            "answer_placement": placement,
            "pdf_backend": pdf_backend,
            "only_kinds": effective_kinds,
            "warnings": warnings}


# ------------------------------------------------------------ 删除条目 ----
def delete_entry(workspace: Workspace, slug: str, entry_id: str) -> dict[str, Any]:
    binding = workspace.binding(slug)
    wanted = str(entry_id or "").strip()
    index = load_index(workspace)
    entry = next((row for row in index["entries"]
                  if row["id"] == wanted
                  and row["space_id"] == binding.course_slug), None)
    if entry is None:
        raise CompendiumError("未找到对应的合订本条目。")
    if entry["source"] == "synced":
        raise CompendiumError("同步入库的资料由同步流程维护，暂不支持网页删除。")
    path = _safe_entry_path(workspace, binding, wanted)
    index["entries"] = [row for row in index["entries"]
                        if row["id"] != wanted]
    save_index(workspace, index)
    path.unlink(missing_ok=True)
    path.with_suffix(".html").unlink(missing_ok=True)
    return {"ok": True, "deleted": wanted, "title": entry["title"]}


# ------------------------------------------------ 多讲离线 Markdown+assets ZIP ----
_ZIP_STEM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_IMG_MD_RE = re.compile(r"!\[([^\]]*)\]\(([^)\n]+)\)")
_IMG_HTML_RE = re.compile(r"""<img\b([^>]*?)\bsrc=(["'])([^"']+)\2([^>]*)>""", re.I)
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"})


def _path_in_roots(candidate: Path, roots: list[Path]) -> bool:
    for base in roots:
        try:
            candidate.relative_to(base)
            return True
        except ValueError:
            continue
    return False


def _clean_md_image_target(raw_target: str) -> tuple[str, str]:
    """拆分 Markdown 图片语法 ``path "title"`` 为 (raw_url, optional_title_suffix)。"""
    text = str(raw_target or "").strip()
    if text.startswith("<") and ">" in text:
        right = text.index(">")
        return text[1:right].strip(), text[right + 1:]
    m = re.match(r'^(\S+)(\s+["\'].*)$', text)
    if m:
        return m.group(1), m.group(2)
    return text, ""


def export_lectures_zip(workspace: Workspace, slug: str, *,
                        stems: Iterable[str] | None = None,
                        include_transcript: bool = False
                        ) -> tuple[bytes, str, dict[str, Any]]:
    """把所选讲次精编 Markdown、本地图片（至 ``assets/``）与可选原文稿打包为离线 ZIP。"""
    from . import notes as notes_mod
    from . import views as views_mod

    binding = workspace.binding(slug)
    sessions = views_mod._sessions_raw(workspace, binding.course_slug)
    session_list = [s for s in (sessions.get("sessions") or []) if isinstance(s, dict)]
    by_stem = {str(s.get("session_id") or ""): s for s in session_list}
    source_map = {src.source_id: src for src in binding.sources}
    course_dir = workspace.course_dir(binding.course_slug).resolve()

    raw_stems = [str(item or "").strip() for item in (stems or []) if str(item or "").strip()]
    if not raw_stems:
        wanted_stems = [str(s.get("session_id") or "") for s in session_list
                        if str(s.get("notes_markdown") or "").strip()]
    else:
        wanted_stems = []
        seen_stem: set[str] = set()
        for item in raw_stems:
            if not _ZIP_STEM_RE.match(item) or ".." in item or "/" in item or "\\" in item:
                raise CompendiumError(f"讲次标识非法，已拒绝导出：{item}")
            if item not in seen_stem:
                seen_stem.add(item)
                wanted_stems.append(item)

    if not wanted_stems:
        raise CompendiumError("没有可导出的讲次；请先选择至少一篇包含 Markdown 的讲义。")

    buf = io.BytesIO()
    manifest_rows: list[dict[str, Any]] = []
    copied_assets: dict[Path, str] = {}
    used_asset_names: set[str] = set()

    def _copy_local_image(raw_ref: str, stem: str, md_parent: Path,
                          source_root: Path | None) -> tuple[str | None, str]:
        ref_clean = unquote(raw_ref.split("#", 1)[0].split("?", 1)[0].strip())
        if not ref_clean or re.match(r"^(?:https?:|data:|mailto:|#)", ref_clean, re.I):
            return None, ""
        # 拒绝绝对路径 / 盘符路径（只允许相对链接）
        if ref_clean.startswith("/") or re.match(r"^[A-Za-z]:", ref_clean):
            return None, f"跳过非相对图片链接：{ref_clean}"
        allowed_roots = [md_path.parent.resolve(),
                         (course_dir / "materials").resolve()]
        search_bases = list(allowed_roots)
        cand_file: Path | None = None
        saw_outside = False
        for base in search_bases:
            try:
                cand = (base / ref_clean).resolve()
            except OSError:
                continue
            if not _path_in_roots(cand, allowed_roots):
                saw_outside = True
                continue
            if cand.is_file() and cand.suffix.lower() in _IMAGE_SUFFIXES:
                cand_file = cand
                break
        if cand_file is None:
            if saw_outside:
                return None, f"路径越界已跳过：{ref_clean}"
            return None, f"图片文件缺失已跳过：{ref_clean}"
        if cand_file in copied_assets:
            return copied_assets[cand_file], ""
        safe_leaf = re.sub(r"[^A-Za-z0-9._-]", "_", cand_file.name) or "image.png"
        dest_name = f"{stem}_{safe_leaf}"
        idx = 2
        while dest_name in used_asset_names:
            dest_name = f"{stem}_{idx}_{safe_leaf}"
            idx += 1
        used_asset_names.add(dest_name)
        arc_path = f"assets/{dest_name}"
        copied_assets[cand_file] = arc_path
        return arc_path, ""

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for stem in wanted_stems:
            entry = by_stem.get(stem)
            if entry is None:
                manifest_rows.append({
                    "stem": stem, "title": stem, "date": "",
                    "status": "skipped", "note": "未在课程会话索引找到该讲次",
                    "images": 0, "transcript": False,
                })
                continue
            notes_rel = str(entry.get("notes_markdown") or "").strip()
            source_id = str(entry.get("source_id") or "")
            source = source_map.get(source_id)
            if not notes_rel or source is None:
                manifest_rows.append({
                    "stem": stem,
                    "title": str(entry.get("title") or stem),
                    "date": str(entry.get("lecture_date") or ""),
                    "status": "skipped",
                    "note": "该讲次无 Markdown 讲义，已跳过",
                    "images": 0, "transcript": False,
                })
                continue
            source_root = resolve_source_root(source, workspace.root).resolve()
            md_path = (source_root / notes_rel).resolve()
            if not _path_in_roots(md_path, [source_root, course_dir]):
                raise CompendiumError(f"讲义路径越界，已拒绝导出：{stem}")
            if not md_path.is_file():
                manifest_rows.append({
                    "stem": stem,
                    "title": str(entry.get("title") or stem),
                    "date": str(entry.get("lecture_date") or ""),
                    "status": "skipped",
                    "note": "讲义文件不存在，已跳过",
                    "images": 0, "transcript": False,
                })
                continue

            raw_md = md_path.read_text(encoding="utf-8-sig", errors="replace")
            lec_notes: list[str] = []
            img_count = 0

            def _sub_md_img(match: re.Match[str]) -> str:
                nonlocal img_count
                alt = match.group(1)
                raw_url, title_sfx = _clean_md_image_target(match.group(2))
                new_rel, warn = _copy_local_image(
                    raw_url, stem, md_path.parent, source_root)
                if warn:
                    lec_notes.append(warn)
                if new_rel:
                    img_count += 1
                    return f"![{alt}]({new_rel}{title_sfx})"
                return match.group(0)

            def _sub_html_img(match: re.Match[str]) -> str:
                nonlocal img_count
                before, quote_ch, raw_url, after = match.groups()
                new_rel, warn = _copy_local_image(
                    raw_url, stem, md_path.parent, source_root)
                if warn:
                    lec_notes.append(warn)
                if new_rel:
                    img_count += 1
                    return f"<img{before}src={quote_ch}{new_rel}{quote_ch}{after}>"
                return match.group(0)

            rewritten = _IMG_MD_RE.sub(_sub_md_img, raw_md)
            rewritten = _IMG_HTML_RE.sub(_sub_html_img, rewritten)
            zf.writestr(f"{stem}.md", rewritten.encode("utf-8"))

            has_tx = False
            if include_transcript:
                probe = notes_mod.probe_lecture_transcript(
                    workspace, binding.course_slug, stem)
                tx_path = probe.get("path")
                if probe.get("has_transcript") and isinstance(tx_path, Path) and tx_path.is_file():
                    tx_bytes = tx_path.read_text(encoding="utf-8-sig", errors="replace").encode("utf-8")
                    zf.writestr(f"transcripts/{stem}.md", tx_bytes)
                    has_tx = True
                else:
                    lec_notes.append("无时间戳原文稿")

            manifest_rows.append({
                "stem": stem,
                "title": str(entry.get("title") or stem),
                "date": str(entry.get("lecture_date") or ""),
                "status": "ok",
                "note": "；".join(dict.fromkeys(lec_notes)),
                "images": img_count,
                "transcript": has_tx,
            })

        # 写入去重后的本地图片到 assets/
        for src_file, arc_path in copied_assets.items():
            zf.writestr(arc_path, src_file.read_bytes())

        display_name = binding.display_name or binding.course_slug
        ok_count = sum(1 for r in manifest_rows if r["status"] == "ok")
        if ok_count == 0:
            raise CompendiumError("所选讲次均没有可导出的 Markdown 文件。")
        readme_lines = [
            f"# {display_name} · 离线讲义打包导出",
            "",
            f"- 课程标识：`{binding.course_slug}`",
            f"- 导出时间：{_stamp()}",
            f"- 成功讲次：{ok_count} 讲 / 本地图片：{len(copied_assets)} 张",
            "",
            "| 日期 | 讲次标题 | Markdown 文件 | 原文稿 | 图片 | 说明 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for row in manifest_rows:
            md_link = (f"[{row['title']}]({row['stem']}.md)"
                       if row["status"] == "ok" else row["title"])
            tx_cell = (f"[transcripts/{row['stem']}.md](transcripts/{row['stem']}.md)"
                       if row["transcript"] else ("无" if include_transcript else "未勾选"))
            note_cell = row["note"] or ("正常" if row["status"] == "ok" else "跳过")
            readme_lines.append(
                f"| {row['date'] or '—'} | {row['title']} | {md_link} | "
                f"{tx_cell} | {row['images']} | {note_cell} |"
            )
        zf.writestr("README.md", ("\n".join(readme_lines) + "\n").encode("utf-8"))

    filename = f"{binding.course_slug}_lectures.zip"
    return buf.getvalue(), filename, {
        "course": binding.course_slug,
        "exported_lectures": sum(1 for r in manifest_rows if r["status"] == "ok"),
        "assets_count": len(copied_assets),
        "rows": manifest_rows,
    }
