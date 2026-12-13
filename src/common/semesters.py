# -*- coding: utf-8 -*-
"""学期注册表：工作区顶层学期维度、活跃学期与教学周计算。

``<data_dir>/semesters.json`` 是唯一事实来源：

```json
{
  "schema_version": "1.0",
  "active": "2026-2027-fall",
  "semesters": [
    {"id": "2026-2027-fall", "display_name": "2026-2027 秋季学期",
     "start_date": "2026-09-07", "aliases": ["2026-fall"]}
  ]
}
```

* 学期 id 规则与小写 slug 一致；`aliases` 用于兼容历史 ``course.semester`` 值；
* 未显式创建注册表时，按 ``courses.json`` 中学期字段自动推导，保证旧工作区可读；
* 教学周按 ``start_date`` 与当前日期计算，未配置起始日期时返回 ``None``。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from .atomic import atomic_write_json

SEMESTERS_FILE = "semesters.json"
SCHEMA_VERSION = "1.0"
DEFAULT_SEMESTER_ID = "current"
DEFAULT_DISPLAY_NAME = "当前学期"
SEMESTER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class SemesterError(RuntimeError):
    """学期注册表不合法。"""


def _now_stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None


def normalize_id(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if not SEMESTER_ID_RE.match(text):
        raise SemesterError(
            f"学期标识非法：{text!r}（小写字母/数字开头，可含 . _ -，长度 1-64）")
    return text


def normalize_id_safe(value: Any) -> str:
    """宽松版 id 规范化：非法值视为空（旧数据中的自由文本学期名）。"""
    try:
        return normalize_id(value)
    except SemesterError:
        return ""


def normalize_date(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        date.fromisoformat(text[:10])
    except ValueError:
        raise SemesterError(f"学期起始日期必须是 YYYY-MM-DD：{text!r}") from None
    return text[:10]


def _binding_semester(binding: Any) -> str:
    raw = getattr(binding, "semester", "")
    if not raw and isinstance(binding, Mapping):
        raw = binding.get("semester")
    try:
        return normalize_id(raw)
    except SemesterError:
        return ""


def build_default(bindings: Iterable[Any] = ()) -> dict[str, Any]:
    """按课程绑定推导默认注册表；旧工作区无需手工迁移即可读。"""
    counts: dict[str, int] = {}
    for binding in bindings or ():
        semester = _binding_semester(binding)
        if semester:
            counts[semester] = counts.get(semester, 0) + 1
    if counts:
        active = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]
    else:
        active = DEFAULT_SEMESTER_ID
    semesters = [
        {
            "id": semester,
            "display_name": semester,
            "start_date": "",
            "aliases": [],
            "status": "active" if semester == active else "archived",
        }
        for semester in sorted(counts)
    ]
    if not semesters:
        semesters = [{
            "id": DEFAULT_SEMESTER_ID,
            "display_name": DEFAULT_DISPLAY_NAME,
            "start_date": "",
            "aliases": [],
            "status": "active",
        }]
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _now_stamp(),
        "active": active,
        "semesters": semesters,
    }


def _normalize_entry(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    try:
        semester_id = normalize_id(raw.get("id"))
    except SemesterError:
        return None
    if not semester_id:
        return None
    aliases = []
    for alias in raw.get("aliases") or []:
        try:
            value = normalize_id(alias)
        except SemesterError:
            continue
        if value and value != semester_id:
            aliases.append(value)
    return {
        "id": semester_id,
        "display_name": str(raw.get("display_name") or semester_id).strip()
        or semester_id,
        "start_date": normalize_date(raw.get("start_date")),
        "aliases": aliases,
        "status": str(raw.get("status") or "").strip() or "active",
    }


def normalize_registry(payload: Any, bindings: Iterable[Any] = ()) -> dict[str, Any]:
    fallback = build_default(bindings)
    if not isinstance(payload, Mapping):
        return fallback
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in payload.get("semesters") or []:
        entry = _normalize_entry(raw)
        if entry is None or entry["id"] in seen:
            continue
        seen.add(entry["id"])
        entries.append(entry)
    if not entries:
        return fallback
    try:
        active = normalize_id(payload.get("active")) or entries[0]["id"]
    except SemesterError:
        active = entries[0]["id"]
    if active not in {entry["id"] for entry in entries}:
        active = entries[0]["id"]
    for entry in entries:
        entry["status"] = "active" if entry["id"] == active else "archived"
    return {
        "schema_version": str(payload.get("schema_version") or SCHEMA_VERSION),
        "updated_at": str(payload.get("updated_at") or _now_stamp()),
        "active": active,
        "semesters": entries,
    }


def registry_path(root: str | Path) -> Path:
    return Path(root) / SEMESTERS_FILE


def load_registry(root: str | Path, bindings: Iterable[Any] = (), *,
                  create: bool = False) -> dict[str, Any]:
    target = registry_path(root)
    payload = _read_json(target) if target.is_file() else None
    registry = normalize_registry(payload, bindings)
    if create and not target.is_file():
        save_registry(root, registry)
    return registry


def save_registry(root: str | Path, registry: Mapping[str, Any]) -> dict[str, Any]:
    normalized = normalize_registry(registry)
    normalized["updated_at"] = _now_stamp()
    atomic_write_json(registry_path(root), normalized)
    return normalized


def resolve_id(registry: Mapping[str, Any], value: Any = "") -> str:
    """把 id / 别名解析为规范学期 id；未知值原样返回（供导入时登记）。"""
    try:
        wanted = normalize_id(value)
    except SemesterError:
        return str(value or "").strip()
    if not wanted:
        return str(registry.get("active") or DEFAULT_SEMESTER_ID)
    for entry in registry.get("semesters") or []:
        if entry["id"] == wanted or wanted in (entry.get("aliases") or []):
            return entry["id"]
    return wanted


def find_entry(registry: Mapping[str, Any], value: Any) -> dict[str, Any] | None:
    wanted = resolve_id(registry, value)
    for entry in registry.get("semesters") or []:
        if entry["id"] == wanted:
            return dict(entry)
    return None


def semester_ids(registry: Mapping[str, Any]) -> list[str]:
    return [entry["id"] for entry in registry.get("semesters") or []]


def ensure_semester(registry: dict[str, Any], semester_id: Any, *,
                    display_name: str = "", start_date: str = "",
                    aliases: Iterable[Any] = ()) -> tuple[dict[str, Any], bool]:
    """登记学期（存在则原样返回）；返回 (entry, created)。"""
    wanted = normalize_id(semester_id)
    if not wanted:
        raise SemesterError("学期标识不能为空。")
    for entry in registry.get("semesters") or []:
        if entry["id"] == wanted:
            return entry, False
    entry = {
        "id": wanted,
        "display_name": str(display_name or wanted).strip() or wanted,
        "start_date": normalize_date(start_date),
        "aliases": [normalize_id(alias) for alias in aliases
                    if normalize_id(alias) and normalize_id(alias) != wanted],
        "status": "archived",
    }
    registry.setdefault("semesters", []).append(entry)
    return entry, True


def set_active(registry: dict[str, Any], value: Any) -> dict[str, Any]:
    wanted = resolve_id(registry, value)
    if not any(entry["id"] == wanted for entry in registry.get("semesters") or []):
        raise SemesterError(f"学期不存在：{value!r}")
    registry["active"] = wanted
    for entry in registry.get("semesters") or []:
        entry["status"] = "active" if entry["id"] == wanted else "archived"
    return registry


def update_semester(registry: dict[str, Any], value: Any, *,
                    display_name: str | None = None,
                    start_date: str | None = None,
                    aliases: Iterable[Any] | None = None,
                    ) -> dict[str, Any]:
    entry = find_entry(registry, value)
    if entry is None:
        raise SemesterError(f"学期不存在：{value!r}")
    if display_name is not None:
        entry["display_name"] = str(display_name).strip() or entry["id"]
    if start_date is not None:
        entry["start_date"] = normalize_date(start_date)
    if aliases is not None:
        cleaned = []
        for alias in aliases:
            try:
                alias_id = normalize_id(alias)
            except SemesterError:
                continue
            if alias_id and alias_id != entry["id"]:
                cleaned.append(alias_id)
        entry["aliases"] = cleaned
    for index, item in enumerate(registry.get("semesters") or []):
        if item["id"] == entry["id"]:
            registry["semesters"][index] = entry
            break
    return entry


def teaching_week(start_date: str, now: datetime | date | None = None) -> int | None:
    """按起始日期计算教学周（第 1 周从 start_date 当天开始）。"""
    if not start_date:
        return None
    try:
        start = date.fromisoformat(str(start_date)[:10])
    except ValueError:
        return None
    today = now.date() if isinstance(now, datetime) else (now or date.today())
    delta = (today - start).days
    if delta < 0:
        return 0
    return delta // 7 + 1


def semester_view(registry: Mapping[str, Any], *,
                  now: datetime | date | None = None) -> dict[str, Any]:
    active = str(registry.get("active") or DEFAULT_SEMESTER_ID)
    rows = []
    for entry in registry.get("semesters") or []:
        row = dict(entry)
        row["active"] = entry["id"] == active
        row["teaching_week"] = teaching_week(entry.get("start_date", ""), now)
        rows.append(row)
    return {
        "schema_version": str(registry.get("schema_version") or SCHEMA_VERSION),
        "active": active,
        "semesters": rows,
        "generated_at": _now_stamp(),
    }
