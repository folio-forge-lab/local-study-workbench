# -*- coding: utf-8 -*-
"""资讯页顶部快捷入口的原生子视图：时段网格与实时负载列表。

状态文件：

* ``state/feed_widgets/<widget_id>.json`` 最新快捷视图数据
* ``state/feed_widgets/webhooks.json``     可选本地刷新钩子（按 widget 配置）
* ``state/feed_widgets/refresh_state.json`` 刷新冷却与结果

两种通用视图：

* ``slot_grid``：区域下拉 + 7 日标签 + 1–N 时段网格 + 当前时段高亮；
* ``occupancy_list``：日期标签 + 筛选 + 状态卡片（人数 / 容量进度条）。

刷新钩子只允许本机地址；冷却状态持久化，防止重复点击导致上游被刷。
"""
from __future__ import annotations

import json
import re
import threading
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock
from src.common.workspace import Workspace

WIDGET_DIR = Path("state") / "feed_widgets"
WEBHOOKS_FILE = WIDGET_DIR / "webhooks.json"
REFRESH_STATE_FILE = WIDGET_DIR / "refresh_state.json"
EXAMPLE_FILE = "widgets.example.json"
SCHEMA_VERSION = "1.0"
VIEW_TYPES = ("slot_grid", "occupancy_list")
DEFAULT_COOLDOWN_SEC = 60
MAX_COOLDOWN_SEC = 3600
MAX_ROOMS = 2000
MAX_PLACES = 500
MAX_DAYS = 14
MAX_PERIODS = 24
WIDGET_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
_REFRESH_LOCK = threading.Lock()


class WidgetError(ValueError):
    """快捷视图数据不合法（消息可直接展示给用户）。"""


def _plugin_dir() -> Path:
    return Path(__file__).resolve().parent


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _stamp(moment: datetime | None = None) -> str:
    return (moment or datetime.now()).astimezone().isoformat(timespec="seconds")


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.astimezone()


def _clean(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def widget_dir(workspace: Workspace) -> Path:
    return Path(workspace.root) / WIDGET_DIR


def check_widget_id(widget_id: Any) -> str:
    text = str(widget_id or "").strip()
    if not WIDGET_ID_RE.match(text):
        raise WidgetError("快捷视图 id 只能包含字母、数字、下划线与连字符。")
    return text


def _normalize_days(raw: Any) -> list[dict[str, Any]]:
    days: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        date_text = _clean(item.get("date"), 10)
        if not date_text:
            continue
        days.append({
            "date": date_text,
            "label": _clean(item.get("label"), 20) or date_text,
            "weekday": _clean(item.get("weekday"), 8),
            "available": item.get("available") is not False,
        })
        if len(days) >= MAX_DAYS:
            break
    return days


def _normalize_periods(raw: Any) -> list[dict[str, Any]]:
    periods: list[dict[str, Any]] = []
    for index, item in enumerate(raw if isinstance(raw, list) else [], start=1):
        if isinstance(item, (int, str)):
            item = {"index": item}
        if not isinstance(item, dict):
            continue
        number = _int(item.get("index") or item.get("number"), index)
        if number <= 0:
            continue
        periods.append({
            "index": number,
            "label": _clean(item.get("label"), 12) or str(number),
            "time": _clean(item.get("time"), 24),
        })
        if len(periods) >= MAX_PERIODS:
            break
    if not periods:
        periods = [{"index": index, "label": str(index), "time": ""}
                   for index in range(1, 13)]
    periods.sort(key=lambda row: row["index"])
    return periods


def _normalize_slot_map(raw: Any) -> dict[str, dict[str, str]]:
    slots: dict[str, dict[str, str]] = {}
    if not isinstance(raw, dict):
        return slots
    for date_text, day_slots in raw.items():
        if not isinstance(day_slots, dict):
            continue
        clean_day: dict[str, str] = {}
        for period, state in day_slots.items():
            text = str(state or "").strip().lower()
            if state is True or text in ("free", "open", "空闲", "1"):
                clean_day[str(period)] = "free"
            elif state is False or text in ("busy", "占用", "0"):
                clean_day[str(period)] = "busy"
        slots[str(date_text)] = clean_day
    return slots


def _normalize_slot_grid(payload: dict[str, Any]) -> dict[str, Any]:
    areas: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in payload.get("areas") or []:
        if isinstance(item, str):
            item = {"id": item, "label": item}
        if not isinstance(item, dict):
            continue
        area_id = _clean(item.get("id"), 40)
        if not area_id or area_id in seen:
            continue
        seen.add(area_id)
        areas.append({"id": area_id,
                      "label": _clean(item.get("label"), 40) or area_id})
    rooms: list[dict[str, Any]] = []
    for item in payload.get("rooms") or []:
        if not isinstance(item, dict):
            continue
        name = _clean(item.get("name") or item.get("room"), 40)
        if not name:
            continue
        area_id = _clean(item.get("area"), 40)
        if area_id and area_id not in seen:
            seen.add(area_id)
            areas.append({"id": area_id, "label": area_id})
        rooms.append({
            "area": area_id,
            "name": name,
            "seats": max(0, _int(item.get("seats") or item.get("capacity"))),
            "note": _clean(item.get("note"), 80),
            "slots": _normalize_slot_map(item.get("slots")),
        })
        if len(rooms) >= MAX_ROOMS:
            break
    current = payload.get("current") if isinstance(payload.get("current"),
                                                   dict) else {}
    filter_raw = payload.get("filter") if isinstance(payload.get("filter"),
                                                     dict) else {}
    filter_mode = _clean(filter_raw.get("mode"), 12).lower()
    if filter_mode not in ("now", "rest"):
        filter_mode = "now"
    filter_label = _clean(filter_raw.get("label"), 20) or (
        "当前可用" if filter_mode == "rest" else "现在空的")
    return {
        "areas": areas,
        "days": _normalize_days(payload.get("days")),
        "periods": _normalize_periods(payload.get("periods")),
        "current": {
            "date": _clean(current.get("date"), 10),
            "period": _int(current.get("period") or current.get("index")),
            "label": _clean(current.get("label"), 40),
            "in_session": bool(current.get("in_session")),
        },
        "filter": {"label": filter_label, "mode": filter_mode},
        "rooms": rooms,
    }


def _normalize_occupancy_list(payload: dict[str, Any]) -> dict[str, Any]:
    places: list[dict[str, Any]] = []
    for item in payload.get("places") or []:
        if not isinstance(item, dict):
            continue
        name = _clean(item.get("name"), 60)
        if not name:
            continue
        status = _clean(item.get("status"), 12).lower()
        if status not in ("open", "closed", "planned", "unknown"):
            status = "unknown"
        count = item.get("count")
        try:
            count = max(0, int(count)) if count is not None else None
        except (TypeError, ValueError):
            count = None
        places.append({
            "name": name,
            "area": _clean(item.get("area"), 40),
            "open_periods": _clean(item.get("open_periods"), 160),
            "status": status,
            "status_label": _clean(item.get("status_label"), 20),
            "note": _clean(item.get("note"), 160),
            "count": count,
            "capacity": max(0, _int(item.get("capacity"))),
            "updated_at": _clean(item.get("updated_at"), 40),
        })
        if len(places) >= MAX_PLACES:
            break
    return {
        "days": _normalize_days(payload.get("days")),
        "default_date": _clean(payload.get("default_date"), 10),
        "places": places,
    }


def normalize_widget(widget_id: str, raw: Any) -> dict[str, Any]:
    widget_id = check_widget_id(widget_id)
    payload = raw.get("widget") if isinstance(raw, dict) and \
        isinstance(raw.get("widget"), dict) else raw
    payload = payload if isinstance(payload, dict) else {}
    view = _clean(payload.get("view") or payload.get("type"), 20).lower()
    if view not in VIEW_TYPES:
        raise WidgetError("快捷视图类型只支持 slot_grid / occupancy_list。")
    inner = payload.get("payload") if isinstance(payload.get("payload"),
                                                 dict) else {}
    normalized_payload = (_normalize_slot_grid(inner)
                          if view == "slot_grid"
                          else _normalize_occupancy_list(inner))
    return {
        "schema_version": SCHEMA_VERSION,
        "id": widget_id,
        "view": view,
        "title": _clean(payload.get("title"), 80) or widget_id,
        "subtitle": _clean(payload.get("subtitle"), 160),
        "note": _clean(payload.get("note"), 300),
        "source_label": _clean(payload.get("source_label"), 80),
        "updated_at": _clean(payload.get("updated_at"), 40) or _stamp(),
        "payload": normalized_payload,
    }


# ------------------------------------------------------------ 读写 ----
def _example_widgets() -> dict[str, Any]:
    payload = _read_json(_plugin_dir() / EXAMPLE_FILE, None)
    if not isinstance(payload, dict):
        raise WidgetError(f"插件缺少示例文件：{EXAMPLE_FILE}")
    widgets = payload.get("widgets")
    return widgets if isinstance(widgets, dict) else {}


def load_widget(workspace: Workspace, widget_id: str) -> dict[str, Any]:
    widget_id = check_widget_id(widget_id)
    path = widget_dir(workspace) / f"{widget_id}.json"
    payload = _read_json(path, None)
    if isinstance(payload, dict):
        widget = normalize_widget(widget_id, payload)
        widget["example"] = False
        return widget
    example = _example_widgets().get(widget_id)
    if example is None:
        raise WidgetError(f"未找到快捷视图：{widget_id}")
    widget = normalize_widget(widget_id, example)
    widget["example"] = True
    return widget


def save_widget(workspace: Workspace, widget_id: str, raw: Any, *,
                now: datetime | None = None) -> dict[str, Any]:
    widget = normalize_widget(widget_id, raw)
    payload = raw.get("widget") if isinstance(raw, dict) and \
        isinstance(raw.get("widget"), dict) else raw
    explicit = (_clean(payload.get("updated_at"), 40)
                if isinstance(payload, dict) else "")
    widget["updated_at"] = explicit or _stamp(now)
    path = widget_dir(workspace) / f"{widget['id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="info-feed-widget", timeout=10.0):
        atomic_write_json(path, {
            "schema_version": SCHEMA_VERSION,
            "saved_at": _stamp(now),
            "widget": widget,
        })
    return widget


# ------------------------------------------------------------ 刷新 ----
def _local_webhook(url: str) -> str:
    parts = urllib.parse.urlsplit(str(url or "").strip())
    if parts.scheme not in ("http", "https"):
        return ""
    if (parts.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
        return ""
    return str(url).strip()


def load_webhooks(workspace: Workspace) -> dict[str, dict[str, Any]]:
    payload = _read_json(widget_dir(workspace) / WEBHOOKS_FILE.name, {})
    raw = payload.get("widgets") if isinstance(payload, dict) else {}
    hooks: dict[str, dict[str, Any]] = {}
    for widget_id, entry in (raw or {}).items():
        if not isinstance(entry, dict):
            continue
        url = _local_webhook(entry.get("webhook") or entry.get("url") or "")
        if not url:
            continue
        try:
            cooldown = int(entry.get("cooldown_sec") or DEFAULT_COOLDOWN_SEC)
        except (TypeError, ValueError):
            cooldown = DEFAULT_COOLDOWN_SEC
        hooks[str(widget_id)] = {
            "webhook": url,
            "cooldown_sec": max(5, min(MAX_COOLDOWN_SEC, cooldown)),
        }
    return hooks


def _load_refresh_state(workspace: Workspace) -> dict[str, Any]:
    payload = _read_json(widget_dir(workspace) / REFRESH_STATE_FILE.name, {})
    raw = payload.get("widgets") if isinstance(payload, dict) else {}
    return raw if isinstance(raw, dict) else {}


def _save_refresh_state(workspace: Workspace, state: dict[str, Any],
                        now: datetime | None = None) -> None:
    path = widget_dir(workspace) / REFRESH_STATE_FILE.name
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="info-feed-refresh",
                  timeout=10.0):
        atomic_write_json(path, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(now),
            "widgets": state,
        })


def refresh_widget(workspace: Workspace, widget_id: str, *,
                   now: datetime | None = None, poster: Any = None
                   ) -> dict[str, Any]:
    widget_id = check_widget_id(widget_id)
    load_widget(workspace, widget_id)
    moment = _aware(now or datetime.now())
    hooks = load_webhooks(workspace)
    hook = hooks.get(widget_id)
    if hook is None:
        return {
            "ok": False,
            "code": "hook_unavailable",
            "message": ("未配置本地刷新钩子；可等待定时同步，"
                        "或由外部脚本重新推送该视图数据。"),
        }
    with _REFRESH_LOCK:
        state = _load_refresh_state(workspace)
        entry = state.get(widget_id) if isinstance(state.get(widget_id),
                                                   dict) else {}
        last_at = str(entry.get("last_at") or "")
        if last_at:
            try:
                elapsed = (moment - datetime.fromisoformat(
                    last_at)).total_seconds()
            except ValueError:
                elapsed = hook["cooldown_sec"]
            if elapsed < hook["cooldown_sec"]:
                retry = int(hook["cooldown_sec"] - max(0.0, elapsed)) + 1
                return {
                    "ok": True,
                    "cooldown": True,
                    "retry_after": retry,
                    "message": f"刷新冷却中，请 {retry} 秒后再试。",
                }
        body = json.dumps({"widget_id": widget_id,
                           "requested_at": _stamp(moment)},
                          ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            hook["webhook"], data=body,
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            opener = poster or urllib.request.urlopen
            with opener(request, timeout=8.0) as response:
                text = response.read().decode("utf-8", "replace")
            parsed = json.loads(text) if text.strip() else {}
        except Exception as exc:  # noqa: BLE001 - 钩子故障不影响读取旧数据
            return {
                "ok": False,
                "code": "refresh_failed",
                "message": f"本地刷新钩子调用失败（{type(exc).__name__}）。",
            }
        parsed = parsed if isinstance(parsed, dict) else {}
        ok = bool(parsed.get("ok", True))
        state[widget_id] = {
            "last_at": _stamp(moment),
            "result": ok,
            "detail": _clean(parsed.get("message") or
                             ("started" if parsed.get("started") else "done"),
                             200),
        }
        _save_refresh_state(workspace, state, moment)
    return {
        "ok": ok,
        "started": bool(parsed.get("started")),
        "running": bool(parsed.get("running")),
        "message": _clean(parsed.get("message") or "已触发按需刷新，"
                          "数据稍后自动更新。", 200),
    }


def view_for_feed(workspace: Workspace) -> list[dict[str, Any]]:
    """给资讯页返回每个快捷视图的可用性与刷新冷却配置。"""
    hooks = load_webhooks(workspace)
    return [{
        "id": widget_id,
        "refresh": True,
        "cooldown_sec": hook["cooldown_sec"],
    } for widget_id, hook in sorted(hooks.items())]
