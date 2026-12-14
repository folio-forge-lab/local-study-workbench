# -*- coding: utf-8 -*-
"""资讯与公告聚合：目录、条目、订阅与加待办状态。

状态文件统一落在 ``<工作区>/state/``：

* ``feed_catalog.json``       分组 / 信源 / quick_links（首次从示例初始化）
* ``feed_items.json``         同步后的条目（首次从示例初始化）
* ``feed_subscriptions.json`` 用户订阅勾选
* ``feed_added.json``         已加待办的条目映射（去重）
* ``feed_read.json``          已阅收纳（按条目 id 持久化，同步不覆盖）

样例文件位于插件目录 ``feed_*.example.json``，只含中性示例数据。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock
from src.common.workspace import Workspace
from src.watchers.dates import parse_due

PLUGIN_ID = "info_feed"
SCHEMA_VERSION = "1.0"
STATE_DIR = Path("state")
CATALOG_FILE = STATE_DIR / "feed_catalog.json"
ITEMS_FILE = STATE_DIR / "feed_items.json"
SUBS_FILE = STATE_DIR / "feed_subscriptions.json"
ADDED_FILE = STATE_DIR / "feed_added.json"
READ_FILE = STATE_DIR / "feed_read.json"
EXAMPLE_CATALOG = "feed_catalog.example.json"
EXAMPLE_ITEMS = "feed_items.example.json"
CATEGORIES = ("教务", "学术", "就业", "活动", "通知", "其他")
SOURCE_TYPES = {"web": "网页", "rss": "RSS", "local_push": "本地推送"}
QUICK_TYPES = ("calendar_widget", "link", "widget")
RECENT_DAYS = 14
MAX_ITEMS = 5000
MAX_TEXT = 2000
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")

_HOST_APIS: dict[str, Any] = {}


class FeedError(ValueError):
    """资讯数据不合法（消息可直接展示给用户）。"""


def _now() -> datetime:
    return datetime.now()


def _stamp(moment: datetime | None = None) -> str:
    return (moment or _now()).astimezone().isoformat(timespec="seconds")


def _plugin_dir() -> Path:
    return Path(__file__).resolve().parent


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(workspace: Workspace, path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="info-feed", timeout=10.0):
        atomic_write_json(path, payload)


def state_path(workspace: Workspace, name: str) -> Path:
    return Path(workspace.root) / STATE_DIR / name


def _example_payload(name: str) -> Any:
    path = _plugin_dir() / name
    payload = _read_json(path, None)
    if payload is None:
        raise FeedError(f"插件缺少示例文件：{name}")
    return payload


# ------------------------------------------------------------ 目录规范 ----
def _clean_text(value: Any, limit: int = 120) -> str:
    return str(value or "").strip()[:limit]


def _safe_url(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith(("https://", "http://")):
        return text[:500]
    return ""


def normalize_catalog(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    groups: list[dict[str, Any]] = []
    seen_groups: set[str] = set()
    seen_sources: set[str] = set()
    for raw_group in raw.get("groups") or []:
        if not isinstance(raw_group, dict):
            continue
        group_id = _clean_text(raw_group.get("id"), 40)
        if not group_id or group_id in seen_groups:
            continue
        seen_groups.add(group_id)
        sources: list[dict[str, Any]] = []
        for raw_source in raw_group.get("sources") or []:
            if not isinstance(raw_source, dict):
                continue
            source_id = _clean_text(raw_source.get("id"), 40)
            if not source_id or source_id in seen_sources:
                continue
            seen_sources.add(source_id)
            source_type = _clean_text(raw_source.get("type"), 20).lower()
            sources.append({
                "id": source_id,
                "name": _clean_text(raw_source.get("name"), 80) or source_id,
                "type": source_type if source_type in SOURCE_TYPES else "web",
                "type_label": SOURCE_TYPES.get(source_type,
                                               SOURCE_TYPES["web"]),
                "default_subscribed": bool(
                    raw_source.get("default_subscribed")),
            })
        groups.append({
            "id": group_id,
            "name": _clean_text(raw_group.get("name"), 80) or group_id,
            "sources": sources,
        })
    quick_links: list[dict[str, Any]] = []
    seen_links: set[str] = set()
    for raw_link in raw.get("quick_links") or []:
        if not isinstance(raw_link, dict):
            continue
        link_id = _clean_text(raw_link.get("id"), 40)
        link_type = _clean_text(raw_link.get("type"), 20).lower()
        if not link_id or link_id in seen_links or link_type not in QUICK_TYPES:
            continue
        seen_links.add(link_id)
        url = _safe_url(raw_link.get("url"))
        widget_id = _clean_text(raw_link.get("widget_id"), 40)
        if link_type == "link" and not url:
            continue
        if link_type == "widget" and not widget_id:
            continue
        quick_links.append({
            "id": link_id,
            "label": _clean_text(raw_link.get("label"), 60) or link_id,
            "type": link_type,
            "url": url,
            "widget_id": widget_id,
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _clean_text(raw.get("updated_at"), 40),
        "groups": groups,
        "quick_links": quick_links,
    }


def _source_index(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for group in catalog["groups"]:
        for source in group["sources"]:
            item = dict(source)
            item["group_id"] = group["id"]
            item["group_name"] = group["name"]
            index[source["id"]] = item
    return index


# ------------------------------------------------------------ 状态初始化 ----
def ensure_state(workspace: Workspace) -> dict[str, Any]:
    """首次访问时从示例文件初始化 state/ 下的状态文件。"""
    catalog_path = state_path(workspace, CATALOG_FILE.name)
    items_path = state_path(workspace, ITEMS_FILE.name)
    subs_path = state_path(workspace, SUBS_FILE.name)
    added_path = state_path(workspace, ADDED_FILE.name)
    read_path = state_path(workspace, READ_FILE.name)
    if not catalog_path.is_file():
        catalog = normalize_catalog(_example_payload(EXAMPLE_CATALOG))
        _write_json(workspace, catalog_path, catalog)
    else:
        catalog = normalize_catalog(_read_json(catalog_path, {}))
    if not items_path.is_file():
        raw_items = _example_payload(EXAMPLE_ITEMS)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "items": _normalize_items(
                raw_items.get("items") if isinstance(raw_items, dict)
                else raw_items, _source_index(catalog))["items"],
        }
        _write_json(workspace, items_path, payload)
    if not subs_path.is_file():
        defaults = [source["id"] for group in catalog["groups"]
                    for source in group["sources"]
                    if source["default_subscribed"]]
        _write_json(workspace, subs_path, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "source_ids": defaults,
        })
    if not added_path.is_file():
        _write_json(workspace, added_path, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "items": {},
        })
    if not read_path.is_file():
        _write_json(workspace, read_path, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "items": {},
        })
    return {
        "catalog": catalog_path,
        "items": items_path,
        "subscriptions": subs_path,
        "added": added_path,
        "read": read_path,
    }


def load_catalog(workspace: Workspace) -> dict[str, Any]:
    ensure_state(workspace)
    return normalize_catalog(
        _read_json(state_path(workspace, CATALOG_FILE.name), {}))


def save_catalog(workspace: Workspace, raw: Any) -> dict[str, Any]:
    """整体写入目录；保留有效订阅，旧信源全部失效时按默认信源回填。"""
    ensure_state(workspace)
    catalog = normalize_catalog(raw)
    if not catalog["groups"]:
        raise FeedError("目录至少需要一个分组。")
    subs_path = state_path(workspace, SUBS_FILE.name)
    previous_payload = _read_json(subs_path, {})
    previous = [str(item) for item in
                (previous_payload.get("source_ids")
                 if isinstance(previous_payload, dict) else []) or []]
    catalog["updated_at"] = _stamp()
    _write_json(workspace, state_path(workspace, CATALOG_FILE.name), catalog)
    known = set(_source_index(catalog))
    valid = [source_id for source_id in previous if source_id in known]
    if previous and not valid:
        valid = [source["id"] for group in catalog["groups"]
                 for source in group["sources"]
                 if source["default_subscribed"]]
    save_subscriptions(workspace, valid)
    return catalog


def load_items(workspace: Workspace) -> list[dict[str, Any]]:
    ensure_state(workspace)
    payload = _read_json(state_path(workspace, ITEMS_FILE.name), {})
    raw = payload.get("items") if isinstance(payload, dict) else []
    catalog = load_catalog(workspace)
    normalized = _normalize_items(raw, _source_index(catalog))
    return normalized["items"]


def _normalize_items(raw_items: Any, sources: dict[str, dict[str, Any]]
                     ) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for raw in raw_items or []:
        if not isinstance(raw, dict):
            continue
        item_id = _clean_text(raw.get("id"), 80)
        source_id = _clean_text(raw.get("source_id"), 40)
        title = _clean_text(raw.get("title"), 200)
        if not item_id or item_id in seen:
            continue
        if not source_id or source_id not in sources:
            warnings.append(f"条目 {item_id} 的信源不存在，已跳过")
            continue
        if not title:
            continue
        seen.add(item_id)
        source = sources[source_id]
        category = _clean_text(raw.get("category"), 20)
        if category not in CATEGORIES:
            category = "其他"
        published = _clean_text(raw.get("published_at"), 40)
        event = _clean_text(raw.get("event_time"), 40)
        deadline = _clean_text(raw.get("deadline"), 40)
        feed_date = ""
        for value in (event, published, deadline):
            match = DATE_RE.match(value)
            if match:
                feed_date = match.group(1)
                break
        if not feed_date:
            feed_date = date.today().isoformat()
        items.append({
            "id": item_id,
            "source_id": source_id,
            "source_name": source["name"],
            "source_type": source["type"],
            "group_id": source["group_id"],
            "group_name": source["group_name"],
            "category": category,
            "title": title,
            "published_at": published,
            "event_time": event,
            "location": _clean_text(raw.get("location"), 120),
            "deadline": deadline,
            "requires_signup": bool(raw.get("requires_signup")),
            "summary": _clean_text(raw.get("summary"), MAX_TEXT),
            "url": _safe_url(raw.get("url")),
            "date": feed_date,
        })
        if len(items) >= MAX_ITEMS:
            warnings.append(f"条目超过 {MAX_ITEMS} 条，已截断")
            break
    items.sort(key=lambda row: (row["date"], row["id"]))
    return {"items": items, "warnings": warnings}


# ------------------------------------------------------------ 订阅状态 ----
def load_subscriptions(workspace: Workspace) -> list[str]:
    ensure_state(workspace)
    payload = _read_json(state_path(workspace, SUBS_FILE.name), {})
    raw = payload.get("source_ids") if isinstance(payload, dict) else []
    catalog = load_catalog(workspace)
    known = set(_source_index(catalog))
    return sorted({str(item) for item in raw or [] if str(item) in known})


def save_subscriptions(workspace: Workspace,
                       source_ids: Iterable[Any]) -> list[str]:
    catalog = load_catalog(workspace)
    known = set(_source_index(catalog))
    wanted = sorted({str(item).strip() for item in source_ids or []
                     if str(item).strip() in known})
    _write_json(workspace, state_path(workspace, SUBS_FILE.name), {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _stamp(),
        "source_ids": wanted,
    })
    return wanted


# ------------------------------------------------------------ 已阅收纳 ----
def load_read(workspace: Workspace) -> dict[str, dict[str, Any]]:
    ensure_state(workspace)
    payload = _read_json(state_path(workspace, READ_FILE.name), {})
    items = payload.get("items") if isinstance(payload, dict) else {}
    if not isinstance(items, dict):
        return {}
    return {str(key): dict(value) for key, value in items.items()
            if isinstance(value, dict)}


def _save_read(workspace: Workspace, items: dict[str, Any]) -> None:
    _write_json(workspace, state_path(workspace, READ_FILE.name), {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _stamp(),
        "items": items,
    })


def mark_read(workspace: Workspace, item_id: str, *, read: bool = True,
              now: datetime | None = None) -> dict[str, Any]:
    """标记 / 取消已阅；只写 feed_read.json，同步与目录更新不会重置。"""
    wanted = _clean_text(item_id, 80)
    if not wanted:
        raise FeedError("缺少 item_id 参数。")
    items = load_read(workspace)
    if read:
        if _find_item(workspace, wanted) is None:
            raise FeedError("未找到对应的资讯条目。")
        items[wanted] = {"read_at": _stamp(now)}
    else:
        items.pop(wanted, None)
    _save_read(workspace, items)
    return {"ok": True, "item_id": wanted, "read": bool(read),
            "read_count": len(items)}


# ------------------------------------------------------------ 待办映射 ----
def load_added(workspace: Workspace) -> dict[str, dict[str, Any]]:
    ensure_state(workspace)
    payload = _read_json(state_path(workspace, ADDED_FILE.name), {})
    items = payload.get("items") if isinstance(payload, dict) else {}
    if not isinstance(items, dict):
        return {}
    return {str(key): dict(value) for key, value in items.items()
            if isinstance(value, dict)}


def _save_added(workspace: Workspace, items: dict[str, Any]) -> None:
    _write_json(workspace, state_path(workspace, ADDED_FILE.name), {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _stamp(),
        "items": items,
    })


def _find_item(workspace: Workspace, item_id: str) -> dict[str, Any] | None:
    wanted = _clean_text(item_id, 80)
    return next((row for row in load_items(workspace)
                 if row["id"] == wanted), None)


def _todo_due(item: dict[str, Any],
              now: datetime | None = None) -> str:
    for value in (item.get("deadline"), item.get("event_time"),
                  item.get("published_at")):
        text = str(value or "").strip()
        if not text:
            continue
        candidate = text if ":" in text else text[:10] + " 23:59"
        if parse_due(candidate) is not None:
            return candidate
    return (now or _now()).strftime("%Y-%m-%d 23:59")


def bind_host_api(root: str | Path, host_api: Any) -> None:
    _HOST_APIS[str(Path(root).resolve())] = host_api


def host_api_for(root: str | Path) -> Any:
    return _HOST_APIS.get(str(Path(root).resolve()))


def add_to_todo(workspace: Workspace, item_id: str, *, host_api: Any = None,
                now: datetime | None = None) -> dict[str, Any]:
    item = _find_item(workspace, item_id)
    if item is None:
        raise FeedError("未找到对应的资讯条目。")
    added = load_added(workspace)
    existing = added.get(item["id"])
    if existing:
        return {"ok": True, "already": True, "item_id": item["id"],
                "ddl_id": int(existing.get("ddl_id") or 0),
                "added_at": str(existing.get("added_at") or "")}
    due = _todo_due(item, now)
    note_parts = [item.get("summary") or "",
                  f"来源：{item['source_name']}"]
    if item.get("location"):
        note_parts.append(f"地点：{item['location']}")
    note = "；".join(part for part in note_parts if part)[:1000]
    api = host_api or host_api_for(workspace.root)
    if api is not None and hasattr(api, "add_ddl"):
        row = api.add_ddl(title=item["title"], due=due, note=note,
                          link=item.get("url") or "", course="",
                          semester=workspace.semester_id,
                          source_label="info_feed")
    else:
        from src.planner.ddl import add_ddl
        row = add_ddl(Path(workspace.root) / "ddls.json", course="",
                      title=item["title"], due=due, note=note,
                      link=item.get("url") or "",
                      semester=workspace.semester_id,
                      source_label="info_feed")
    ddl_id = int(row.get("id") or 0)
    added[item["id"]] = {"ddl_id": ddl_id, "added_at": _stamp(now)}
    _save_added(workspace, added)
    return {"ok": True, "already": False, "item_id": item["id"],
            "ddl_id": ddl_id, "due": due, "title": item["title"]}


# ------------------------------------------------------------ 视图与同步 ----
def semester_context(workspace: Workspace) -> dict[str, Any]:
    entry = workspace.semester_entry()
    return {
        "id": workspace.semester_id,
        "display_name": str(entry.get("display_name")
                            or workspace.semester_id),
        "start_date": str(entry.get("start_date") or ""),
        "teaching_week": workspace.teaching_week(),
    }


def view(workspace: Workspace, *, filter_mode: str = "subscribed",
         query: str = "", show_read: bool = False,
         now: datetime | None = None) -> dict[str, Any]:
    filter_mode = "all" if str(filter_mode).lower() == "all" else "subscribed"
    keyword = str(query or "").strip().casefold()
    moment = now or _now()
    today = moment.date()
    catalog = load_catalog(workspace)
    items = load_items(workspace)
    subscriptions = set(load_subscriptions(workspace))
    added = load_added(workspace)
    read_map = load_read(workspace)
    sources = _source_index(catalog)
    recent_cutoff = (today - timedelta(days=RECENT_DAYS)).isoformat()
    recent_counts: dict[str, int] = {}
    for item in items:
        if item["date"] >= recent_cutoff:
            recent_counts[item["source_id"]] = recent_counts.get(
                item["source_id"], 0) + 1
    groups_out = []
    subscribed_sources = 0
    total_sources = 0
    for group in catalog["groups"]:
        sources_out = []
        subscribed_in_group = 0
        for source in group["sources"]:
            total_sources += 1
            subscribed = source["id"] in subscriptions
            if subscribed:
                subscribed_sources += 1
                subscribed_in_group += 1
            sources_out.append({
                "id": source["id"],
                "name": source["name"],
                "type": source["type"],
                "type_label": source["type_label"],
                "default_subscribed": source["default_subscribed"],
                "subscribed": subscribed,
                "recent_count": recent_counts.get(source["id"], 0),
            })
        groups_out.append({
            "id": group["id"],
            "name": group["name"],
            "sources": sources_out,
            "subscribed_count": subscribed_in_group,
            "source_count": len(sources_out),
        })
    visible: list[dict[str, Any]] = []
    today_count = 0
    for item in items:
        source = sources.get(item["source_id"])
        if source is None:
            continue
        subscribed = item["source_id"] in subscriptions
        if filter_mode == "subscribed" and not subscribed:
            continue
        haystack = " ".join((item["title"], item["source_name"],
                             item["location"])).casefold()
        if keyword and keyword not in haystack:
            continue
        read_entry = read_map.get(item["id"]) or {}
        is_read = item["id"] in read_map
        if is_read and not show_read:
            continue
        if item["date"] == today.isoformat():
            today_count += 1
        row = dict(item)
        row.update({
            "subscribed": subscribed,
            "added": item["id"] in added,
            "added_ddl_id": int((added.get(item["id"]) or {}).get("ddl_id")
                                or 0),
            "added_at": str((added.get(item["id"]) or {}).get("added_at")
                            or ""),
            "read": is_read,
            "read_at": str(read_entry.get("read_at") or ""),
        })
        visible.append(row)

    def sort_key(row: dict[str, Any]) -> tuple[int, int]:
        try:
            day = date.fromisoformat(row["date"])
        except ValueError:
            day = today
        if day >= today:
            return (0, day.toordinal())
        return (1, -day.toordinal())

    visible.sort(key=sort_key)
    return {
        "ok": True,
        "semester": semester_context(workspace),
        "groups": groups_out,
        "quick_links": catalog["quick_links"],
        "items": visible,
        "filter": filter_mode,
        "query": str(query or ""),
        "show_read": bool(show_read),
        "source_types": SOURCE_TYPES,
        "categories": list(CATEGORIES),
        "counts": {
            "total": len(items),
            "visible": len(visible),
            "today": today_count,
            "read": len(read_map),
            "subscribed_sources": subscribed_sources,
            "sources": total_sources,
        },
        "generated_at": _stamp(moment),
    }


def sync_items(workspace: Workspace, raw_items: Any, *,
               replace: bool = False) -> dict[str, Any]:
    catalog = load_catalog(workspace)
    sources = _source_index(catalog)
    normalized = _normalize_items(raw_items, sources)
    warnings = list(normalized["warnings"])
    incoming = normalized["items"]
    existing = [] if replace else load_items(workspace)
    by_id = {row["id"]: row for row in existing}
    added = updated = 0
    for row in incoming:
        if row["id"] in by_id:
            updated += 1
        else:
            added += 1
        by_id[row["id"]] = row
    merged = sorted(by_id.values(), key=lambda row: (row["date"], row["id"]))
    if len(merged) > MAX_ITEMS:
        merged = merged[-MAX_ITEMS:]
        warnings.append(f"条目超过 {MAX_ITEMS} 条，已保留最新部分")
    _write_json(workspace, state_path(workspace, ITEMS_FILE.name), {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _stamp(),
        "items": merged,
    })
    return {"ok": True, "added": added, "updated": updated,
            "total": len(merged), "warnings": warnings}


# ------------------------------------------------------------ 健康探针 ----
def health(workspace: Workspace) -> dict[str, Any]:
    try:
        paths = ensure_state(workspace)
        catalog = load_catalog(workspace)
        items = load_items(workspace)
        subscriptions = load_subscriptions(workspace)
    except (FeedError, OSError, ValueError) as exc:
        return {"status": "error",
                "summary": f"资讯存储不可用：{exc}"}
    return {
        "status": "healthy",
        "summary": (f"资讯存储可用：{len(catalog['groups'])} 个分组 / "
                    f"{sum(len(g['sources']) for g in catalog['groups'])} 个信源 / "
                    f"{len(items)} 条资讯；已订阅 {len(subscriptions)} 个信源。"),
        "metrics": {
            "groups": len(catalog["groups"]),
            "sources": sum(len(g["sources"]) for g in catalog["groups"]),
            "items": len(items),
            "subscribed": len(subscriptions),
            "state_dir": str(Path(paths["catalog"]).parent),
        },
    }
