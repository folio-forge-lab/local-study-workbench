# -*- coding: utf-8 -*-
"""学习笔记视图：课程目录、置顶笔记、统一讲次列表、分屏阅读与 FTS5 检索。"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock
from src.common.workspace import Workspace, resolve_source_root
from . import compendiums, views

PINS_SCHEMA = "1.0"
NOTES_FTS_TABLE = "notes_fts"
MAX_BODY_CHARS = 200_000


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ------------------------------------------------------------ 置顶存储 ----
def pins_path(workspace: Workspace) -> Path:
    return Path(workspace.root) / "plugin_data" / "study_pack" / "pins.json"


def load_pins(workspace: Workspace) -> dict[str, Any]:
    payload = _read_json(pins_path(workspace), {})
    if not isinstance(payload, dict):
        payload = {}
    courses = payload.get("courses")
    courses = dict(courses) if isinstance(courses, dict) else {}
    artifacts = payload.get("artifacts")
    artifacts = dict(artifacts) if isinstance(artifacts, dict) else {}
    return {
        "schema_version": PINS_SCHEMA,
        "updated_at": str(payload.get("updated_at") or ""),
        "courses": courses,
        "artifacts": artifacts,
    }


def _save_pins(workspace: Workspace, pins: dict[str, Any]) -> None:
    path = pins_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="notes-pins", timeout=10.0):
        atomic_write_json(path, {
            "schema_version": PINS_SCHEMA,
            "updated_at": _stamp(),
            "courses": pins.get("courses") or {},
            "artifacts": pins.get("artifacts") or {},
        })


def _course_pin(pins: dict[str, Any], slug: str) -> dict[str, Any]:
    entry = pins["courses"].get(slug)
    if not isinstance(entry, dict):
        entry = {}
    return {
        "starred": bool(entry.get("starred")),
        "pinned_lectures": [str(item) for item in
                            entry.get("pinned_lectures") or []],
    }


def toggle_pin(workspace: Workspace, payload: dict[str, Any]) -> dict[str, Any]:
    kind = str(payload.get("kind") or "").strip().lower()
    slug = str(payload.get("course") or payload.get("slug") or "").strip()
    if not slug:
        raise ValueError("缺少 course 参数。")
    binding = workspace.binding(slug)
    pins = load_pins(workspace)
    course_entry = pins["courses"].get(binding.course_slug)
    course_entry = dict(course_entry) if isinstance(course_entry, dict) else {}
    pinned = [str(item) for item in course_entry.get("pinned_lectures") or []]
    wanted = payload.get("pinned")
    if kind == "course":
        course_entry["starred"] = (bool(wanted) if isinstance(wanted, bool)
                                   else not bool(course_entry.get("starred")))
    elif kind == "lecture":
        stem = str(payload.get("stem") or "").strip()
        if not stem:
            raise ValueError("缺少 stem 参数。")
        should_pin = bool(wanted) if isinstance(wanted, bool) else \
            stem not in pinned
        if should_pin and stem not in pinned:
            pinned.append(stem)
        if not should_pin:
            pinned = [item for item in pinned if item != stem]
        course_entry["pinned_lectures"] = pinned[-50:]
    elif kind in ("compendium", "cheatsheet"):
        entry = pins["artifacts"].get(binding.course_slug)
        entry = dict(entry) if isinstance(entry, dict) else {}
        entry[kind] = (bool(wanted) if isinstance(wanted, bool)
                       else not bool(entry.get(kind)))
        pins["artifacts"][binding.course_slug] = entry
    else:
        raise ValueError("kind 只支持 course / lecture / compendium / cheatsheet。")
    course_entry["starred"] = bool(course_entry.get("starred"))
    pins["courses"][binding.course_slug] = course_entry
    _save_pins(workspace, pins)
    return {"ok": True, "course": binding.course_slug, "kind": kind,
            "pins": {"course": _course_pin(pins, binding.course_slug),
                     "artifacts": pins["artifacts"].get(binding.course_slug, {})}}


# ------------------------------------------------------------ 笔记视图 ----
def _lecture_rows(workspace: Workspace, binding,
                  brick_counts: dict[str, int]) -> list[dict[str, Any]]:
    sessions = views._sessions_raw(workspace, binding.course_slug)
    source_map = {source.source_id: source for source in binding.sources}
    rows = []
    for entry in sessions.get("sessions") or []:
        if not isinstance(entry, dict):
            continue
        kind, kind_label = views._lecture_kind(entry)
        stem = str(entry.get("session_id") or "")
        pdf_rel = str(entry.get("notes_pdf") or "").strip()
        source_id = str(entry.get("source_id") or "")
        pdf = None
        if pdf_rel and source_id in source_map:
            pdf = {
                "name": Path(pdf_rel).name,
                "url": "/api/file?course=%s&root=upstream&source=%s&path=%s" % (
                    binding.course_slug, source_id, pdf_rel),
            }
        rows.append({
            "stem": stem,
            "date": str(entry.get("lecture_date") or ""),
            "title": str(entry.get("title") or stem),
            "kind": kind,
            "kind_label": kind_label,
            "status": str(entry.get("status") or ""),
            "brick_count": int(brick_counts.get(stem) or 0),
            "has_markdown": bool(str(entry.get("notes_markdown") or "").strip()),
            "pdf": pdf,
        })
    rows.sort(key=lambda row: (row["date"] or "9999-99-99", row["stem"]))
    return rows


def notes_view(workspace: Workspace) -> dict[str, Any]:
    pins = load_pins(workspace)
    courses = []
    for binding in workspace.courses:
        paths = workspace.paths(binding.course_slug)
        index_payload = _read_json(paths["bricks_index"], {})
        brick_counts: dict[str, int] = {}
        for item in index_payload.get("lectures") or []:
            if isinstance(item, dict):
                brick_counts[str(item.get("lecture_stem") or "")] = int(
                    item.get("brick_count") or 0)
        sessions = views._sessions_raw(workspace, binding.course_slug)
        lectures = _lecture_rows(workspace, binding, brick_counts)
        pin = _course_pin(pins, binding.course_slug)
        pinned = [row for row in lectures
                  if row["stem"] in pin["pinned_lectures"]]
        recitations = [row for row in lectures
                       if row["kind"] in ("exercise", "recitation")][:3]
        artifacts = views._artifact_index(workspace, binding.course_slug)
        compendium = views._compendium_contexts(
            workspace, binding.course_slug, sessions)
        source_reports = {
            str(report.get("source_id") or ""): report
            for report in sessions.get("sources") or []
            if isinstance(report, dict)}
        for item in compendium:
            source_id = str(item.get("source_id") or "")
            comp = (source_reports.get(source_id) or {}).get("compendium")
            comp = comp if isinstance(comp, dict) else {}
            markdown_rel = str(comp.get("markdown") or "").strip()
            if source_id and markdown_rel:
                item["markdown_url"] = (
                    "/api/file?course=%s&root=upstream&source=%s&path=%s" % (
                        binding.course_slug, source_id, markdown_rel))
        courses.append({
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "domain": binding.domain,
            "semester_id": workspace.semester_of(binding),
            "starred": pin["starred"],
            "lectures": lectures,
            "pinned": pinned,
            "recitations": recitations,
            "artifacts": artifacts,
            "compendium": compendium,
            "compendiums": compendiums.list_entries(
                workspace, binding.course_slug),
            "artifact_pins": pins["artifacts"].get(binding.course_slug, {}),
        })
    courses.sort(key=lambda row: (not row["starred"], row["name"]))
    return {
        "ok": True,
        "semester": workspace.semester_id,
        "teaching_week": workspace.teaching_week(),
        "courses": courses,
    }


# ------------------------------------------------------------ FTS5 检索 ----
def _notes_db(workspace: Workspace, slug: str) -> Path:
    return workspace.paths(slug)["bank_dir"] / "notes_fts.sqlite"


def _fingerprint(paths: dict[str, Path]) -> str:
    parts = []
    for key in ("sessions_index", "bricks_index"):
        path = paths.get(key)
        try:
            stat = path.stat()
            parts.append(f"{key}:{stat.st_size}:{stat.st_mtime_ns}")
        except (AttributeError, OSError):
            parts.append(f"{key}:0:0")
    return "|".join(parts)


def _detect_tokenizer(conn: sqlite3.Connection) -> str:
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE temp._notes_probe USING fts5(x, tokenize='trigram')")
        conn.execute("DROP TABLE temp._notes_probe")
        return "trigram"
    except sqlite3.OperationalError:
        return "unicode61"


def _lecture_body(workspace: Workspace, binding, entry: dict[str, Any],
                  brick_bodies: dict[str, list[str]]) -> str:
    parts = []
    stem = str(entry.get("session_id") or "")
    parts.extend(brick_bodies.get(stem) or [])
    notes_rel = str(entry.get("notes_markdown") or "").strip()
    source_id = str(entry.get("source_id") or "")
    source = next((item for item in binding.sources
                   if item.source_id == source_id), None)
    if notes_rel and source is not None:
        try:
            root = resolve_source_root(source, workspace.root).resolve()
            path = (root / notes_rel).resolve()
            path.relative_to(root)
            if path.is_file():
                parts.append(path.read_text(encoding="utf-8-sig",
                                            errors="replace")[:MAX_BODY_CHARS])
        except (OSError, ValueError):
            pass
    return "\n\n".join(part for part in parts if part)


def _build_notes_index(workspace: Workspace, slug: str) -> dict[str, Any]:
    binding = workspace.binding(slug)
    course_dir = workspace.course_dir(slug)
    paths = workspace.paths(slug)
    try:
        from .bricks import load_library
        library = load_library(course_dir)
        bricks = library["bricks"]
    except Exception:  # noqa: BLE001 - 索引尽力而为
        bricks = []
    brick_bodies: dict[str, list[str]] = {}
    for brick in bricks:
        stem = str(brick.get("lecture_stem") or "")
        text = "\n".join(part for part in (
            str(brick.get("title") or ""),
            str(brick.get("body_md") or "")) if part)
        brick_bodies.setdefault(stem, []).append(text)
    sessions = views._sessions_raw(workspace, slug)
    rows = []
    for entry in sessions.get("sessions") or []:
        if not isinstance(entry, dict):
            continue
        stem = str(entry.get("session_id") or "")
        rows.append((stem, str(entry.get("lecture_date") or ""),
                     str(entry.get("title") or stem),
                     _lecture_body(workspace, binding, entry, brick_bodies)))
    target = _notes_db(workspace, slug)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + f".tmp-{os.getpid()}")
    for suffix in ("", "-journal", "-wal", "-shm"):
        Path(str(tmp) + suffix).unlink(missing_ok=True)
    fingerprint = _fingerprint(paths)
    conn = sqlite3.connect(str(tmp))
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        tokenizer = _detect_tokenizer(conn)
        conn.execute(
            f"CREATE VIRTUAL TABLE {NOTES_FTS_TABLE} USING fts5("
            "lecture_stem UNINDEXED, date UNINDEXED, title, body, "
            f"tokenize='{tokenizer}')")
        conn.execute("CREATE TABLE meta_kv (key TEXT PRIMARY KEY, value TEXT)")
        conn.executemany(
            "INSERT INTO meta_kv(key, value) VALUES(?, ?)",
            [("schema_version", "1.0"), ("tokenizer", tokenizer),
             ("fingerprint", fingerprint)])
        conn.executemany(
            f"INSERT INTO {NOTES_FTS_TABLE}(lecture_stem, date, title, body) "
            "VALUES (?, ?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp, target)
    return {"indexed": len(rows), "tokenizer": tokenizer,
            "fingerprint": fingerprint}


def _ensure_notes_index(workspace: Workspace, slug: str) -> dict[str, Any]:
    target = _notes_db(workspace, slug)
    fingerprint = _fingerprint(workspace.paths(slug))
    if target.is_file():
        try:
            conn = sqlite3.connect(str(target))
            try:
                row = conn.execute(
                    "SELECT value FROM meta_kv WHERE key='fingerprint'"
                ).fetchone()
            finally:
                conn.close()
            if row and row[0] == fingerprint:
                return {"rebuilt": False, "fingerprint": fingerprint}
        except sqlite3.Error:
            pass
    result = _build_notes_index(workspace, slug)
    result["rebuilt"] = True
    return result


def _manual_snippet(body: str, needle: str, width: int = 90) -> str:
    index = body.casefold().find(needle.casefold())
    if index < 0:
        return body[:width]
    start = max(0, index - width // 3)
    end = min(len(body), index + len(needle) + width)
    prefix = "…" if start else ""
    suffix = "…" if end < len(body) else ""
    return f"{prefix}{body[start:end]}{suffix}".replace("\n", " ")


def search_notes(workspace: Workspace, query: str, *,
                 course: str = "", limit: int = 20) -> dict[str, Any]:
    text = str(query or "").strip()
    if not text:
        return {"ok": True, "q": text, "hits": [], "indexed": []}
    bindings = [workspace.binding(course)] if str(course or "").strip() \
        else list(workspace.courses)
    hits: list[dict[str, Any]] = []
    indexed = []
    per_course = max(3, limit // max(1, len(bindings)))
    for binding in bindings:
        try:
            info = _ensure_notes_index(workspace, binding.course_slug)
            indexed.append({"course": binding.course_slug,
                            "indexed": info.get("indexed", 0),
                            "rebuilt": info.get("rebuilt", False)})
        except (OSError, sqlite3.Error, ValueError):
            continue
        db_path = _notes_db(workspace, binding.course_slug)
        if not db_path.is_file():
            continue
        conn = sqlite3.connect(str(db_path))
        try:
            if len(text) >= 3:
                match = '"' + text.replace('"', '""') + '"'
                try:
                    cursor = conn.execute(
                        f"SELECT lecture_stem, date, title, "
                        f"snippet({NOTES_FTS_TABLE}, 3, '[', ']', '…', 12) "
                        f"FROM {NOTES_FTS_TABLE} WHERE {NOTES_FTS_TABLE} MATCH ? "
                        "ORDER BY rank LIMIT ?", (match, per_course))
                    rows = cursor.fetchall()
                except sqlite3.OperationalError:
                    rows = []
            else:
                like = f"%{text}%"
                rows = conn.execute(
                    f"SELECT lecture_stem, date, title, body "
                    f"FROM {NOTES_FTS_TABLE} "
                    "WHERE title LIKE ? OR body LIKE ? LIMIT ?",
                    (like, like, per_course)).fetchall()
                rows = [(row[0], row[1], row[2],
                         _manual_snippet(str(row[3]), text)) for row in rows]
        finally:
            conn.close()
        for stem, date, title, snippet in rows:
            hits.append({
                "course": binding.course_slug,
                "course_name": binding.display_name or binding.course_slug,
                "semester_id": workspace.semester_of(binding),
                "stem": stem,
                "date": date,
                "title": title,
                "snippet": snippet,
            })
    hits.sort(key=lambda row: (row["date"] or "9999-99-99", row["stem"]))
    return {"ok": True, "q": text, "hits": hits[:max(1, limit)],
            "indexed": indexed}
