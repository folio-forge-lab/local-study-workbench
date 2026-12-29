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

import json
import os
import re
import secrets
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock
from src.common.workspace import Workspace, resolve_source_root
from .bricks.library import load_library
from .bricks.mastery import load_mastery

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
                      only_kinds: Iterable[str] | None = None
                      ) -> dict[str, Any]:
    binding = workspace.binding(slug)
    effective_kinds = _normalize_only_kinds(only_kinds, kinds)
    bricks, warnings = _select_bricks(
        workspace, binding, lecture_stems=lecture_stems,
        statuses=statuses, kinds=effective_kinds)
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
    if not include_answers:
        filters.append("无答案刷题版")
    out_dir = compendium_dir(workspace, binding.course_slug)
    out_dir.mkdir(parents=True, exist_ok=True)
    name_prefix = "compilation" if include_answers else "compilation_no_ans"
    target = out_dir / _unique_name(name_prefix)
    temp = out_dir / ("build-" + secrets.token_hex(4) + ".pdf")

    def footer(canvas, doc):
        canvas.setFont("STSong-Light", 8)
        canvas.setFillColorRGB(0.45, 0.45, 0.5)
        canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, f"第 {doc.page} 页")

    doc_title = title or (
        f"{display_name} · 考前精选汇编"
        + ("" if include_answers else "（无答案刷题版）")
    )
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
    for lecture_stem, group in summary.items():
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
            kind_label = BRICK_LABELS.get(
                str(brick.get("kind") or ""), "知识砖")
            status = STATUS_LABELS.get(str(brick.get("_status") or ""), "未评")
            story.append(Paragraph(
                _escape_xml(f"【{kind_label}】{brick.get('title') or '未命名'}"
                            f"（掌握度：{status}）"), body_style))
            body = _brick_compilation_body(
                brick, include_answers=bool(include_answers))
            if body:
                story.append(Paragraph(
                    _escape_xml(body).replace("\n", "<br/>"), body_style))
        story.append(Spacer(1, 6))
    try:
        doc.build(story)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    pages = _page_count(target)
    orig_suffix = "" if include_answers else "_no_ans.pdf"
    row = _register(workspace, binding,
                    title=doc_title,
                    kind="compilation", source="generated", path=target,
                    page_count=pages, original_name=orig_suffix)
    return {"ok": True, "entry": row, "page_count": pages,
            "brick_count": len(bricks), "lecture_count": len(summary),
            "include_answers": bool(include_answers),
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
    return {"ok": True, "deleted": wanted, "title": entry["title"]}
