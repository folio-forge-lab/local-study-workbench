# -*- coding: utf-8 -*-
"""RFC 5545 日历生成与同步（外部路径 / GitHub Gist，凭证仅读环境变量）。"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from ..common.atomic import atomic_write_bytes, atomic_write_json, atomic_write_text
from ..common import course_archive
from ..common.workspace import Workspace
from .ddl import PlannerError, load_items, parse_due, parse_start

UID_SUFFIX = "folioforge.local"
PRODID = "-//FolioForge//local-study-workbench//CN"
DEFAULT_GIST_API = "https://api.github.com/gists"
GIST_TOKEN_ENVS = ("STUDY_WORKBENCH_GIST_TOKEN", "GITHUB_TOKEN")

Poster = Callable[[str, dict, dict, int], tuple[int, str]]


def escape_text(value: str) -> str:
    """RFC 5545 TEXT 值转义。"""
    return (str(value or "").replace("\\", "\\\\")
            .replace(";", "\\;")
            .replace(",", "\\,")
            .replace("\r\n", "\\n")
            .replace("\n", "\\n"))


def fold_line(line: str, limit: int = 75) -> list[str]:
    """按字节折行，续行以单个空格开头；不会截断多字节字符。"""
    physical: list[str] = []
    current = ""
    used = 0
    for char in line:
        size = len(char.encode("utf-8"))
        if used + size > limit:
            physical.append(current)
            current = " " + char
            used = 1 + size
        else:
            current += char
            used += size
    physical.append(current)
    return physical


def _emit(key: str, value: str) -> list[str]:
    return fold_line(f"{key}:{value}")


def _utc_stamp(now: datetime) -> str:
    aware = now.astimezone(timezone.utc)
    return aware.strftime("%Y%m%dT%H%M%SZ")


def _ddl_event(item, stamp: str, warnings: list[str]) -> list[str]:
    try:
        due = parse_due(item.due)
    except PlannerError as exc:
        warnings.append(f"DDL #{item.id} 跳过：{exc}")
        return []
    start_raw = str(getattr(item, "start_at", "") or "").strip()
    start_dt = None
    if start_raw:
        try:
            start_dt = parse_start(start_raw)
        except PlannerError as exc:
            warnings.append(f"DDL #{item.id} 的开始时间已忽略：{exc}")
    lines = ["BEGIN:VEVENT"]
    lines += _emit("UID", f"ddl-{item.id}@{UID_SUFFIX}")
    lines += _emit("DTSTAMP", stamp)
    due_has_time = ":" in str(item.due).strip()
    if start_dt is not None:
        span_has_time = due_has_time or ":" in start_raw
        if span_has_time:
            end_dt = due if due > start_dt else start_dt + timedelta(minutes=30)
            lines += _emit("DTSTART", start_dt.strftime("%Y%m%dT%H%M%S"))
            lines += _emit("DTEND", end_dt.strftime("%Y%m%dT%H%M%S"))
        else:
            end_day = max(due.date(), start_dt.date()) + timedelta(days=1)
            lines += _emit("DTSTART;VALUE=DATE", start_dt.strftime("%Y%m%d"))
            lines += _emit("DTEND;VALUE=DATE", end_day.strftime("%Y%m%d"))
    elif due_has_time:
        lines += _emit("DTSTART", due.strftime("%Y%m%dT%H%M%S"))
        lines += _emit("DTEND", (due + timedelta(minutes=30)).strftime(
            "%Y%m%dT%H%M%S"))
    else:
        lines += _emit("DTSTART;VALUE=DATE", due.strftime("%Y%m%d"))
        lines += _emit("DTEND;VALUE=DATE",
                       (due + timedelta(days=1)).strftime("%Y%m%d"))
    lines += _emit("SUMMARY", escape_text(item.title))
    description = "；".join(part for part in (
        f"课程：{item.course}" if item.course else "",
        f"链接：{item.link}" if item.link else "",
        item.note) if part)
    if description:
        lines += _emit("DESCRIPTION", escape_text(description))
    lines.append("END:VEVENT")
    return lines


def _exam_events(workspace: Workspace, stamp: str,
                 warnings: list[str]) -> list[str]:
    lines: list[str] = []
    for binding in workspace.courses:
        meta_path = workspace.paths(binding.course_slug)["course_meta"]
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        exam = meta.get("exam") if isinstance(meta.get("exam"), dict) else {}
        raw_date = str(exam.get("date") or "").strip()
        if not raw_date:
            continue
        try:
            day = datetime.strptime(raw_date[:10], "%Y-%m-%d")
        except ValueError:
            warnings.append(f"{binding.course_slug}：考试日期非法（{raw_date}）")
            continue
        name = str(meta.get("display_name") or binding.display_name
                   or binding.course_slug)
        kind = str(exam.get("kind") or "final")
        lines.append("BEGIN:VEVENT")
        lines += _emit("UID", f"exam-{binding.course_slug}@{UID_SUFFIX}")
        lines += _emit("DTSTAMP", stamp)
        lines += _emit("DTSTART;VALUE=DATE", day.strftime("%Y%m%d"))
        lines += _emit("DTEND;VALUE=DATE",
                       (day + timedelta(days=1)).strftime("%Y%m%d"))
        lines += _emit("SUMMARY", escape_text(f"{name} · 考试"))
        lines += _emit("DESCRIPTION", escape_text(f"类型：{kind}"))
        lines.append("END:VEVENT")
    return lines


def _default_poster(url: str, payload: dict, headers: dict,
                    timeout: int) -> tuple[int, str]:
    request = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"User-Agent": "FolioForge-ICS/1.0",
                 "Content-Type": "application/json", **headers},
        method="PATCH")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(2000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = exc.read(2000).decode("utf-8", "replace") if exc.fp else ""
        return exc.code, body


def _sync_state_path(workspace: Workspace) -> Path:
    return workspace.root / "state" / "calendar_sync.json"


def _content_fingerprint(content: str) -> str:
    """内容指纹：剔除 DTSTAMP（生成时间）后计算，避免每次重建都误判为变更。"""
    stable = "\n".join(line for line in content.splitlines()
                       if not line.startswith("DTSTAMP:"))
    return hashlib.sha256(stable.encode("utf-8")).hexdigest()


def _sync_gist(workspace: Workspace, content: str, config: dict,
               *, force: bool, poster: Poster | None) -> dict[str, Any]:
    gist = config.get("gist") if isinstance(config.get("gist"), dict) else {}
    if not gist.get("enabled"):
        return {"status": "disabled"}
    gist_id = str(gist.get("gist_id") or "").strip()
    if not gist_id:
        return {"status": "missing_gist_id"}
    token = ""
    for env_name in GIST_TOKEN_ENVS:
        token = os.environ.get(env_name, "").strip()
        if token:
            break
    if not token:
        return {"status": "missing_token",
                "note": "请设置 STUDY_WORKBENCH_GIST_TOKEN（或 GITHUB_TOKEN）。"}
    fingerprint = _content_fingerprint(content)
    state_path = _sync_state_path(workspace)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        state = {}
    if not force and state.get("gist_id") == gist_id \
            and state.get("sha256") == fingerprint:
        return {"status": "unchanged"}
    filename = str(gist.get("filename") or "study_calendar.ics")
    api_url = str(gist.get("api_url") or DEFAULT_GIST_API).rstrip("/")
    url = f"{api_url}/{gist_id}"
    payload = {"files": {filename: {"content": content}}}
    headers = {"Authorization": f"Bearer {token}",
               "Accept": "application/vnd.github+json"}
    try:
        status, _body = (poster or _default_poster)(url, payload, headers, 15)
    except Exception as exc:  # noqa: BLE001 - 同步失败不阻断本地日历
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:200]}
    if not 200 <= int(status) < 300:
        return {"status": "error", "http_status": int(status)}
    atomic_write_json(state_path, {
        "schema_version": "1.0",
        "gist_id": gist_id,
        "sha256": fingerprint,
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    })
    return {"status": "ok", "http_status": int(status)}


def build_calendar(workspace: Workspace, *, now: datetime | None = None,
                   out_path: str | Path | None = None, sync: bool = True,
                   force_sync: bool = False,
                   poster: Poster | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    config = workspace.workspace.get("calendar")
    config = config if isinstance(config, dict) else {}
    warnings: list[str] = []
    stamp = _utc_stamp(now)

    if out_path is not None:
        target = Path(out_path).expanduser()
    else:
        target = Path(str(config.get("out") or "calendar.ics")).expanduser()
    if not target.is_absolute():
        target = (workspace.root / target).resolve()

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    lines += _emit("X-WR-CALNAME", "FolioForge 日历")
    lines += ["X-PUBLISHED-TTL:PT1H", "REFRESH-INTERVAL;VALUE=DURATION:PT1H"]

    ddl_count = 0
    ddls_path = workspace.root / "ddls.json"
    if ddls_path.is_file():
        archive_now = (now.astimezone().replace(tzinfo=None)
                       if now.tzinfo is not None else now)
        states, archive_ws = course_archive.states_for_ddls_path(
            ddls_path, archive_now)
        for item in load_items(ddls_path):
            if item.status != "pending":
                continue
            if str(getattr(item, "kind", "") or "").strip().lower() == "notice":
                continue
            info = course_archive.state_for_course_ref(
                getattr(item, "course", ""), states, archive_ws)
            if info and (info.get("archived") or info.get("review_active")):
                continue
            events = _ddl_event(item, stamp, warnings)
            if events:
                lines.extend(events)
                ddl_count += 1
    exam_lines = _exam_events(workspace, stamp, warnings)
    exam_count = exam_lines.count("BEGIN:VEVENT")
    lines.extend(exam_lines)
    lines.append("END:VCALENDAR")
    content = "\r\n".join(lines) + "\r\n"

    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, content)

    sync_result: dict[str, Any] = {"external": None, "gist": {"status": "skipped"}}
    if sync:
        sync_path = str(config.get("sync_path") or "").strip()
        if sync_path:
            external = Path(sync_path).expanduser()
            if not external.is_absolute():
                external = (workspace.root / external).resolve()
            if external.suffix.lower() == ".ics":
                external_file = external
            else:
                external_file = external / target.name
            external_file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(external_file, content.encode("utf-8"))
            sync_result["external"] = str(external_file)
        sync_result["gist"] = _sync_gist(
            workspace, content, config, force=force_sync, poster=poster)

    return {
        "ok": True,
        "task": "planner-ics",
        "generated_at": now.astimezone().isoformat(timespec="seconds"),
        "ics_path": str(target),
        "counts": {"ddl_events": ddl_count, "exam_events": exam_count},
        "sync": sync_result,
        "warnings": warnings,
    }
