#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 FolioForge 插件目录骨架（清单 / 入口 / 前端脚本 / 基础测试）。

用法：
    python tools/create_plugin.py <plugin_id> [--name "显示名"] [--root <仓库根>] [--force]

生成结构：
    plugins/<plugin_id>/
    ├─ plugin.json
    ├─ plugin.py
    ├─ web/<plugin_id>.js
    └─ tests/test_<plugin_id>_plugin.py   （写入仓库 tests/ 目录）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.plugins.loader import HOST_API_VERSION  # noqa: E402

PLUGIN_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class ScaffoldError(RuntimeError):
    pass


def _camel(plugin_id: str) -> str:
    return "".join(part.capitalize() for part in plugin_id.split("_") if part) or "Plugin"


def _plugin_json(plugin_id: str, name: str) -> dict:
    return {
        "id": plugin_id,
        "name": name,
        "version": "0.1.0",
        "host_api": HOST_API_VERSION,
        "description": "由 tools/create_plugin.py 生成的插件骨架；按需修改。",
        "default_enabled": False,
        "entry": "plugin.py",
        "builtin": True,
        "nav_tabs": [{
            "id": plugin_id,
            "label": name,
            "icon": "◆",
            "render": f"web/{plugin_id}.js",
            "handler": f"tab_{plugin_id}",
        }],
        "overview_widgets": [{
            "id": f"{plugin_id}_home",
            "title": name,
            "handler": "widget_home",
            "tab": plugin_id,
        }],
        "api_handlers": [{
            "method": "GET",
            "path": f"/api/{plugin_id}/ping",
            "handler": "get_ping",
        }],
        "actions": [{
            "id": f"{plugin_id}.ping",
            "handler": "action_ping",
        }],
        "gateway_commands": [{
            "name": plugin_id,
            "handler": "gateway_command",
            "usage": f"/{plugin_id}",
            "summary": f"{name} 脚手架示例指令",
        }],
    }


PLUGIN_PY = '''# -*- coding: utf-8 -*-
"""{name} 插件入口（脚手架生成）。

插件私有数据统一放在 ``<工作区>/plugin_data/<plugin_id>/``；
停用 / 卸载插件不会删除该目录。
"""
from __future__ import annotations

from pathlib import Path

PLUGIN_ID = "{plugin_id}"


def plugin_data_dir(workspace) -> Path:
    path = Path(workspace.root) / "plugin_data" / PLUGIN_ID
    path.mkdir(parents=True, exist_ok=True)
    return path


def on_load(context: dict) -> None:
    return None


def on_enable(context: dict) -> None:
    return None


def on_disable(context: dict) -> None:
    """停用只解除挂载，绝不清删数据。"""
    return None


def tab_{plugin_id}(context: dict | None = None) -> dict:
    return {{"id": PLUGIN_ID}}


def get_ping(workspace, payload=None, query=None) -> dict:
    return {{"ok": True, "plugin": PLUGIN_ID, "pong": True}}


def action_ping(workspace, args=None) -> dict:
    return {{"ok": True, "plugin": PLUGIN_ID,
            "echo": (args or {{}}).get("value")}}


def widget_home(workspace) -> dict:
    return {{
        "id": "{plugin_id}_home",
        "title": "{name}",
        "tab": PLUGIN_ID,
        "stats": [{{"label": "状态", "value": "已启用"}}],
        "items": [],
        "empty": "在「{name}」标签页查看详情。",
    }}


def gateway_command(workspace, args=None) -> dict:
    return {{"ok": True,
            "message": "{name} 在线（脚手架插件）",
            "result": {{"args": list(args or [])}}}}
'''

WEB_JS = '''/* {name} · 脚手架前端脚本。 */
(function(){{
  const F = window.FolioForge;
  F.registerTab("{plugin_id}", function(panel){{
    panel.innerHTML = `
      <div class="card">
        <div class="card-hd"><h2>{name}</h2>
          <span class="sub">由 tools/create_plugin.py 生成的骨架</span></div>
        <div class="empty">把你的插件 UI 写在这里；数据接口见 plugin.json。</div>
        <div class="actions">
          <button class="btn primary small" id="{plugin_id}-ping">测试接口</button>
        </div>
      </div>`;
    panel.querySelector("#{plugin_id}-ping").onclick = async ()=>{{
      try{{
        const data = await F.api("/api/{plugin_id}/ping");
        F.toast("插件在线：" + (data.plugin || "{plugin_id}"));
      }}catch(err){{ F.toast(err.message); }}
    }};
  }});
}})();
'''

TEST_PY = '''# -*- coding: utf-8 -*-
"""{name} 插件的基础单元测试（由 tools/create_plugin.py 生成）。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.common.workspace import Workspace  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402

PLUGIN_ID = "{plugin_id}"


class Generated{camel}PluginTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.registry = PluginRegistry(self.root,
                                       plugins_dir=ROOT / "plugins")

    def test_manifest_is_discovered_and_off_by_default(self) -> None:
        manifest = self.registry.manifest(PLUGIN_ID)
        self.assertIsNotNone(manifest)
        self.assertFalse(manifest.default_enabled)
        self.assertFalse(self.registry.enabled(PLUGIN_ID))

    def test_toggle_registers_all_surfaces(self) -> None:
        result = self.registry.toggle(PLUGIN_ID)
        self.assertTrue(result["plugin"]["enabled"])
        self.assertIn(PLUGIN_ID, [tab["id"] for tab in self.registry.nav_tabs()])
        handler = self.registry.find_route("GET", f"/api/{{PLUGIN_ID}}/ping")
        self.assertIsNotNone(handler)
        workspace = Workspace.open(self.root)
        self.assertTrue(handler(workspace, None, {{}})["pong"])
        action = self.registry.actions().get(f"{{PLUGIN_ID}}.ping")
        self.assertEqual(action(workspace, {{"value": 7}}).get("echo"), 7)
        self.assertTrue(self.registry.widgets(workspace))
        self.assertIsNotNone(self.registry.gateway_command(PLUGIN_ID))


if __name__ == "__main__":
    unittest.main()
'''


def create_plugin(plugin_id: str, *, name: str = "", root: str | Path | None = None,
                  force: bool = False, emit=print) -> dict:
    plugin_id = str(plugin_id or "").strip()
    if not PLUGIN_ID_RE.match(plugin_id):
        raise ScaffoldError(
            "插件 id 必须以小写字母开头，只含小写字母 / 数字 / 下划线，长度 1–32。")
    repo = Path(root).expanduser().resolve() if root else \
        Path(__file__).resolve().parent.parent
    display = str(name or plugin_id).strip() or plugin_id
    plugin_dir = repo / "plugins" / plugin_id
    test_path = repo / "tests" / f"test_{plugin_id}_plugin.py"
    targets = {
        plugin_dir / "__init__.py": f'# -*- coding: utf-8 -*-\n"""{display} 插件。"""\n',
        plugin_dir / "plugin.json": json.dumps(
            _plugin_json(plugin_id, display), ensure_ascii=False, indent=2) + "\n",
        plugin_dir / "plugin.py": PLUGIN_PY.format(
            name=display, plugin_id=plugin_id),
        plugin_dir / "web" / f"{plugin_id}.js": WEB_JS.format(
            name=display, plugin_id=plugin_id),
        test_path: TEST_PY.format(
            name=display, plugin_id=plugin_id, camel=_camel(plugin_id)),
    }
    existing = [path for path in targets if path.exists()]
    if existing and not force:
        raise ScaffoldError(
            "目标已存在（加 --force 覆盖生成文件）："
            + "、".join(str(path.relative_to(repo)) for path in existing))
    for path, content in targets.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    emit(f"已生成插件 {plugin_id}（{display}）：")
    for path in targets:
        emit(f"  - {path.relative_to(repo).as_posix()}")
    emit("下一步：")
    emit(f"  1. 在插件中心启用 {display}，或 POST /api/plugins/{plugin_id}/toggle")
    emit(f"  2. 运行 python -m unittest tests.test_{plugin_id}_plugin -v")
    emit("  3. 参考 docs/plugin-guide.md 扩展导航 / 卡片 / 接口 / 导入钩子")
    return {"ok": True, "plugin_id": plugin_id,
            "files": [str(path) for path in targets]}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    parser = argparse.ArgumentParser(
        prog="tools/create_plugin.py",
        description="生成 FolioForge 插件目录骨架")
    parser.add_argument("plugin_id", help="小写插件 id，如 habit_pulse")
    parser.add_argument("--name", default="", help="插件显示名")
    parser.add_argument("--root", default="", help="仓库根（默认本脚本上级目录）")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的生成文件")
    args = parser.parse_args(argv)
    try:
        create_plugin(args.plugin_id, name=args.name,
                      root=args.root or None, force=args.force)
    except ScaffoldError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
