# -*- coding: utf-8 -*-
"""晨间复习简报：冲刺砖块 + 临近 DDL + 最新监控事件 + 可选天气钩子。"""
from __future__ import annotations

import html as html_lib
import json
import re
import shlex
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

from ..bricks import daily_sprint
from ..common import course_archive
from ..common import exams as exam_catalog
from ..common.atomic import atomic_write_text
from ..common.subprocess_utils import silent_subprocess_kwargs
from ..common.textio import decode_bytes, utf8_child_env
from ..common.workspace import Workspace
from ..contracts.models import ContractError, load_watch_events
from .ddl import bucketize

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


class PlannerError(RuntimeError):
    pass


def _weather(workspace: Workspace,
             runner: Callable[[list[str]], str] | None = None) -> dict[str, Any]:
    config = workspace.workspace.get("brief")
    config = config if isinstance(config, dict) else {}
    command = config.get("weather_command")
    if isinstance(command, str):
        command = shlex.split(command)
    if not command:
        return {"status": "disabled", "text": ""}
    try:
        if runner is not None:
            text = runner(command)
        else:
            completed = subprocess.run(
                [str(item) for item in command], capture_output=True,
                timeout=20, env=utf8_child_env(),
                **silent_subprocess_kwargs())
            if completed.returncode != 0:
                raise RuntimeError(f"返回码 {completed.returncode}")
            text = decode_bytes(completed.stdout)
        return {"status": "ok", "text": str(text or "").strip()[:2000]}
    except Exception as exc:  # noqa: BLE001 - 天气是可选增强
        return {"status": "error", "text": "",
                "error": f"{type(exc).__name__}: {exc}"[:200]}


def _coerce_workspace(workspace: Any) -> Workspace:
    """兼容 Workspace 对象与 data_dir 路径（含 None 默认解析）。"""
    if isinstance(workspace, Workspace):
        return workspace
    if workspace is not None and hasattr(workspace, "root") \
            and hasattr(workspace, "courses"):
        return workspace
    return Workspace.open(workspace)


def _course_sprints(workspace: Workspace, now: datetime,
                    states: Mapping[str, dict[str, Any]] | None = None
                    ) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    resolved = states if states is not None else \
        course_archive.resolve_course_states(workspace, now=now)
    for binding in workspace.courses:
        info = resolved.get(binding.course_slug) or {}
        if info.get("archived"):
            continue
        course_dir = workspace.course_dir(binding.course_slug)
        row: dict[str, Any] = {
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "selected": 0,
            "top": [],
            "counts": {"red": 0, "yellow": 0, "green": 0, "unrated": 0},
            "built": False,
        }
        sprint = daily_sprint(course_dir, limit=3, now=now)
        if sprint.get("total_bricks"):
            row.update({
                "selected": len(sprint.get("items") or []),
                "top": [item.get("title") or item.get("brick_id")
                        for item in sprint.get("items") or []],
                "counts": sprint.get("mastery_counts") or row["counts"],
                "built": True,
            })
        rows.append(row)
    return rows


def _recent_events(workspace: Workspace, limit: int = 5) -> list[dict[str, Any]]:
    path = workspace.root / "watch_events.json"
    if not path.is_file():
        return []
    try:
        events = load_watch_events(path)
    except ContractError:
        return []
    active = [event for event in events
              if event.status not in ("ignored", "dropped")]
    active.sort(key=lambda event: (event.detected_at or "",
                                   event.event_id), reverse=True)
    return [event.to_dict() for event in active[:limit]]


def _all_bindings(workspace: Any) -> list[Any]:
    try:
        return list(workspace.courses_for(workspace.semester_id,
                                          include_archived=True))
    except Exception:  # noqa: BLE001 - 简化对象回退到现有绑定
        return list(getattr(workspace, "all_courses", None)
                    or getattr(workspace, "courses", []))


def _archive_filter(workspace: Any,
                    states: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    """归档过滤信息：列出被软归档隐藏的课程（手动 / 考完 / 自动过期）。"""
    hidden: list[dict[str, Any]] = []
    for binding in _all_bindings(workspace):
        info = states.get(binding.course_slug) or {}
        if not info.get("archived"):
            continue
        state = str(info.get("state") or "archived")
        hidden.append({
            "slug": binding.course_slug,
            "name": binding.display_name or binding.course_slug,
            "state": state,
            "archive_state": state,
            "archive_reason": str(info.get("archive_reason") or ""),
            "auto_archived": bool(info.get("auto_archived")),
            "review_active": bool(info.get("review_active")),
            "evergreen": bool(info.get("evergreen")),
            "exam_end_at": str(info.get("exam_end_at") or ""),
            "archived_at": str(info.get("archived_at") or ""),
            "archived_by": str(info.get("archived_by") or ""),
        })
    hidden.sort(key=lambda row: str(row.get("slug") or ""))
    slugs = [str(row.get("slug") or "") for row in hidden]
    return {
        "hidden_courses": hidden,
        "archived_courses": [dict(row) for row in hidden],
        "hidden_slugs": slugs,
        "excluded_slugs": list(slugs),
        "hidden_count": len(hidden),
    }


def _pending_confirm_count(workspace: Any) -> int:
    """待核验收件箱计数（只读容错，损坏文件按 0 处理）。"""
    path = Path(workspace.root) / "ddls.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return 0
    rows = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        return 0
    return sum(1 for row in rows if isinstance(row, dict)
               and str(row.get("status") or "").strip().lower()
               == "pending_confirm")


def _active_exams(workspace: Any, now: datetime) -> list[dict[str, Any]]:
    """活跃考试清单：倒计时 / 时间 / 地点，归档与 pending_confirm 已排除。"""
    try:
        rows = exam_catalog.collect_exam_catalog(workspace, now=now)
    except Exception:  # noqa: BLE001 - 考试目录只读容错
        return []
    exams: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict) or row.get("archived"):
            continue
        item = dict(row)
        days_left = item.get("days_left")
        item["countdown_days"] = days_left
        if isinstance(days_left, int) and not isinstance(days_left, bool):
            if days_left > 0:
                item["countdown_text"] = f"还有 {days_left} 天"
            elif days_left == 0:
                item["countdown_text"] = "今天"
            else:
                item["countdown_text"] = f"已过 {-days_left} 天"
        else:
            item["countdown_text"] = ""
        item.setdefault("time", str(item.get("time_text") or ""))
        exams.append(item)
    return exams


def build_brief_data(workspace: Any = None, *, now: datetime | None = None
                     ) -> dict[str, Any]:
    """结构化早报数据（只读、不写盘、不联网、不调用天气子进程）。

    返回活跃考试、DDL 分桶、活跃课程冲刺砖块、最近监控事件、归档过滤信息
    与待确认收件箱计数；``build_brief`` 的 Markdown/HTML 渲染直接消费本结果。
    """
    ws = _coerce_workspace(workspace)
    moment = now or datetime.now()
    states = course_archive.resolve_course_states(ws, now=moment)
    sprints = _course_sprints(ws, moment, states=states)
    try:
        buckets = bucketize(ws.root / "ddls.json", moment)
    except (ContractError, OSError, ValueError):
        buckets = {"overdue": [], "within_24h": [], "within_7d": [],
                   "later": []}
    events = _recent_events(ws)
    exams = _active_exams(ws, moment)
    archive = _archive_filter(ws, states)
    pending_confirm_count = _pending_confirm_count(ws)
    generated_at = moment.astimezone().isoformat(timespec="seconds")
    date_text = moment.date().isoformat()
    weekday = WEEKDAYS[moment.weekday()]
    counts = {
        "exams": len(exams),
        "courses": len(sprints),
        "overdue": len(buckets.get("overdue") or []),
        "within_24h": len(buckets.get("within_24h") or []),
        "within_7d": len(buckets.get("within_7d") or []),
        "later": len(buckets.get("later") or []),
        "events": len(events),
        "pending_confirm": pending_confirm_count,
    }
    return {
        "ok": True,
        "task": "planner-brief-data",
        "generated_at": generated_at,
        "date": date_text,
        "weekday": weekday,
        "exams": exams,
        "active_exams": exams,
        "buckets": buckets,
        "ddl_buckets": buckets,
        "sprints": sprints,
        "course_sprints": sprints,
        "events": events,
        "recent_events": events,
        "archive": archive,
        "archive_info": archive,
        "archived_courses": archive["hidden_courses"],
        "pending_confirm_count": pending_confirm_count,
        "counts": counts,
    }


def _render_markdown(date_text: str, weekday: str,
                     data: Mapping[str, Any],
                     weather: Mapping[str, Any],
                     generated_at: str) -> str:
    sprints: list[dict[str, Any]] = list(data.get("sprints") or [])
    buckets: Mapping[str, list[dict[str, Any]]] = data.get("buckets") or {}
    events: list[dict[str, Any]] = list(data.get("events") or [])
    lines = [f"# 晨间复习简报 · {date_text} {weekday}", ""]
    lines += ["## 今日冲刺", ""]
    if not sprints:
        lines += ["（当前没有活跃的备考科目；已考完科目可在工作台「已结课 / 归档」视图查看。）", ""]
    lines += ["| 课程 | 冲刺块 | 红 | 黄 | 绿 | 未评 |",
              "| --- | --- | --- | --- | --- | --- |"]
    for row in sprints:
        counts = row["counts"]
        name = str(row["name"]).replace("|", "\\|")
        lines.append(
            f"| {name} | {row['selected']} | {counts.get('red', 0)} | "
            f"{counts.get('yellow', 0)} | {counts.get('green', 0)} | "
            f"{counts.get('unrated', 0)} |")
    lines.append("")
    for row in sprints:
        if row["top"]:
            lines.append(f"- {row['name']}：优先复习 " + "、".join(row["top"]))
        elif not row["built"]:
            lines.append(f"- {row['name']}：还没有知识砖")
    lines.append("")

    lines += ["## 临近 DDL", ""]
    sections = (
        ("overdue", "已逾期"),
        ("within_24h", "24 小时内"),
        ("within_7d", "7 天内"),
    )
    for key, label in sections:
        items = buckets.get(key) or []
        lines.append(f"### {label}（{len(items)}）")
        if not items:
            lines.append("- 无")
        for item in items:
            course = item.get("course") or ""
            suffix = f"（{course}）" if course else ""
            if str(item.get("kind") or "").strip().lower() == "event":
                start = str(item.get("start_at") or "").strip()
                when = (f"{start} ~ {item.get('due')}" if start
                        else str(item.get("due") or ""))
                label = "时间"
            else:
                when = str(item.get("due") or "")
                label = "截止"
            lines.append(f"- #{item.get('id')} {item.get('title')} · "
                         f"{label} {when}{suffix}")
        lines.append("")

    lines += ["## 最新通知", ""]
    if not events:
        lines.append("- 暂无监控事件")
    for event in events:
        title = event.get("title") or event.get("event_id")
        url = event.get("url") or ""
        due = event.get("due") or ""
        tail = f"（截止 {due}）" if due else ""
        if url:
            lines.append(f"- [{title}]({url}){tail}")
        else:
            lines.append(f"- {title}{tail}")
    lines.append("")

    if weather.get("text"):
        lines += ["## 天气", "", str(weather["text"]), ""]
    elif weather.get("status") == "error":
        lines += ["## 天气", "", f"（天气钩子失败：{weather.get('error')}）", ""]

    lines += [f"> 生成时间：{generated_at}", ""]
    return "\n".join(lines).rstrip() + "\n"


def markdown_to_text(markdown: str) -> str:
    lines: list[str] = []
    for raw in str(markdown or "").splitlines():
        line = raw.strip()
        if not line:
            lines.append("")
            continue
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if cells and all(set(cell) <= set("-: ") and "-" in cell
                             for cell in cells):
                continue
            lines.append("：".join(cell for cell in cells if cell))
            continue
        line = re.sub(r"^#+\s*", "", line)
        line = LINK_RE.sub(lambda match: f"{match.group(1)}（{match.group(2)}）",
                           line)
        line = line.replace("**", "").replace("`", "")
        lines.append(line)
    return "\n".join(lines).strip() + "\n"


def render_html(markdown: str) -> tuple[str, bool]:
    """优先使用可选的 markdown 依赖；缺失时降级为转义 <pre>。"""
    degraded = False
    try:
        import markdown as markdown_lib  # type: ignore
        body = markdown_lib.markdown(markdown, extensions=["tables"])
    except Exception:  # noqa: BLE001 - 可选依赖缺失或渲染失败
        degraded = True
        body = "<pre>" + html_lib.escape(markdown) + "</pre>"
    document = (
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
        "<title>晨间复习简报</title>\n"
        "<style>body{font:14px/1.6 -apple-system,'Segoe UI',sans-serif;"
        "max-width:860px;margin:24px auto;padding:0 16px;color:#1f2937}"
        "table{border-collapse:collapse}td,th{border:1px solid #d1d5db;"
        "padding:4px 10px}blockquote{color:#6b7280}</style>\n"
        "</head>\n<body>\n" + body + "\n</body>\n</html>\n")
    return document, degraded


def build_brief(data_dir: str | Path | None = None, *, date: str | None = None,
                now: datetime | None = None,
                weather_runner: Callable[[list[str]], str] | None = None
                ) -> dict[str, Any]:
    workspace = Workspace.open(data_dir)
    now = now or datetime.now()
    date_text = str(date or now.date().isoformat()).strip()
    try:
        day = datetime.strptime(date_text, "%Y-%m-%d")
    except ValueError:
        raise PlannerError(f"日期格式应为 YYYY-MM-DD：{date_text!r}") from None
    weekday = WEEKDAYS[day.weekday()]
    generated_at = now.astimezone().isoformat(timespec="seconds")

    data = build_brief_data(workspace, now=now)
    sprints = data.get("sprints") or []
    buckets = data.get("buckets") or {}
    events = data.get("events") or []
    weather = _weather(workspace, weather_runner)
    markdown = _render_markdown(date_text, weekday, data, weather,
                                generated_at)
    plain = markdown_to_text(markdown)
    html, degraded = render_html(markdown)

    out_dir = workspace.root / "briefs"
    out_dir.mkdir(parents=True, exist_ok=True)
    base = f"morning_brief_{date_text}"
    paths = {
        "markdown": str(out_dir / f"{base}.md"),
        "text": str(out_dir / f"{base}.txt"),
        "html": str(out_dir / f"{base}.html"),
    }
    atomic_write_text(paths["markdown"], markdown)
    atomic_write_text(paths["text"], plain)
    atomic_write_text(paths["html"], html)
    return {
        "ok": True,
        "task": "planner-brief",
        "date": date_text,
        "weekday": weekday,
        "paths": paths,
        "counts": {
            "courses": len(sprints),
            "overdue": len(buckets.get("overdue") or []),
            "within_24h": len(buckets.get("within_24h") or []),
            "within_7d": len(buckets.get("within_7d") or []),
            "events": len(events),
        },
        "weather": weather.get("status"),
        "html_degraded": degraded,
    }
