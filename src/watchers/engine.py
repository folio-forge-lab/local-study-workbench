# -*- coding: utf-8 -*-
"""监控规则引擎：拉取 -> 过滤 -> 事件落盘 -> DDL 幂等归并。"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..common.workspace import Workspace
from ..contracts.models import ContractError, DdlItem, normalize_watch_rules
from .base import BaseWatcher, Fetcher, WatcherError
from .sources import GithubReleaseWatcher, HtmlSelectorWatcher, RssWatcher

USER_AGENT = "FolioForge-Watcher/1.0"
DEFAULT_INTERVAL_SEC = 900


def default_fetcher(url: str, timeout: float = 10,
                    headers: dict[str, str] | None = None) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def make_watcher(target: dict[str, Any],
                 rules: dict[str, Any]) -> BaseWatcher:
    kind = str(target.get("type") or "").strip().lower()
    if not kind:
        url = str(target.get("url") or "").lower()
        if target.get("repo") or "api.github.com" in url:
            kind = "github_release"
        elif url.split("?")[0].endswith((".xml", ".rss", ".atom")) \
                or "/feed" in url:
            kind = "rss"
        else:
            kind = "html_selector"
    mapping = {
        "rss": RssWatcher,
        "atom": RssWatcher,
        "feed": RssWatcher,
        "github_release": GithubReleaseWatcher,
        "github": GithubReleaseWatcher,
        "release": GithubReleaseWatcher,
        "html_selector": HtmlSelectorWatcher,
        "html": HtmlSelectorWatcher,
    }
    watcher_class = mapping.get(kind)
    if watcher_class is None:
        raise WatcherError(f"不支持的数据源类型：{kind!r}")
    return watcher_class(target, rules)


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _state_path(root: Path) -> Path:
    return root / "state" / "watch_state.json"


def _ddl_key(course: Any, title: Any, due: Any) -> tuple[str, str, str]:
    return (str(course or "").strip().casefold(),
            str(title or "").strip().casefold(),
            str(due or "").strip())


def _merge_ddls(ddls: list[dict[str, Any]],
                events: list[dict[str, Any]]) -> tuple[list[int], list[str]]:
    """把带截止时间的事件幂等归并进 DDL 列表（就地修改事件与列表）。"""
    index = {_ddl_key(item.get("course"), item.get("title"), item.get("due")): item
             for item in ddls if isinstance(item, dict)}
    link_index = {str(item.get("link") or "").strip(): item
                  for item in ddls
                  if isinstance(item, dict) and str(item.get("link") or "").strip()}
    next_id = max([int(item.get("id") or 0) for item in ddls
                   if isinstance(item, dict)] + [0]) + 1
    added: list[int] = []
    warnings: list[str] = []
    for event in events:
        due = str(event.get("due") or "").strip()
        if not due:
            continue
        course = str(event.get("course") or event.get("target") or "").strip()
        title = str(event.get("title") or "").strip()
        link = str(event.get("url") or "").strip()
        existing = index.get(_ddl_key(course, title, due))
        if existing is None and link:
            existing = link_index.get(link)
        if existing is not None:
            event["ddl_id"] = int(existing.get("id") or 0) or None
            event["status"] = "queued"
            continue
        candidate = {
            "id": next_id,
            "course": course,
            "title": title,
            "due": due,
            "status": "pending",
            "time_precision": "exact" if ":" in due else "date_only",
            "source_label": f"watch:{event.get('target') or ''}".strip(),
            "source": str(event.get("source_type") or ""),
            "link": link,
            "published_at": str(event.get("published_at") or ""),
            "summary": str(event.get("summary") or "")[:300],
        }
        try:
            validated = DdlItem.from_dict(candidate)
            validated.validate()
        except ContractError as exc:
            warnings.append(f"{title or '(无标题)'}：{exc}")
            continue
        canonical = validated.to_dict()
        ddls.append(canonical)
        index[_ddl_key(course, title, due)] = canonical
        if link:
            link_index[link] = canonical
        event["ddl_id"] = next_id
        event["status"] = "queued"
        added.append(next_id)
        next_id += 1
    return added, warnings


def _load_ddls(path: Path) -> list[dict[str, Any]]:
    raw = _read_json(path, [])
    if isinstance(raw, dict):
        raw = raw.get("items") or []
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, dict)]


def run_watch(data_dir: str | Path | None = None, *, targets: list[str] | None = None,
              force: bool = False, dry_run: bool = False,
              now: datetime | None = None,
              fetcher: Fetcher | None = None) -> dict[str, Any]:
    workspace = Workspace.open(data_dir)
    root = workspace.root
    rules_path = root / "watch_rules.json"
    if not rules_path.is_file():
        raise WatcherError(f"监控规则不存在：{rules_path}")
    rules = normalize_watch_rules(_read_json(rules_path, {}))
    all_targets = [dict(item) for item in rules.get("targets") or []
                   if isinstance(item, dict)]
    selected = {str(name).strip() for name in targets or [] if str(name).strip()}
    if selected:
        known = {str(item.get("name") or "") for item in all_targets}
        missing = selected - known
        if missing:
            raise WatcherError(f"未找到监控目标：{sorted(missing)}")
        target_cfgs = [item for item in all_targets
                       if str(item.get("name") or "") in selected]
    else:
        target_cfgs = all_targets
    now = now or datetime.now()
    stamp = now.isoformat(timespec="seconds")
    base_result: dict[str, Any] = {
        "ok": True,
        "task": "watchers-run",
        "enabled": bool(rules.get("enabled")),
        "generated_at": stamp,
        "dry_run": dry_run,
        "targets": [],
        "added_events": [],
        "added_ddls": [],
        "counts": {"targets": 0, "executed": 0, "events": 0, "ddls": 0,
                   "duplicates": 0},
        "warnings": [],
    }
    if not rules.get("enabled") and not selected:
        base_result["warnings"].append(
            "watch_rules.json 未启用（enabled=false）；使用 --target 可强制运行指定目标。")
        return base_result
    if not target_cfgs:
        raise WatcherError("watch_rules.json 没有可运行的 targets。")

    fetcher = fetcher or default_fetcher
    state = _read_json(_state_path(root), {})
    state_targets = state.get("targets") if isinstance(state.get("targets"), dict) else {}
    reports: list[dict[str, Any]] = []
    pending_events: list[dict[str, Any]] = []
    executed: list[str] = []
    warnings: list[str] = base_result["warnings"]

    for target in target_cfgs:
        name = str(target.get("name") or target.get("url") or "target").strip()
        interval = DEFAULT_INTERVAL_SEC
        try:
            interval = int(target.get("min_interval_sec")
                           or rules.get("min_interval_sec")
                           or DEFAULT_INTERVAL_SEC)
        except (TypeError, ValueError):
            pass
        previous = state_targets.get(name) if isinstance(state_targets.get(name), dict) else {}
        last_run = previous.get("last_run_at")
        if not force and last_run:
            try:
                previous_dt = datetime.fromisoformat(str(last_run))
            except ValueError:
                previous_dt = None
            if previous_dt and (now - previous_dt).total_seconds() < max(0, interval):
                reports.append({
                    "name": name, "type": str(target.get("type") or ""),
                    "status": "skipped_interval", "fetched": 0, "events": 0,
                    "new_events": 0, "skipped_past": 0, "skipped_keywords": 0,
                    "error": "",
                })
                continue
        try:
            watcher = make_watcher(target, rules)
            items = watcher.fetch_items(fetcher)
            processed = watcher.process_items(items, now)
        except (WatcherError, OSError, TimeoutError) as exc:
            message = f"{type(exc).__name__}: {exc}"[:300]
            warnings.append(f"{name}：{message}")
            reports.append({
                "name": name,
                "type": str(target.get("type") or ""),
                "status": "error", "fetched": 0, "events": 0, "new_events": 0,
                "skipped_past": 0, "skipped_keywords": 0, "error": message,
            })
            continue
        events = processed["events"]
        for event in events:
            pending_events.append(event)
        executed.append(name)
        reports.append({
            "name": name,
            "type": watcher.source_type,
            "status": "ok",
            "fetched": len(items),
            "events": len(events),
            "new_events": 0,
            "skipped_past": processed["skipped_past"],
            "skipped_keywords": processed["skipped_keywords"],
            "error": "",
        })

    if dry_run:
        preview = [dict(event) for event in pending_events]
        added_ddls, merge_warnings = _merge_ddls(
            [dict(item) for item in _load_ddls(root / "ddls.json")], preview)
        warnings.extend(merge_warnings)
        base_result.update({
            "targets": reports,
            "added_events": [event["event_id"] for event in preview],
            "added_ddls": added_ddls,
            "counts": {"targets": len(reports), "executed": len(executed),
                       "events": len(preview), "ddls": len(added_ddls),
                       "duplicates": 0},
        })
        return base_result

    events_path = root / "watch_events.json"
    ddls_path = root / "ddls.json"
    with FileLock(str(root / "state" / ".watch.lock"), tag="watchers",
                  timeout=10.0):
        events_payload = _read_json(events_path, {})
        if not isinstance(events_payload, dict):
            events_payload = {}
        events = [dict(item) for item in events_payload.get("events") or []
                  if isinstance(item, dict)]
        known_ids = {str(item.get("event_id") or "") for item in events
                     if item.get("event_id")}
        ddls = _load_ddls(ddls_path)
        added_ids: list[str] = []
        duplicates = 0
        new_by_target: dict[str, int] = {}
        new_event_objects: list[dict[str, Any]] = []
        for event in pending_events:
            event_id = str(event.get("event_id") or "")
            if not event_id or event_id in known_ids:
                duplicates += 1
                continue
            known_ids.add(event_id)
            events.append(event)
            new_event_objects.append(event)
            added_ids.append(event_id)
            new_by_target[event["target"]] = new_by_target.get(event["target"], 0) + 1
        added_ddls, merge_warnings = _merge_ddls(ddls, new_event_objects)
        warnings.extend(merge_warnings)
        events_payload["schema_version"] = events_payload.get(
            "schema_version", "1.0") or "1.0"
        events_payload["updated_at"] = stamp
        events_payload["events"] = events
        atomic_write_json(events_path, events_payload)
        if added_ddls or ddls_path.is_file():
            atomic_write_json(ddls_path, ddls)

        state = _read_json(_state_path(root), {})
        if not isinstance(state, dict):
            state = {}
        state.setdefault("schema_version", "1.0")
        state["updated_at"] = stamp
        state_targets = state.get("targets")
        if not isinstance(state_targets, dict):
            state_targets = {}
            state["targets"] = state_targets
        for name in executed:
            entry = state_targets.get(name)
            if not isinstance(entry, dict):
                entry = {}
            entry["last_run_at"] = stamp
            entry["last_status"] = "ok"
            entry["last_error"] = ""
            recent = list(entry.get("recent_event_ids") or [])
            recent.extend(event_id for event_id in added_ids
                          if event_id and event_id not in recent)
            entry["recent_event_ids"] = recent[-20:]
            state_targets[name] = entry
        for report in reports:
            if report["status"] == "error":
                entry = state_targets.get(report["name"])
                if not isinstance(entry, dict):
                    entry = {}
                entry["last_run_at"] = stamp
                entry["last_status"] = "error"
                entry["last_error"] = report["error"]
                state_targets[report["name"]] = entry
        atomic_write_json(_state_path(root), state)

    for report in reports:
        report["new_events"] = new_by_target.get(report["name"], 0)
    base_result.update({
        "targets": reports,
        "added_events": added_ids,
        "added_ddls": added_ddls,
        "counts": {"targets": len(reports), "executed": len(executed),
                   "events": len(added_ids), "ddls": len(added_ddls),
                   "duplicates": duplicates},
        "warnings": warnings,
    })
    return base_result
