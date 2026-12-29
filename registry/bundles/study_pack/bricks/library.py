# -*- coding: utf-8 -*-
"""砖块库：从 sessions_index 只读扫描讲义，构建/加载/检索 bricks 与总索引。"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.workspace import (
    Workspace,
    cache_get,
    cache_set,
    parse_flat_stem,
    resolve_source_root,
    write_sessions_index,
)
from src.contracts.models import SessionIndexEntry
from .splitter import build_lecture_payload

SCHEMA_VERSION = "1.0"
KIND_ALIASES = {
    "def": "definition", "定义": "definition",
    "thm": "theorem", "定理": "theorem",
    "pitfall": "pitfall", "易错": "pitfall",
    "method": "method", "方法": "method",
    "example": "example", "例题": "example",
    "code": "code", "代码": "code",
    "note": "note", "笔记": "note",
}


class BricksError(RuntimeError):
    pass


# 砖块分层：归档层仍保留在 library / 看板 / 检索中，但不进每日冲刺与 Recall 队列。
ARCHIVE_TIER = "archive_detail"


def brick_tier(brick: dict[str, Any] | None) -> str:
    if not isinstance(brick, dict):
        return ""
    return str(brick.get("tier") or "").strip()


def is_archived_brick(brick: dict[str, Any] | None) -> bool:
    return brick_tier(brick) == ARCHIVE_TIER


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def normalize_kind_filter(raw: str) -> set[str]:
    kinds: set[str] = set()
    for part in re.split(r"[,，、;\s]+", str(raw or "").strip()):
        if not part:
            continue
        key = part.strip().casefold()
        kinds.add(KIND_ALIASES.get(key, key))
    return kinds


def _sessions(path: Path) -> list[SessionIndexEntry]:
    data = _read_json(path)
    entries: list[SessionIndexEntry] = []
    for raw in data.get("sessions") or []:
        if not isinstance(raw, dict):
            continue
        try:
            entry = SessionIndexEntry.from_dict(raw)
            entry.validate()
        except Exception:  # noqa: BLE001 - 损坏条目跳过，避免阻断整库
            continue
        entries.append(entry)
    return entries


def _collect_index(course_dir: Path, stem_meta: dict[str, dict[str, Any]]) -> dict[str, Any]:
    bricks_dir = course_dir / "bricks"
    lectures: list[dict[str, Any]] = []
    total = 0
    for path in sorted(bricks_dir.glob("*.bricks.json")):
        if path.name == "bricks_index.json":
            continue
        payload = _read_json(path)
        stem = str(payload.get("lecture_stem") or path.name[:-len(".bricks.json")])
        bricks = [item for item in payload.get("bricks") or []
                  if isinstance(item, dict)]
        date = str(payload.get("date") or "")
        meta = stem_meta.get(stem) or {}
        lectures.append({
            "lecture_stem": stem,
            "date": date,
            "title": str(meta.get("title") or stem),
            "source_id": str(meta.get("source_id") or ""),
            "source_kind": str(meta.get("source_kind") or ""),
            "bricks_file": path.name,
            "brick_count": len(bricks),
            "bricks": [
                {
                    "brick_id": str(item.get("brick_id") or ""),
                    "kind": str(item.get("kind") or ""),
                    "title": str(item.get("title") or ""),
                }
                for item in bricks
            ],
        })
        total += len(bricks)
    lectures.sort(key=lambda item: (item["date"] or "9999-99-99",
                                    item["lecture_stem"]))
    return {
        "schema_version": SCHEMA_VERSION,
        "course_slug": course_dir.name,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "counts": {"lectures": len(lectures), "bricks": total},
        "lectures": lectures,
    }


def build_library(workspace: Workspace, slug: str, *, dry_run: bool = False,
                  ) -> dict[str, Any]:
    """读取 sessions_index 指向的讲义 Markdown，确定性重建砖块与总索引。"""
    binding = workspace.binding(slug)
    paths = workspace.paths(slug)
    sessions_path = paths["sessions_index"]
    if not sessions_path.is_file():
        write_sessions_index(workspace, slug)
    source_map = {source.source_id: source for source in binding.sources}
    entries = _sessions(sessions_path)
    if not entries:
        raise BricksError(
            f"空间 {slug} 还没有可用笔记；请先在「空间与资料」导入或生成笔记。")

    built: list[dict[str, Any]] = []
    warnings: list[str] = []
    stem_meta: dict[str, dict[str, Any]] = {}
    for entry in entries:
        stem_meta[entry.session_id] = {
            "title": entry.title,
            "source_id": entry.source_id,
            "source_kind": entry.source_kind,
        }
        if not entry.notes_markdown:
            warnings.append(f"{entry.session_id}：清单中没有 Markdown 讲义，已跳过。")
            continue
        source = source_map.get(entry.source_id)
        if source is None:
            warnings.append(
                f"{entry.session_id}：找不到来源 {entry.source_id} 的绑定，已跳过。")
            continue
        root = resolve_source_root(source, workspace.root).resolve()
        md_path = (root / entry.notes_markdown).resolve()
        try:
            md_path.relative_to(root)
        except ValueError:
            warnings.append(
                f"{entry.session_id}：讲义路径越出只读源根，已跳过。")
            continue
        if not md_path.is_file():
            warnings.append(f"{entry.session_id}：讲义文件不存在：{md_path}")
            continue
        try:
            text = md_path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            warnings.append(f"{entry.session_id}：讲义读取失败（{type(exc).__name__}）。")
            continue
        date = entry.lecture_date or parse_flat_stem(entry.session_id)[0]
        payload = build_lecture_payload(
            text, lecture_stem=entry.session_id, date=date,
            source_file=md_path.name)
        if payload["brick_count"] == 0:
            warnings.append(f"{entry.session_id}：没有可切分的内容，已跳过。")
            continue
        target = paths["bricks_dir"] / f"{entry.session_id}.bricks.json"
        if not dry_run:
            atomic_write_json(target, payload)
        built.append({
            "lecture_stem": entry.session_id,
            "source_file": md_path.name,
            "brick_count": payload["brick_count"],
            "target": str(target),
            "dry_run": dry_run,
        })

    index_payload: dict[str, Any] | None = None
    index_path = paths["bricks_index"]
    if dry_run:
        total = sum(item["brick_count"] for item in built)
        index_payload = {
            "schema_version": SCHEMA_VERSION,
            "course_slug": slug,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "counts": {"lectures": len(built), "bricks": total},
            "lectures": [],
            "dry_run": True,
        }
    else:
        index_payload = _collect_index(workspace.course_dir(slug), stem_meta)
        index_payload["course_slug"] = slug
        atomic_write_json(index_path, index_payload)

    return {
        "ok": True,
        "task": "bricks-build",
        "course_slug": slug,
        "dry_run": dry_run,
        "built": built,
        "warnings": warnings,
        "counts": (index_payload or {}).get("counts", {}),
        "index_path": str(index_path),
    }


def load_library(course_dir: str | Path) -> dict[str, Any]:
    """加载课程全部砖块；返回 index / bricks / files。"""
    course_dir = Path(course_dir)
    cache_key = ("study_pack.library", str(course_dir.resolve()))
    cached = cache_get(cache_key, None)
    if isinstance(cached, dict):
        return {
            "index": cached["index"],
            "bricks": [dict(item) for item in cached["bricks"]],
            "files": dict(cached["files"]),
        }
    bricks_dir = course_dir / "bricks"
    index = _read_json(bricks_dir / "bricks_index.json")
    if not index.get("lectures"):
        raise BricksError(
            f"{course_dir.name}：还没有知识砖。请先在「空间与资料」导入或生成笔记。")
    bricks: list[dict[str, Any]] = []
    files: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    for lecture in index.get("lectures") or []:
        if not isinstance(lecture, dict):
            continue
        file_name = str(lecture.get("bricks_file") or "")
        stem = str(lecture.get("lecture_stem") or "")
        payload = _read_json(bricks_dir / file_name)
        files[stem] = payload
        for raw in payload.get("bricks") or []:
            if not isinstance(raw, dict):
                continue
            brick_id = str(raw.get("brick_id") or "").strip()
            if not brick_id or brick_id in seen:
                continue
            seen.add(brick_id)
            item = dict(raw)
            item.setdefault("lecture_stem", stem)
            item.setdefault("date", lecture.get("date") or "")
            item["source_id"] = str(lecture.get("source_id") or "")
            item["source_kind"] = str(lecture.get("source_kind") or "")
            item["lecture_title"] = str(lecture.get("title") or stem)
            bricks.append(item)
    result = {"index": index, "bricks": bricks, "files": files}
    cache_set(cache_key, result)
    return {"index": index, "bricks": list(bricks), "files": dict(files)}


def find_brick(course_dir: str | Path, brick_id: str) -> dict[str, Any] | None:
    library = load_library(course_dir)
    wanted = str(brick_id or "").strip()
    for brick in library["bricks"]:
        if brick.get("brick_id") == wanted:
            return brick
    return None


def brick_id_set(course_dir: str | Path) -> set[str]:
    return {brick.get("brick_id", "")
            for brick in load_library(course_dir)["bricks"] if brick.get("brick_id")}


def _summary(brick: dict[str, Any], limit: int = 120) -> str:
    text = re.sub(r"\s+", " ", str(brick.get("body_md") or "")).strip()
    if len(text) > limit:
        text = text[:max(0, limit - 1)].rstrip() + "…"
    return text


def search_bricks(course_dir: str | Path, query: str = "", *,
                  kind: str = "", section: str = "", limit: int = 10,
                  ) -> list[dict[str, Any]]:
    """按关键词 / 章节 / 类型过滤检索砖块。"""
    allowed_kinds = normalize_kind_filter(kind)
    section_filter = str(section or "").strip().casefold()
    terms = [term.casefold() for term in re.split(r"\s+", str(query or "").strip())
             if term]
    library = load_library(course_dir)
    hits: list[dict[str, Any]] = []
    for brick in library["bricks"]:
        brick_kind = str(brick.get("kind") or "").casefold()
        if allowed_kinds and brick_kind not in allowed_kinds:
            continue
        brick_section = str(brick.get("section") or "")
        if section_filter and section_filter not in brick_section.casefold():
            continue
        brick_id = str(brick.get("brick_id") or "")
        title = str(brick.get("title") or "")
        body = str(brick.get("body_md") or "")
        kp_text = " ".join(str(item) for item in brick.get("kp_hints") or [])
        query_low = str(query or "").strip().casefold()
        score = 0.0
        if query_low and brick_id.casefold() == query_low:
            score = 100.0
        elif terms:
            matched = 0
            for term in terms:
                term_score = 0.0
                if term in title.casefold():
                    term_score += 3.0 if term == title.casefold() else 2.2
                if term in kp_text.casefold():
                    term_score += 1.8
                if term in brick_section.casefold():
                    term_score += 1.2
                if term in body.casefold():
                    term_score += 0.6
                if term_score:
                    matched += 1
                    score += term_score
            if matched == 0:
                continue
            score += 1.5 * (matched / len(terms))
        else:
            score = 1.0
        hits.append({
            "brick_id": brick_id,
            "lecture_stem": brick.get("lecture_stem", ""),
            "date": brick.get("date", ""),
            "section": brick_section,
            "kind": brick_kind,
            "title": title,
            "summary": _summary(brick),
            "kp_hints": list(brick.get("kp_hints") or []),
            "score": round(score, 2),
        })
    hits.sort(key=lambda item: (-item["score"], item["lecture_stem"],
                                item["brick_id"]))
    return hits[:max(1, int(limit or 10))]
