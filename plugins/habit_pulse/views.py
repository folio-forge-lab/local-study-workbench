# -*- coding: utf-8 -*-
"""Habit Pulse 视图：今日习惯卡片与概览组件。"""
from __future__ import annotations

from . import store


def today_widget(workspace) -> dict:
    data = store.summary(workspace)
    stats = data.get("stats") or {}
    week = data.get("week") or {}
    items = []
    for habit in (data.get("habits") or [])[:6]:
        unit = "天" if habit["period"] == "daily" else "周"
        items.append({
            "title": f"{habit['name']} · {habit['period_label']}",
            "meta": f"连续 {habit['streak']} {unit} · 本周 {habit['week_rate']}%",
            "status": "green" if habit["done_today"] else "",
            "status_label": "已打卡" if habit["done_today"] else "待打卡",
            "habit_id": habit["id"],
        })
    return {
        "id": "today_habits",
        "title": "今日习惯",
        "tab": "habits",
        "stats": [
            {"label": "今日", "value": f"{stats.get('done', 0)}/"
                                    f"{stats.get('total', 0)}"},
            {"label": "本周达成", "value": f"{week.get('rate', 0)}%"},
        ],
        "items": items,
        "empty": "还没有习惯。去「习惯」页创建第一个每日或每周习惯。",
    }
