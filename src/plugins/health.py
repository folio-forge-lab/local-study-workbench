# -*- coding: utf-8 -*-
"""宿主 + 插件健康监控：动态探针注册与聚合。

* 宿主固定注册 2 项基础探针：本地网关与 SQLite/FTS5 存储、Core 引擎衔接；
* 已启用插件按 ``plugin.json`` 的 ``health_checks`` 动态加入，数量随启停变化；
* 插件可在生命周期钩子中通过 ``host_api.report_health(...)`` 上报心跳，
  宿主也可调用插件声明的 ``handler`` 做实时探测；
* 上报记录持久化在 ``<工作区>/state/health_reports.json``。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..common.studio import (
    STUDIO_HOME_ENV,
    find_launcher,
    probe_studio,
    studio_url,
)

HEALTH_FILE = Path("state") / "health_reports.json"
EXTERNAL_FILE = Path("state") / "health_external.json"
CORE_STATUS_FILE = Path("state") / "core_engine_status.json"
SCHEMA_VERSION = "1.0"
STATUSES = ("healthy", "degraded", "stale", "error")
PROBE_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
DEFAULT_TTL_SEC = 900
MIN_TTL_SEC = 30
MAX_TTL_SEC = 7 * 24 * 3600
MAX_EXTERNAL_PROBES = 100
CORE_FAILURE_WINDOW_SEC = 24 * 3600


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).astimezone().isoformat(timespec="seconds")


def _normalize_status(value: Any, default: str = "stale") -> str:
    text = str(value or "").strip().lower()
    return text if text in STATUSES else default


def _path(root: str | Path) -> Path:
    return Path(root) / HEALTH_FILE


def _read(root: str | Path) -> dict[str, Any]:
    try:
        payload = json.loads(_path(root).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    plugins = payload.get("plugins")
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": str(payload.get("updated_at") or ""),
        "plugins": dict(plugins) if isinstance(plugins, Mapping) else {},
    }


def load_reports(root: str | Path) -> dict[str, dict[str, dict[str, Any]]]:
    return _read(root)["plugins"]


def write_report(root: str | Path, plugin_id: str, check_id: str, *,
                 status: str, summary: str = "",
                 metrics: Mapping[str, Any] | None = None) -> dict[str, Any]:
    record = {
        "status": _normalize_status(status),
        "summary": str(summary or "")[:500],
        "metrics": dict(metrics or {}),
        "reported_at": _stamp(),
    }
    path = _path(root)
    with FileLock(str(path) + ".lock", tag="plugin-health", timeout=10.0):
        payload = _read(root)
        plugins = payload["plugins"]
        plugin_reports = plugins.get(plugin_id)
        plugin_reports = dict(plugin_reports) if isinstance(
            plugin_reports, Mapping) else {}
        plugin_reports[check_id] = record
        plugins[plugin_id] = plugin_reports
        atomic_write_json(path, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "plugins": plugins,
        })
    return record


class HostApi:
    """交给插件的宿主 API 句柄：健康上报与通用待办写入。"""

    def __init__(self, workspace_root: str | Path, plugin_id: str,
                 registry: Any = None) -> None:
        self.workspace_root = str(workspace_root)
        self.plugin_id = str(plugin_id)
        self.registry = registry

    def report_health(self, check_id: Any, status: Any, summary: str = "",
                      metrics: Mapping[str, Any] | None = None
                      ) -> dict[str, Any]:
        check = str(check_id or "").strip()
        if not check:
            raise ValueError("report_health 需要 check_id。")
        return write_report(self.workspace_root, self.plugin_id, check,
                            status=status, summary=summary, metrics=metrics)

    def add_ddl(self, *, title: str, due: str, note: str = "",
                link: str = "", course: str = "", semester: str = "",
                source_label: str = "", start_at: str = "",
                kind: str = "", time_precision: str = "",
                location: str = "", place: str = "") -> dict[str, Any]:
        """通过宿主待办状态机写入一条 DDL，并广播 ``ddl.added`` 事件。"""
        from ..planner.ddl import add_ddl

        item = add_ddl(
            Path(self.workspace_root) / "ddls.json",
            course=str(course or ""), title=str(title or ""),
            due=str(due or ""), start_at=str(start_at or ""),
            kind=str(kind or ""), time_precision=str(time_precision or ""),
            place=str(place or ""), location=str(location or ""),
            note=str(note or ""),
            link=str(link or ""), semester=str(semester or ""),
            source_label=str(source_label or f"plugin:{self.plugin_id}"))
        if self.registry is not None:
            try:
                self.registry.notify_event("ddl.added", {
                    "id": item.get("id"), "title": item.get("title"),
                    "due": item.get("due"), "start_at": item.get("start_at"),
                    "course": item.get("course"),
                    "source": self.plugin_id,
                })
            except Exception:  # noqa: BLE001 - 广播失败不得回滚写入
                pass
        return item


# -------------------------------------------------------- 外部连接器探针 ----
def _external_path(root: str | Path) -> Path:
    return Path(root) / EXTERNAL_FILE


def _external_read(root: str | Path) -> dict[str, Any]:
    try:
        payload = json.loads(
            _external_path(root).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    probes = payload.get("probes")
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": str(payload.get("updated_at") or ""),
        "probes": dict(probes) if isinstance(probes, Mapping) else {},
    }


def _parse_iso(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _aware_pair(left: datetime, right: datetime) -> tuple[datetime, datetime]:
    if (left.tzinfo is None) != (right.tzinfo is None):
        return left.replace(tzinfo=None), right.replace(tzinfo=None)
    return left, right


def _ttl(value: Any) -> int:
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return DEFAULT_TTL_SEC
    return max(MIN_TTL_SEC, min(MAX_TTL_SEC, seconds))


def _external_item(probe_id: str, raw: Mapping[str, Any],
                   now: datetime) -> dict[str, Any]:
    status = _normalize_status(raw.get("status"), "stale")
    summary = str(raw.get("summary") or "")
    expires = _parse_iso(raw.get("expires_at"))
    expired = False
    if expires is not None:
        left, right = _aware_pair(expires, now)
        expired = left <= right
    if expired:
        status = "stale"
        ttl_seconds = raw.get("ttl_seconds") or DEFAULT_TTL_SEC
        summary = (f"心跳超时（TTL {ttl_seconds}s，最后上报 "
                   f"{raw.get('reported_at') or '未知'}），等待连接器续报。")
    return {
        "id": probe_id,
        "scope": "external",
        "plugin_id": "",
        "group": str(raw.get("group") or "external"),
        "label": str(raw.get("label") or probe_id),
        "status": status,
        "summary": summary[:500],
        "metrics": dict(raw.get("metrics") or {}),
        "last_at": str(raw.get("reported_at") or ""),
        "expires_at": str(raw.get("expires_at") or ""),
        "ttl_seconds": int(raw.get("ttl_seconds") or DEFAULT_TTL_SEC),
        "live": False,
    }


def load_external_probes(root: str | Path, *,
                         now: datetime | None = None) -> list[dict[str, Any]]:
    moment = now or datetime.now()
    payload = _external_read(root)
    rows = [_external_item(probe_id, raw, moment)
            for probe_id, raw in sorted(payload["probes"].items())
            if isinstance(raw, Mapping)]
    return rows


def register_external_probes(root: str | Path,
                             probes: Iterable[Mapping[str, Any]], *,
                             now: datetime | None = None
                             ) -> list[dict[str, Any]]:
    """注册 / 续报外部连接器探针；同一 probe_id 覆盖并刷新 TTL。"""
    moment = now or datetime.now()
    stamp = _stamp(moment)
    accepted: list[dict[str, Any]] = []
    path = _external_path(root)
    with FileLock(str(path) + ".lock", tag="external-health", timeout=10.0):
        payload = _external_read(root)
        store = payload["probes"]
        for raw in probes:
            if not isinstance(raw, Mapping):
                continue
            probe_id = str(raw.get("probe_id")
                           or raw.get("id") or "").strip()
            if not PROBE_ID_RE.match(probe_id):
                raise ValueError(
                    f"外部探针 probe_id 非法：{probe_id!r}"
                    "（小写字母开头，可含 . _ -，长度 1-64）")
            ttl_seconds = _ttl(raw.get("ttl_seconds"))
            expires = moment + timedelta(seconds=ttl_seconds)
            record = {
                "label": str(raw.get("label") or probe_id).strip()
                or probe_id,
                "group": str(raw.get("group") or "external").strip()
                or "external",
                "status": _normalize_status(raw.get("status"), "stale"),
                "summary": str(raw.get("summary") or "")[:500],
                "metrics": dict(raw.get("metrics") or {})
                if isinstance(raw.get("metrics"), Mapping) else {},
                "reported_at": str(raw.get("reported_at") or stamp),
                "expires_at": _stamp(expires),
                "ttl_seconds": ttl_seconds,
            }
            store[probe_id] = record
            accepted.append({"probe_id": probe_id, **record})
        if len(store) > MAX_EXTERNAL_PROBES:
            ordered = sorted(store.items(),
                             key=lambda item: str(
                                 item[1].get("reported_at") or ""),
                             reverse=True)
            store = dict(ordered[:MAX_EXTERNAL_PROBES])
            payload["probes"] = store
        atomic_write_json(path, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": stamp,
            "probes": store,
        })
    return accepted


# ------------------------------------------------------------ 基础探针 ----
def _gateway_configured(workspace) -> bool:
    """网关是可选的本地伴生服务：按 Token / 配置判断是否已接线（不发网络请求）。"""
    if os.environ.get("STUDY_GATEWAY_TOKEN", "").strip():
        return True
    config = workspace.workspace.get("gateway")
    if isinstance(config, dict) and str(config.get("token") or "").strip():
        return True
    state_dir = Path(workspace.root) / "state"
    if (state_dir / "gateway_token.txt").is_file():
        return True
    heartbeat = state_dir / "gateway_heartbeat.json"
    try:
        payload = json.loads(heartbeat.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(payload, dict) and \
        payload.get("service") == "folioforge-gateway"


def _probe_storage(workspace, now: datetime) -> dict[str, Any]:
    root = Path(workspace.root)
    writable = False
    state_dir = root / "state"
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=str(state_dir), prefix=".health-",
                                         delete=True):
            writable = True
    except OSError:
        writable = False
    fts_total = 0
    fts_ok = 0
    broken: list[str] = []
    for binding in workspace.all_courses:
        try:
            db_path = workspace.paths(binding.course_slug)["fts_db"]
        except Exception:  # noqa: BLE001 - 单课程路径异常不拖垮探针
            broken.append(binding.course_slug)
            continue
        if not db_path.is_file():
            continue
        fts_total += 1
        try:
            conn = sqlite3.connect(str(db_path))
            try:
                row = conn.execute(
                    "SELECT count(*) FROM sqlite_master "
                    "WHERE type='table' AND name='questions_fts'"
                ).fetchone()
                if row and int(row[0]) > 0:
                    fts_ok += 1
                else:
                    broken.append(binding.course_slug)
            finally:
                conn.close()
        except sqlite3.Error:
            broken.append(binding.course_slug)
    gateway_ready = _gateway_configured(workspace)
    if not writable:
        status, summary = "error", "工作区不可写，存储探针失败。"
    elif broken:
        status = "degraded"
        summary = f"{len(broken)} 个课程的 FTS5 索引不可读：{', '.join(broken[:3])}"
    elif fts_total and fts_ok < fts_total:
        status, summary = "degraded", "部分课程 FTS5 索引尚未建立。"
    else:
        status = "healthy"
        summary = (f"存储可用；{len(workspace.all_courses)} 个课程、"
                   f"{fts_total} 个 FTS5 索引；"
                   f"网关{'已接线' if gateway_ready else '未接线（可选）'}。")
    return {
        "id": "host.gateway_storage",
        "scope": "host",
        "plugin_id": "",
        "label": "本地网关与 SQLite/FTS5 存储",
        "status": status,
        "summary": summary,
        "metrics": {
            "data_dir_writable": writable,
            "sqlite_available": True,
            "courses": len(workspace.all_courses),
            "fts_total": fts_total,
            "fts_ok": fts_ok,
            "gateway_configured": gateway_ready,
        },
        "last_at": _stamp(now),
        "live": True,
    }


def record_core_status(root: str | Path, result: Mapping[str, Any], *,
                       now: datetime | None = None) -> dict[str, Any]:
    """记录一次 Core 引擎唤醒 / 运行结果，供待命判定读取。"""
    moment = now or datetime.now()
    ready = bool(result.get("ready"))
    outcome = str(result.get("status") or "").strip().lower()
    failed = (not ready) and outcome in (
        "launch_failed", "launch_timeout", "start_failed", "failed", "error")
    record = {
        "schema_version": "1.0",
        "status": "ok" if ready else ("error" if failed else "idle"),
        "message": str(result.get("message") or "")[:300],
        "engine_status": outcome,
        "last_run_at": _stamp(moment),
    }
    atomic_write_json(Path(root) / CORE_STATUS_FILE, record)
    return record


def _recent_core_failure(workspace, now: datetime
                         ) -> tuple[bool, dict[str, Any]]:
    try:
        payload = json.loads(
            (Path(workspace.root) / CORE_STATUS_FILE).read_text(
                encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return False, {}
    if not isinstance(payload, dict):
        return False, {}
    if str(payload.get("status") or "").strip().lower() != "error":
        return False, payload
    last_run = _parse_iso(payload.get("last_run_at"))
    if last_run is None:
        return False, payload
    left, right = _aware_pair(last_run, now)
    if (right - left).total_seconds() > CORE_FAILURE_WINDOW_SEC:
        return False, payload
    return True, payload


def _probe_core_link(workspace, now: datetime) -> dict[str, Any]:
    payload = probe_studio(timeout=0.6)
    configured = bool((os.environ.get(STUDIO_HOME_ENV) or "").strip())
    launcher = find_launcher()
    recent_failure, status_record = _recent_core_failure(workspace, now)
    if payload:
        status = "healthy"
        summary = "Core 引擎（Note Studio）已连接。"
        standby = False
    elif recent_failure:
        status = "degraded"
        summary = ("Core 引擎最近任务报错："
                   + (str(status_record.get("message") or "")
                      or str(status_record.get("engine_status") or "unknown"))
                   + "；在下次成功唤醒前保持预警。")
        standby = False
    elif configured and launcher is None:
        status = "degraded"
        summary = ("已配置的 Core 引擎路径不可达："
                   f"{os.environ.get(STUDIO_HOME_ENV, '')} 下未找到入口；"
                   "请修正路径或移除该环境变量。")
        standby = False
    elif launcher is not None:
        status = "healthy"
        summary = "Core 引擎按需待命（Standby）：未常驻不视为异常，可直接唤醒。"
        standby = True
    else:
        status = "healthy"
        summary = "Core 引擎未安装（可选）：保持按需待命（Standby）。"
        standby = True
    return {
        "id": "host.core_link",
        "scope": "host",
        "plugin_id": "",
        "label": "Core 引擎衔接",
        "status": status,
        "summary": summary,
        "metrics": {
            "ready": bool(payload),
            "standby": standby,
            "launcher": bool(launcher),
            "configured": configured,
            "recent_failure": recent_failure,
            "url": studio_url(),
        },
        "last_at": _stamp(now),
        "live": True,
    }


# ------------------------------------------------------------ 聚合入口 ----
def _plugin_items(workspace, registry, reports: dict[str, Any],
                  now: datetime) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for manifest in registry.enabled_manifests():
        module = registry.module(manifest.plugin_id)
        plugin_reports = reports.get(manifest.plugin_id)
        plugin_reports = (plugin_reports
                          if isinstance(plugin_reports, Mapping) else {})
        for check in manifest.health_checks:
            check_id = str(check.get("id") or "").strip()
            if not check_id:
                continue
            report = plugin_reports.get(check_id)
            report = dict(report) if isinstance(report, Mapping) else {}
            status = _normalize_status(report.get("status"), "stale")
            summary = str(report.get("summary") or "")
            metrics = dict(report.get("metrics") or {})
            last_at = str(report.get("reported_at") or "")
            live = False
            handler_name = str(check.get("handler") or "").strip()
            handler = getattr(module, handler_name, None) \
                if module is not None and handler_name else None
            if callable(handler):
                try:
                    result = handler(workspace) or {}
                except Exception as exc:  # noqa: BLE001 - 插件探针异常隔离
                    result = {
                        "status": "error",
                        "summary": f"探针执行失败：{type(exc).__name__}: {exc}",
                    }
                if isinstance(result, Mapping):
                    status = _normalize_status(result.get("status"), status)
                    summary = str(result.get("summary") or summary)
                    if isinstance(result.get("metrics"), Mapping):
                        metrics = dict(result["metrics"])
                    last_at = _stamp(now)
                    live = True
            if not summary:
                summary = ("尚未上报心跳。" if status == "stale"
                           else "已上报运行状态。")
            items.append({
                "id": check_id,
                "scope": "plugin",
                "plugin_id": manifest.plugin_id,
                "plugin_name": manifest.name,
                "label": str(check.get("label") or check_id),
                "status": status,
                "summary": summary[:500],
                "metrics": metrics,
                "last_at": last_at,
                "live": live,
            })
    return items


def collect_health(workspace, registry, *,
                   now: datetime | None = None) -> dict[str, Any]:
    moment = now or datetime.now()
    reports = load_reports(workspace.root)
    items = [_probe_storage(workspace, moment),
             _probe_core_link(workspace, moment)]
    items.extend(_plugin_items(workspace, registry, reports, moment))
    items.extend(load_external_probes(workspace.root, now=moment))
    counts = {status: 0 for status in STATUSES}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    if counts.get("error"):
        overall = "error"
        label = "存在异常"
    elif counts.get("degraded") or counts.get("stale"):
        overall = "degraded"
        label = "需关注"
    else:
        overall = "healthy"
        label = "系统正常"
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "status": overall,
        "label": label,
        "healthy": counts.get("healthy", 0),
        "total": len(items),
        "counts": counts,
        "items": items,
        "generated_at": _stamp(moment),
    }
