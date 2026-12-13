# -*- coding: utf-8 -*-
"""周期课表（Timetable）：按学期分桶的每周固定日程。

存储：``<工作区>/timetable.json``（唯一事实来源）

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-13T19:30:00+08:00",
  "semesters": {
    "2026-2027-fall": {"entries": [
      {"id": "tt-1a2b3c4d", "title": "高等数学（示例）", "space_id": "math-1",
       "weekday": 2, "start_time": "08:00", "end_time": "09:50",
       "location": "教一 101", "weeks": [11, 12, 13, 14, 15, 16], "note": ""}
    ]}
  }
}
```

* ``weekday`` 为 1–7（周一到周日）；``weeks`` 是生效教学周列表；
* 具体日期由学期注册表（``semesters.json``）的 ``start_date`` 计算：
  第 1 教学周从 start_date 当天（周一）开始；
* RFC 5545 输出用 ``RRULE:FREQ=WEEKLY;BYDAY=..;COUNT=..``，非连续周自动拆成多段；
* 读写都走 ``src/common/atomic.py`` + ``src/common/locking.py``。
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .atomic import atomic_write_json
from .locking import FileLock

TT_FILE = Path("timetable.json")
SCHEMA_VERSION = "1.0"
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
RANGE_RE = re.compile(r"(\d{1,2})\s*[-–—~至]\s*(\d{1,2})")
WEEKDAY_RRULE = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
WEEKDAY_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
MAX_WEEK = 30


class TimetableError(ValueError):
    """课表条目不合法（消息可直接展示给用户）。"""


def _stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def timetable_path(root: str | Path) -> Path:
    return Path(root) / TT_FILE


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


# ------------------------------------------------------------ 校验与读写 ----
def _clean_text(value: Any, limit: int = 120) -> str:
    return str(value or "").strip()[:limit]


def _norm_time(value: Any, label: str) -> str:
    text = str(value or "").strip()
    match = TIME_RE.match(text)
    if not match:
        raise TimetableError(f"{label}必须是 HH:MM（例如 08:00）：{text!r}")
    return "%02d:%s" % (int(match.group(1)), match.group(2))


def parse_weeks_text(text: Any) -> list[int]:
    """``11-16`` / ``11,13,15-16`` → [11,12,...]；空串返回空列表。"""
    raw = str(text or "").replace("，", ",").strip()
    if not raw:
        return []
    weeks: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        match = RANGE_RE.search(part)
        if match:
            low, high = int(match.group(1)), int(match.group(2))
            if low > high:
                low, high = high, low
            if high - low > MAX_WEEK:
                raise TimetableError(f"教学周区间过大：{part}")
            weeks.update(range(low, high + 1))
            continue
        if part.isdigit():
            weeks.add(int(part))
            continue
        raise TimetableError(f"无法识别的教学周写法：{part!r}")
    cleaned = sorted(w for w in weeks if 1 <= w <= MAX_WEEK)
    if not cleaned:
        raise TimetableError("教学周不能为空（例如 11-16）")
    return cleaned


def weeks_to_text(weeks: Iterable[int]) -> str:
    ordered = sorted({int(w) for w in weeks if 1 <= int(w) <= MAX_WEEK})
    if not ordered:
        return ""
    runs: list[str] = []
    start = prev = ordered[0]
    for week in ordered[1:]:
        if week == prev + 1:
            prev = week
            continue
        runs.append(f"{start}-{prev}" if prev > start else str(start))
        start = prev = week
    runs.append(f"{start}-{prev}" if prev > start else str(start))
    return ",".join(runs)


def normalize_entry(raw: Any, *, entry_id: str = "") -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TimetableError("课表条目必须是 JSON 对象。")
    title = _clean_text(raw.get("title"), 80)
    if not title:
        raise TimetableError("课程名称不能为空。")
    try:
        weekday = int(raw.get("weekday"))
    except (TypeError, ValueError):
        raise TimetableError("星期必须是 1-7 的整数。") from None
    if not 1 <= weekday <= 7:
        raise TimetableError("星期必须是 1-7 的整数。")
    start_time = _norm_time(raw.get("start_time"), "开始时间")
    end_time = _norm_time(raw.get("end_time"), "结束时间")
    if end_time <= start_time:
        raise TimetableError("结束时间必须晚于开始时间。")
    weeks_raw = raw.get("weeks")
    if isinstance(weeks_raw, str):
        weeks = parse_weeks_text(weeks_raw)
    elif isinstance(weeks_raw, list):
        weeks = []
        for item in weeks_raw:
            try:
                week = int(item)
            except (TypeError, ValueError):
                continue
            if 1 <= week <= MAX_WEEK:
                weeks.append(week)
        weeks = sorted(set(weeks))
        if not weeks:
            raise TimetableError("教学周不能为空（例如 11-16）")
    else:
        raise TimetableError("教学周必须是数组或 11-16 这样的文本。")
    return {
        "id": _clean_text(raw.get("id") or entry_id, 40)
        or "tt-" + secrets.token_hex(4),
        "title": title,
        "space_id": _clean_text(raw.get("space_id"), 64),
        "weekday": weekday,
        "start_time": start_time,
        "end_time": end_time,
        "location": _clean_text(raw.get("location"), 80),
        "weeks": weeks,
        "note": _clean_text(raw.get("note"), 200),
    }


def load_timetable(root: str | Path) -> dict[str, Any]:
    path = timetable_path(root)
    payload = _read_json(path, {})
    payload = payload if isinstance(payload, dict) else {}
    semesters_raw = payload.get("semesters")
    semesters_raw = semesters_raw if isinstance(semesters_raw, dict) else {}
    semesters: dict[str, dict[str, Any]] = {}
    for semester_id, bucket in semesters_raw.items():
        entry_rows = bucket.get("entries") if isinstance(bucket, dict) else []
        entries: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in entry_rows or []:
            try:
                entry = normalize_entry(raw)
            except TimetableError:
                continue
            if entry["id"] in seen:
                continue
            seen.add(entry["id"])
            entries.append(entry)
        semesters[str(semester_id)] = {"entries": entries}
    return {
        "schema_version": str(payload.get("schema_version") or SCHEMA_VERSION),
        "updated_at": str(payload.get("updated_at") or ""),
        "semesters": semesters,
    }


def save_timetable(root: str | Path, payload: dict[str, Any]) -> dict[str, Any]:
    path = timetable_path(root)
    data = {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _stamp(),
        "semesters": payload.get("semesters") or {},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="timetable", timeout=10.0):
        atomic_write_json(path, data)
    return data


def entries_for(root: str | Path, semester_id: str) -> list[dict[str, Any]]:
    data = load_timetable(root)
    bucket = data["semesters"].get(str(semester_id)) or {}
    return [dict(entry) for entry in bucket.get("entries") or []]


def upsert_entry(root: str | Path, semester_id: str, raw: Any) -> dict[str, Any]:
    entry = normalize_entry(raw)
    data = load_timetable(root)
    bucket = data["semesters"].setdefault(str(semester_id), {"entries": []})
    entries = bucket["entries"]
    for index, current in enumerate(entries):
        if current["id"] == entry["id"]:
            entries[index] = entry
            break
    else:
        entries.append(entry)
    entries.sort(key=lambda row: (row["weekday"], row["start_time"], row["title"]))
    save_timetable(root, data)
    return entry


def delete_entry(root: str | Path, semester_id: str, entry_id: str) -> bool:
    data = load_timetable(root)
    bucket = data["semesters"].get(str(semester_id))
    if not bucket:
        return False
    before = len(bucket["entries"])
    bucket["entries"] = [row for row in bucket["entries"]
                         if row["id"] != str(entry_id)]
    if len(bucket["entries"]) == before:
        return False
    save_timetable(root, data)
    return True


def import_entries(root: str | Path, semester_id: str, entries: list[Any],
                   *, replace: bool = False) -> dict[str, Any]:
    data = load_timetable(root)
    bucket = data["semesters"].setdefault(str(semester_id), {"entries": []})
    if replace:
        bucket["entries"] = []
    existing = {row["id"]: row for row in bucket["entries"]}
    added = updated = 0
    for raw in entries or []:
        try:
            entry = normalize_entry(raw)
        except TimetableError:
            continue
        if entry["id"] in existing:
            updated += 1
        else:
            added += 1
        existing[entry["id"]] = entry
    bucket["entries"] = sorted(existing.values(),
                               key=lambda row: (row["weekday"], row["start_time"],
                                                row["title"]))
    save_timetable(root, data)
    return {"added": added, "updated": updated,
            "total": len(bucket["entries"])}


# ------------------------------------------------------------ 日期计算 ----
def parse_start_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def monday_of_week(start: date, week: int) -> date:
    from datetime import timedelta
    return start + timedelta(days=7 * (max(1, int(week)) - 1))


def teaching_week_of(start: date | None, day: date) -> int | None:
    if start is None:
        return None
    return (day - start).days // 7 + 1


def week_runs(weeks: Iterable[int]) -> list[list[int]]:
    ordered = sorted({int(w) for w in weeks})
    runs: list[list[int]] = []
    for week in ordered:
        if runs and week == runs[-1][-1] + 1:
            runs[-1].append(week)
        else:
            runs.append([week])
    return runs


def entry_dates(entry: dict[str, Any], start: date | None) -> list[dict[str, Any]]:
    """条目在学期内的具体上课日期（按教学周展开）。"""
    if start is None:
        return []
    dates = []
    for week in entry.get("weeks") or []:
        day = monday_of_week(start, week)
        from datetime import timedelta
        day = day + timedelta(days=int(entry["weekday"]) - 1)
        dates.append({"date": day.isoformat(), "week": int(week)})
    return dates


def rrule_lines(entry: dict[str, Any], start: date | None) -> list[str]:
    """按连续周段生成 RRULE；单周不生成（VEVENT 本身就是一次）。"""
    if start is None:
        return []
    byday = WEEKDAY_RRULE[int(entry["weekday"]) - 1]
    lines = []
    for run in week_runs(entry.get("weeks") or []):
        if len(run) <= 1:
            continue
        lines.append("FREQ=WEEKLY;BYDAY=%s;COUNT=%d" % (byday, len(run)))
    return lines


def _entry_times(entry: dict[str, Any], day: date) -> tuple[datetime, datetime]:
    sh, sm = (int(part) for part in entry["start_time"].split(":"))
    eh, em = (int(part) for part in entry["end_time"].split(":"))
    return (datetime(day.year, day.month, day.day, sh, sm),
            datetime(day.year, day.month, day.day, eh, em))


def today_view(entries: list[dict[str, Any]], start: date | None,
               now: datetime | None = None) -> dict[str, Any]:
    """今日课表 + 当前/下一节高亮；没有今日后续课时向后找最近的下一节课。"""
    moment = now or datetime.now()
    today = moment.date()
    weekday = today.isoweekday()
    week = teaching_week_of(start, today)
    today_rows = []
    if week is not None and week >= 1:
        for entry in sorted(entries, key=lambda row: row["start_time"]):
            if int(entry["weekday"]) != weekday:
                continue
            if week not in (entry.get("weeks") or []):
                continue
            begin, end = _entry_times(entry, today)
            status = ("ongoing" if begin <= moment <= end
                      else "done" if end < moment else "upcoming")
            today_rows.append({"entry": entry, "status": status,
                               "start": begin.isoformat(timespec="minutes"),
                               "end": end.isoformat(timespec="minutes")})
    marked = False
    for row in today_rows:
        if row["status"] == "upcoming" and not marked:
            row["status"] = "next"
            marked = True
    nxt = None
    if start is not None:
        for offset in range(0, 22):
            from datetime import timedelta
            day = today + timedelta(days=offset)
            week_no = teaching_week_of(start, day)
            if week_no is None or week_no < 1:
                continue
            for entry in sorted(entries, key=lambda row: row["start_time"]):
                if int(entry["weekday"]) != day.isoweekday():
                    continue
                if week_no not in (entry.get("weeks") or []):
                    continue
                begin, end = _entry_times(entry, day)
                if end <= moment and offset == 0:
                    continue
                nxt = {"entry": entry, "date": day.isoformat(),
                       "start": begin.isoformat(timespec="minutes"),
                       "end": end.isoformat(timespec="minutes"),
                       "week": week_no}
                break
            if nxt:
                break
    return {"date": today.isoformat(), "weekday": weekday,
            "weekday_label": WEEKDAY_CN[weekday - 1],
            "teaching_week": week, "items": today_rows, "next": nxt}


# ------------------------------------------------------------ ICS 导入 ----
def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _prop_value(line: str) -> tuple[str, str]:
    name, _, value = line.partition(":")
    return name.split(";")[0].upper(), value


def _unescape_ics(value: str) -> str:
    return (value.replace("\\n", "\n").replace("\\N", "\n")
            .replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\"))


def _parse_dt(line: str) -> datetime | None:
    _, value = _prop_value(line)
    text = value.strip()
    utc = text.endswith("Z")
    text = text.rstrip("Z")
    for fmt in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M", "%Y%m%d"):
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if utc:
            dt = dt.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
        return dt
    return None


def parse_ics(text: str, *, semester_start: str | date | None = None
              ) -> list[dict[str, Any]]:
    """极简 ICS 导入：VEVENT + SUMMARY/LOCATION/DTSTART/DTEND/RRULE(WEEKLY)。"""
    start = parse_start_date(semester_start) if not isinstance(semester_start, date) \
        else semester_start
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in _unfold(text):
        upper = line.strip().upper()
        if upper == "BEGIN:VEVENT":
            current = {}
            continue
        if upper == "END:VEVENT":
            if current is not None:
                entry = _ics_entry(current, start)
                if entry is not None:
                    entries.append(entry)
            current = None
            continue
        if current is None:
            continue
        name, value = _prop_value(line)
        if name == "SUMMARY":
            current["title"] = _unescape_ics(value.strip())
        elif name == "LOCATION":
            current["location"] = _unescape_ics(value.strip())
        elif name == "DTSTART":
            current["dtstart"] = _parse_dt(line)
        elif name == "DTEND":
            current["dtend"] = _parse_dt(line)
        elif name == "RRULE":
            current["rrule"] = value.strip()
    return entries


def _ics_entry(raw: dict[str, Any], start: date | None) -> dict[str, Any] | None:
    begin = raw.get("dtstart")
    if not isinstance(begin, datetime):
        return None
    end = raw.get("dtend") if isinstance(raw.get("dtend"), datetime) else None
    title = _clean_text(raw.get("title"), 80) or "未命名课程"
    weeks: list[int] = []
    rrule = str(raw.get("rrule") or "")
    start_week = teaching_week_of(start, begin.date())
    count = 1
    match = re.search(r"COUNT=(\d+)", rrule, flags=re.IGNORECASE)
    if match:
        count = max(1, min(MAX_WEEK, int(match.group(1))))
    until = re.search(r"UNTIL=(\d{8})", rrule, flags=re.IGNORECASE)
    if "FREQ=WEEKLY" in rrule.upper() and start is not None and start_week:
        if until:
            try:
                until_day = datetime.strptime(until.group(1), "%Y%m%d").date()
                count = max(1, teaching_week_of(start, until_day) - start_week + 1)
            except ValueError:
                pass
        weeks = list(range(start_week, start_week + count))
    elif start_week:
        weeks = [start_week]
    else:
        weeks = [1]
    end_time = end.strftime("%H:%M") if end and end.date() == begin.date() \
        else (begin.replace(hour=min(23, begin.hour + 1)).strftime("%H:%M"))
    return normalize_entry({
        "title": title,
        "location": raw.get("location") or "",
        "weekday": begin.isoweekday(),
        "start_time": begin.strftime("%H:%M"),
        "end_time": end_time,
        "weeks": weeks,
        "note": "ICS 导入",
    })


def import_json(text: str) -> list[Any]:
    payload = json.loads(text)
    if isinstance(payload, dict):
        payload = payload.get("entries") or payload.get("timetable") or []
    if not isinstance(payload, list):
        raise TimetableError("JSON 导入需要条目数组，或 {\"entries\": [...]}。")
    return payload


def view_payload(root: str | Path, semester_id: str,
                 start_date: str | date | None, *, now: datetime | None = None
                 ) -> dict[str, Any]:
    """API/界面共用的课表视图：条目 + 展开日期 + RRULE + 今日高亮。"""
    start = start_date if isinstance(start_date, date) else parse_start_date(start_date)
    entries = entries_for(root, semester_id)
    rows = []
    for entry in entries:
        row = dict(entry)
        row["weeks_text"] = weeks_to_text(entry["weeks"])
        row["weekday_label"] = WEEKDAY_CN[int(entry["weekday"]) - 1]
        row["dates"] = entry_dates(entry, start)
        row["rrule"] = rrule_lines(entry, start)
        rows.append(row)
    return {
        "ok": True,
        "semester": semester_id,
        "start_date": start.isoformat() if start else "",
        "entries": rows,
        "today": today_view(entries, start, now),
        "generated_at": _stamp(),
    }
