# -*- coding: utf-8 -*-
"""插件注册表：启停状态、热切换、生命周期钩子与声明式能力聚合。

状态文件：``<工作区>/state/plugins.json``

* 首次加载（文件不存在）时按清单 ``default_enabled`` 计算默认值；
* 若检测到工作区已有知识砖 / 题库 / 掌握度等历史学习数据，则自动把
  ``study_pack`` 置为启用（旧工作区平滑迁移）；
* 全新空工作区保持插件关闭，以“个人事务与空间”的纯净底座形态呈现。

钩子契约（均为可选，缺失即跳过）：

    on_load(ctx) / on_enable(ctx) / on_disable(ctx)
    extend_spaces(workspace, rows) -> rows | None
    overview_extension(workspace) -> dict | None

清单中声明的 handler 名称按同名属性从插件模块解析：
``nav_tabs[].handler`` 仅用于展示排序；``nav_tabs[].render`` 是前端脚本；
``overview_widgets[].handler(workspace) -> dict``；
``api_handlers[].handler(workspace, payload, query) -> dict``；
``actions[].handler(workspace, args) -> dict``；
``import_hooks[].handler(ctx) -> dict``。
"""
from __future__ import annotations

import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..common.atomic import atomic_write_json
from .health import HostApi
from .loader import (
    DEFAULT_PLUGINS_DIR,
    PluginError,
    PluginManifest,
    discover,
    load_module,
    plugins_root,
    resolve_extra_plugin_dirs,
)
from .manager import restore_official_bundle

STATE_RELPATH = Path("state") / "plugins.json"
SCHEMA_VERSION = "1.0"
STUDY_PLUGIN_ID = "study_pack"

_LIFECYCLE_LOCK = threading.Lock()
_LOAD_DONE: set[tuple[str, str]] = set()
_ENABLE_DONE: set[tuple[str, str]] = set()
_PATH_PARAM_RE = re.compile(r"^<([A-Za-z_][A-Za-z0-9_]*)>$")


def _match_path_template(pattern: str, path: str) -> dict[str, str] | None:
    """单段 ``<name>`` 模板匹配；段数不一致或含空段时返回 None。"""
    wanted = pattern.split("/")
    actual = path.split("/")
    if len(wanted) != len(actual):
        return None
    params: dict[str, str] = {}
    for part, value in zip(wanted, actual):
        match = _PATH_PARAM_RE.match(part)
        if match:
            if not value:
                return None
            params[match.group(1)] = value
            continue
        if part != value:
            return None
    return params


class RegistryError(RuntimeError):
    """插件不存在或状态切换失败。"""


def _stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json(path: Path, default: Any) -> Any:
    import json
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _has_brick_files(directory: Path) -> bool:
    if not directory.is_dir():
        return False
    return any(True for _ in directory.glob("*.bricks.json"))


def _course_dirs(courses_root: Path) -> list[Path]:
    """兼容 ``courses/<slug>`` 与 ``courses/<semester>/<slug>`` 两种布局。"""
    found: list[Path] = []
    for child in sorted(courses_root.iterdir()):
        if not child.is_dir() or child.name.startswith((".", "_")):
            continue
        if (child / "course_meta.json").is_file() or \
                (child / "sessions_index.json").is_file() or \
                (child / "bricks").is_dir():
            found.append(child)
            continue
        for grand in sorted(child.iterdir()):
            if grand.is_dir() and (
                    (grand / "course_meta.json").is_file() or
                    (grand / "sessions_index.json").is_file() or
                    (grand / "bricks").is_dir()):
                found.append(grand)
    return found


def learning_data_hits(root: Path) -> list[str]:
    """返回工作区中命中“历史学习数据”的目录清单（用于一次性迁移）。"""
    hits: list[str] = []
    root = Path(root)
    if _has_brick_files(root / "bricks"):
        hits.append("bricks/")
    if _has_brick_files(root / "banks"):
        hits.append("banks/")
    for name in ("banks", "recall", "exams"):
        directory = root / name
        if directory.is_dir() and any(directory.iterdir()):
            hits.append(name + "/")
    courses = root / "courses"
    if courses.is_dir():
        for course in sorted(_course_dirs(courses)):
            prefix = f"courses/{course.relative_to(courses).as_posix()}"
            if _has_brick_files(course / "bricks"):
                hits.append(prefix + "/bricks")
            bank = course / "bank"
            if (bank / "question_bank.json").is_file() or \
                    (bank / "wrong_book.json").is_file():
                hits.append(prefix + "/bank")
            if (course / "mastery.json").is_file():
                hits.append(prefix + "/mastery.json")
            cheatsheets = course / "cheatsheets"
            if cheatsheets.is_dir() and any(cheatsheets.glob("*.md")):
                hits.append(prefix + "/cheatsheets")
    return hits


class PluginRegistry:
    """一次请求 / 一次服务启动内的插件视图。

    构造开销很小：清单扫描与模块导入均有进程内缓存，状态文件每个实例
    重新读取，因此 Web / Gateway 可以在下一次请求看到 ``POST
    /api/plugins/<id>/toggle`` 的最新状态，实现热切换。
    """

    def __init__(self, workspace_root: str | Path, *,
                 plugins_dir: str | Path | None = None) -> None:
        self.root = Path(workspace_root).expanduser().resolve()
        self.plugins_dir = (Path(plugins_dir).expanduser().resolve()
                            if plugins_dir else plugins_root())
        self.extra_dirs = resolve_extra_plugin_dirs(self.root)
        self.errors: dict[str, str] = {}
        self.manifests: dict[str, PluginManifest] = self._discover()
        self._modules: dict[str, Any] = {}
        self.state, self.auto_enabled = self._load_state()

    def _discover(self) -> dict[str, PluginManifest]:
        return discover(self.plugins_dir, self.errors,
                        extra_dirs=self.extra_dirs)

    # ------------------------------------------------------------ 状态 ----
    def state_path(self) -> Path:
        return self.root / STATE_RELPATH

    def _default_state(self) -> tuple[dict[str, dict[str, Any]],
                                      list[str]]:
        hits = learning_data_hits(self.root)
        if hits and STUDY_PLUGIN_ID not in self.manifests:
            if restore_official_bundle(STUDY_PLUGIN_ID, self.plugins_dir):
                self.manifests = self._discover()
        state: dict[str, dict[str, Any]] = {}
        auto: list[str] = []
        stamp = _stamp()
        for plugin_id, manifest in self.manifests.items():
            enabled = bool(manifest.default_enabled)
            source = "default"
            if plugin_id == STUDY_PLUGIN_ID and hits:
                enabled = True
                source = "auto"
                auto.append(plugin_id)
            state[plugin_id] = {
                "enabled": enabled,
                "source": source,
                "updated_at": stamp,
            }
        if hits:
            state.setdefault("_meta", {})["learning_data_hits"] = hits[:20]
        return state, auto

    def _load_state(self) -> tuple[dict[str, dict[str, Any]], list[str]]:
        path = self.state_path()
        payload = _read_json(path, None) if path.is_file() else None
        if isinstance(payload, dict):
            raw = payload.get("plugins")
            raw = raw if isinstance(raw, dict) else {}
            restored = False
            for plugin_id, entry in raw.items():
                if isinstance(entry, dict) and entry.get("enabled") is True \
                        and plugin_id not in self.manifests:
                    if restore_official_bundle(plugin_id, self.plugins_dir):
                        restored = True
            if restored:
                self.manifests = self._discover()
            meta = payload.get("meta")
            meta = dict(meta) if isinstance(meta, dict) else {}
            state: dict[str, dict[str, Any]] = {}
            for plugin_id, manifest in self.manifests.items():
                entry = raw.get(plugin_id)
                entry = entry if isinstance(entry, dict) else {}
                enabled = entry.get("enabled")
                state[plugin_id] = {
                    "enabled": (bool(enabled) if isinstance(enabled, bool)
                                else bool(manifest.default_enabled)),
                    "source": str(entry.get("source") or "state"),
                    "updated_at": str(entry.get("updated_at") or ""),
                }
            state["_meta"] = meta
            auto = [str(item) for item in payload.get("auto_enabled") or []
                    if isinstance(item, str)]
            return state, auto
        state, auto = self._default_state()
        self._write_state(state, auto)
        return state, auto

    def _write_state(self, state: dict[str, dict[str, Any]],
                     auto_enabled: list[str] | None = None) -> None:
        meta = state.get("_meta") if isinstance(state.get("_meta"), dict) else {}
        plugins = {key: value for key, value in state.items()
                   if key != "_meta"}
        atomic_write_json(self.state_path(), {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "auto_enabled": list(self.auto_enabled if auto_enabled is None
                                 else auto_enabled),
            "plugins": plugins,
            "meta": meta,
        })

    def enabled(self, plugin_id: str) -> bool:
        return bool(self.state.get(plugin_id, {}).get("enabled"))

    def manifest(self, plugin_id: str) -> PluginManifest | None:
        return self.manifests.get(plugin_id)

    def enabled_manifests(self) -> list[PluginManifest]:
        return [manifest for plugin_id, manifest in sorted(self.manifests.items())
                if self.enabled(plugin_id)]

    def describe(self) -> dict[str, Any]:
        tabs = self.nav_tabs()
        widgets = [dict(item) for manifest in self.enabled_manifests()
                   for item in manifest.overview_widgets]
        plugins = []
        for plugin_id, manifest in sorted(self.manifests.items()):
            entry = self.state.get(plugin_id, {})
            item = manifest.to_dict()
            item.update({
                "enabled": self.enabled(plugin_id),
                "auto_enabled": plugin_id in self.auto_enabled,
                "state_source": str(entry.get("source") or ""),
                "updated_at": str(entry.get("updated_at") or ""),
                "loaded": plugin_id in self._modules and
                          self._modules[plugin_id] is not None,
            })
            if plugin_id in self.errors:
                item["error"] = self.errors[plugin_id]
            plugins.append(item)
        for name, message in sorted(self.errors.items()):
            if name in self.manifests:
                continue
            plugins.append({
                "id": name,
                "name": name,
                "version": "",
                "host_api": "",
                "description": "",
                "default_enabled": False,
                "entry": "",
                "builtin": False,
                "nav_tabs": [],
                "overview_widgets": [],
                "api_handlers": [],
                "actions": [],
                "import_hooks": [],
                "gateway_commands": [],
                "enabled": False,
                "auto_enabled": False,
                "state_source": "",
                "updated_at": "",
                "loaded": False,
                "broken": True,
                "error": message,
            })
        return {
            "plugins": plugins,
            "nav_tabs": tabs,
            "widgets": widgets,
        }

    def toggle(self, plugin_id: str) -> dict[str, Any]:
        manifest = self.manifests.get(plugin_id)
        if manifest is None:
            raise RegistryError(f"未知插件：{plugin_id}")
        new_value = not self.enabled(plugin_id)
        self.state.setdefault(plugin_id, {})
        self.state[plugin_id].update({
            "enabled": new_value,
            "source": "user",
            "updated_at": _stamp(),
        })
        self._write_state(self.state)
        module = self.module(plugin_id)
        if module is not None:
            self._call_hook(plugin_id, module,
                            "on_enable" if new_value else "on_disable")
        return {
            "ok": True,
            "plugin": {
                "id": plugin_id,
                "enabled": new_value,
                "updated_at": self.state[plugin_id]["updated_at"],
            },
            "nav_tabs": self.nav_tabs(),
        }

    def notify_event(self, event: str, payload: dict[str, Any] | None = None
                     ) -> None:
        """向已启用插件广播宿主事件（DDL 增删改完成等）。

        插件可选实现 ``on_host_event(ctx, event, payload)``；钩子异常只记录到
        ``errors``，绝不影响发起写入的宿主请求。
        """
        event = str(event or "").strip()
        if not event:
            return
        payload = dict(payload or {})
        for manifest in self.enabled_manifests():
            module = self.module(manifest.plugin_id)
            if module is None:
                continue
            if not callable(getattr(module, "on_host_event", None)):
                continue
            self._call_hook(manifest.plugin_id, module, "on_host_event",
                            extra=(event, payload))

    # ------------------------------------------------------------ 模块 ----
    def module(self, plugin_id: str):
        if plugin_id in self._modules:
            return self._modules[plugin_id]
        manifest = self.manifests.get(plugin_id)
        if manifest is None:
            return None
        try:
            module = load_module(manifest)
        except PluginError as exc:
            self.errors[plugin_id] = str(exc)
            self._modules[plugin_id] = None
            return None
        self._modules[plugin_id] = module
        self.errors.pop(plugin_id, None)
        self._call_hook(plugin_id, module, "on_load", once=True)
        return module

    def _call_hook(self, plugin_id: str, module, name: str, *,
                   once: bool = False, extra: tuple = ()) -> None:
        hook = getattr(module, name, None)
        if not callable(hook):
            return
        key = (str(self.root), plugin_id)
        if once:
            with _LIFECYCLE_LOCK:
                if key in _LOAD_DONE:
                    return
                _LOAD_DONE.add(key)
        context = {
            "workspace_root": str(self.root),
            "plugins_dir": str(self.plugins_dir),
            "plugin_data_dir": str(self.root / "plugin_data" / plugin_id),
            "plugin_id": plugin_id,
            "registry": self,
            "host_api": HostApi(self.root, plugin_id, registry=self),
        }
        try:
            hook(context, *extra)
        except Exception as exc:  # noqa: BLE001 - 钩子失败不阻断宿主
            self.errors[plugin_id] = (
                f"{name} 钩子失败：{type(exc).__name__}: {exc}")

    def bootstrap(self) -> "PluginRegistry":
        """服务启动时调用：加载已启用插件并触发一次 on_enable。"""
        for manifest in self.enabled_manifests():
            module = self.module(manifest.plugin_id)
            if module is None:
                continue
            key = (str(self.root), manifest.plugin_id)
            with _LIFECYCLE_LOCK:
                already = key in _ENABLE_DONE
                _ENABLE_DONE.add(key)
            if not already:
                self._call_hook(manifest.plugin_id, module, "on_enable",
                                once=False)
        return self

    # ------------------------------------------------------ 声明式聚合 ----
    def nav_tabs(self) -> list[dict[str, Any]]:
        tabs: list[dict[str, Any]] = []
        for manifest in self.enabled_manifests():
            module = self.module(manifest.plugin_id)
            if module is None:
                continue
            badges: dict[str, Any] = {}
            hook = getattr(module, "nav_badge", None)
            if callable(hook):
                try:
                    result = hook(str(self.root))
                    if isinstance(result, dict):
                        badges = result
                    elif isinstance(result, (int, float, str)):
                        badges = {"*": result}
                except Exception as exc:  # noqa: BLE001 - 角标失败不影响标签
                    self.errors[manifest.plugin_id] = (
                        f"nav_badge 钩子失败：{type(exc).__name__}: {exc}")
            for entry in manifest.nav_tabs:
                tab = dict(entry)
                tab["plugin_id"] = manifest.plugin_id
                tab["plugin_name"] = manifest.name
                tab["plugin_version"] = manifest.version
                raw_badge = badges.get(entry["id"], badges.get("*", 0))
                try:
                    tab["badge"] = max(0, int(raw_badge or 0))
                except (TypeError, ValueError):
                    tab["badge"] = 0
                tabs.append(tab)
        return tabs

    def _resolved(self, manifest: PluginManifest, entries: list[dict[str, Any]],
                  ) -> list[tuple[dict[str, Any], Callable]]:
        module = self.module(manifest.plugin_id)
        if module is None:
            return []
        resolved = []
        for entry in entries:
            handler = getattr(module, entry["handler"], None)
            if not callable(handler):
                self.errors[manifest.plugin_id] = (
                    f"清单声明的 handler 不存在：{entry['handler']}")
                continue
            resolved.append((entry, handler))
        return resolved

    def api_routes(self) -> list[dict[str, Any]]:
        routes: list[dict[str, Any]] = []
        for manifest in self.enabled_manifests():
            for entry, handler in self._resolved(manifest,
                                                 manifest.api_handlers):
                routes.append({
                    "plugin_id": manifest.plugin_id,
                    "method": entry["method"],
                    "path": entry["path"],
                    "handler": handler,
                    "raw": bool(entry.get("raw")),
                    "public": bool(entry.get("public")),
                    "binary": bool(entry.get("binary")),
                    "local_only": bool(entry.get("local_only")),
                    "gateway_only": bool(entry.get("gateway_only")),
                    "stream": str(entry.get("stream") or ""),
                })
        return routes

    def find_route_entry(self, method: str, path: str
                         ) -> dict[str, Any] | None:
        """按方法 + 路径查找插件路由；支持 ``<name>`` 单段动态参数。

        返回的条目在命中动态模板时附带 ``params``（如 ``{"widget_id": "x"}``），
        调用方需把它们并回 query 再交给 handler。
        """
        method = method.upper()
        routes = [route for route in self.api_routes()
                  if route["method"] == method]
        for route in routes:
            if route["path"] == path:
                return route
        for route in routes:
            if "<" not in route["path"]:
                continue
            params = _match_path_template(route["path"], path)
            if params is not None:
                matched = dict(route)
                matched["params"] = params
                return matched
        return None

    def find_route(self, method: str, path: str):
        route = self.find_route_entry(method, path)
        return route["handler"] if route is not None else None

    def public_paths(self, method: str = "GET") -> set[str]:
        """声明了 ``public: true`` 的插件路由：由插件自行校验访问令牌。"""
        return {route["path"] for route in self.api_routes()
                if route["method"] == method.upper() and route["public"]}

    def actions(self) -> dict[str, Callable]:
        table: dict[str, Callable] = {}
        for manifest in self.enabled_manifests():
            for entry, handler in self._resolved(manifest, manifest.actions):
                table[entry["id"]] = handler
        return table

    def import_hook(self, hook_id: str) -> Callable | None:
        return self.import_hooks().get(hook_id)

    def import_hooks(self) -> dict[str, Callable]:
        """已启用插件声明的全部导入钩子（id -> handler）。"""
        table: dict[str, Callable] = {}
        for manifest in self.enabled_manifests():
            for entry, handler in self._resolved(manifest,
                                                 manifest.import_hooks):
                table.setdefault(entry["id"], handler)
        return table

    def gateway_commands(self) -> list[dict[str, Any]]:
        """已启用插件的网关快捷指令（清单项 + handler + 插件元数据）。"""
        commands: list[dict[str, Any]] = []
        for manifest in self.enabled_manifests():
            for entry, handler in self._resolved(
                    manifest, manifest.gateway_commands):
                item = dict(entry)
                item["handler"] = handler
                item["plugin_id"] = manifest.plugin_id
                item["plugin_name"] = manifest.name
                commands.append(item)
        return commands

    def gateway_command(self, name: str) -> dict[str, Any] | None:
        name = str(name or "").strip().lower()
        for entry in self.gateway_commands():
            if entry["name"] == name:
                return entry
        return None

    def known_gateway_command(self, name: str) -> bool:
        """已发现（含未启用）的插件里是否有这个指令，用于给出插件未启用的提示。"""
        name = str(name or "").strip().lower()
        return any(entry.get("name") == name
                   for manifest in self.manifests.values()
                   for entry in manifest.gateway_commands)

    def widgets(self, workspace) -> list[dict[str, Any]]:
        widgets: list[dict[str, Any]] = []
        for manifest in self.enabled_manifests():
            for entry, handler in self._resolved(manifest,
                                                 manifest.overview_widgets):
                try:
                    payload = handler(workspace)
                except Exception as exc:  # noqa: BLE001 - 单个卡片失败不拖垮首页
                    payload = {
                        "id": entry.get("id") or entry["handler"],
                        "title": entry.get("title") or entry["handler"],
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                if not isinstance(payload, dict):
                    continue
                widget = dict(payload)
                widget.setdefault("id", entry.get("id") or entry["handler"])
                widget.setdefault("title", entry.get("title") or "")
                widget.setdefault("tab", entry.get("tab") or "")
                if entry.get("hidden") is True:
                    widget["hidden"] = True
                widget["plugin_id"] = manifest.plugin_id
                widget["plugin_name"] = manifest.name
                widgets.append(widget)
        return widgets

    def extend_spaces(self, workspace, rows: list[dict[str, Any]],
                      ) -> list[dict[str, Any]]:
        for manifest in self.enabled_manifests():
            module = self.module(manifest.plugin_id)
            if module is None:
                continue
            hook = getattr(module, "extend_spaces", None)
            if not callable(hook):
                continue
            try:
                result = hook(workspace, rows)
            except Exception as exc:  # noqa: BLE001
                self.errors[manifest.plugin_id] = (
                    f"extend_spaces 失败：{type(exc).__name__}: {exc}")
                continue
            if isinstance(result, list):
                rows = result
        return rows

    def overview_extension(self, workspace) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for manifest in self.enabled_manifests():
            module = self.module(manifest.plugin_id)
            if module is None:
                continue
            hook = getattr(module, "overview_extension", None)
            if not callable(hook):
                continue
            try:
                result = hook(workspace)
            except Exception as exc:  # noqa: BLE001
                self.errors[manifest.plugin_id] = (
                    f"overview_extension 失败：{type(exc).__name__}: {exc}")
                continue
            if isinstance(result, dict):
                merged.update(result)
        return merged
