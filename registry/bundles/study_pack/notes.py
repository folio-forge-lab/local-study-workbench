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


# ------------------------------------------------------------ 划词制卡 ----
def create_quick_brick(workspace: Workspace,
                       payload: dict[str, Any] | None = None
                       ) -> dict[str, Any]:
    """把阅读器选中段落保存为随手笔记砖块，可选加入复习队列。"""
    payload = payload if isinstance(payload, dict) else {}
    slug = str(payload.get("course") or payload.get("slug") or "").strip()
    stem = str(payload.get("stem") or "").strip()
    text = str(payload.get("text") or "").strip()
    if not slug or not stem:
        raise ValueError("缺少 course 或 stem 参数。")
    if not text:
        raise ValueError("选中的正文不能为空。")
    text = text[:4000]
    binding = workspace.binding(slug)
    paths = workspace.paths(binding.course_slug)
    target = paths["bricks_dir"] / f"{stem}.bricks.json"
    paths["bricks_dir"].mkdir(parents=True, exist_ok=True)
    with FileLock(str(target) + ".lock", tag="notes-brick", timeout=10.0):
        brick_payload = _read_json(target, None)
        if not isinstance(brick_payload, dict) or not isinstance(
                brick_payload.get("bricks"), list):
            sessions = views._sessions_raw(workspace, binding.course_slug)
            entry = next((item for item in sessions.get("sessions") or []
                          if isinstance(item, dict)
                          and item.get("session_id") == stem), None) or {}
            brick_payload = {
                "schema_version": "1.0",
                "source_file": "",
                "lecture_stem": stem,
                "date": str(entry.get("lecture_date")
                            or datetime.now().date().isoformat()),
                "brick_count": 0,
                "bricks": [],
            }
        bricks = [item for item in brick_payload.get("bricks") or []
                  if isinstance(item, dict)]
        existing_ids = {str(item.get("brick_id") or "") for item in bricks}
        seq = int(brick_payload.get("brick_count") or len(bricks)) + 1
        brick_id = f"{stem}#q{seq:03d}"
        while brick_id in existing_ids:
            seq += 1
            brick_id = f"{stem}#q{seq:03d}"
        raw_title = str(payload.get("title") or "").strip()
        title = raw_title or (text.strip().splitlines()[0][:40]
                              if text.strip() else "随手制卡")
        section = str(payload.get("section") or "随手制卡").strip() or "随手制卡"
        start_sec = payload.get("start_sec")
        end_sec = payload.get("end_sec")
        try:
            start = float(start_sec) if start_sec not in (None, "") else None
        except (TypeError, ValueError):
            start = None
        try:
            end = float(end_sec) if end_sec not in (None, "") else None
        except (TypeError, ValueError):
            end = None
        try:
            from .bricks.splitter import md_to_tex
            body_tex = md_to_tex(text)
        except Exception:  # noqa: BLE001 - 公式转换失败时保留纯文本
            body_tex = text
        brick = {
            "brick_id": brick_id,
            "lecture_stem": stem,
            "date": str(brick_payload.get("date")
                        or datetime.now().date().isoformat()),
            "section": section,
            "kind": "note",
            "title": title[:120],
            "body_md": text,
            "body_tex": body_tex,
            "kp_hints": [section],
            "video_ref": {
                "original_name": str(payload.get("media_name") or ""),
                "original_sha256": "",
                "course": "",
                "course_id": "",
                "start_sec": start,
                "end_sec": end,
                "media_path": str(payload.get("media_path") or ""),
            },
            "related_bricks": [],
            "corner_cases": [],
        }
        bricks.append(brick)
        brick_payload["bricks"] = bricks
        brick_payload["brick_count"] = len(bricks)
        brick_payload.setdefault("lecture_stem", stem)
        atomic_write_json(target, brick_payload)
        index = _read_json(paths["bricks_index"], None)
        if not isinstance(index, dict):
            index = {
                "schema_version": "1.0",
                "course_slug": binding.course_slug,
                "generated_at": _stamp(),
                "counts": {"lectures": 0, "bricks": 0},
                "lectures": [],
            }
        lectures = index.get("lectures")
        lectures = lectures if isinstance(lectures, list) else []
        entry = next((item for item in lectures
                      if isinstance(item, dict)
                      and item.get("lecture_stem") == stem), None)
        if entry is None:
            sessions = views._sessions_raw(workspace, binding.course_slug)
            meta = next((item for item in sessions.get("sessions") or []
                         if isinstance(item, dict)
                         and item.get("session_id") == stem), None) or {}
            entry = {
                "lecture_stem": stem,
                "date": str(meta.get("lecture_date")
                            or brick_payload.get("date") or ""),
                "title": str(meta.get("title") or stem),
                "source_id": str(meta.get("source_id") or ""),
                "source_kind": str(meta.get("source_kind") or ""),
                "bricks_file": target.name,
                "brick_count": 0,
                "bricks": [],
            }
            lectures.append(entry)
        entry["bricks"] = [
            item for item in entry.get("bricks") or []
            if isinstance(item, dict) and item.get("brick_id") != brick_id]
        entry["bricks"].append({
            "brick_id": brick_id, "kind": "note", "title": brick["title"]})
        entry["brick_count"] = len(entry["bricks"])
        index["lectures"] = lectures
        index["counts"] = {
            "lectures": len(lectures),
            "bricks": sum(int(item.get("brick_count") or 0)
                          for item in lectures if isinstance(item, dict)),
        }
        index["generated_at"] = _stamp()
        atomic_write_json(paths["bricks_index"], index)
    review = None
    if payload.get("queue") is not False:
        from .bricks.mastery import schedule_review
        rating = str(payload.get("rating") or "hard").strip() or "hard"
        review = schedule_review(paths["mastery"], brick_id, rating,
                                 course_id=binding.course_slug)
    return {
        "ok": True,
        "brick_id": brick_id,
        "brick": brick,
        "review": review,
        "queued": review is not None,
        "message": ("已制卡并加入复习队列：" if review is not None
                    else "已制卡：") + brick["title"],
    }


# ------------------------------------------------------------ 置顶存储 ----
def pins_path(workspace: Workspace) -> Path:
    return Path(workspace.root) / "plugin_data" / "study_pack" / "pins.json"


def _safe_stem(stem: str) -> bool:
    text = str(stem or "").strip()
    if not text or text in (".", ".."):
        return False
    return not any(ch in text for ch in ("/", "\\", "\x00")) and ".." not in text


def probe_lecture_transcript(workspace: Workspace, slug: str, stem: str
                             ) -> dict[str, Any]:
    """只读探测单讲是否关联 transcript.md（不返回正文）。"""
    clean_stem = str(stem or "").strip()
    if not _safe_stem(clean_stem):
        return {"has_transcript": False, "transcript_bytes": 0,
                "path": None, "traversal": bool(clean_stem)}
    binding = workspace.binding(slug)
    sessions = views._sessions_raw(workspace, binding.course_slug)
    entry = next((item for item in sessions.get("sessions") or []
                  if isinstance(item, dict)
                  and item.get("session_id") == clean_stem), None)
    if entry is None:
        return {"has_transcript": False, "transcript_bytes": 0,
                "path": None, "traversal": False}
    course_dir = workspace.course_dir(binding.course_slug).resolve()
    source_id = str(entry.get("source_id") or "")
    source = next((item for item in binding.sources
                   if item.source_id == source_id), None)
    source_root = (resolve_source_root(source, workspace.root).resolve()
                   if source is not None else None)
    allowed = [course_dir] + ([source_root] if source_root is not None else [])
    candidates: list[Path] = []
    traversal = False
    explicit_rel = str(entry.get("transcript_markdown") or "").strip()
    if explicit_rel and source_root is not None:
        cand = (source_root / explicit_rel).resolve()
        try:
            cand.relative_to(source_root)
            candidates.append(cand)
        except ValueError:
            traversal = True
    notes_rel = str(entry.get("notes_markdown") or "").strip()
    if notes_rel and source_root is not None:
        npath = (source_root / notes_rel).resolve()
        try:
            npath.relative_to(source_root)
            candidates.append((npath.parent / "transcript.md").resolve())
        except ValueError:
            traversal = True
    candidates.append((course_dir / "transcripts" / clean_stem / "transcript.md").resolve())
    if source_root is not None:
        candidates.append((source_root / "transcripts" / clean_stem / "transcript.md").resolve())
    for cand in candidates:
        in_allowed = False
        for base in allowed:
            try:
                cand.relative_to(base)
                in_allowed = True
                break
            except ValueError:
                continue
        if not in_allowed:
            traversal = True
            continue
        if cand.is_file() and cand.suffix.lower() in (".md", ".markdown", ".txt"):
            return {"has_transcript": True,
                    "transcript_bytes": int(cand.stat().st_size),
                    "path": cand, "traversal": False}
    return {"has_transcript": False, "transcript_bytes": 0,
            "path": None, "traversal": traversal}


def read_lecture_transcript(workspace: Workspace, slug: str, stem: str
                            ) -> dict[str, Any]:
    """懒加载读取单讲关联 transcript.md 内容。"""
    info = probe_lecture_transcript(workspace, slug, stem)
    path = info.get("path")
    if info.get("traversal") and path is None:
        raise ValueError("原文稿路径越界。")
    if path is None:
        return {"ok": False, "has_transcript": False,
                "transcript_bytes": 0, "markdown": "",
                "error": "该讲次暂无原文稿。"}
    return {
        "ok": True,
        "course": workspace.binding(slug).course_slug,
        "stem": str(stem).strip(),
        "has_transcript": True,
        "transcript_bytes": int(info.get("transcript_bytes") or 0),
        "markdown": path.read_text(encoding="utf-8-sig",
                                   errors="replace")[:400_000],
    }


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
    for binding, info in views._ordered_bindings(workspace,
                                                 include_archived=True):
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
            **views._archive_fields(info),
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
        else views._all_bindings(workspace)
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
                "course_archived": bool(getattr(binding, "archived", False)),
            })
    hits.sort(key=lambda row: (row["date"] or "9999-99-99", row["stem"]))
    return {"ok": True, "q": text, "hits": hits[:max(1, limit)],
            "indexed": indexed}
