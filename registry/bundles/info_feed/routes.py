# -*- coding: utf-8 -*-
"""资讯与公告聚合 HTTP 接口。"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from src.common.workspace import Workspace
from . import store

FEED_USAGE = "用法：/feed <标题> | <链接>"


def _query_value(query: dict[str, Any] | None, name: str) -> str:
    values = (query or {}).get(name) or [""]
    return str(values[0] if isinstance(values, list) else values).strip()


def get_feed(workspace: Workspace, payload: dict[str, Any] | None = None,
             query: dict[str, Any] | None = None) -> dict[str, Any]:
    return store.view(
        workspace,
        filter_mode=_query_value(query, "filter") or "subscribed",
        query=_query_value(query, "q"))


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
