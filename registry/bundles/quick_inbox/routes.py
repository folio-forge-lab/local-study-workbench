# -*- coding: utf-8 -*-
"""灵感剪藏 HTTP 接口。"""
from __future__ import annotations

from typing import Any

from src.common.workspace import Workspace
from . import store


def _query_value(query: dict[str, Any] | None, key: str) -> str:
    raw = (query or {}).get(key)
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw or "").strip()


def _query_limit(query: dict[str, Any] | None) -> int | None:
    raw = _query_value(query, "limit")
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def get_clips(workspace: Workspace, payload: dict[str, Any] | None = None,
              query: dict[str, Any] | None = None) -> dict[str, Any]:
    include_archived = _query_value(query, "include_archived").lower() in (
        "1", "true", "yes")
    clips = store.list_clips(
        workspace, _query_value(query, "q"),
        include_archived=include_archived, limit=_query_limit(query))
    return {"ok": True, "clips": clips,
            "include_archived": include_archived}


def post_create_clip(workspace: Workspace,
                     payload: dict[str, Any] | None = None,
                     query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    clip = store.create(workspace, payload.get("content"),
                        tags=payload.get("tags"),
                        title=payload.get("title"),
                        semester=payload.get("semester") or "")
    return {"ok": True, "clip": clip, "message": "已保存剪藏。"}


def post_archive_clip(workspace: Workspace,
                      payload: dict[str, Any] | None = None,
                      query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    clip = store.archive(workspace, payload.get("id"),
                         payload.get("archived", True))
    state = "归档" if clip["archived"] else "恢复"
    return {"ok": True, "clip": clip, "message": f"已{state}剪藏。"}


def post_save_to_space(workspace: Workspace,
                       payload: dict[str, Any] | None = None,
                       query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    return store.to_space(
        workspace, payload.get("id"),
        payload.get("space") or payload.get("space_slug"),
        semester=payload.get("semester") or "")


def post_to_ddl(workspace: Workspace,
                payload: dict[str, Any] | None = None,
                query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    return store.to_ddl(workspace, payload.get("id"), payload)


def post_to_note(workspace: Workspace,
                 payload: dict[str, Any] | None = None,
                 query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    return store.to_note(
        workspace, payload.get("id"),
        payload.get("space") or payload.get("space_slug"),
        semester=payload.get("semester") or "")
