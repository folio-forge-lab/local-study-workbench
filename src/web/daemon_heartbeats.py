# -*- coding: utf-8 -*-
"""后台守护心跳聚合：读取外部守护脚本写入的 daemon_heartbeats.json 并计算健康态。

* 文件缺失 / 损坏 / 字段缺失时一律返回 ``ok: true`` 的空状态或占位记录，绝不抛 500；
* 健康态：上报 ``status=error`` -> ``error``；超时（距上次心跳超过
  ``next_expected_interval_sec × stale_multiplier`` 或缺少有效时间戳）-> ``stale``；
  其余为 ``healthy``；
* 节点清单（``expected``）与名称全部由心跳文件自身的 ``expected_daemons`` / ``daemons``
  提供，不在公开源码中写死任何外部仓库或任务名字面量；
* 只读，不修改外部状态文件；文件定位优先环境变量，其次
  ``<data_dir>/../state/daemon_heartbeats.json``（生产 data_dir 为
  ``.../workbench_data``，自然解析到同级 ``.../state/daemon_heartbeats.json``）。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

STALE_MULTIPLIER = 2.0
DEFAULT_INTERVAL_SEC = 300
MAX_FILE_BYTES = 512 * 1024
HEARTBEAT_RELPATH = Path("state") / "daemon_heartbeats.json"
HEARTBEAT_ENV_NAMES = (
    "WORKBENCH_DAEMON_HEARTBEATS_FILE",
)
LABEL_SUFFIXES = (
    ("_Bot_Tray", "托盘守护"),
    ("_Notes_Watcher", "笔记精编监听"),
    ("_Morning_Brief", "每日早报"),
)


def daemon_label(daemon_id: str) -> str:
    text = str(daemon_id or "").strip()
    for suffix, label in LABEL_SUFFIXES:
        if text.endswith(suffix):
            return label
    return text


def resolve_heartbeat_file(data_dir: str | Path) -> Path:
    for name in HEARTBEAT_ENV_NAMES:
        raw = (os.environ.get(name) or "").strip()
        if raw:
            return Path(raw).expanduser()
    root = Path(data_dir).expanduser().resolve()
    return root.parent / HEARTBEAT_RELPATH


def _iso(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).astimezone().isoformat(
            timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return ""


def _parse_timestamp(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if float(value) > 0 else None
    text = str(value).strip()
    if not text:
        return None
    candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        return datetime.fromisoformat(candidate).timestamp()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).timestamp()
        except ValueError:
            continue
    return None


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def _interval(value: Any) -> int:
    seconds = _safe_int(value, DEFAULT_INTERVAL_SEC)
    if seconds <= 0:
        seconds = DEFAULT_INTERVAL_SEC
    return max(1, min(seconds, 30 * 24 * 3600))


def _summary(value: Any, limit: int = 200) -> str:
    text = " ".join(str(value or "").replace("\x00", " ").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _normalize_daemon(daemon_id: str, raw: Any, *, now_ts: float,
                      missing: bool = False,
                      stale_multiplier: float = STALE_MULTIPLIER
                      ) -> dict[str, Any]:
    record = raw if isinstance(raw, dict) else {}
    last_run_at = str(record.get("last_run_at") or "").strip()
    ts = _parse_timestamp(last_run_at) if last_run_at else None
    if ts is None:
        ts = _parse_timestamp(record.get("last_run_ts"))
        if ts is not None and not last_run_at:
            last_run_at = _iso(ts)
    reported = str(record.get("status") or "").strip().lower()
    if reported not in ("ok", "warn", "error"):
        reported = ""
    interval = _interval(record.get("next_expected_interval_sec"))
    stale_after = max(1, int(round(interval * float(stale_multiplier))))
    if ts is None:
        age_sec = None
    else:
        age_sec = max(0, int(now_ts - ts)) if now_ts >= ts else 0
    if reported == "error":
        health = "error"
    elif ts is None or (now_ts - ts) > stale_after:
        health = "stale"
    else:
        health = "healthy"
    summary = _summary(record.get("summary"))
    is_missing = bool(missing or not record)
    if not summary:
        summary = "尚未收到心跳" if is_missing or health == "stale" else "无摘要"
    return {
        "id": daemon_id,
        "label": daemon_label(daemon_id),
        "status": health,
        "reported_status": reported or "unknown",
        "last_run_at": last_run_at,
        "last_run_ts": ts or 0,
        "duration_ms": max(0, _safe_int(record.get("duration_ms"), 0)),
        "summary": summary,
        "next_expected_interval_sec": interval,
        "stale_after_sec": stale_after,
        "age_sec": age_sec,
        "last_node": str(record.get("last_node") or "").strip()[:40],
        "missing": is_missing,
    }


def _empty_payload(source: str, *, now_ts: float,
                   message: str) -> dict[str, Any]:
    return {
        "ok": True,
        "available": False,
        "source": source,
        "generated_at": _iso(now_ts),
        "updated_at": "",
        "stale_multiplier": STALE_MULTIPLIER,
        "expected": [],
        "daemon_labels": {},
        "summary": {"total": 0, "healthy": 0, "stale": 0, "error": 0},
        "daemons": [],
        "message": message,
    }


def _expected_from_file(payload: dict[str, Any]) -> list[str]:
    raw = payload.get("expected_daemons")
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        key = str(item or "").strip()
        if key and key not in out:
            out.append(key)
    return out


def build_heartbeat_payload(path: str | Path, *, now: float | None = None,
                            stale_multiplier: float = STALE_MULTIPLIER
                            ) -> dict[str, Any]:
    target = Path(path)
    now_ts = time.time() if now is None else float(now)
    multiplier = max(1.0, float(stale_multiplier or STALE_MULTIPLIER))
    try:
        if not target.is_file():
            return _empty_payload(
                "missing", now_ts=now_ts,
                message="后台守护心跳文件尚未生成")
        if target.stat().st_size > MAX_FILE_BYTES:
            return _empty_payload(
                "invalid", now_ts=now_ts,
                message="后台守护心跳文件过大，已忽略")
        payload = json.loads(target.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return _empty_payload("missing", now_ts=now_ts,
                              message="后台守护心跳文件尚未生成")
    except (OSError, ValueError):
        return _empty_payload("invalid", now_ts=now_ts,
                              message="后台守护心跳文件暂不可读")
    if not isinstance(payload, dict):
        return _empty_payload("invalid", now_ts=now_ts,
                              message="后台守护心跳格式不合法")
    raw_daemons = payload.get("daemons")
    table: dict[str, Any] = {}
    if isinstance(raw_daemons, dict):
        table = {str(key): value for key, value in raw_daemons.items()
                 if isinstance(key, str) and key}
    elif isinstance(raw_daemons, list):
        for row in raw_daemons:
            if not isinstance(row, dict):
                continue
            key = str(row.get("id") or row.get("daemon") or "").strip()
            if key:
                table[key] = row
    else:
        expected_names = _expected_from_file(payload)
        for key in expected_names:
            if key in payload:
                table[key] = payload[key]
    expected = _expected_from_file(payload)
    ordered = list(expected)
    for key in table:
        if key not in ordered:
            ordered.append(key)
    if not ordered:
        return _empty_payload("empty", now_ts=now_ts,
                              message="后台守护心跳暂无记录")
    daemons: list[dict[str, Any]] = []
    for daemon_id in ordered:
        if daemon_id in table:
            daemons.append(_normalize_daemon(
                daemon_id, table[daemon_id], now_ts=now_ts,
                missing=False, stale_multiplier=multiplier))
        elif daemon_id in expected:
            daemons.append(_normalize_daemon(
                daemon_id, {}, now_ts=now_ts, missing=True,
                stale_multiplier=multiplier))
    if not daemons:
        return _empty_payload("empty", now_ts=now_ts,
                              message="后台守护心跳暂无记录")
    counts = {"total": len(daemons), "healthy": 0, "stale": 0, "error": 0}
    for row in daemons:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    file_updated = str(payload.get("updated_at") or "").strip()
    if not file_updated:
        stamps = [row["last_run_at"] for row in daemons if row["last_run_at"]]
        file_updated = max(stamps) if stamps else ""
    labels = {row["id"]: row["label"] for row in daemons}
    return {
        "ok": True,
        "available": True,
        "source": "file",
        "generated_at": _iso(now_ts),
        "updated_at": file_updated,
        "stale_multiplier": multiplier,
        "expected": expected or [row["id"] for row in daemons],
        "daemon_labels": labels,
        "summary": counts,
        "daemons": daemons,
        "message": "",
    }
