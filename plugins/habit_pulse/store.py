# -*- coding: utf-8 -*-
"""Habit Pulse 数据层：习惯定义与打卡记录。

数据文件：``<工作区>/habits/habits.json``（原子写 + FileLock）。
只有启停状态在 ``state/plugins.json``；习惯数据与学习数据完全独立。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock

SCHEMA_VERSION = "1.0"
PERIODS = {"daily": "每天", "weekly": "每周"}
PERIOD_ALIASES = {
    "daily": "daily", "day": "daily", "每天": "daily", "每日": "daily",
    "weekly": "weekly", "week": "weekly", "每周": "weekly",
}
DATE_FMT = "%Y-%m-%d"
MAX_NAME_CHARS = 60
HEATMAP_DAYS = 56


class HabitError(ValueError):
    """可安全展示给用户的习惯操作错误。"""


def store_path(workspace) -> Path:
    return Path(workspace.root) / "habits" / "habits.json"


def _today(now: datetime | None = None) -> date:
    return (now or datetime.now()).date()


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _empty() -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "updated_at": "",
            "habits": [], "checkins": {}}


def _normalize_day(value: Any) -> str:
    text = str(value or "").strip()
    try:
        day = date.fromisoformat(text)
    except ValueError:
        raise HabitError(f"日期格式应为 YYYY-MM-DD：{text!r}") from None
    return day.isoformat()


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    habits = []
    for item in data.get("habits") or []:
        if not isinstance(item, dict):
            continue
        habit_id = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        period = str(item.get("period") or "daily").strip().lower()
        if not habit_id or not name:
            continue
        if period not in PERIODS:
            period = "daily"
        habits.append({
            "id": habit_id,
            "name": name[:MAX_NAME_CHARS],
            "period": period,
            "created_at": str(item.get("created_at") or ""),
            "archived": bool(item.get("archived")),
        })
    checkins: dict[str, list[str]] = {}
    raw_checkins = data.get("checkins")
    if isinstance(raw_checkins, dict):
        for habit_id, days in raw_checkins.items():
            if not isinstance(days, list):
                continue
            cleaned = []
            for value in days:
                try:
                    cleaned.append(_normalize_day(value))
                except HabitError:
                    continue
            checkins[str(habit_id)] = sorted(set(cleaned))
    return {"schema_version": SCHEMA_VERSION,
            "updated_at": str(data.get("updated_at") or ""),
            "habits": habits, "checkins": checkins}


def _lock(path: Path) -> FileLock:
    return FileLock(str(path) + ".lock", tag="habits", timeout=10.0)


def _save(path: Path, data: dict[str, Any], now: datetime | None = None) -> None:
    data["schema_version"] = SCHEMA_VERSION
    data["updated_at"] = _stamp(now)
    atomic_write_json(path, data)


def _active(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [habit for habit in data["habits"] if not habit.get("archived")]


def _find(data: dict[str, Any], ref: Any) -> dict[str, Any]:
    text = str(ref or "").strip()
    if not text:
        raise HabitError("请提供习惯名称或 ID。")
    folded = text.casefold()
    for habit in _active(data):
        if habit["id"] == text or habit["name"].casefold() == folded:
            return habit
    raise HabitError(f"未找到习惯：{text}")


def _next_id(data: dict[str, Any]) -> str:
    best = 0
    for habit in data["habits"]:
        suffix = str(habit.get("id") or "").rsplit("-", 1)[-1]
        if suffix.isdigit():
            best = max(best, int(suffix))
    return f"h-{best + 1:04d}"


def _streak_daily(days: list[str], today: date) -> int:
    present = set(days)
    cursor = today if today.isoformat() in present else today - timedelta(days=1)
    count = 0
    while cursor.isoformat() in present:
        count += 1
        cursor -= timedelta(days=1)
    return count


def _iso_week_key(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year:04d}-W{week:02d}"


def _streak_weekly(days: list[str], today: date) -> int:
    weeks = {_iso_week_key(date.fromisoformat(value)) for value in days}
    cursor = today
    if _iso_week_key(cursor) not in weeks:
        cursor -= timedelta(days=7)
    count = 0
    while _iso_week_key(cursor) in weeks:
        count += 1
        cursor -= timedelta(days=7)
    return count


def _week_window(today: date) -> tuple[date, date]:
    monday = today - timedelta(days=today.weekday())
    return monday, today


def _week_stats(habit: dict[str, Any], days: list[str],
                today: date) -> dict[str, Any]:
    start, end = _week_window(today)
    done = sum(1 for value in days
               if start <= date.fromisoformat(value) <= end)
    expected = (end - start).days + 1 if habit["period"] == "daily" else 1
    done = min(done, expected)
    rate = int(round(done * 100 / expected)) if expected else 0
    return {"done": done, "expected": expected, "rate": rate}


def _heatmap(data: dict[str, Any], today: date) -> list[dict[str, Any]]:
    start = today - timedelta(days=HEATMAP_DAYS - 1)
    habits = _active(data)
    rows = []
    cursor = start
    while cursor <= today:
        total = 0
        done = 0
        key = cursor.isoformat()
        for habit in habits:
            created = str(habit.get("created_at") or "")[:10]
            if created and created > key:
                continue
            total += 1
            if key in data["checkins"].get(habit["id"], []):
                done += 1
        ratio = int(round(done * 100 / total)) if total else 0
        rows.append({"date": key, "weekday": cursor.weekday(),
                     "done": done, "total": total, "rate": ratio})
        cursor += timedelta(days=1)
    return rows


def summary(workspace, *, now: datetime | None = None) -> dict[str, Any]:
    """习惯总览：今日状态、连续天数、本周达成率与近 8 周热力图。"""
    today = _today(now)
    data = _load(store_path(workspace))
    habits = []
    total_done = total_expected = today_done = 0
    for habit in _active(data):
        days = data["checkins"].get(habit["id"], [])
        week = _week_stats(habit, days, today)
        total_done += week["done"]
        total_expected += week["expected"]
        done_today = today.isoformat() in days
        if done_today:
            today_done += 1
        habits.append({
            "id": habit["id"],
            "name": habit["name"],
            "period": habit["period"],
            "period_label": PERIODS[habit["period"]],
            "done_today": done_today,
            "streak": (_streak_daily(days, today)
                       if habit["period"] == "daily"
                       else _streak_weekly(days, today)),
            "week_done": week["done"],
            "week_expected": week["expected"],
            "week_rate": week["rate"],
            "checkins_total": len(days),
        })
    week_rate = int(round(total_done * 100 / total_expected)) \
        if total_expected else 0
    return {
        "ok": True,
        "today": today.isoformat(),
        "habits": habits,
        "stats": {
            "done": today_done,
            "total": len(habits),
            "rate": int(round(today_done * 100 / len(habits))) if habits else 0,
        },
        "week": {"done": total_done, "expected": total_expected,
                 "rate": week_rate},
        "heatmap": _heatmap(data, today),
        "updated_at": data.get("updated_at") or "",
    }


def create(workspace, name: Any, period: Any = "daily", *,
           now: datetime | None = None) -> dict[str, Any]:
    title = str(name or "").strip()
    if not title:
        raise HabitError("习惯名称不能为空。")
    if len(title) > MAX_NAME_CHARS:
        raise HabitError(f"习惯名称最多 {MAX_NAME_CHARS} 个字符。")
    period_key = PERIOD_ALIASES.get(str(period or "daily").strip().lower())
    if period_key is None:
        raise HabitError("周期只支持 daily / weekly（每天 / 每周）。")
    path = store_path(workspace)
    with _lock(path):
        data = _load(path)
        if any(habit["name"].casefold() == title.casefold()
               for habit in _active(data)):
            raise HabitError(f"习惯「{title}」已存在。")
        habit = {
            "id": _next_id(data),
            "name": title,
            "period": period_key,
            "created_at": _stamp(now),
            "archived": False,
        }
        data["habits"].append(habit)
        _save(path, data, now)
    return habit


def checkin(workspace, ref: Any, *, day: Any = None,
            now: datetime | None = None) -> dict[str, Any]:
    today = _today(now)
    day_text = _normalize_day(day) if day else today.isoformat()
    target = date.fromisoformat(day_text)
    if target > today:
        raise HabitError("不能给未来的日期打卡。")
    path = store_path(workspace)
    with _lock(path):
        data = _load(path)
        habit = _find(data, ref)
        days = data["checkins"].setdefault(habit["id"], [])
        already = day_text in days
        if not already:
            days.append(day_text)
            days.sort()
            _save(path, data, now)
        streak = (_streak_daily(days, today)
                  if habit["period"] == "daily"
                  else _streak_weekly(days, today))
    return {
        "ok": True,
        "already": already,
        "habit": habit,
        "date": day_text,
        "streak": streak,
        "message": (f"「{habit['name']}」今天已经打过卡（连续 {streak} "
                    f"{'天' if habit['period'] == 'daily' else '周'}）"
                    if already else
                    f"已打卡：{habit['name']}（连续 {streak} "
                    f"{'天' if habit['period'] == 'daily' else '周'}）"),
    }
