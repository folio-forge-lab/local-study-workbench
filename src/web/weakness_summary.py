# -*- coding: utf-8 -*-
"""考前薄弱点快照读取：只读解析状态目录中的 exam_weakness_summary.json。

* 文件缺失 / 损坏 / 字段缺失时一律返回 ``ok: true`` 的空状态（``available: false``），
  绝不抛 500；
* 科目名、知识点标签、错误频次、正确率与速查摘要全部由快照文件动态提供，
  公开源码不硬编码任何学校或具体课程名称；
* 文件定位优先环境变量 ``WORKBENCH_EXAM_WEAKNESS_SUMMARY_FILE``，其次
  ``<data_dir>/../state/exam_weakness_summary.json``（生产 data_dir 为
  ``.../workbench_data``，自然解析到同级 ``.../state/exam_weakness_summary.json``）。
"""
from __future__ import annotations

import importlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

MAX_FILE_BYTES = 1024 * 1024
SUMMARY_RELPATH = Path("state") / "exam_weakness_summary.json"
SUMMARY_ENV_NAMES = (
    "WORKBENCH_EXAM_WEAKNESS_SUMMARY_FILE",
)


def resolve_weakness_summary_file(data_dir: str | Path) -> Path:
    for name in SUMMARY_ENV_NAMES:
        raw = (os.environ.get(name) or "").strip()
        if raw:
            return Path(raw).expanduser()
    root = Path(data_dir).expanduser().resolve()
    return root.parent / SUMMARY_RELPATH


def _iso(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).astimezone().isoformat(
            timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return ""


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(round(float(value))))
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any, limit: int = 240) -> str:
    text = " ".join(str(value or "").replace("\x00", " ").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _empty_payload(source: str, *, now_ts: float, message: str) -> dict[str, Any]:
    return {
        "ok": True,
        "available": False,
        "source": source,
        "generated_at": _iso(now_ts),
        "updated_at": "",
        "summary": {"subjects": 0, "weak_points": 0},
        "subjects": [],
        "message": message,
    }


def _normalize_point(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    kp = _text(raw.get("kp") or raw.get("label") or raw.get("name"), 120)
    if not kp:
        return None
    wrong = _safe_int(raw.get("wrong_count"), 0)
    attempts = max(wrong, _safe_int(raw.get("attempts"), 0))
    correct = _safe_int(raw.get("correct_count"), 0)
    if attempts and not correct:
        correct = max(0, attempts - wrong)
    accuracy = _safe_float(raw.get("accuracy"))
    if accuracy is None:
        accuracy = _safe_float(raw.get("accuracy_percent"))
        if accuracy is not None:
            accuracy = accuracy / 100.0
    if accuracy is None and attempts > 0:
        accuracy = max(0.0, min(1.0, (attempts - wrong) / attempts))
    if accuracy is not None:
        if accuracy > 1.0 and accuracy <= 100.0:
            accuracy = accuracy / 100.0
        accuracy = round(max(0.0, min(1.0, accuracy)), 4)
    percent = _safe_float(raw.get("accuracy_percent"))
    if percent is None and accuracy is not None:
        percent = round(accuracy * 100.0, 1)
    elif percent is not None:
        percent = round(max(0.0, percent), 1)
    summary = _text(raw.get("mistake_summary") or raw.get("quick_note")
                    or raw.get("summary") or raw.get("note"), 240)
    sources = raw.get("sources")
    if not isinstance(sources, list):
        sources = [str(raw.get("source") or "").strip()] if raw.get("source") else []
    sources = [str(item) for item in sources if str(item or "").strip()]
    return {
        "kp": kp,
        "label": kp,
        "wrong_count": wrong,
        "attempts": attempts,
        "accuracy": accuracy,
        "accuracy_percent": percent,
        "mistake_summary": summary,
        "summary": summary,
        "quick_note": summary,
        "last_practiced_at": _text(raw.get("last_practiced_at"), 60),
        "sources": sources,
    }


def _normalize_subject(raw: Any, index: int) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    name = _text(raw.get("course_name") or raw.get("display_name")
                 or raw.get("name") or raw.get("course_slug")
                 or raw.get("course_id"), 120)
    if not name:
        name = "未命名科目"
    slug = _text(raw.get("course_slug"), 80)
    course_id = _text(raw.get("course_id"), 80)
    points = []
    raw_points = raw.get("weak_points")
    if not isinstance(raw_points, list):
        raw_points = raw.get("points") if isinstance(raw.get("points"), list) else []
    for entry in raw_points:
        point = _normalize_point(entry)
        if point is not None:
            points.append(point)
    if not points:
        return None
    points.sort(key=lambda item: (
        -item["wrong_count"],
        -(item["accuracy"] if item["accuracy"] is not None else 2.0),
        item["kp"]))
    return {
        "id": slug or course_id or ("subject-%d" % (index + 1)),
        "course_id": course_id,
        "course_slug": slug,
        "course_name": name,
        "name": name,
        "weak_count": len(points),
        "weak_points": points,
        "updated_at": _text(raw.get("updated_at"), 60),
    }


def _now_moment(now: Any) -> datetime:
    if isinstance(now, datetime):
        moment = now
    elif now is None:
        moment = datetime.now()
    else:
        moment = datetime.fromtimestamp(float(now))
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment


def _default_live_provider() -> Callable[..., dict[str, Any]] | None:
    """懒加载 study_pack 实时聚合实现（插件不可用时返回 None）。"""
    try:
        from src.plugins.loader import ensure_plugins_package_path
        ensure_plugins_package_path()
    except Exception:  # noqa: BLE001 - 隔离环境无插件路径时直接跳过
        pass
    for module_name in ("plugins.study_pack.weakness",
                        "registry.bundles.study_pack.weakness"):
        try:
            module = importlib.import_module(module_name)
        except Exception:  # noqa: BLE001 - 插件缺失/损坏不阻断静态回退
            continue
        builder = getattr(module, "build_live_weakness_payload", None)
        if callable(builder):
            return builder
        builder = getattr(module, "build_weakness_summary", None)
        if callable(builder):
            return builder
    return None


def _call_live_provider(provider: Callable[..., Any], workspace: Any,
                        moment: datetime) -> Any:
    try:
        return provider(workspace, now=moment)
    except TypeError:
        try:
            return provider(workspace)
        except TypeError:
            return provider()
    except Exception:  # noqa: BLE001 - 实时聚合失败按空数据处理
        return None


def _normalize_live_subject(entry: Any, index: int
                            ) -> dict[str, Any] | None:
    subject = _normalize_subject(entry, index)
    if subject is None or not isinstance(entry, dict):
        return subject
    raw_points = entry.get("weak_points")
    extras: dict[str, dict[str, Any]] = {}
    if isinstance(raw_points, list):
        for raw_point in raw_points:
            if not isinstance(raw_point, dict):
                continue
            kp = _text(raw_point.get("kp") or raw_point.get("label")
                       or raw_point.get("name"), 120)
            if kp:
                extras.setdefault(kp.casefold(), raw_point)
    for out_point in subject["weak_points"]:
        raw_point = extras.get(str(out_point.get("kp") or "").casefold())
        if not raw_point:
            continue
        for key, value in raw_point.items():
            if key not in out_point:
                out_point[key] = value
    for key, value in entry.items():
        if key not in subject:
            subject[key] = value
    return subject


def _live_payload(provider: Callable[..., Any] | None, workspace: Any,
                  moment: datetime, now_ts: float
                  ) -> dict[str, Any] | None:
    if provider is None:
        return None
    raw = _call_live_provider(provider, workspace, moment)
    if not isinstance(raw, dict) or raw.get("ok") is False:
        return None
    if not raw.get("available"):
        return None
    raw_subjects = raw.get("subjects")
    if not isinstance(raw_subjects, list) or not raw_subjects:
        return None
    subjects: list[dict[str, Any]] = []
    for index, entry in enumerate(raw_subjects):
        subject = _normalize_live_subject(entry, index)
        if subject is not None:
            subjects.append(subject)
    if not subjects:
        return None
    subjects.sort(key=lambda item: (
        -sum(point["wrong_count"] for point in item["weak_points"]),
        -item["weak_count"],
        item["course_name"]))
    updated = _text(raw.get("updated_at"), 60)
    if not updated:
        updated = max((str(item.get("updated_at") or "")
                       for item in subjects), default="")
    total_points = sum(len(item["weak_points"]) for item in subjects)
    return {
        "ok": True,
        "available": True,
        "source": "live",
        "generated_at": _text(raw.get("generated_at"), 60)
        or _iso(now_ts),
        "updated_at": updated,
        "summary": {"subjects": len(subjects), "weak_points": total_points},
        "subjects": subjects,
        "message": "",
    }


def build_weakness_payload(path: str | Path, *, now: Any = None,
                           workspace: Any = None,
                           live_provider: Callable[..., Any] | None = None
                           ) -> dict[str, Any]:
    moment = _now_moment(now)
    now_ts = float(now) if isinstance(now, (int, float)) \
        and not isinstance(now, bool) else moment.timestamp()
    provider = live_provider
    if provider is None and workspace is not None:
        provider = _default_live_provider()
    live = _live_payload(provider, workspace, moment, now_ts)
    if live is not None:
        return live
    target = Path(path)
    try:
        if not target.is_file():
            return _empty_payload(
                "missing", now_ts=now_ts,
                message="考前薄弱点快照尚未生成")
        if target.stat().st_size > MAX_FILE_BYTES:
            return _empty_payload(
                "invalid", now_ts=now_ts,
                message="考前薄弱点快照过大，已忽略")
        payload = json.loads(target.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return _empty_payload("missing", now_ts=now_ts,
                              message="考前薄弱点快照尚未生成")
    except (OSError, ValueError):
        return _empty_payload("invalid", now_ts=now_ts,
                              message="考前薄弱点快照暂不可读")
    if not isinstance(payload, dict):
        return _empty_payload("invalid", now_ts=now_ts,
                              message="考前薄弱点快照格式不合法")
    subjects: list[dict[str, Any]] = []
    raw_subjects = payload.get("subjects")
    if isinstance(raw_subjects, list):
        for index, entry in enumerate(raw_subjects):
            subject = _normalize_subject(entry, index)
            if subject is not None:
                subjects.append(subject)
    if not subjects:
        empty = _empty_payload("empty", now_ts=now_ts,
                               message="暂无模考或错题薄弱点数据")
        empty["generated_at"] = _text(payload.get("generated_at"), 60) or empty[
            "generated_at"]
        empty["updated_at"] = _text(payload.get("updated_at"), 60)
        return empty
    subjects.sort(key=lambda item: (
        -sum(point["wrong_count"] for point in item["weak_points"]),
        -item["weak_count"],
        item["course_name"]))
    timestamps = [str(item.get("updated_at") or "") for item in subjects]
    updated = str(payload.get("updated_at") or payload.get("generated_at")
                  or "").strip()
    if not updated:
        updated = max((t for t in timestamps if t), default="")
    total_points = sum(len(item["weak_points"]) for item in subjects)
    return {
        "ok": True,
        "available": True,
        "source": "static",
        "generated_at": _text(payload.get("generated_at"), 60)
        or (_iso(now_ts) if updated else ""),
        "updated_at": updated,
        "summary": {"subjects": len(subjects), "weak_points": total_points},
        "subjects": subjects,
        "message": "",
    }


__all__ = [
    "resolve_weakness_summary_file",
    "build_weakness_payload",
]
