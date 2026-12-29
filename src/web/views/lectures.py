# -*- coding: utf-8 -*-
"""讲次笔记详情、音视频与转写原文懒加载解析。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ...common.workspace import Workspace, resolve_source_root, write_sessions_index
from ...contracts.models import ContractError
from .common import (
    HEADING_MD_RE,
    MEDIA_NAME_RE,
    MEDIA_SUFFIXES,
    TIME_RANGE_RE,
    TIME_TOKEN_RE,
    WebError,
    _read_json,
)
from .spaces import _media_kind, _media_root_for, _sessions_raw


def _clock_parts_seconds(first: str, second: str,
                         third: str | None = None) -> float:
    if third is not None:
        return float(int(first) * 3600 + int(second) * 60 + int(third))
    return float(int(first) * 60 + int(second))


def parse_timestamp(value: Any) -> float | None:
    """解析时间戳：秒数、mm:ss 或 hh:mm:ss；非法值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return max(0.0, float(text))
    match = re.fullmatch(r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?", text)
    if not match:
        return None
    return _clock_parts_seconds(match.group(1), match.group(2),
                                match.group(3))


def parse_timestamp_range(text: str) -> tuple[float | None, float | None]:
    """从文本中解析时间范围或单个起始时间戳。"""
    body = str(text or "")
    match = TIME_RANGE_RE.search(body)
    if match:
        start = _clock_parts_seconds(match.group(1), match.group(2),
                                     match.group(3))
        end = _clock_parts_seconds(match.group(4), match.group(5),
                                   match.group(6))
        return start, end if end >= start else None
    single = TIME_TOKEN_RE.search(body)
    if single:
        return _clock_parts_seconds(single.group(1), single.group(2),
                                    single.group(3)), None
    return None, None


def format_clock(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total = int(max(0, round(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _strip_time_markers(text: str) -> str:
    body = TIME_RANGE_RE.sub("", str(text or ""))
    body = TIME_TOKEN_RE.sub("", body)
    body = re.sub(r"[\[\(（【]\s*[-–—~至]?\s*[\]\)）】]", "", body)
    body = re.sub(r"\s{2,}", " ", body).strip(" -–—|·:：")
    return body.strip()


def extract_markdown_sections(markdown: str, *, min_level: int = 2,
                              max_level: int = 4) -> list[dict[str, Any]]:
    """提取 Markdown 标题大纲与时间戳元数据（无时间戳时向后兼容）。"""
    sections: list[dict[str, Any]] = []
    in_fence = False
    for raw_line in str(markdown or "").replace("\r\n", "\n").split("\n"):
        line = raw_line.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = HEADING_MD_RE.match(line)
        if not match:
            continue
        level = len(match.group(1))
        if level < min_level or level > max_level:
            continue
        raw_title = match.group(2).strip()
        start, end = parse_timestamp_range(raw_title)
        clean = _strip_time_markers(raw_title) or raw_title
        sections.append({
            "index": len(sections),
            "level": level,
            "title": clean,
            "raw_title": raw_title,
            "start_sec": start,
            "end_sec": end,
        })
    for index, section in enumerate(sections):
        if section["start_sec"] is None or section["end_sec"] is not None:
            continue
        for nxt in sections[index + 1:]:
            if nxt["start_sec"] is not None and \
                    nxt["start_sec"] > section["start_sec"]:
                section["end_sec"] = nxt["start_sec"]
                break
    for section in sections:
        section["time_label"] = format_clock(section["start_sec"])
    return sections


def _markdown_media_name(markdown: str) -> str:
    for match in MEDIA_NAME_RE.finditer(str(markdown or "")):
        raw = match.group(0).strip().strip("`\"'“”‘’ ")
        name = Path(raw).name
        if name and Path(name).suffix.lower() in MEDIA_SUFFIXES:
            return name
    return ""


def _resolve_lecture_media(workspace: Workspace, binding, entry: dict[str, Any],
                           source_root: Path, notes_path: Path | None,
                           markdown: str) -> dict[str, Any] | None:
    stem_media_path = str(entry.get("media_path") or "").replace("\\", "/").strip()
    notes_dir = Path(notes_path).parent if notes_path is not None else None
    names: list[str] = []

    def add_name(candidate: str) -> None:
        name = Path(str(candidate or "").replace("\\", "/")).name
        if name and name not in names and \
                Path(name).suffix.lower() in MEDIA_SUFFIXES:
            names.append(name)

    if stem_media_path:
        add_name(stem_media_path)
    add_name(_markdown_media_name(markdown))
    manifest_rel = str(entry.get("manifest_path") or "").strip()
    if manifest_rel:
        try:
            manifest = _read_json((Path(source_root) / manifest_rel).resolve(),
                                  {})
            if isinstance(manifest, dict):
                source_meta = manifest.get("source")
                if isinstance(source_meta, dict):
                    add_name(str(source_meta.get("name") or ""))
        except Exception:  # noqa: BLE001 - 清单不可读时按其它线索降级
            pass
    resolved: tuple[str, str, str, str] | None = None
    media_root = _media_root_for(workspace, binding)
    if stem_media_path:
        materials_dir = (workspace.course_dir(binding.course_slug)
                         / "materials")
        candidates: list[tuple[str, Path]] = []
        if media_root is not None:
            candidates.append(("media", media_root))
        candidates.extend([("upstream", Path(source_root)),
                           ("materials", materials_dir)])
        for root_kind, base in candidates:
            base_resolved = base.resolve()
            try:
                target = (base_resolved / stem_media_path).resolve()
                target.relative_to(base_resolved)
            except (ValueError, OSError):
                continue
            if target.is_file() and target.suffix.lower() in MEDIA_SUFFIXES:
                rel = target.relative_to(base_resolved).as_posix()
                if root_kind == "upstream":
                    resolved = ("upstream", str(entry.get("source_id") or ""),
                                rel, target.name)
                elif root_kind == "media":
                    resolved = ("media", "", rel, target.name)
                else:
                    resolved = ("materials", "", rel, target.name)
                break
    if resolved is None:
        search_roots: list[Path] = []
        if notes_dir is not None:
            search_roots.append(notes_dir)
        if media_root is not None:
            search_roots.append(media_root)
        prefix = str(entry.get("notes_prefix") or binding.prefix or "").strip()
        if prefix:
            search_roots.append(Path(source_root) / prefix)
        search_roots.append(Path(source_root))
        search_roots.append(workspace.course_dir(binding.course_slug)
                            / "materials")
        materials_dir = (workspace.course_dir(binding.course_slug)
                         / "materials").resolve()
        source_resolved = Path(source_root).resolve()
        for name in names:
            found: Path | None = None
            for base in search_roots:
                try:
                    direct = base / name
                    if direct.is_file():
                        found = direct.resolve()
                        break
                    if base.is_dir():
                        for path in base.rglob(name):
                            if path.is_file():
                                found = path.resolve()
                                break
                except OSError:
                    continue
                if found is not None:
                    break
            if found is None:
                continue
            if media_root is not None:
                try:
                    rel = found.relative_to(media_root.resolve()).as_posix()
                    resolved = ("media", "", rel, found.name)
                    break
                except ValueError:
                    pass
            try:
                rel = found.relative_to(source_resolved).as_posix()
                resolved = ("upstream", str(entry.get("source_id") or ""),
                            rel, found.name)
                break
            except ValueError:
                pass
            try:
                rel = found.relative_to(materials_dir).as_posix()
                resolved = ("materials", "", rel, found.name)
                break
            except ValueError:
                continue
    duration = parse_timestamp(entry.get("duration_sec"))
    if resolved is None:
        if not names:
            return None
        return {
            "kind": _media_kind(Path(names[0]).suffix),
            "name": names[0],
            "url": "",
            "available": False,
            "media_path": stem_media_path,
            "duration_sec": duration,
            "start_sec": parse_timestamp(entry.get("media_start_sec")),
            "end_sec": parse_timestamp(entry.get("media_end_sec")),
        }
    root_kind, source_id, rel, name = resolved
    if root_kind == "upstream":
        url = "/api/file?course=%s&root=upstream&source=%s&path=%s" % (
            quote(binding.course_slug, safe=""), quote(source_id, safe=""),
            quote(rel, safe="/"))
    elif root_kind == "media":
        url = "/api/file?course=%s&root=media&path=%s" % (
            quote(binding.course_slug, safe=""), quote(rel, safe="/"))
    else:
        url = "/api/file?course=%s&root=materials&path=%s" % (
            quote(binding.course_slug, safe=""), quote(rel, safe="/"))
    return {
        "kind": _media_kind(Path(name).suffix),
        "name": name,
        "url": url,
        "available": True,
        "media_path": stem_media_path or rel,
        "duration_sec": duration,
        "start_sec": parse_timestamp(entry.get("media_start_sec")),
        "end_sec": parse_timestamp(entry.get("media_end_sec")),
    }


def _safe_lecture_stem(stem: str) -> bool:
    text = str(stem or "").strip()
    if not text or text in (".", ".."):
        return False
    return not any(ch in text for ch in ("/", "\\", "\x00")) and ".." not in text


def _path_within_any(path: Path, roots: list[Path]) -> bool:
    resolved = path.resolve()
    for base in roots:
        try:
            resolved.relative_to(base.resolve())
            return True
        except ValueError:
            continue
    return False


def _resolve_lecture_transcript(workspace: Workspace, binding,
                                entry: dict[str, Any]
                                ) -> tuple[Path | None, int, bool]:
    """探测同讲次关联 transcript.md（严格限制在授权课程或只读源目录内）。"""
    stem = str(entry.get("session_id") or "").strip()
    if not _safe_lecture_stem(stem):
        return None, 0, True
    source_id = str(entry.get("source_id") or "")
    source = next((item for item in binding.sources
                   if item.source_id == source_id), None)
    course_dir = workspace.course_dir(binding.course_slug).resolve()
    allowed_roots = [course_dir]
    source_root: Path | None = None
    if source is not None:
        source_root = resolve_source_root(source, workspace.root).resolve()
        allowed_roots.append(source_root)
    candidates: list[Path] = []
    traversal_detected = False
    explicit_rel = str(entry.get("transcript_markdown") or "").strip()
    if explicit_rel and source_root is not None:
        cand = (source_root / explicit_rel).resolve()
        if _path_within_any(cand, [source_root, course_dir]):
            candidates.append(cand)
        else:
            traversal_detected = True
    manifest_rel = str(entry.get("manifest_path") or "").strip()
    if manifest_rel and source_root is not None:
        mpath = (source_root / manifest_rel).resolve()
        if _path_within_any(mpath, [source_root]):
            manifest_data = _read_json(mpath, {})
            art_rel = str((((manifest_data.get("artifacts") or {})
                            .get("transcript_markdown") or {})
                           .get("path")) or "").strip()
            if art_rel:
                acand = (source_root / art_rel).resolve()
                if _path_within_any(acand, [source_root]):
                    candidates.append(acand)
                else:
                    traversal_detected = True
            candidates.append((mpath.parent / "transcript.md").resolve())
    notes_rel = str(entry.get("notes_markdown") or "").strip()
    if notes_rel and source_root is not None:
        npath = (source_root / notes_rel).resolve()
        if _path_within_any(npath, [source_root]):
            candidates.append((npath.parent / "transcript.md").resolve())
            candidates.append(
                (npath.parent / f"{stem}.transcript.md").resolve())
    candidates.append((course_dir / "transcripts" / stem / "transcript.md").resolve())
    if source_root is not None:
        candidates.append((source_root / "transcripts" / stem / "transcript.md").resolve())
    for cand in candidates:
        if not _path_within_any(cand, allowed_roots):
            traversal_detected = True
            continue
        if cand.is_file() and cand.suffix.lower() in (".md", ".markdown", ".txt"):
            try:
                return cand, int(cand.stat().st_size), False
            except OSError:
                return cand, 0, False
    return None, 0, traversal_detected


def _load_lecture_bricks(workspace: Workspace, slug: str, stem: str
                         ) -> list[dict[str, Any]]:
    if not _safe_lecture_stem(stem):
        return []
    bricks_dir = workspace.paths(slug)["bricks_dir"].resolve()
    target = (bricks_dir / f"{stem}.bricks.json").resolve()
    if not _path_within_any(target, [bricks_dir]) or not target.is_file():
        return []
    payload = _read_json(target, {})
    rows = payload.get("bricks") if isinstance(payload, dict) else []
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        out.append({
            "brick_id": str(item.get("brick_id") or ""),
            "kind": str(item.get("kind") or ""),
            "title": str(item.get("title") or ""),
            "section": str(item.get("section") or ""),
            "body_md": str(item.get("body_md") or "")[:4000],
            "video_ref": item.get("video_ref")
            if isinstance(item.get("video_ref"), dict) else {},
        })
    return out


def lecture_view(workspace: Workspace, slug: str, stem: str) -> dict[str, Any]:
    binding = workspace.binding(slug)
    sessions = _sessions_raw(workspace, binding.course_slug)
    entry = next((item for item in sessions.get("sessions") or []
                  if isinstance(item, dict)
                  and item.get("session_id") == str(stem).strip()), None)
    if entry is None:
        raise WebError(f"未找到讲次：{stem}")
    notes = str(entry.get("notes_markdown") or "").strip()
    if not notes:
        raise WebError("该讲次没有可预览的 Markdown 讲义。")
    source_id = str(entry.get("source_id") or "")
    source = next((item for item in binding.sources
                   if item.source_id == source_id), None)
    if source is None:
        raise WebError(f"未找到来源绑定：{source_id}")
    root = resolve_source_root(source, workspace.root).resolve()
    path = (root / notes).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        raise WebError("讲义路径越出只读源根。") from None
    if not path.is_file():
        raise WebError(f"讲义文件不存在：{notes}")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        media = _resolve_lecture_media(workspace, binding, entry, root, path,
                                       text)
    except Exception:  # noqa: BLE001 - 媒体解析失败不影响讲义阅读
        media = None
    sections = extract_markdown_sections(text)
    transcript_path, transcript_bytes, _ = _resolve_lecture_transcript(
        workspace, binding, entry)
    bricks = _load_lecture_bricks(
        workspace, binding.course_slug, str(entry.get("session_id") or stem))
    payload = {
        "ok": True,
        "course": binding.course_slug,
        "stem": str(stem),
        "title": entry.get("title") or stem,
        "date": entry.get("lecture_date") or "",
        "markdown": text[:200_000],
        "source": source_id,
        "media": media,
        "sections": sections,
        "has_transcript": bool(transcript_path is not None),
        "transcript_bytes": int(transcript_bytes),
        "bricks": bricks,
        "duration_sec": (media or {}).get("duration_sec")
        or parse_timestamp(entry.get("duration_sec")),
        "media_path": str(entry.get("media_path")
                          or (media or {}).get("media_path") or ""),
        "start_sec": (media or {}).get("start_sec")
        or parse_timestamp(entry.get("media_start_sec")),
        "end_sec": (media or {}).get("end_sec")
        or parse_timestamp(entry.get("media_end_sec")),
    }
    return payload


def lecture_transcript_view(workspace: Workspace, slug: str, stem: str
                            ) -> tuple[int, dict[str, Any]]:
    """懒加载单讲 transcript.md（严格限制路径不越界到授权课程之外）。"""
    clean_stem = str(stem or "").strip()
    if not str(slug or "").strip() or not clean_stem:
        raise WebError("缺少 course 或 stem 参数。")
    if not _safe_lecture_stem(clean_stem):
        return 403, {
            "ok": False,
            "has_transcript": False,
            "transcript_bytes": 0,
            "markdown": "",
            "error": "原文稿路径越界。",
        }
    try:
        binding = workspace.binding(slug)
    except (ContractError, ValueError):
        return 404, {
            "ok": False,
            "has_transcript": False,
            "transcript_bytes": 0,
            "markdown": "",
            "error": f"未找到课程：{slug}",
        }
    sessions = _sessions_raw(workspace, binding.course_slug)
    entry = next((item for item in sessions.get("sessions") or []
                  if isinstance(item, dict)
                  and item.get("session_id") == clean_stem), None)
    if entry is None:
        return 404, {
            "ok": False,
            "has_transcript": False,
            "transcript_bytes": 0,
            "markdown": "",
            "error": f"未找到讲次：{clean_stem}",
        }
    transcript_path, transcript_bytes, traversal = _resolve_lecture_transcript(
        workspace, binding, entry)
    if traversal and transcript_path is None:
        return 403, {
            "ok": False,
            "has_transcript": False,
            "transcript_bytes": 0,
            "markdown": "",
            "error": "原文稿路径越出授权课程目录。",
        }
    if transcript_path is None:
        return 404, {
            "ok": False,
            "has_transcript": False,
            "transcript_bytes": 0,
            "markdown": "",
            "error": "该讲次暂无原文稿。",
        }
    text = transcript_path.read_text(encoding="utf-8-sig", errors="replace")
    return 200, {
        "ok": True,
        "course": binding.course_slug,
        "stem": clean_stem,
        "has_transcript": True,
        "transcript_bytes": int(transcript_bytes),
        "markdown": text[:400_000],
    }
