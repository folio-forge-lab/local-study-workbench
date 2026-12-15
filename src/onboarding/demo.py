# -*- coding: utf-8 -*-
"""零数据工作区的一键演示课程：加载、状态与清空。

演示内容全部来自仓库内的 ``examples/demo_workspace`` 与
``examples/demo_upstream``（虚构课程），不读取任何个人数据。
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..common.workspace import Workspace, write_sessions_index
from ..contracts.models import ContractError, validate_slug
from .errors import OnboardingError

MARKER_REL = Path("state") / "demo_workspace.json"
UPSTREAM_DIR = "_demo_upstream"
TOP_FILES = ("workspace.json", "courses.json", "ddls.json",
             "watch_rules.json", "watch_events.json", "notify_queue.json")


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _demo_root() -> Path:
    return _repo_root() / "examples" / "demo_workspace"


def _demo_upstream() -> Path:
    return _repo_root() / "examples" / "demo_upstream"


def _read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _marker_path(workspace: Workspace) -> Path:
    return workspace.root / MARKER_REL


def demo_status(workspace: Workspace) -> dict[str, Any]:
    marker = _read_json(_marker_path(workspace), None)
    loaded = isinstance(marker, dict)
    slugs = [str(item) for item in (marker or {}).get("demo_slugs") or []
             if str(item).strip()] if loaded else []
    valid = loaded and bool(slugs)
    current = {binding.course_slug for binding in workspace.courses}
    return {
        "loaded": valid,
        "kind": str((marker or {}).get("kind") or "study") if valid else "",
        "can_load": (not valid) and len(workspace.courses) == 0,
        "can_clear": valid,
        "slugs": slugs,
        "loaded_at": str((marker or {}).get("loaded_at") or "") if valid else "",
        "present": sorted(current & set(slugs)),
    }


def _workspace_is_empty(workspace: Workspace) -> bool:
    if workspace.courses:
        return False
    courses_dir = workspace.root / "courses"
    if courses_dir.is_dir() and any(courses_dir.iterdir()):
        return False
    ddls = _read_json(workspace.root / "ddls.json", [])
    if isinstance(ddls, list) and ddls:
        return False
    events = _read_json(workspace.root / "watch_events.json", {})
    if isinstance(events, dict) and events.get("events"):
        return False
    return True


def _rewrite_sources(payload: dict[str, Any]) -> None:
    for source in payload.get("sources") or []:
        if not isinstance(source, dict):
            continue
        raw = str(source.get("root") or "").replace("\\", "/").strip()
        if raw.startswith("../demo_upstream"):
            source["root"] = UPSTREAM_DIR + raw[len("../demo_upstream"):]


def _snapshot_top(root: Path) -> dict[str, bytes | None]:
    snapshot: dict[str, bytes | None] = {}
    for name in TOP_FILES:
        path = root / name
        try:
            snapshot[name] = path.read_bytes()
        except OSError:
            snapshot[name] = None
    return snapshot


def _restore_top(root: Path, snapshot: dict[str, bytes | None]) -> None:
    for name, content in snapshot.items():
        path = root / name
        try:
            if content is None:
                if path.exists():
                    path.unlink()
            else:
                path.write_bytes(content)
        except OSError:
            pass


def _remove_dir(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
    except OSError:
        pass


def _course_stats(workspace: Workspace, slugs: list[str]) -> dict[str, int]:
    bricks = questions = 0
    for slug in slugs:
        paths = workspace.paths(slug)
        index = _read_json(paths["bricks_index"], {}) or {}
        bricks += int((index.get("counts") or {}).get("bricks") or 0)
        bank = _read_json(paths["question_bank"], {}) or {}
        questions += len(bank.get("questions") or [])
    return {"bricks": bricks, "questions": questions}


def _set_study_plugin_enabled(workspace: Workspace, enabled: bool) -> bool:
    """为双场景沙盒切换同步 Study Pack 启用状态；任何异常静默降级。"""
    try:
        from ..plugins import PluginRegistry
        from ..plugins.manager import restore_official_bundle
        registry = PluginRegistry(workspace.root)
        if enabled:
            if registry.manifest("study_pack") is None:
                try:
                    restore_official_bundle("study_pack", registry.plugins_dir)
                except Exception:  # noqa: BLE001
                    pass
                registry = PluginRegistry(workspace.root)
            if registry.manifest("study_pack") is not None and \
                    not registry.enabled("study_pack"):
                registry.toggle("study_pack")
                return True
        elif registry.enabled("study_pack"):
            registry.toggle("study_pack")
            return True
    except Exception:  # noqa: BLE001 - 插件状态不可用时不影响演示数据
        return False
    return False


def load_demo(workspace: Workspace, kind: str | None = None) -> dict[str, Any]:
    """加载内置演示数据。

    ``kind``：``auto``（默认，按 Study Pack 状态选择）/ ``study`` / ``life``。
    学习演示沿用 ``examples/demo_workspace``；生活与项目演示由
    :mod:`src.onboarding.demo_life` 现场生成，不写任何学习产物。
    已加载另一种演示场景时，会先清空旧演示再切换到目标场景。
    """
    requested = str(kind or "auto").strip().lower()
    if requested == "auto":
        from ..plugins import PluginRegistry
        requested = ("study" if PluginRegistry(workspace.root).enabled(
            "study_pack") else "life")
    if requested not in ("life", "study"):
        raise OnboardingError(f"未知的演示数据类型：{kind!r}（可选 life / study）")
    marker_before = _read_json(_marker_path(workspace), None)
    if isinstance(marker_before, dict) and marker_before.get("demo_slugs"):
        current_kind = str(marker_before.get("kind") or "study")
        if current_kind != requested:
            clear_demo(workspace)
            workspace = Workspace.open(workspace.root)
    if requested == "life":
        from .demo_life import load_life_demo
        return load_life_demo(workspace)
    demo_root = _demo_root()
    upstream = _demo_upstream()
    if not (demo_root / "courses.json").is_file() or not upstream.is_dir():
        raise OnboardingError("内置演示课程缺失；请确认 examples/demo_workspace 与 "
                              "examples/demo_upstream 完整。")
    lock_path = workspace.root / "state" / ".onboarding.lock"
    with FileLock(str(lock_path), tag="onboarding", timeout=30.0):
        marker = _read_json(_marker_path(workspace), None)
        if isinstance(marker, dict) and marker.get("demo_slugs"):
            return {"ok": True, "already": True, "status": "already_loaded",
                    "demo": demo_status(workspace)}
        if _marker_path(workspace).exists():
            try:
                _marker_path(workspace).unlink()
            except OSError:
                pass
        if not _workspace_is_empty(workspace):
            raise OnboardingError(
                "当前工作区已有课程或待办。演示课程只能加载到空工作区；"
                "请先新建一个临时目录，或清空现有数据后再试。")
        before = _snapshot_top(workspace.root)
        demo_payload = _read_json(demo_root / "courses.json", {}) or {}
        slugs = [str(item.get("course_slug") or "").strip()
                 for item in demo_payload.get("courses") or []
                 if isinstance(item, dict) and str(item.get("course_slug") or "").strip()]
        target_upstream = workspace.root / UPSTREAM_DIR
        if target_upstream.exists():
            raise OnboardingError("工作区里已有演示素材目录，无法重复加载。")
        try:
            shutil.copytree(upstream, target_upstream)
            shutil.copytree(demo_root, workspace.root, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("workspace.json"))
            for course in demo_payload.get("courses") or []:
                if isinstance(course, dict):
                    _rewrite_sources(course)
            atomic_write_json(workspace.root / "courses.json", demo_payload)
            for slug in slugs:
                meta_path = workspace.root / "courses" / slug / "course_meta.json"
                meta = _read_json(meta_path, None)
                if isinstance(meta, dict):
                    _rewrite_sources(meta)
                    atomic_write_json(meta_path, meta)
            workspace_before = _read_json(workspace.root / "workspace.json", None)
            demo_workspace = _read_json(demo_root / "workspace.json", {}) or {}
            merged = dict(demo_workspace)
            if isinstance(workspace_before, dict):
                merged.update(workspace_before)
            merged["workspace_name"] = "演示学习工作区"
            merged["updated_at"] = _now_iso()
            atomic_write_json(workspace.root / "workspace.json", merged)

            fresh = Workspace.open(workspace.root)
            warnings: list[str] = []
            for binding in fresh.courses:
                try:
                    write_sessions_index(fresh, binding.course_slug)
                except Exception as exc:  # noqa: BLE001 - 演示加载不因单课索引失败中断
                    warnings.append(f"{binding.course_slug}：{exc}")
            try:
                from ..contracts.models import QuestionItem
                from ..ingest.fts import build_index
                for binding in fresh.courses:
                    paths = fresh.paths(binding.course_slug)
                    bank = _read_json(paths["question_bank"], {}) or {}
                    raw_questions = (bank.get("questions")
                                     if isinstance(bank, dict) else None) or []
                    questions = [QuestionItem.from_dict(item)
                                 for item in raw_questions
                                 if isinstance(item, dict)]
                    if questions:
                        build_index(paths["fts_db"], questions)
            except Exception as exc:  # noqa: BLE001 - 索引失败只告警，不阻断演示
                warnings.append(f"演示题库索引构建失败：{exc}")

            ddls = _read_json(workspace.root / "ddls.json", [])
            ddl_keys = [[str(item.get("course") or ""),
                         str(item.get("title") or ""),
                         str(item.get("due") or "")]
                        for item in ddls if isinstance(item, dict)] \
                if isinstance(ddls, list) else []
            events_payload = _read_json(workspace.root / "watch_events.json", {})
            event_ids = [str(item.get("event_id") or "")
                         for item in (events_payload.get("events") if isinstance(
                             events_payload, dict) else []) or []
                         if isinstance(item, dict) and item.get("event_id")]
            queue_payload = _read_json(workspace.root / "notify_queue.json", {})
            notify_ids = [str(item.get("id") or "")
                          for item in (queue_payload.get("items") if isinstance(
                              queue_payload, dict) else []) or []
                          if isinstance(item, dict) and item.get("id")]
            try:
                from ..plugins import PluginRegistry as _Registry
                study_was_enabled = bool(
                    _Registry(workspace.root).enabled("study_pack"))
            except Exception:  # noqa: BLE001
                study_was_enabled = True
            auto_enabled_study = False
            if not study_was_enabled:
                auto_enabled_study = _set_study_plugin_enabled(
                    workspace, True)
            marker = {
                "schema_version": "1.0",
                "kind": "study",
                "loaded_at": _now_iso(),
                "demo_slugs": slugs,
                "demo_ddl_keys": ddl_keys,
                "demo_event_ids": event_ids,
                "demo_notify_ids": notify_ids,
                "upstream_dir": UPSTREAM_DIR,
                "watch_rules_sha256": _sha256(workspace.root / "watch_rules.json"),
                "workspace_json_sha256": _sha256(workspace.root / "workspace.json"),
                "created_workspace_json": workspace_before is None,
                "workspace_json_before": workspace_before
                if isinstance(workspace_before, dict) else None,
                "study_pack_was_enabled": study_was_enabled,
                "auto_enabled_study_pack": auto_enabled_study,
            }
            atomic_write_json(_marker_path(workspace), marker)
            stats = _course_stats(Workspace.open(workspace.root), slugs)
            return {
                "ok": True, "already": False, "status": "loaded",
                "courses": len(slugs), "bricks": stats["bricks"],
                "questions": stats["questions"], "ddls": len(ddl_keys),
                "events": len(event_ids), "warnings": warnings,
                "demo": demo_status(Workspace.open(workspace.root)),
            }
        except Exception as exc:  # noqa: BLE001 - 失败时回滚到空库
            _remove_dir(target_upstream)
            for slug in slugs:
                _remove_dir(workspace.root / "courses" / slug)
            _restore_top(workspace.root, before)
            try:
                _marker_path(workspace).unlink(missing_ok=True)
            except OSError:
                pass
            if isinstance(exc, OnboardingError):
                raise
            raise OnboardingError(f"加载演示课程失败：{exc}") from exc


def clear_demo(workspace: Workspace) -> dict[str, Any]:
    marker_path = _marker_path(workspace)
    marker = _read_json(marker_path, None)
    if not isinstance(marker, dict):
        return {"ok": True, "status": "not_loaded", "demo": demo_status(workspace)}
    lock_path = workspace.root / "state" / ".onboarding.lock"
    with FileLock(str(lock_path), tag="onboarding", timeout=30.0):
        marker = _read_json(marker_path, None)
        if not isinstance(marker, dict):
            return {"ok": True, "status": "not_loaded",
                    "demo": demo_status(workspace)}
        slugs: list[str] = []
        for item in marker.get("demo_slugs") or []:
            try:
                slugs.append(validate_slug(str(item)))
            except ContractError:
                continue
        for slug in slugs:
            _remove_dir(workspace.root / "courses" / slug)
        _remove_dir(workspace.root / UPSTREAM_DIR)

        courses_path = workspace.root / "courses.json"
        courses_payload = _read_json(courses_path, {})
        if isinstance(courses_payload, dict):
            courses_payload["courses"] = [
                item for item in courses_payload.get("courses") or []
                if isinstance(item, dict)
                and str(item.get("course_slug") or "") not in slugs]
            courses_payload["updated_at"] = _now_iso()
            atomic_write_json(courses_path, courses_payload)

        demo_keys = {tuple(item) for item in marker.get("demo_ddl_keys") or []
                     if isinstance(item, list) and len(item) == 3}
        ddls = _read_json(workspace.root / "ddls.json", [])
        if isinstance(ddls, list):
            remaining = [item for item in ddls if isinstance(item, dict)
                         and (str(item.get("course") or ""),
                              str(item.get("title") or ""),
                              str(item.get("due") or "")) not in demo_keys]
            atomic_write_json(workspace.root / "ddls.json", remaining)

        demo_events = {str(item) for item in marker.get("demo_event_ids") or []}
        events_path = workspace.root / "watch_events.json"
        events_payload = _read_json(events_path, {})
        if isinstance(events_payload, dict):
            events_payload["events"] = [
                item for item in events_payload.get("events") or []
                if isinstance(item, dict)
                and str(item.get("event_id") or "") not in demo_events]
            events_payload["updated_at"] = _now_iso()
            atomic_write_json(events_path, events_payload)

        rules_path = workspace.root / "watch_rules.json"
        if rules_path.is_file() and \
                _sha256(rules_path) == str(marker.get("watch_rules_sha256") or ""):
            atomic_write_json(rules_path, {
                "schema_version": "1.0", "enabled": False, "notify": True,
                "timeout_sec": 10, "keywords": [], "targets": [],
            })

        demo_notify = {str(item) for item in marker.get("demo_notify_ids") or []}
        queue_path = workspace.root / "notify_queue.json"
        queue_payload = _read_json(queue_path, {})
        if isinstance(queue_payload, dict):
            queue_payload["items"] = [
                item for item in queue_payload.get("items") or []
                if isinstance(item, dict)
                and str(item.get("id") or "") not in demo_notify]
            atomic_write_json(queue_path, {
                "version": 1, "items": queue_payload["items"]})

        workspace_path = workspace.root / "workspace.json"
        if workspace_path.is_file() and \
                _sha256(workspace_path) == str(
                    marker.get("workspace_json_sha256") or ""):
            if marker.get("created_workspace_json"):
                try:
                    workspace_path.unlink()
                except OSError:
                    pass
            elif isinstance(marker.get("workspace_json_before"), dict):
                atomic_write_json(workspace_path,
                                  marker["workspace_json_before"])
        try:
            marker_path.unlink(missing_ok=True)
        except OSError:
            pass
        if marker.get("auto_enabled_study_pack") and \
                not marker.get("study_pack_was_enabled"):
            _set_study_plugin_enabled(workspace, False)
    return {"ok": True, "status": "cleared",
            "removed_courses": len(slugs),
            "demo": demo_status(Workspace.open(workspace.root))}
