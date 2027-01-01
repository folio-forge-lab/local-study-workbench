# -*- coding: utf-8 -*-
"""考完软归档（Soft Archive）：课程/考试的活跃判定、自动过期兜底与手动切换。

语义约定：
* ``completed`` / ``archived`` 是归档语义，与 ``ddl_delete`` 使用的 ``deleted`` 严格区分；
* ``pending_confirm`` 为上游抽取的待核验条目：不参与提醒/日历/课程归档判定；
  ``ignored`` 与 ``dropped`` 同属终态语义；
* 历史数据缺少新字段时默认 ``active``（向后兼容，读时推导，不自动改写数据）；
* 自动兜底：考试结束时间（``due``，无 ``due`` 时退化到 ``start_at`` / 考试日期）
  已过去超过 ``AUTO_ARCHIVE_GRACE_HOURS`` 小时 → 视为已考完，退出活跃队列；
* 手动重新激活：``review_active=True`` 显式标记，优先级最高，不会被自动兜底再次拦截；
* ``evergreen=True`` 常青参考标签，仅影响归档视图排序与展示，不改变活跃判定。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

AUTO_ARCHIVE_GRACE_HOURS = 2
AUTO_ARCHIVE_GRACE = timedelta(hours=AUTO_ARCHIVE_GRACE_HOURS)
EXAM_TEXT_MARKERS = ("考试", "期末", "期中", "补考", "缓考", "机试", "机考", "笔试", "考核")
ARCHIVE_STATUSES = ("completed", "archived")
_ARCHIVED_STATES = {"archived", "completed", "expired"}
_HIDDEN_DDL_STATUSES = {"dropped", "cancelled", "canceled", "deleted", "ignored"}
# 待核验条目不参与课程归档判定/镜像（确认后转 pending 才生效）。
_UNVERIFIED_DDL_STATUSES = {"pending_confirm"}
_TIME_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2})[:：](\d{2})\s*[-–—~至]\s*(\d{1,2})[:：](\d{2})(?!\d)")

# 稳定公开接口（只读查询 + 手动切换/镜像）；下划线帮手不对外承诺兼容。
__all__ = [
    "AUTO_ARCHIVE_GRACE_HOURS",
    "ARCHIVE_STATUSES",
    "normalize_course_key",
    "parse_local_dt",
    "is_exam_ddl",
    "exam_end_moment",
    "exam_time_passed",
    "course_aliases",
    "resolve_modes_all",
    "resolve_course_states",
    "course_state_map_with_aliases",
    "state_for_course_ref",
    "ddl_archive_info",
    "item_hidden_by_archive",
    "reminder_hidden",
    "states_for_ddls_path",
    "exam_item_effectively_archived",
    "exam_ddl_effectively_archived",
    "set_course_archive",
    "sync_course_after_ddl_update",
    "sync_course_after_ddl_undo",
]


def normalize_course_key(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    return re.sub(r"[\s\-_/·.,，。:：()\[\]（）]+", "", text)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "是")
    return False


def _flag(obj: Any, *names: str) -> bool:
    if isinstance(obj, dict):
        return any(_as_bool(obj.get(name)) for name in names)
    return any(_as_bool(getattr(obj, name, False)) for name in names)


def _text(obj: Any, name: str, default: str = "") -> str:
    if isinstance(obj, dict):
        value = obj.get(name)
    else:
        value = getattr(obj, name, default)
    return str(value if value is not None else default).strip()


def parse_local_dt(value: Any, *, end_of_day: bool = False) -> datetime | None:
    """解析本地时间字符串为 naive datetime；纯日期按 end_of_day 取 23:59。"""
    if isinstance(value, datetime):
        moment = value
        if moment.tzinfo is not None:
            moment = moment.astimezone().replace(tzinfo=None)
        return moment
    raw = str(value or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    try:
        day = datetime.strptime(raw[:10], "%Y-%m-%d")
    except ValueError:
        pass
    else:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            return day.replace(hour=23, minute=59) if end_of_day else day
        if len(raw) >= 16 and raw[10] in (" ", "T"):
            try:
                return datetime.strptime(raw[:16], "%Y-%m-%d %H:%M")
            except ValueError:
                pass
        return day.replace(hour=23, minute=59) if end_of_day else day
    try:
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment


def is_exam_ddl(item: Any) -> bool:
    """判断 DDL 是否为考试事件（kind=event/exam 且标题/备注/来源带考试语义）。"""
    if not isinstance(item, dict):
        return False
    kind = str(item.get("kind") or "").strip().lower()
    if kind not in ("event", "exam"):
        return False
    text = " ".join(str(item.get(key) or "") for key in (
        "title", "note", "summary", "source_label", "category"))
    if any(marker in text for marker in EXAM_TEXT_MARKERS):
        return True
    return "exam" in text.casefold()


def exam_end_moment(item: Any, *, end_of_day: bool = True) -> datetime | None:
    """考试结束时刻：due 优先，无 due 时退化到 start_at（再退到日期）。"""
    if not isinstance(item, dict):
        return None
    due = parse_local_dt(item.get("due"), end_of_day=end_of_day)
    if due is not None:
        return due
    return parse_local_dt(item.get("start_at"), end_of_day=end_of_day)


def exam_time_passed(item: Any, now: datetime | None = None,
                     grace_hours: float = AUTO_ARCHIVE_GRACE_HOURS
                     ) -> bool:
    """考试结束时间是否已过去超过宽限期（纯时间判定，不受 review_active 影响）。"""
    moment = now or datetime.now()
    end = exam_end_moment(item)
    if end is None:
        return False
    return moment > end + timedelta(hours=float(grace_hours))


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def _read_json_any(paths: list[Path], default: Any) -> Any:
    for path in paths:
        if path.is_file():
            data = _read_json(path, None)
            if data is not None:
                return data
    return default


def _raw_ddls(root: Path) -> list[dict[str, Any]]:
    payload = _read_json(root / "ddls.json", [])
    rows = payload.get("items") if isinstance(payload, dict) else payload
    return [row for row in rows or [] if isinstance(row, dict)]


def _course_meta(workspace: Any, binding: Any) -> dict[str, Any]:
    try:
        path = workspace.paths(binding.course_slug)["course_meta"]
    except Exception:  # noqa: BLE001 - 读取容错
        path = Path(workspace.root) / "courses" / binding.course_slug / "course_meta.json"
    meta = _read_json(Path(path), {})
    return meta if isinstance(meta, dict) else {}


def _sprint_exam(workspace: Any, binding: Any) -> dict[str, Any]:
    try:
        path = workspace.paths(binding.course_slug)["course_meta"]
    except Exception:  # noqa: BLE001
        path = Path(workspace.root) / "courses" / binding.course_slug / "course_meta.json"
    payload = _read_json(Path(path).parent / "sprint" / "sprint_summary.json", {})
    exam = payload.get("exam") if isinstance(payload, dict) else None
    return exam if isinstance(exam, dict) else {}


def _meta_exam_end(exam: dict[str, Any], *, end_of_day: bool = True) -> datetime | None:
    raw_date = str(exam.get("date") or "").strip()
    if not raw_date:
        return None
    day = parse_local_dt(raw_date[:10], end_of_day=end_of_day)
    if day is None:
        return None
    time_text = str(exam.get("time") or exam.get("time_text") or "").strip()
    match = _TIME_RANGE_RE.search(time_text)
    if match:
        try:
            hour, minute = int(match.group(3)), int(match.group(4))
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return day.replace(hour=hour, minute=minute)
        except (TypeError, ValueError):
            pass
    end_text = str(exam.get("end_time") or "").strip()
    if end_text and ":" in end_text:
        try:
            hour_text, minute_text = end_text.split(":", 1)
            hour, minute = int(hour_text), int(minute_text[:2])
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return day.replace(hour=hour, minute=minute)
        except (TypeError, ValueError):
            pass
    return day.replace(hour=23, minute=59) if end_of_day else day


def _binding_exam_end(workspace: Any, binding: Any, meta: dict[str, Any]
                      ) -> datetime | None:
    meta_exam = meta.get("exam") if isinstance(meta.get("exam"), dict) else {}
    binding_exam = getattr(binding, "exam", {}) if isinstance(
        getattr(binding, "exam", None), dict) else {}
    for exam in (meta_exam, binding_exam, _sprint_exam(workspace, binding)):
        if not isinstance(exam, dict) or not exam:
            continue
        moment = _meta_exam_end(exam)
        if moment is not None:
            return moment
    return None


def course_aliases(binding: Any, meta: dict[str, Any] | None = None) -> set[str]:
    meta = meta if isinstance(meta, dict) else {}
    keys = {
        normalize_course_key(getattr(binding, "course_slug", "")),
        normalize_course_key(getattr(binding, "display_name", "")),
        normalize_course_key(getattr(binding, "prefix", "")),
        normalize_course_key(meta.get("course_slug")),
        normalize_course_key(meta.get("display_name")),
        normalize_course_key(meta.get("prefix")),
    }
    return {key for key in keys if key}


def _latest_end(event_ends: list[datetime], meta_end: datetime | None
                ) -> datetime | None:
    if not event_ends:
        return meta_end
    latest_event = max(event_ends)
    if meta_end is not None and meta_end.date() > latest_event.date():
        return meta_end
    return latest_event


def _resolve_binding(binding: Any, meta: dict[str, Any], events: list[dict[str, Any]],
                     meta_end: datetime | None, now: datetime) -> dict[str, Any]:
    review_active = _flag(binding, "review_active", "force_active") or any(
        _flag(event, "review_active", "force_active") for event in events)
    evergreen = _flag(binding, "evergreen") or any(
        _flag(event, "evergreen") for event in events)
    binding_status = _text(binding, "archive_status").lower()
    explicit_archived = _flag(binding, "archived") or binding_status in ARCHIVE_STATUSES
    live_events = [event for event in events
                   if str(event.get("status") or "pending").strip().lower()
                   not in _HIDDEN_DDL_STATUSES]
    active_events = [event for event in live_events
                     if str(event.get("status") or "pending").strip().lower()
                     not in ARCHIVE_STATUSES]
    event_archived = bool(live_events) and not active_events and all(
        str(event.get("status") or "").strip().lower() in ARCHIVE_STATUSES
        for event in live_events)
    event_ends = [moment for moment in (
        exam_end_moment(event) for event in live_events) if moment is not None]
    end = _latest_end(event_ends, meta_end)

    archived = False
    state = "active"
    reason = ""
    auto = False
    if review_active:
        state, reason = "active", "reactivated"
    elif explicit_archived:
        state, archived = "archived", True
        reason = "manual"
        if binding_status == "completed":
            reason = "completed"
    elif event_archived:
        state, archived, reason = "archived", True, "exam_completed"
    elif end is not None and now > end + AUTO_ARCHIVE_GRACE:
        state, archived, reason, auto = "expired", True, "exam_passed", True
    parent_course = str(getattr(binding, "parent_course", None) or "").strip() or None
    return {
        "slug": getattr(binding, "course_slug", ""),
        "name": getattr(binding, "display_name", "") or getattr(binding, "course_slug", ""),
        "state": state,
        "archived": archived,
        "archive_state": state,
        "archive_reason": reason,
        "auto_archived": auto,
        "review_active": bool(review_active),
        "evergreen": bool(evergreen),
        "parent_course": parent_course,
        "inherited_from": "",
        "archive_status": binding_status or ("active" if not archived else state),
        "exam_end_at": end.isoformat(timespec="minutes") if end else "",
        "exam_end": end,
        "archived_at": _text(binding, "archived_at"),
        "archived_by": _text(binding, "archived_by"),
        "event_ids": [int(event.get("id") or 0) for event in events
                      if int(event.get("id") or 0) > 0],
    }


def resolve_modes_all(workspace: Any) -> dict[str, dict[str, Any]]:
    """解析当前学期全部课程（含已归档）的 review_mode，避免归档课程被误判为 none。"""
    from . import review_modes
    try:
        from .workspace import Workspace
        full = Workspace.open(
            workspace.root,
            semester=getattr(workspace, "semester_id", None) or None,
            include_archived=True)
        return review_modes.resolve_all(full)
    except Exception:  # noqa: BLE001 - 简化对象/读取失败回退原工作区
        return review_modes.resolve_all(workspace)


def resolve_course_states(workspace: Any, *, now: datetime | None = None,
                          ddls: list[dict[str, Any]] | None = None
                          ) -> dict[str, dict[str, Any]]:
    """返回当前学期全部课程（含已归档）的软归档解析结果，按 slug 索引。"""
    moment = now or datetime.now()
    rows = ddls if ddls is not None else _raw_ddls(Path(workspace.root))
    exam_rows = [row for row in rows
                 if is_exam_ddl(row)
                 and str(row.get("status") or "pending").strip().lower()
                 not in (_HIDDEN_DDL_STATUSES | _UNVERIFIED_DDL_STATUSES)]
    try:
        bindings = workspace.courses_for(workspace.semester_id, include_archived=True)
    except Exception:  # noqa: BLE001 - 兜底使用当前可见课程
        bindings = list(getattr(workspace, "courses", []) or [])
    states: dict[str, dict[str, Any]] = {}
    alias_to_slug: dict[str, str] = {}
    for binding in bindings:
        meta = _course_meta(workspace, binding)
        keys = course_aliases(binding, meta)
        matched = [row for row in exam_rows
                   if normalize_course_key(row.get("course")) in keys]
        meta_end = _binding_exam_end(workspace, binding, meta)
        states[binding.course_slug] = _resolve_binding(
            binding, meta, matched, meta_end, moment)
        for key in keys:
            alias_to_slug.setdefault(key, binding.course_slug)
        alias_to_slug.setdefault(
            normalize_course_key(binding.course_slug), binding.course_slug)

    memo: dict[str, dict[str, Any]] = {}

    def _with_inheritance(slug: str, visiting: set[str]) -> dict[str, Any]:
        if slug in memo:
            return memo[slug]
        info = dict(states.get(slug) or {})
        # 优先级 1/2：附属课自身显式 review_active 或自身手动/考试完成归档，
        # 不受主课状态覆盖。自身自动过期仍允许在父课归档时标记 inherited_from 便于排查。
        if info.get("review_active") or (
                info.get("archived")
                and str(info.get("archive_reason") or "") in (
                    "manual", "completed", "exam_completed")):
            memo[slug] = info
            return info
        parent_key = normalize_course_key(info.get("parent_course"))
        if parent_key:
            parent_slug = alias_to_slug.get(parent_key)
            if parent_slug and parent_slug != slug and parent_slug not in visiting:
                parent_info = _with_inheritance(parent_slug, visiting | {slug})
                if parent_info.get("archived") and str(
                        parent_info.get("state") or "") in ("archived", "expired"):
                    info.update({
                        "state": "archived",
                        "archive_state": "archived",
                        "archived": True,
                        "archive_reason": "inherited",
                        "auto_archived": bool(parent_info.get("auto_archived")),
                        "inherited_from": parent_slug,
                        "inherited_parent_state": str(parent_info.get("state") or ""),
                    })
        memo[slug] = info
        return info

    return {slug: _with_inheritance(slug, set()) for slug in states}


def course_state_map_with_aliases(states: dict[str, dict[str, Any]],
                                  workspace: Any | None = None
                                  ) -> dict[str, dict[str, Any]]:
    """把 slug / 显示名 / 前缀别名都映射到同一课程状态。"""
    mapping: dict[str, dict[str, Any]] = {}
    for slug, info in states.items():
        mapping[slug] = info
        mapping[normalize_course_key(slug)] = info
        for key in (info.get("name"),):
            norm = normalize_course_key(key)
            if norm:
                mapping[norm] = info
    if workspace is not None:
        try:
            bindings = workspace.courses_for(workspace.semester_id,
                                             include_archived=True)
        except Exception:  # noqa: BLE001
            bindings = list(getattr(workspace, "courses", []) or [])
        for binding in bindings:
            info = states.get(binding.course_slug)
            if info is None:
                continue
            for alias in (binding.course_slug, binding.display_name,
                          getattr(binding, "prefix", "")):
                norm = normalize_course_key(alias)
                if norm:
                    mapping.setdefault(norm, info)
    return mapping


def state_for_course_ref(ref: Any, states: dict[str, dict[str, Any]],
                         workspace: Any | None = None) -> dict[str, Any] | None:
    key = normalize_course_key(ref)
    if not key:
        return None
    mapping = course_state_map_with_aliases(states, workspace)
    hit = mapping.get(key)
    if hit is not None:
        return hit
    for candidate, info in mapping.items():
        if candidate and (candidate in key or key in candidate):
            if min(len(candidate), len(key)) >= 2:
                return info
    return None


def ddl_archive_info(item: dict[str, Any], now: datetime | None = None, *,
                     course_review_active: bool = False,
                     grace_hours: float = AUTO_ARCHIVE_GRACE_HOURS) -> dict[str, Any]:
    """单条 DDL 的软归档状态视图（含状态/原因/终止时刻），供 API 与测试复用。"""
    moment = now or datetime.now()
    if not isinstance(item, dict):
        return {"state": "active", "archived": False, "reason": "",
                "auto_archived": False, "review_active": False,
                "end_at": ""}
    review_active = _flag(item, "review_active", "force_active") or bool(course_review_active)
    status = str(item.get("status") or "pending").strip().lower()
    end = exam_end_moment(item)
    if not is_exam_ddl(item):
        archived = status == "archived"
        return {"state": "archived" if archived else status,
                "archived": archived, "reason": "manual" if archived else "",
                "auto_archived": False, "review_active": review_active,
                "end_at": end.isoformat(timespec="minutes") if end else ""}
    if review_active:
        state, archived, reason, auto = "active", False, "reactivated", False
    elif status == "archived":
        state, archived, reason, auto = "archived", True, "manual", False
    elif status == "completed":
        state, archived, reason, auto = "archived", True, "completed", False
    elif end is not None and moment > end + timedelta(hours=float(grace_hours)):
        state, archived, reason, auto = "expired", True, "exam_passed", True
    else:
        state, archived, reason, auto = "active", False, "", False
    return {
        "state": state, "archived": archived, "reason": reason,
        "auto_archived": auto, "review_active": bool(review_active),
        "end_at": end.isoformat(timespec="minutes") if end else "",
    }


def item_hidden_by_archive(item: dict[str, Any], now: datetime | None = None,
                           states: dict[str, dict[str, Any]] | None = None,
                           workspace: Any | None = None) -> bool:
    """默认活跃列表隐藏判定：归档科目的任意 DDL + 已归档/过期考试。

    终态（deleted/dropped/ignored 等）由调用方按状态过滤；pending_confirm
    待核验条目始终保留给收件箱，不被归档/过期兜底隐藏。
    """
    if not isinstance(item, dict):
        return False
    moment = now or datetime.now()
    status = str(item.get("status") or "pending").strip().lower()
    if status in ("deleted", "dropped", "cancelled", "canceled", "ignored",
                  "pending_confirm"):
        return False
    if states:
        info = state_for_course_ref(item.get("course"), states, workspace)
        if info is not None and info.get("archived") and not info.get("review_active"):
            return True
    if is_exam_ddl(item):
        return exam_item_effectively_archived(item, moment, states, workspace)
    return False


def reminder_hidden(item: dict[str, Any], now: datetime | None = None,
                    states: dict[str, dict[str, Any]] | None = None,
                    workspace: Any | None = None) -> bool:
    """主动提醒/早报分桶隐藏判定：归档或已重新激活复习的科目 DDL 全部静默，
    考试结束超过 2 小时的考试条目也静默（即使 review_active 也不再当逾期作业提醒）。"""
    if not isinstance(item, dict):
        return False
    moment = now or datetime.now()
    status = str(item.get("status") or "pending").strip().lower()
    if status in ("deleted", "dropped", "cancelled", "canceled", "ignored"):
        return False
    if states:
        info = state_for_course_ref(item.get("course"), states, workspace)
        if info is not None and (info.get("archived") or info.get("review_active")):
            return True
    if is_exam_ddl(item) and exam_time_passed(item, moment):
        return True
    return False


def states_for_ddls_path(ddls_path: str | Path,
                         now: datetime | None = None
                         ) -> tuple[dict[str, dict[str, Any]], Any]:
    """从 ddls.json 路径反推工作区并解析课程归档状态；失败返回空表与 None。"""
    try:
        from .workspace import Workspace
        root = Path(ddls_path).resolve().parent
        workspace = Workspace.open(root, include_archived=True)
        return resolve_course_states(workspace, now=now), workspace
    except Exception:  # noqa: BLE001 - 极简/损坏工作区按无归档状态处理
        return {}, None


def exam_item_effectively_archived(item: dict[str, Any], now: datetime,
                                   states: dict[str, dict[str, Any]] | None = None,
                                   workspace: Any | None = None) -> bool:
    """单条考试 DDL 是否按软归档口径默认隐藏（不含 deleted/dropped 等由调用方处理）。"""
    if not is_exam_ddl(item):
        return False
    status = str(item.get("status") or "pending").strip().lower()
    if status in ("deleted", "dropped", "cancelled", "canceled", "ignored"):
        return False
    course_info = state_for_course_ref(item.get("course"), states or {}, workspace) \
        if states else None
    if _flag(item, "review_active", "force_active") or (
            course_info is not None and course_info.get("review_active")):
        return False
    if status in ARCHIVE_STATUSES:
        return True
    return exam_time_passed(item, now)


def exam_ddl_effectively_archived(item: dict[str, Any], now: datetime | None = None,
                                  workspace: Any | None = None,
                                  states: dict[str, dict[str, Any]] | None = None
                                  ) -> bool:
    moment = now or datetime.now()
    if states is None and workspace is not None:
        states = resolve_course_states(workspace, now=moment)
    return exam_item_effectively_archived(item, moment, states, workspace)


# ------------------------------------------------------------ 手动切换 ----
def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).strftime("%Y-%m-%d %H:%M")


def _backup_file(root: Path, filename: str, tag: str, now: datetime | None = None
                 ) -> str:
    source = Path(root) / filename
    backups = Path(root) / "state" / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S_%f")
    safe_tag = re.sub(r"[^A-Za-z0-9_-]+", "_", str(tag or "soft_archive"))[:32]
    name = "assistant_%s_%s_%s.json" % (filename.replace(".", "_"), stamp, safe_tag)
    dest = backups / name
    if source.is_file():
        tmp = dest.with_name(dest.name + ".tmp")
        shutil.copyfile(source, tmp)
        os.replace(tmp, dest)
    return name


def _find_binding(workspace: Any, ref: Any):
    from .workspace import Workspace
    full = Workspace.open(workspace.root, semester=workspace.semester_id,
                          include_archived=True)
    text = normalize_course_key(ref)
    matches = []
    for binding in full.all_courses:
        keys = {normalize_course_key(binding.course_slug),
                normalize_course_key(binding.display_name),
                normalize_course_key(getattr(binding, "prefix", ""))}
        keys.discard("")
        if text and text in keys:
            matches.append(binding)
    if len(matches) == 1:
        return full, matches[0]
    if not matches:
        for binding in full.all_courses:
            keys = [normalize_course_key(binding.course_slug),
                    normalize_course_key(binding.display_name),
                    normalize_course_key(getattr(binding, "prefix", ""))]
            if any(key and text and min(len(key), len(text)) >= 2
                   and (text in key or key in text) for key in keys):
                matches.append(binding)
    if len(matches) == 1:
        return full, matches[0]
    if not matches:
        raise ValueError(f"未找到课程空间：{ref}")
    raise ValueError(f"「{ref}」匹配到多门课程，请使用 course_slug 指定。")


def _matched_exam_rows(root: Path, binding: Any, meta: dict[str, Any]
                       ) -> list[dict[str, Any]]:
    keys = course_aliases(binding, meta)
    return [row for row in _raw_ddls(root)
            if is_exam_ddl(row)
            and normalize_course_key(row.get("course")) in keys
            and str(row.get("status") or "pending").strip().lower()
            not in (_HIDDEN_DDL_STATUSES | _UNVERIFIED_DDL_STATUSES)
            and int(row.get("id") or 0) > 0]


def set_course_archive(workspace: Any, course_ref: Any, action: str, *,
                       evergreen: bool | None = None,
                       now: datetime | None = None, by: str = "web"
                       ) -> dict[str, Any]:
    """手动切换课程软归档状态。

    action:
      * ``complete`` / ``archive``：标记已考完/归档（同时镜像到匹配的考试 DDL）
      * ``reactivate`` / ``restore``：重新激活复习（写 ``review_active=True``）
      * ``evergreen``：设置/切换常青参考标签
    """
    from ..planner.ddl import update_ddl
    moment = now or datetime.now()
    stamp = _stamp(moment)
    act = str(action or "").strip().lower()
    if act not in ("complete", "archive", "reactivate", "restore", "evergreen"):
        raise ValueError(f"不支持的归档动作：{action!r}")
    full, binding = _find_binding(workspace, course_ref)
    root = Path(full.root)
    meta = _course_meta(full, binding)
    matched = _matched_exam_rows(root, binding, meta)
    changed_binding = False
    updated_ids: list[int] = []
    archived_flag = act in ("complete", "archive")
    reactivate_flag = act in ("reactivate", "restore")
    courses_backup = ""
    ddls_backup = ""
    if act == "evergreen":
        target = (not bool(getattr(binding, "evergreen", False))) \
            if evergreen is None else bool(evergreen)
        if bool(getattr(binding, "evergreen", False)) != target:
            courses_backup = _backup_file(root, "courses.json", "course_evergreen", moment)
            binding.evergreen = target
            changed_binding = True
        for row in matched:
            current = bool(row.get("evergreen"))
            if current != target:
                if not ddls_backup:
                    ddls_backup = _backup_file(root, "ddls.json", "ddl_evergreen", moment)
                update_ddl(root / "ddls.json", int(row["id"]), evergreen=target)
                updated_ids.append(int(row["id"]))
    elif archived_flag:
        if not bool(getattr(binding, "archived", False)) or \
                getattr(binding, "archive_status", "") != (
                    "completed" if act == "complete" else "archived") or \
                bool(getattr(binding, "review_active", False)):
            courses_backup = _backup_file(root, "courses.json", "course_complete", moment)
            binding.archived = True
            binding.archive_status = "completed" if act == "complete" else "archived"
            binding.review_active = False
            binding.archived_at = stamp
            binding.archived_by = by
            changed_binding = True
        target_status = "completed" if act == "complete" else "archived"
        for row in matched:
            if str(row.get("status") or "").lower() == target_status and \
                    str(row.get("archive_mode") or "") == "manual" and \
                    not _flag(row, "review_active"):
                continue
            if not ddls_backup:
                ddls_backup = _backup_file(root, "ddls.json", "ddl_complete", moment)
            fields = {"status": target_status, "review_active": False,
                      "archive_mode": "manual", "archived_at": stamp,
                      "archived_by": by}
            if target_status == "completed":
                fields["completed_at"] = stamp
                fields["completed_by"] = by
            update_ddl(root / "ddls.json", int(row["id"]), **fields)
            updated_ids.append(int(row["id"]))
    else:  # reactivate
        if bool(getattr(binding, "archived", False)) or \
                getattr(binding, "archive_status", "") not in ("", "active") or \
                not bool(getattr(binding, "review_active", False)):
            courses_backup = _backup_file(root, "courses.json", "course_reactivate", moment)
            binding.archived = False
            binding.archive_status = "active"
            binding.review_active = True
            binding.archived_at = ""
            binding.archived_by = ""
            changed_binding = True
        for row in matched:
            if str(row.get("status") or "").lower() == "pending" and \
                    _flag(row, "review_active") and \
                    not str(row.get("archived_at") or ""):
                continue
            if not ddls_backup:
                ddls_backup = _backup_file(root, "ddls.json", "ddl_reactivate", moment)
            update_ddl(root / "ddls.json", int(row["id"]),
                       status="pending", review_active=True,
                       completed_at="", completed_by="",
                       archived_at="", archived_by="", archive_mode="")
            updated_ids.append(int(row["id"]))
    if changed_binding:
        full.save_binding(binding)
    refreshed = _find_binding(workspace, binding.course_slug)[0]
    states = resolve_course_states(refreshed, now=moment)
    info = states.get(binding.course_slug, {})
    return {
        "ok": True,
        "course": binding.course_slug,
        "name": binding.display_name or binding.course_slug,
        "action": act,
        "state": info.get("state", "active"),
        "archived": bool(info.get("archived")),
        "review_active": bool(info.get("review_active")),
        "evergreen": bool(info.get("evergreen")),
        "updated_ddl_ids": updated_ids,
        "courses_backup": courses_backup,
        "ddls_backup": ddls_backup,
    }


def sync_course_after_ddl_update(workspace: Any, item: dict[str, Any],
                                 *, now: datetime | None = None,
                                 by: str = "gateway") -> dict[str, Any] | None:
    """考试 DDL 经 ddl_update 变更后，把归档/重新激活/常青语义镜像回课程绑定。

    仅当条目是考试事件且能唯一匹配课程时写入；无变化不写盘、不产生备份。
    """
    if not isinstance(item, dict) or not is_exam_ddl(item):
        return None
    root = Path(workspace.root)
    ref = item.get("course")
    if not str(ref or "").strip():
        return None
    try:
        full, binding = _find_binding(workspace, ref)
    except ValueError:
        return None
    if normalize_course_key(ref) not in course_aliases(binding, _course_meta(full, binding)):
        # 仅允许精确别名命中，避免模糊匹配把别的课归档。
        if normalize_course_key(ref) not in {
                normalize_course_key(binding.course_slug),
                normalize_course_key(binding.display_name),
                normalize_course_key(getattr(binding, "prefix", ""))}:
            return None
    moment = now or datetime.now()
    stamp = _stamp(moment)
    status = str(item.get("status") or "").strip().lower()
    review_active = _flag(item, "review_active", "force_active")
    evergreen = _flag(item, "evergreen")
    changed = False
    if review_active:
        if not getattr(binding, "review_active", False) or \
                getattr(binding, "archive_status", "") not in ("", "active") or \
                bool(getattr(binding, "archived", False)):
            _backup_file(root, "courses.json", "ddl_reactivate_sync", moment)
            binding.archived = False
            binding.archive_status = "active"
            binding.review_active = True
            binding.archived_at = ""
            binding.archived_by = ""
            changed = True
    elif status in ARCHIVE_STATUSES:
        # 仅当该课程没有其他仍在进行的考试事件时，才把课程整体标记为已归档。
        matched = _matched_exam_rows(root, binding, _course_meta(full, binding))
        others_active = [row for row in matched
                         if int(row.get("id") or 0) != int(item.get("id") or 0)
                         and str(row.get("status") or "").lower() not in ARCHIVE_STATUSES
                         and not exam_time_passed(row, moment)]
        if not others_active:
            target = "completed" if status == "completed" else "archived"
            if not bool(getattr(binding, "archived", False)) or \
                    getattr(binding, "archive_status", "") != target or \
                    bool(getattr(binding, "review_active", False)):
                _backup_file(root, "courses.json", "ddl_complete_sync", moment)
                binding.archived = True
                binding.archive_status = target
                binding.review_active = False
                binding.archived_at = stamp
                binding.archived_by = by
                changed = True
    if bool(getattr(binding, "evergreen", False)) != evergreen:
        if not changed:
            _backup_file(root, "courses.json", "ddl_evergreen_sync", moment)
        else:
            _backup_file(root, "courses.json", "ddl_evergreen_sync", moment)
        binding.evergreen = evergreen
        changed = True
    if changed:
        full.save_binding(binding)
        states = resolve_course_states(full, now=moment)
        return states.get(binding.course_slug)
    return None


def sync_course_after_ddl_undo(workspace: Any, item: dict[str, Any],
                               *, changed: list[str] | None = None,
                               now: datetime | None = None) -> dict[str, Any] | None:
    """undo_last 回滚 DDL 后同步课程绑定：恢复 review_active/归档/常青镜像状态。"""
    if not isinstance(item, dict):
        return None
    info = sync_course_after_ddl_update(workspace, item, now=now, by="undo")
    if info is not None:
        return info
    if not is_exam_ddl(item):
        return None
    status = str(item.get("status") or "").strip().lower()
    keys = set(changed or [])
    if status not in ("pending", "overdue", "pending_confirm", ""):
        return None
    if keys and not keys & {"status", "review_active", "completed_at",
                            "completed_by", "archived_at", "archived_by",
                            "archive_mode"}:
        return None
    ref = item.get("course")
    if not str(ref or "").strip():
        return None
    try:
        full, binding = _find_binding(workspace, ref)
    except ValueError:
        return None
    if normalize_course_key(ref) not in {
            normalize_course_key(binding.course_slug),
            normalize_course_key(binding.display_name),
            normalize_course_key(getattr(binding, "prefix", ""))}:
        return None
    moment = now or datetime.now()
    keys = set(changed or [])
    if bool(getattr(binding, "review_active", False)) and \
            not _flag(item, "review_active", "force_active") and \
            (not keys or keys & {"review_active", "status", "archived_at",
                                  "completed_at", "completed_by"}):
        _backup_file(full.root, "courses.json", "ddl_undo_sync", moment)
        binding.review_active = False
        binding.archive_status = "active"
        binding.archived = False
        binding.archived_at = ""
        binding.archived_by = ""
        full.save_binding(binding)
        return resolve_course_states(full, now=moment).get(binding.course_slug)
    if not bool(getattr(binding, "archived", False)) and \
            getattr(binding, "archive_status", "") not in ("completed", "archived"):
        return None
    if bool(getattr(binding, "review_active", False)):
        return None
    _backup_file(full.root, "courses.json", "ddl_undo_sync", moment)
    binding.archived = False
    binding.archive_status = "active"
    binding.review_active = False
    binding.archived_at = ""
    binding.archived_by = ""
    full.save_binding(binding)
    return resolve_course_states(full, now=moment).get(binding.course_slug)
