# -*- coding: utf-8 -*-
"""Habit Pulse 网关快捷指令：/habit。"""
from __future__ import annotations

from typing import Any

from . import store

USAGE = ("用法：/habit [list|new <名称> [daily|weekly]|done <名称>|stats]\n"
         "示例：/habit new 晨跑 daily ｜ /habit done 晨跑 ｜ /habit list")


def _summary_message(data: dict[str, Any]) -> str:
    stats = data.get("stats") or {}
    week = data.get("week") or {}
    lines = [f"今日习惯：{stats.get('done', 0)}/{stats.get('total', 0)}"
             f"｜本周达成 {week.get('rate', 0)}%"]
    for habit in data.get("habits") or []:
        unit = "天" if habit["period"] == "daily" else "周"
        mark = "✓" if habit["done_today"] else "○"
        lines.append(f"{mark} {habit['name']}（{habit['period_label']}）· "
                     f"连续 {habit['streak']} {unit} · 本周 {habit['week_rate']}%")
    if len(lines) == 1:
        lines.append("还没有习惯。用 /habit new <名称> [daily|weekly] 创建。")
    return "\n".join(lines)


def gateway_command(workspace, args: list[str] | None = None) -> dict[str, Any]:
    argv = [str(item) for item in (args or []) if str(item).strip()]
    action = argv[0].lower() if argv else "list"
    if action in ("list", "today", "ls"):
        data = store.summary(workspace)
        return {"ok": True, "message": _summary_message(data), "result": data}
    if action in ("new", "add", "create"):
        tokens = argv[1:]
        period = "daily"
        if tokens and tokens[-1].lower() in store.PERIOD_ALIASES:
            period = tokens.pop()
        name = " ".join(tokens).strip()
        if not name:
            return {"ok": False, "message": "请给出习惯名称。\n" + USAGE,
                    "result": {}}
        habit = store.create(workspace, name, period)
        data = store.summary(workspace)
        return {"ok": True,
                "message": f"已创建习惯：{habit['name']}（{store.PERIODS[habit['period']]}）",
                "result": data}
    if action in ("done", "check", "checkin", "打卡"):
        ref = " ".join(argv[1:]).strip()
        if not ref:
            return {"ok": False, "message": "请给出习惯名称或 ID。\n" + USAGE,
                    "result": {}}
        result = store.checkin(workspace, ref)
        result["summary"] = store.summary(workspace)
        return {"ok": True, "message": result["message"], "result": result}
    if action in ("stats", "stat", "统计"):
        data = store.summary(workspace)
        lines = [f"本周达成率：{(data.get('week') or {}).get('rate', 0)}%"]
        for habit in data.get("habits") or []:
            lines.append(f"- {habit['name']}：本周 {habit['week_rate']}% · "
                         f"连续 {habit['streak']} · 累计 {habit['checkins_total']} 次")
        return {"ok": True, "message": "\n".join(lines), "result": data}
    return {"ok": False, "message": "未知子命令。\n" + USAGE, "result": {}}
