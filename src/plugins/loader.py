# -*- coding: utf-8 -*-
"""插件清单发现与模块加载。

分层单源布局（同 id 按优先级去重，不报错）：

    <仓库根>/plugins/<plugin_id>/          第三方已安装插件与显式本地覆盖
    <仓库根>/registry/bundles/<plugin_id>/ 官方内置单源（git 跟踪，直载）
    workspace.json.plugins.extra_dirs      工作区私有插件目录

每个插件目录含 ``plugin.json`` 声明式清单与 ``plugin.py`` 生命周期钩子。
官方内置源仅在有效安装目录为仓库默认 ``plugins/`` 且未设置
``FOLIOFORGE_PLUGINS_DIR`` 覆盖时参与发现，自定义目录（如测试 tmp_path）
保持隔离。清单字段见 docs/data-contracts.md §7；模块加载失败不会让宿主崩溃，
错误会记录在注册表的 ``errors`` 中并以“未加载插件”的形式展示。
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKBENCH_ROOT = REPO_ROOT
DEFAULT_PLUGINS_DIR = REPO_ROOT / "plugins"
OFFICIAL_BUNDLES_DIR = REPO_ROOT / "registry" / "bundles"
PLUGINS_DIR_ENV = "FOLIOFORGE_PLUGINS_DIR"
HOST_API_VERSION = "1.6"
HOST_API_PARTS = (1, 6)
HOST_API_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})$")
PLUGIN_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
ENTRY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\.py$")
TAB_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
HEALTH_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")


class PluginError(RuntimeError):
    """插件清单不合法或加载失败。"""


def plugins_root() -> Path:
    """插件安装目录：默认 ``<仓库根>/plugins``，可用环境变量覆盖。"""
    override = (os.environ.get(PLUGINS_DIR_ENV) or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return DEFAULT_PLUGINS_DIR


def official_bundles_active(plugins_dir: str | Path | None = None) -> bool:
    """官方内置源是否参与发现/资源服务。

    仅当有效安装目录解析为仓库默认 ``plugins/`` 且未设置环境变量覆盖时
    开启；自定义目录（测试 tmp_path、便携安装区）保持隔离。
    """
    if (os.environ.get(PLUGINS_DIR_ENV) or "").strip():
        return False
    root = (Path(plugins_dir).expanduser().resolve()
            if plugins_dir else DEFAULT_PLUGINS_DIR.resolve())
    return root == DEFAULT_PLUGINS_DIR.resolve()


def check_host_api(value: Any, *, plugin_id: str = "") -> str:
    """校验插件声明的 host_api 是否兼容宿主（同主版本且次版本不超前）。"""
    text = str(value or "").strip()
    label = plugin_id or "插件"
    match = HOST_API_RE.match(text)
    if not match:
        raise PluginError(
            f"{label} 缺少合法的 host_api（宿主支持 {HOST_API_VERSION}）。")
    major, minor = int(match.group(1)), int(match.group(2))
    host_major, host_minor = HOST_API_PARTS
    if major != host_major or minor > host_minor:
        raise PluginError(
            f"{label} 与宿主 API 不兼容：插件要求 {major}.{minor}，"
            f"宿主支持 {host_major}.{host_minor}。")
    return f"{major}.{minor}"


@dataclass
class PluginManifest:
    plugin_id: str
    name: str
    version: str = "0.0.0"
    host_api: str = ""
    description: str = ""
    default_enabled: bool = False
    entry: str = "plugin.py"
    builtin: bool = True
    permissions: list[str] = field(default_factory=list)
    nav_tabs: list[dict[str, Any]] = field(default_factory=list)
    overview_widgets: list[dict[str, Any]] = field(default_factory=list)
    api_handlers: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    import_hooks: list[dict[str, Any]] = field(default_factory=list)
    gateway_commands: list[dict[str, Any]] = field(default_factory=list)
    health_checks: list[dict[str, Any]] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    shortcuts: list[dict[str, Any]] = field(default_factory=list)
    calendar_view: dict[str, Any] = field(default_factory=dict)
    directory: Path = field(default_factory=Path)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.plugin_id,
            "name": self.name,
            "version": self.version,
            "host_api": self.host_api,
            "description": self.description,
            "default_enabled": bool(self.default_enabled),
            "entry": self.entry,
            "builtin": bool(self.builtin),
            "permissions": list(self.permissions),
            "nav_tabs": [dict(item) for item in self.nav_tabs],
            "overview_widgets": [dict(item) for item in self.overview_widgets],
            "api_handlers": [dict(item) for item in self.api_handlers],
            "actions": [dict(item) for item in self.actions],
            "import_hooks": [dict(item) for item in self.import_hooks],
            "gateway_commands": [dict(item) for item in self.gateway_commands],
            "health_checks": [dict(item) for item in self.health_checks],
            "settings": dict(self.settings),
            "shortcuts": [dict(item) for item in self.shortcuts],
            "calendar_view": dict(self.calendar_view),
        }


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PluginError(f"无法读取插件清单 {path}：{exc}") from exc


def _handler_list(raw: Any, kind: str, plugin_id: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise PluginError(f"插件 {plugin_id} 的 {kind} 必须是数组。")
    out: list[dict[str, Any]] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise PluginError(f"插件 {plugin_id} 的 {kind}[{index}] 必须是对象。")
        entry = dict(item)
        handler = str(entry.get("handler") or "").strip()
        if not handler and kind != "health_checks":
            raise PluginError(
                f"插件 {plugin_id} 的 {kind}[{index}] 缺少 handler。")
        entry["handler"] = handler
        if kind == "health_checks":
            check_id = str(entry.get("id") or "").strip()
            if not HEALTH_ID_RE.match(check_id):
                raise PluginError(
                    f"插件 {plugin_id} 的健康探针 id 非法：{check_id!r}")
            entry["id"] = check_id
            entry["label"] = str(entry.get("label") or check_id).strip()
        elif kind == "nav_tabs":
            tab_id = str(entry.get("id") or "").strip()
            if not TAB_ID_RE.match(tab_id):
                raise PluginError(
                    f"插件 {plugin_id} 的导航标签 id 非法：{tab_id!r}")
            entry["id"] = tab_id
            entry["label"] = str(entry.get("label") or tab_id).strip()
            entry["icon"] = str(entry.get("icon") or "").strip()
            entry["render"] = str(entry.get("render") or "").strip()
        elif kind == "api_handlers":
            method = str(entry.get("method") or "GET").strip().upper()
            path = str(entry.get("path") or "").strip()
            if method not in ("GET", "POST"):
                raise PluginError(
                    f"插件 {plugin_id} 的接口 {path or '?'} 方法只支持 GET/POST。")
            if not path.startswith("/"):
                raise PluginError(
                    f"插件 {plugin_id} 的接口路径必须以 / 开头：{path!r}")
            entry["method"] = method
            entry["path"] = path
            entry["raw"] = bool(entry.get("raw"))
            entry["public"] = bool(entry.get("public"))
            entry["binary"] = bool(entry.get("binary"))
            entry["local_only"] = bool(entry.get("local_only"))
            entry["gateway_only"] = bool(entry.get("gateway_only"))
            stream = str(entry.get("stream") or "").strip().lower()
            if stream not in ("", "sse"):
                raise PluginError(
                    f"插件 {plugin_id} 的接口 {path} stream 只支持 sse。")
            entry["stream"] = stream
        elif kind == "actions":
            action_id = str(entry.get("id") or "").strip()
            if not action_id:
                raise PluginError(
                    f"插件 {plugin_id} 的 actions[{index}] 缺少 id。")
            entry["id"] = action_id
        elif kind == "import_hooks":
            hook_id = str(entry.get("id") or "").strip()
            if not hook_id:
                raise PluginError(
                    f"插件 {plugin_id} 的 import_hooks[{index}] 缺少 id。")
            entry["id"] = hook_id
        elif kind == "gateway_commands":
            name = str(entry.get("name") or "").strip().lower()
            if not TAB_ID_RE.match(name):
                raise PluginError(
                    f"插件 {plugin_id} 的网关指令名非法：{name!r}")
            entry["name"] = name
            entry["usage"] = str(entry.get("usage") or ("/" + name)).strip()
            entry["summary"] = str(entry.get("summary") or "").strip()
        out.append(entry)
    return out


def _settings(raw: Any, plugin_id: str) -> dict[str, Any]:
    """可选配置面板声明：``{render, label, handler}``。

    ``render`` 为相对插件目录的前端脚本，按钮点击时经
    ``/plugin-assets/<id>/<render>`` 按需加载，脚本需调用
    ``window.FolioForge.registerSettings(id, renderFn)`` 注册打开函数。
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise PluginError(f"插件 {plugin_id} 的 settings 必须是对象。")
    render = str(raw.get("render") or "").strip()
    if render and ".." in render.replace("\\", "/").split("/"):
        raise PluginError(f"插件 {plugin_id} 的 settings.render 不能包含 ..")
    return {
        "render": render,
        "handler": str(raw.get("handler") or "").strip(),
        "label": str(raw.get("label") or "插件配置").strip() or "插件配置",
    }


def _calendar_view(raw: Any, plugin_id: str) -> dict[str, Any]:
    """可选可视化日历挂载声明：``{render, label}``。

    ``render`` 为相对插件目录的前端脚本，宿主在「事务与监控」页按需经
    ``/plugin-assets/<id>/<render>`` 加载，脚本需调用
    ``window.FolioForge.registerCalendarView(id, mountFn)`` 注册挂载函数；
    插件停用时宿主自动降级为内置只读排期。
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise PluginError(f"插件 {plugin_id} 的 calendar_view 必须是对象。")
    render = str(raw.get("render") or "").strip()
    if render and ".." in render.replace("\\", "/").split("/"):
        raise PluginError(f"插件 {plugin_id} 的 calendar_view.render 不能包含 ..")
    return {
        "render": render,
        "label": (str(raw.get("label") or "日历视图").strip()
                  or "日历视图"),
    }


def _shortcuts(raw: Any, plugin_id: str) -> list[dict[str, Any]]:
    """宿主页面快捷入口：``{surface, label, settings?}``。"""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise PluginError(f"插件 {plugin_id} 的 shortcuts 必须是数组。")
    out: list[dict[str, Any]] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise PluginError(
                f"插件 {plugin_id} 的 shortcuts[{index}] 必须是对象。")
        entry = dict(item)
        entry["surface"] = str(entry.get("surface") or "affairs").strip()
        entry["label"] = str(entry.get("label") or "").strip()
        if not entry["label"]:
            raise PluginError(
                f"插件 {plugin_id} 的 shortcuts[{index}] 缺少 label。")
        out.append(entry)
    return out


def load_manifest(path: Path, *, check_dir: bool = True) -> PluginManifest:
    payload = _read_json(path)
    if not isinstance(payload, dict):
        raise PluginError(f"插件清单必须是 JSON 对象：{path}")
    plugin_id = str(payload.get("id") or "").strip()
    if not PLUGIN_ID_RE.match(plugin_id):
        raise PluginError(f"插件 id 非法：{plugin_id!r}（应为小写字母开头的标识）")
    if check_dir and plugin_id != path.parent.name:
        raise PluginError(
            f"插件目录名与 id 不一致：{path.parent.name!r} != {plugin_id!r}")
    host_api = check_host_api(payload.get("host_api"), plugin_id=plugin_id)
    entry = str(payload.get("entry") or "plugin.py").strip()
    if not ENTRY_RE.match(entry):
        raise PluginError(f"插件 {plugin_id} 的 entry 必须是单文件模块名：{entry!r}")
    name = str(payload.get("name") or plugin_id).strip() or plugin_id
    permissions = payload.get("permissions")
    permissions = [str(item) for item in permissions
                   if isinstance(item, str) and item.strip()] \
        if isinstance(permissions, list) else []
    return PluginManifest(
        plugin_id=plugin_id,
        name=name,
        version=str(payload.get("version") or "0.0.0"),
        host_api=host_api,
        description=str(payload.get("description") or ""),
        default_enabled=bool(payload.get("default_enabled")),
        entry=entry,
        builtin=bool(payload.get("builtin", True)),
        permissions=permissions,
        nav_tabs=_handler_list(payload.get("nav_tabs"), "nav_tabs", plugin_id),
        overview_widgets=_handler_list(
            payload.get("overview_widgets"), "overview_widgets", plugin_id),
        api_handlers=_handler_list(
            payload.get("api_handlers"), "api_handlers", plugin_id),
        actions=_handler_list(payload.get("actions"), "actions", plugin_id),
        import_hooks=_handler_list(
            payload.get("import_hooks"), "import_hooks", plugin_id),
        gateway_commands=_handler_list(
            payload.get("gateway_commands"), "gateway_commands", plugin_id),
        health_checks=_handler_list(
            payload.get("health_checks"), "health_checks", plugin_id),
        settings=_settings(payload.get("settings"), plugin_id),
        shortcuts=_shortcuts(payload.get("shortcuts"), plugin_id),
        calendar_view=_calendar_view(payload.get("calendar_view"), plugin_id),
        directory=path.parent,
    )


def discover(plugins_dir: str | Path | None = None,
             errors: dict[str, str] | None = None,
             extra_dirs: list[str | Path] | None = None,
             include_official_bundles: bool | None = None
             ) -> dict[str, PluginManifest]:
    """按优先级扫描插件清单：``plugins/`` 覆盖 > 官方内置源 > ``extra_dirs``。

    ``include_official_bundles=None`` 时自动判定：有效安装目录为仓库默认
    ``plugins/`` 且未设置 ``FOLIOFORGE_PLUGINS_DIR`` 覆盖才纳入
    ``registry/bundles/``，自定义目录保持隔离。``extra_dirs`` 是工作区
    ``workspace.json.plugins.extra_dirs`` 声明的附加目录（用于本机私有
    插件）；同 id 按优先级去重。单个插件的清单错误只记录到 ``errors``
    （按目录名），不影响其它插件与宿主。
    """
    root = Path(plugins_dir) if plugins_dir else plugins_root()
    if include_official_bundles is None:
        include_official_bundles = official_bundles_active(root)
    roots = [root]
    if include_official_bundles and OFFICIAL_BUNDLES_DIR not in roots:
        roots.append(OFFICIAL_BUNDLES_DIR)
    for item in extra_dirs or []:
        path = Path(item)
        if path not in roots:
            roots.append(path)
    manifests: dict[str, PluginManifest] = {}
    for root in roots:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name.startswith((".", "_")):
                continue
            manifest_path = child / "plugin.json"
            if not manifest_path.is_file():
                continue
            try:
                manifest = load_manifest(manifest_path)
            except PluginError as exc:
                if errors is not None:
                    errors[child.name] = str(exc)
                continue
            manifests.setdefault(manifest.plugin_id, manifest)
    return manifests


def resolve_extra_plugin_dirs(workspace_root: str | Path) -> list[Path]:
    """读取 ``workspace.json.plugins.extra_dirs``（仅工作区内相对路径）。

    绝对路径、``..`` 越界与不存在的目录一律跳过，避免把工作台变成
    任意目录代码加载器。
    """
    import json
    root = Path(workspace_root).expanduser().resolve()
    try:
        payload = json.loads((root / "workspace.json").read_text(
            encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return []
    plugins = payload.get("plugins") if isinstance(payload, dict) else None
    raw = plugins.get("extra_dirs") if isinstance(plugins, dict) else None
    if not isinstance(raw, list):
        return []
    out: list[Path] = []
    for item in raw[:8]:
        text = str(item or "").strip()
        if not text:
            continue
        candidate = Path(text)
        if candidate.is_absolute():
            continue
        resolved = (root / candidate).resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            continue
        if resolved.is_dir() and resolved not in out:
            out.append(resolved)
    return out


_MODULE_CACHE: dict[str, Any] = {}


def _resolved_path(value: Any) -> Path | None:
    try:
        return Path(str(value)).expanduser().resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        return None


def ensure_workbench_import_path() -> None:
    """确保 WORKBENCH_ROOT 位于 sys.path 首位，优先于外部宿主目录。"""
    root = REPO_ROOT.resolve()
    kept: list[str] = []
    for entry in sys.path:
        candidate = _resolved_path(entry)
        if candidate is not None and candidate == root:
            continue
        kept.append(entry)
    sys.path[:] = [str(root), *kept]


def _prepend_package_search_path(package: Any, directory: Path) -> None:
    target = directory.resolve()
    raw_path = getattr(package, "__path__", None)
    if raw_path is None:
        return
    kept: list[str] = []
    for item in list(raw_path):
        candidate = _resolved_path(item)
        if candidate is not None and candidate == target:
            continue
        kept.append(str(item))
    new_path = [str(target), *kept]
    package.__path__ = new_path  # type: ignore[attr-defined]
    spec = getattr(package, "__spec__", None)
    if spec is not None and \
            getattr(spec, "submodule_search_locations", None) is not None:
        try:
            spec.submodule_search_locations = list(new_path)
        except (AttributeError, TypeError):
            pass


def ensure_plugins_package_path(plugins_dir: str | Path | None = None) -> None:
    """把工作台插件目录注入顶层 ``plugins`` 包，避免外部同名包劫持搜索。

    官方内置源启用时一并注入 ``registry/bundles``，使官方插件与测试直挂
    的 ``plugins.<id>`` 导入共享同一模块实例。
    """
    workspace_plugins = DEFAULT_PLUGINS_DIR.resolve()
    package = sys.modules.get("plugins")
    if package is None:
        spec = importlib.util.spec_from_loader(
            "plugins", loader=None, is_package=True)
        if spec is None:
            return
        package = importlib.util.module_from_spec(spec)
        package.__path__ = [str(workspace_plugins)]  # type: ignore[attr-defined]
        package.__package__ = "plugins"
        sys.modules["plugins"] = package
    ordered = [workspace_plugins]
    if official_bundles_active():
        bundles = OFFICIAL_BUNDLES_DIR.resolve()
        if bundles not in ordered:
            ordered.append(bundles)
    if plugins_dir:
        target = Path(plugins_dir).expanduser().resolve()
        if target not in ordered:
            ordered.append(target)
    # 逆序前插：工作台自带 plugin 目录始终排在首位
    for directory in reversed(ordered):
        _prepend_package_search_path(package, directory)


def _module_under_dir(module: Any, directory: Path) -> bool:
    file_value = getattr(module, "__file__", None)
    path = _resolved_path(file_value) if file_value else None
    if path is None:
        return False
    try:
        path.relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def _evict_foreign_plugin_modules(manifest: PluginManifest) -> None:
    package_name = f"plugins.{manifest.plugin_id}"
    cached = sys.modules.get(package_name)
    if cached is None or _module_under_dir(cached, manifest.directory):
        return
    for name in list(sys.modules):
        if name == package_name or name.startswith(package_name + "."):
            sys.modules.pop(name, None)


def _load_by_path(manifest: PluginManifest):
    package_name = "folioforge_plugin_" + manifest.plugin_id
    init_path = manifest.directory / "__init__.py"
    search = [str(manifest.directory)]
    if init_path.is_file():
        spec = importlib.util.spec_from_file_location(
            package_name, init_path, submodule_search_locations=search)
    else:
        spec = importlib.util.spec_from_loader(
            package_name, loader=None, is_package=True)
    if spec is None:
        raise PluginError(f"无法为插件 {manifest.plugin_id} 创建模块规格。")
    package = importlib.util.module_from_spec(spec)
    package.__path__ = search  # type: ignore[attr-defined]
    sys.modules[package_name] = package
    if spec.loader is not None:
        spec.loader.exec_module(package)
    entry_path = manifest.directory / manifest.entry
    module_name = f"{package_name}.{Path(manifest.entry).stem}"
    entry_spec = importlib.util.spec_from_file_location(module_name, entry_path)
    if entry_spec is None or entry_spec.loader is None:
        raise PluginError(f"无法加载插件入口：{entry_path}")
    module = importlib.util.module_from_spec(entry_spec)
    sys.modules[module_name] = module
    entry_spec.loader.exec_module(module)
    return module


def load_module(manifest: PluginManifest):
    """导入插件入口模块（进程内缓存；失败抛 PluginError）。"""
    key = str(manifest.directory.resolve())
    if key in _MODULE_CACHE:
        return _MODULE_CACHE[key]
    entry_path = manifest.directory / manifest.entry
    if not entry_path.is_file():
        raise PluginError(
            f"插件 {manifest.plugin_id} 缺少入口文件：{manifest.entry}")
    try:
        ensure_workbench_import_path()
        ensure_plugins_package_path()
        single_source_roots = (DEFAULT_PLUGINS_DIR.resolve(),
                               OFFICIAL_BUNDLES_DIR.resolve())
        if manifest.directory.parent.resolve() in single_source_roots:
            _evict_foreign_plugin_modules(manifest)
            module = importlib.import_module(
                f"plugins.{manifest.plugin_id}.{Path(manifest.entry).stem}")
            if not _module_under_dir(module, manifest.directory):
                _evict_foreign_plugin_modules(manifest)
                module = _load_by_path(manifest)
        else:
            module = _load_by_path(manifest)
    except PluginError:
        raise
    except Exception as exc:  # noqa: BLE001 - 第三方插件不得拖垮宿主
        raise PluginError(
            f"插件 {manifest.plugin_id} 加载失败："
            f"{type(exc).__name__}: {exc}") from exc
    _MODULE_CACHE[key] = module
    return module
