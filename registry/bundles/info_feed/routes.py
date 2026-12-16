# -*- coding: utf-8 -*-
"""资讯与公告聚合 HTTP 接口。"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from src.common.workspace import Workspace
from . import calendar, delivery, store, widgets

FEED_USAGE = "用法：/feed <标题> | <链接>"


def _query_value(query: dict[str, Any] | None, name: str) -> str:
    values = (query or {}).get(name) or [""]
    return str(values[0] if isinstance(values, list) else values).strip()


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def get_feed(workspace: Workspace, payload: dict[str, Any] | None = None,
             query: dict[str, Any] | None = None) -> dict[str, Any]:
    if _truthy(_query_value(query, "summary")):
        return store.summary(workspace)
    return store.view(
        workspace,
        filter_mode=_query_value(query, "filter") or "subscribed",
        query=_query_value(query, "q"),
        show_read=_truthy(_query_value(query, "show_read")),
        channel=_query_value(query, "channel"),
        unread_only=_truthy(_query_value(query, "unread")))


def post_subscriptions(workspace: Workspace,
                       payload: dict[str, Any] | None = None,
                       query: dict[str, Any] | None = None
                       ) -> dict[str, Any]:
    payload = payload or {}
    if isinstance(payload.get("source_ids"), list):
        source_ids = payload.get("source_ids") or []
    elif isinstance(payload.get("toggles"), dict):
        current = set(store.load_subscriptions(workspace))
        for source_id, enabled in (payload.get("toggles") or {}).items():
            if bool(enabled):
                current.add(str(source_id))
            else:
                current.discard(str(source_id))
        source_ids = sorted(current)
    else:
        raise store.FeedError("请提供 source_ids 数组或 toggles 对象。")
    saved = store.save_subscriptions(workspace, source_ids)
    view = store.view(workspace, filter_mode="all")
    return {"ok": True, "source_ids": saved, "groups": view["groups"],
            "counts": view["counts"]}


def post_custom_source(workspace: Workspace,
                       payload: dict[str, Any] | None = None,
                       query: dict[str, Any] | None = None
                       ) -> dict[str, Any]:
    return store.save_custom_source(workspace, payload or {})


def post_preview_custom_source(workspace: Workspace,
                              payload: dict[str, Any] | None = None,
                              query: dict[str, Any] | None = None
                              ) -> dict[str, Any]:
    return store.preview_custom_source(workspace, payload or {})


def post_delete_custom_source(workspace: Workspace,
                              payload: dict[str, Any] | None = None,
                              query: dict[str, Any] | None = None
                              ) -> dict[str, Any]:
    return store.delete_custom_source(workspace, payload or {})


def post_add_ddl(workspace: Workspace,
                 payload: dict[str, Any] | None = None,
                 query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    item_id = str(payload.get("item_id") or payload.get("id") or "").strip()
    if not item_id:
        raise store.FeedError("缺少 item_id 参数。")
    return store.add_to_todo(workspace, item_id)


def post_sync(workspace: Workspace,
              payload: dict[str, Any] | None = None,
              query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    items = payload.get("items")
    if not isinstance(items, list):
        raise store.FeedError("items 必须是数组。")
    return store.sync_items(workspace, items,
                            replace=bool(payload.get("replace")))


def post_catalog(workspace: Workspace,
                 payload: dict[str, Any] | None = None,
                 query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    if not isinstance(payload.get("groups"), list):
        raise store.FeedError("groups 必须是数组。")
    catalog = store.save_catalog(workspace, payload)
    view = store.view(workspace, filter_mode="all")
    return {"ok": True, "groups": view["groups"],
            "quick_links": catalog["quick_links"],
            "counts": view["counts"], "source_types": view["source_types"]}


def post_read(workspace: Workspace,
              payload: dict[str, Any] | None = None,
              query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    item_id = str(payload.get("item_id") or payload.get("id") or "").strip()
    if not item_id:
        raise store.FeedError("缺少 item_id 参数。")
    return store.mark_read(workspace, item_id,
                           read=payload.get("read") is not False)


def post_read_all(workspace: Workspace,
                  payload: dict[str, Any] | None = None,
                  query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    channel = str(payload.get("channel") or "").strip().lower()
    return store.mark_all_read(workspace, channel=channel)


def post_notify(workspace: Workspace,
                payload: dict[str, Any] | None = None,
                query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload if isinstance(payload, dict) else {}
    return store.ingest_notification(workspace, payload)


# ------------------------------------------------------------ 学年校历 ----
def get_academic_calendar(workspace: Workspace,
                          payload: dict[str, Any] | None = None,
                          query: dict[str, Any] | None = None
                          ) -> dict[str, Any]:
    return calendar.view_calendar(workspace)


def post_academic_calendar(workspace: Workspace,
                           payload: dict[str, Any] | None = None,
                           query: dict[str, Any] | None = None
                           ) -> dict[str, Any]:
    payload = payload or {}
    source = str(payload.get("source") or "manual").strip().lower()
    priority = payload.get("source_priority")
    try:
        priority = int(priority) if priority is not None else None
    except (TypeError, ValueError):
        raise calendar.CalendarError("source_priority 必须是 0–100 的整数。") \
            from None
    result = calendar.save_calendar(
        workspace, payload, source=source, source_priority=priority,
        force=payload.get("force") is True)
    if not result.get("ok"):
        result["error"] = {"code": result.get("code") or "calendar_protected",
                           "message": result.get("message") or "校历保存被拒绝。"}
    return result


def post_calendar_parse_image(workspace: Workspace,
                              payload: dict[str, Any] | None = None,
                              query: dict[str, Any] | None = None
                              ) -> dict[str, Any]:
    result = calendar.parse_image(workspace, payload or {})
    if not result.get("ok"):
        result["error"] = {"code": result.get("code") or "hook_failed",
                           "message": result.get("message")
                           or "照片解析不可用。"}
    return result


# ------------------------------------------------------------ 投递队列 ----
def get_delivery_queue(workspace: Workspace,
                       payload: dict[str, Any] | None = None,
                       query: dict[str, Any] | None = None) -> dict[str, Any]:
    return delivery.view_queue(
        workspace,
        status=_query_value(query, "status"),
        query=_query_value(query, "q"))


def post_delivery_queue(workspace: Workspace,
                        payload: dict[str, Any] | None = None,
                        query: dict[str, Any] | None = None
                        ) -> dict[str, Any]:
    saved = delivery.save_queue(workspace, payload or {})
    return {"ok": True, "summary": saved["summary"],
            "records": saved["records"], "updated_at": saved["updated_at"]}


# ------------------------------------------------------------ 快捷视图 ----
def get_widget(workspace: Workspace, payload: dict[str, Any] | None = None,
               query: dict[str, Any] | None = None) -> dict[str, Any]:
    widget_id = _query_value(query, "widget_id")
    widget = widgets.load_widget(workspace, widget_id)
    hooks = widgets.load_webhooks(workspace)
    hook = hooks.get(widget["id"]) or {}
    return {
        "ok": True,
        "widget": widget,
        "example": bool(widget.get("example")),
        "refresh": {
            "configured": bool(hook),
            "cooldown_sec": int(hook.get("cooldown_sec")
                                or widgets.DEFAULT_COOLDOWN_SEC),
        },
    }


def post_widget(workspace: Workspace,
                payload: dict[str, Any] | None = None,
                query: dict[str, Any] | None = None) -> dict[str, Any]:
    widget_id = _query_value(query, "widget_id")
    widget = widgets.save_widget(workspace, widget_id, payload or {})
    return {"ok": True, "widget": widget}


def post_widget_refresh(workspace: Workspace,
                        payload: dict[str, Any] | None = None,
                        query: dict[str, Any] | None = None
                        ) -> dict[str, Any]:
    widget_id = _query_value(query, "widget_id")
    result = widgets.refresh_widget(workspace, widget_id)
    if not result.get("ok"):
        result["error"] = {"code": result.get("code") or "refresh_failed",
                           "message": result.get("message")
                           or "刷新失败。"}
    return result


def gateway_feed(workspace: Workspace,
                 args: list[str] | None = None) -> dict[str, Any]:
    """微信 / 网关单篇转发：``/feed 标题 | 链接`` 写入第一条 local_push 信源。"""
    text = " ".join(str(item) for item in (args or [])
                    if str(item).strip()).strip()
    if not text:
        return {"ok": False, "message": FEED_USAGE, "result": {}}
    separator = "|" if "|" in text else ("｜" if "｜" in text else "")
    if separator:
        title, url = text.split(separator, 1)
    else:
        title, url = text, ""
    title = title.strip()[:200]
    url = store._safe_url(url.strip())
    if not title:
        return {"ok": False, "message": "标题不能为空。" + FEED_USAGE,
                "result": {}}
    catalog = store.load_catalog(workspace)
    sources = list(store._source_index(catalog).values())
    local_sources = [source for source in sources
                     if source["type"] == "local_push"]
    source = (local_sources or sources or [None])[0]
    if source is None:
        return {"ok": False, "message": "资讯目录为空，请先配置信源。",
                "result": {}}
    digest = hashlib.sha1(f"{title}|{url}".encode("utf-8")).hexdigest()[:14]
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    item = {
        "id": "feed-push-" + digest,
        "source_id": source["id"],
        "group_id": source["group_id"],
        "category": "通知",
        "title": title,
        "published_at": now,
        "event_time": "",
        "location": "",
        "deadline": "",
        "requires_signup": False,
        "summary": title,
        "url": url,
    }
    synced = store.sync_items(workspace, [item])
    return {"ok": True,
            "message": f"已加入资讯流：{title}"
                       + (f"\n原文：{url}" if url else ""),
            "result": {"item": item, "sync": synced}}
