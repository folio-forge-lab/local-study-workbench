# -*- coding: utf-8 -*-
"""Habit Pulse HTTP / 动作处理器。"""
from __future__ import annotations

from typing import Any

from src.common.workspace import Workspace
from . import store


def get_habits(workspace: Workspace, payload: dict[str, Any] | None = None,
               query: dict[str, Any] | None = None) -> dict[str, Any]:
    return store.summary(workspace)


def post_create_habit(workspace: Workspace,
                      payload: dict[str, Any] | None = None,
                      query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    habit = store.create(workspace, payload.get("name"),
                         payload.get("period") or "daily")
    return {"ok": True, "habit": habit, "summary": store.summary(workspace)}


def post_checkin(workspace: Workspace,
                 payload: dict[str, Any] | None = None,
                 query: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    result = store.checkin(
        workspace, payload.get("habit_id") or payload.get("name"),
        day=payload.get("date"))
    result["summary"] = store.summary(workspace)
    return result


def action_checkin(workspace: Workspace,
                   args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    return store.checkin(
        workspace, args.get("habit_id") or args.get("name") or args.get("habit"),
        day=args.get("date"))
