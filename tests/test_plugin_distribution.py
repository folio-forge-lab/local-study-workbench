# -*- coding: utf-8 -*-
"""插件分发：目录清单、安装器安全边界、熔断隔离、向导 API 与升级兼容。"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from src.common.workspace import Workspace  # noqa: E402
from src.gateway import CommandRouter, create_server as create_gateway  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.plugins.catalog import (  # noqa: E402
    CatalogError,
    load_catalog,
    validate_catalog,
)
from src.plugins.loader import (  # noqa: E402
    DEFAULT_PLUGINS_DIR,
    HOST_API_VERSION,
    OFFICIAL_BUNDLES_DIR,
    discover,
)
from src.plugins.manager import (  # noqa: E402
    PluginInstallError,
    install_from_catalog,
    install_from_local_dir,
    install_from_zip_bytes,
    install_from_url,
    resolve_source,
    restore_official_bundle,
    uninstall,
)
from src.web.server import create_web_server  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))


def _manifest(plugin_id: str, *, host_api: str = HOST_API_VERSION,
              default_enabled: bool = True, **extra) -> dict:
    payload = {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "host_api": host_api,
        "description": "测试插件",
        "default_enabled": default_enabled,
        "entry": "plugin.py",
    }
    payload.update(extra)
    return payload


def _plugin_zip(plugin_id: str = "zip_probe", *, host_api: str = HOST_API_VERSION,
                extra_files: dict[str, str] | None = None,
                manifest: dict | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        payload = manifest if manifest is not None else _manifest(
            plugin_id, host_api=host_api)
        archive.writestr(f"{plugin_id}/plugin.json",
                         json.dumps(payload, ensure_ascii=False))
        archive.writestr(f"{plugin_id}/plugin.py",
                         "def on_load(ctx):\n    return None\n")
        for name, content in (extra_files or {}).items():
            archive.writestr(name, content)
    return buffer.getvalue()


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: D102 - 测试静默
        pass


class CatalogTests(unittest.TestCase):
    def test_official_catalog_is_consistent(self) -> None:
        catalog = load_catalog()
        ids = [entry["id"] for entry in catalog["plugins"]]
        self.assertEqual(ids, ["study_pack", "quick_inbox", "habit_pulse",
                               "calendar_sync", "info_feed", "device_bridge",
                               "snooker_rankings"])
        for entry in catalog["plugins"]:
            self.assertEqual(entry["source_type"], "official")
            self.assertTrue(entry["verified"])
            self.assertEqual(entry["host_api"], HOST_API_VERSION)
            bundle = ROOT / entry["bundle_path"]
            self.assertTrue((bundle / "plugin.json").is_file(), bundle)

    def test_official_device_bridge_plugins_use_lf_and_match_copies(self) -> None:
        bundle_dir = ROOT / "registry" / "bundles" / "device_bridge"
        installed_dir = ROOT / "plugins" / "device_bridge"
        bundles = sorted(bundle_dir.glob("*.py"))
        self.assertTrue(bundles)
        for bundle in bundles:
            bundle_bytes = bundle.read_bytes()
            self.assertNotIn(
                b"\r\n", bundle_bytes,
                f"官方插件包源不应包含 CRLF：{bundle.relative_to(ROOT)}")
            # 干净 CI 中 plugins/ 安装区可能不存在；仅存在时校验副本逐字节一致。
            if installed_dir.is_dir():
                installed = installed_dir / bundle.name
                self.assertTrue(installed.is_file(), installed)
                self.assertEqual(
                    installed.read_bytes(), bundle_bytes,
                    f"plugins 副本与官方包源不一致（疑似 CRLF 漂移）："
                    f"{bundle.name}")

    def test_invalid_entries_are_rejected(self) -> None:
        bad_entries = [
            {"id": "BadId", "name": "x", "host_api": "1.6",
             "category": "life", "source_type": "official",
             "bundle_path": "registry/bundles/study_pack", "verified": True},
            {"id": "demo", "name": "x", "host_api": "not-a-version",
             "category": "life", "source_type": "github",
             "repo_url": "https://github.com/owner/repo"},
            {"id": "demo", "name": "x", "host_api": "1.6",
             "category": "life", "source_type": "zip",
             "url": "https://example.com/a.zip",
             "subdir": "../escape"},
            {"id": "demo", "name": "x", "host_api": "1.6",
             "category": "life", "source_type": "official",
             "bundle_path": "../outside"},
        ]
        for entry in bad_entries:
            with self.assertRaises(CatalogError):
                validate_catalog({"plugins": [entry]})

    def test_github_and_zip_entries_parse(self) -> None:
        payload = validate_catalog({"plugins": [
            {"id": "gh_demo", "name": "GH", "host_api": "1.6",
             "category": "life", "source_type": "github",
             "repo_url": "https://github.com/owner/repo",
             "ref": "main", "subdir": "plugins/demo"},
            {"id": "zip_demo", "name": "ZIP", "host_api": "1.6",
             "category": "study", "source_type": "zip",
             "url": "https://example.com/demo.zip",
             "sha256": "a" * 64},
        ]})
        self.assertEqual(payload["plugins"][0]["subdir"], "plugins/demo")
        self.assertFalse(payload["plugins"][1]["verified"])


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = self.tmp / "wb"
        self.wb.mkdir()
        self.plugins = self.tmp / "plugins"

    def test_official_install_then_uninstall_keeps_data(self) -> None:
        result = install_from_catalog("habit_pulse", plugins_dir=self.plugins,
                                      data_dir=self.wb, enable=True)
        # 单源直载：安装只校验包源并登记状态，不再产生物理副本。
        self.assertEqual(result["path"],
                         str(ROOT / "registry" / "bundles" / "habit_pulse"))
        self.assertFalse((self.plugins / "habit_pulse").exists())
        state = json.loads((self.wb / "state" / "plugins.json").read_text(
            encoding="utf-8"))
        self.assertTrue(state["plugins"]["habit_pulse"]["enabled"])

        data_file = self.wb / "plugin_data" / "habit_pulse" / "keep.json"
        data_file.parent.mkdir(parents=True)
        data_file.write_text('{"keep": true}', encoding="utf-8")
        clips = self.wb / "clips" / "clips.json"
        clips.parent.mkdir()
        clips.write_text('{"clips": []}', encoding="utf-8")

        outcome = uninstall("habit_pulse", plugins_dir=self.plugins,
                            data_dir=self.wb)
        self.assertFalse(outcome["removed"])
        self.assertTrue(outcome["state_updated"])
        self.assertFalse((self.plugins / "habit_pulse").exists())
        self.assertTrue(
            (ROOT / "registry" / "bundles" / "habit_pulse" / "plugin.json")
            .is_file())
        self.assertTrue(data_file.is_file())
        self.assertTrue(clips.is_file())
        state = json.loads((self.wb / "state" / "plugins.json").read_text(
            encoding="utf-8"))
        self.assertFalse(state["plugins"]["habit_pulse"]["enabled"])
        self.assertEqual(state["plugins"]["habit_pulse"]["source"],
                         "uninstalled")

    def test_install_keeps_existing_enable_state(self) -> None:
        state_path = self.wb / "state" / "plugins.json"
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps({
            "schema_version": "1.0",
            "auto_enabled": [],
            "plugins": {"habit_pulse": {"enabled": False, "source": "user"}},
        }), encoding="utf-8")
        install_from_catalog("habit_pulse", plugins_dir=self.plugins,
                             data_dir=self.wb, enable=True)
        state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertFalse(state["plugins"]["habit_pulse"]["enabled"])

    def test_reinstall_is_rejected(self) -> None:
        install_from_catalog("quick_inbox", plugins_dir=self.plugins,
                             data_dir=self.wb)
        with self.assertRaises(PluginInstallError):
            install_from_catalog("quick_inbox", plugins_dir=self.plugins,
                                 data_dir=self.wb)

    def test_upgrade_restores_enabled_missing_bundle(self) -> None:
        state_path = self.wb / "state" / "plugins.json"
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps({
            "schema_version": "1.0",
            "auto_enabled": ["study_pack"],
            "plugins": {"study_pack": {"enabled": True, "source": "auto"}},
        }), encoding="utf-8")
        # 默认安装区：官方单源直载，无需复制即可恢复启用状态。
        registry = PluginRegistry(self.wb)
        self.assertTrue(registry.enabled("study_pack"))
        self.assertIsNotNone(registry.manifest("study_pack"))
        self.assertFalse((self.plugins / "study_pack").exists())

    def test_legacy_learning_data_restores_study_pack(self) -> None:
        bricks = self.wb / "courses" / "demo" / "bricks"
        bricks.mkdir(parents=True)
        (bricks / "demo.bricks.json").write_text("{}", encoding="utf-8")
        registry = PluginRegistry(self.wb)
        self.assertTrue(registry.enabled("study_pack"))
        self.assertIsNotNone(registry.manifest("study_pack"))
        self.assertFalse((self.plugins / "study_pack").exists())


class LocalDirInstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = self.tmp / "wb"
        self.wb.mkdir()
        self.plugins = self.tmp / "plugins"
        self.source = self.tmp / "dev_plugin"
        self.source.mkdir()
        (self.source / "plugin.json").write_text(json.dumps(
            _manifest("dev_plugin")), encoding="utf-8")
        (self.source / "plugin.py").write_text("\n", encoding="utf-8")

    def test_local_dir_install_and_host_api_check(self) -> None:
        result = install_from_local_dir(
            self.source, plugins_dir=self.plugins, data_dir=self.wb)
        self.assertEqual(result["id"], "dev_plugin")
        self.assertTrue((self.plugins / "dev_plugin" / "plugin.json").is_file())
        state = json.loads((self.wb / "state" / "plugins.json").read_text(
            encoding="utf-8"))
        self.assertTrue(state["plugins"]["dev_plugin"]["enabled"])
        with self.assertRaises(PluginInstallError):
            install_from_local_dir(self.source, plugins_dir=self.plugins,
                                   data_dir=self.wb)

    def test_local_dir_host_api_mismatch(self) -> None:
        (self.source / "plugin.json").write_text(json.dumps(
            _manifest("dev_plugin", host_api="9.9")), encoding="utf-8")
        with self.assertRaises(PluginInstallError) as ctx:
            install_from_local_dir(self.source, plugins_dir=self.plugins,
                                   data_dir=self.wb)
        self.assertIn("不兼容", str(ctx.exception))


class ZipInstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = self.tmp / "wb"
        self.wb.mkdir()
        self.plugins = self.tmp / "plugins"

    def test_zip_bytes_install_and_enable(self) -> None:
        result = install_from_zip_bytes(
            _plugin_zip("zip_probe"), plugins_dir=self.plugins,
            data_dir=self.wb)
        self.assertEqual(result["id"], "zip_probe")
        manifest = json.loads(
            (self.plugins / "zip_probe" / "plugin.json").read_text(
                encoding="utf-8"))
        self.assertEqual(manifest["host_api"], HOST_API_VERSION)
        state = json.loads((self.wb / "state" / "plugins.json").read_text(
            encoding="utf-8"))
        self.assertTrue(state["plugins"]["zip_probe"]["enabled"])

    def test_path_traversal_is_rejected(self) -> None:
        payload = _plugin_zip("zip_probe", extra_files={
            "../evil.txt": "pwned", "zip_probe/../../evil2.txt": "pwned"})
        with self.assertRaises(PluginInstallError):
            install_from_zip_bytes(payload, plugins_dir=self.plugins,
                                   data_dir=self.wb)
        self.assertFalse((self.tmp / "evil.txt").exists())
        self.assertFalse((self.plugins / "zip_probe").exists())

    def test_host_api_mismatch_is_rejected(self) -> None:
        with self.assertRaises(PluginInstallError) as ctx:
            install_from_zip_bytes(
                _plugin_zip("future_probe", host_api="9.9"),
                plugins_dir=self.plugins, data_dir=self.wb)
        self.assertIn("不兼容", str(ctx.exception))
        self.assertFalse((self.plugins / "future_probe").exists())

    def test_missing_host_api_is_rejected(self) -> None:
        payload = _plugin_zip("legacy_probe", manifest={
            "id": "legacy_probe", "name": "旧插件", "default_enabled": True,
            "entry": "plugin.py"})
        with self.assertRaises(PluginInstallError) as ctx:
            install_from_zip_bytes(payload, plugins_dir=self.plugins,
                                   data_dir=self.wb)
        self.assertIn("host_api", str(ctx.exception))

    def test_subdir_required_when_multiple_candidates(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for plugin_id in ("pack_a", "pack_b"):
                archive.writestr(f"{plugin_id}/plugin.json", json.dumps(
                    _manifest(plugin_id)))
                archive.writestr(f"{plugin_id}/plugin.py", "\n")
        with self.assertRaises(PluginInstallError) as ctx:
            install_from_zip_bytes(buffer.getvalue(),
                                   plugins_dir=self.plugins, data_dir=self.wb)
        self.assertIn("subdir", str(ctx.exception))
        result = install_from_zip_bytes(buffer.getvalue(),
                                        plugins_dir=self.plugins,
                                        data_dir=self.wb,
                                        subdir="pack_b")
        self.assertEqual(result["id"], "pack_b")

    def test_download_install_from_local_zip_url(self) -> None:
        serve_dir = self.tmp / "serve"
        serve_dir.mkdir()
        (serve_dir / "plugin.zip").write_bytes(_plugin_zip("url_probe"))
        handler = lambda *args, **kwargs: QuietHandler(  # noqa: E731
            *args, directory=str(serve_dir), **kwargs)
        httpd = ThreadingHTTPServer(("localhost", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        url = f"http://localhost:{httpd.server_address[1]}/plugin.zip"
        result = install_from_url(url, plugins_dir=self.plugins,
                                  data_dir=self.wb)
        self.assertEqual(result["id"], "url_probe")
        self.assertTrue((self.plugins / "url_probe" / "plugin.json").is_file())

    def test_github_url_translation(self) -> None:
        resolved = resolve_source("https://github.com/owner/repo",
                                  ref="dev", subdir="plugins/demo")
        self.assertEqual(resolved["archive_url"],
                         "https://codeload.github.com/owner/repo/zip/dev")
        self.assertEqual(resolved["subdir"], "plugins/demo")
        tree = resolve_source("https://github.com/owner/repo/tree/main/sub")
        self.assertEqual(tree["archive_url"],
                         "https://codeload.github.com/owner/repo/zip/main")
        self.assertEqual(tree["subdir"], "sub")


class CircuitBreakerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = self.tmp / "wb"
        self.wb.mkdir()

    def _write_plugin(self, root: Path, plugin_id: str, manifest: dict,
                      plugin_py: str) -> None:
        package = root / plugin_id
        package.mkdir(parents=True)
        package.joinpath("plugin.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        package.joinpath("plugin.py").write_text(plugin_py, encoding="utf-8")

    def test_incompatible_manifest_is_isolated(self) -> None:
        plugins = self.tmp / "plugins"
        self._write_plugin(plugins, "future_pack",
                           _manifest("future_pack", host_api="9.9",
                                     nav_tabs=[{
                                         "id": "future", "label": "未来",
                                         "handler": "tab_future"}]),
                           "def tab_future(ctx=None):\n    return {}\n")
        self._write_plugin(plugins, "good_pack",
                           _manifest("good_pack", nav_tabs=[{
                               "id": "good", "label": "好",
                               "handler": "tab_good"}]),
                           "def tab_good(ctx=None):\n    return {}\n")
        registry = PluginRegistry(self.wb, plugins_dir=plugins)
        self.assertIn("future_pack", registry.errors)
        self.assertIn("不兼容", registry.errors["future_pack"])
        self.assertIsNone(registry.manifest("future_pack"))
        tab_ids = [tab["id"] for tab in registry.nav_tabs()]
        self.assertEqual(tab_ids, ["good"])
        described = {item["id"]: item for item in
                     registry.describe()["plugins"]}
        self.assertIn("error", described["future_pack"])
        self.assertNotIn("error", described["good_pack"])

    def test_broken_module_hides_tabs_but_keeps_others(self) -> None:
        plugins = self.tmp / "plugins"
        self._write_plugin(plugins, "broken_pack",
                           _manifest("broken_pack", nav_tabs=[{
                               "id": "broken", "label": "坏",
                               "handler": "tab_broken"}]),
                           "raise RuntimeError('boom')\n")
        self._write_plugin(plugins, "good_pack",
                           _manifest("good_pack", nav_tabs=[{
                               "id": "good", "label": "好",
                               "handler": "tab_good"}]),
                           "def tab_good(ctx=None):\n    return {}\n")
        registry = PluginRegistry(self.wb, plugins_dir=plugins)
        registry.bootstrap()
        tab_ids = [tab["id"] for tab in registry.nav_tabs()]
        self.assertEqual(tab_ids, ["good"])
        self.assertIn("broken_pack", registry.errors)

    def test_gateway_command_exception_is_contained(self) -> None:
        plugins = self.tmp / "plugins"
        self._write_plugin(plugins, "boom_pack",
                           _manifest("boom_pack", gateway_commands=[{
                               "name": "boom",
                               "handler": "gateway_boom",
                               "usage": "/boom",
                               "summary": "测试异常"}]),
                           "def gateway_boom(workspace, argv):\n"
                           "    raise KeyError('boom')\n")
        registry = PluginRegistry(self.wb, plugins_dir=plugins)
        workspace = Workspace.open(self.wb)
        router = CommandRouter(workspace, registry=registry)
        response = router.handle({"text": "/boom"})
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "plugin_command_failed")
        self.assertIn("插件指令执行失败", response["message"])
        help_response = router.handle({"text": "/help"})
        self.assertTrue(help_response["ok"])


class SetupApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = self.tmp / "wb"
        self.wb.mkdir()
        self.plugins = self.tmp / "plugins"
        # 官方安装走默认安装区（单源直载），状态仍落在临时工作区。
        self.server = create_web_server(self.wb, host="localhost", port=0)
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://{LOOPBACK}:{self.server.server_address[1]}"

    def _get(self, path: str):
        request = urllib.request.Request(self.base + path)
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_setup_status_catalog_and_wizard(self) -> None:
        status = self._get("/api/v1/setup/status")["setup"]
        self.assertTrue(status["fresh"])
        self.assertTrue(status["wizard_required"])
        self.assertFalse(status["completed"])

        catalog = self._get("/api/v1/plugins/catalog")
        self.assertTrue(catalog["ok"])
        ids = [entry["id"] for entry in catalog["catalog"]["plugins"]]
        self.assertEqual(ids, ["study_pack", "quick_inbox", "habit_pulse",
                               "calendar_sync", "info_feed", "device_bridge",
                               "snooker_rankings"])
        self.assertFalse(any(entry["installed"]
                             for entry in catalog["catalog"]["plugins"]))
        self.assertTrue(catalog["setup"]["wizard_required"])

        result = self._post("/api/v1/plugins/install",
                            {"ids": ["habit_pulse"]})
        self.assertTrue(result["ok"])
        self.assertFalse((self.plugins / "habit_pulse").exists())
        installed = {item["id"]: item for item in result["installed"]}
        self.assertTrue(installed["habit_pulse"]["enabled"])
        self.assertFalse(result["setup"]["wizard_required"])

        completed = self._post("/api/v1/setup/complete", {
            "skipped": False, "installed": ["habit_pulse"]})
        self.assertTrue(completed["ok"])
        self.assertTrue(completed["completed"])
        again = self._get("/api/v1/setup/status")["setup"]
        self.assertTrue(again["completed"])
        self.assertFalse(again["wizard_required"])

    def test_uninstall_via_api_keeps_plugin_data(self) -> None:
        self._post("/api/v1/plugins/install", {"ids": ["quick_inbox"]})
        keep = self.wb / "plugin_data" / "quick_inbox" / "keep.txt"
        keep.parent.mkdir(parents=True)
        keep.write_text("keep", encoding="utf-8")
        result = self._post("/api/v1/plugins/uninstall", {"id": "quick_inbox"})
        self.assertTrue(result["ok"])
        self.assertFalse((self.plugins / "quick_inbox").exists())
        self.assertTrue(keep.is_file())

    def test_skip_wizard_marks_completed(self) -> None:
        completed = self._post("/api/v1/setup/complete", {"skipped": True})
        self.assertTrue(completed["ok"])
        status = self._get("/api/v1/setup/status")["setup"]
        self.assertTrue(status["completed"])
        self.assertTrue(status["skipped"])
        self.assertFalse(status["wizard_required"])


class GatewayPluginApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = self.tmp / "wb"
        self.wb.mkdir()
        self.plugins = self.tmp / "plugins"
        self.gateway = create_gateway(self.wb, host="localhost", port=0,
                                      token="api-token")
        threading.Thread(target=self.gateway.serve_forever,
                         daemon=True).start()
        self.addCleanup(self.gateway.server_close)
        self.addCleanup(self.gateway.shutdown)
        self.base = f"http://{LOOPBACK}:{self.gateway.server_address[1]}"

    def _request(self, path: str, *, token: str = "", payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.base + path, data=data,
            headers={"Content-Type": "application/json",
                     **({"Authorization": "Bearer " + token} if token else {})},
            method="POST" if data is not None else "GET")
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_catalog_requires_token_and_lists_entries(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._request("/api/v1/plugins/catalog")
        self.assertEqual(ctx.exception.code, 401)
        payload = self._request("/api/v1/plugins/catalog", token="api-token")
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["catalog"]["plugins"]), 7)

    def test_install_and_setup_complete_over_gateway(self) -> None:
        installed = self._request("/api/v1/plugins/install", token="api-token",
                                  payload={"ids": ["study_pack"]})
        self.assertTrue(installed["ok"])
        completed = self._request("/api/v1/setup/complete", token="api-token",
                                  payload={"skipped": False,
                                           "installed": ["study_pack"]})
        self.assertTrue(completed["completed"])
        status = self._request("/api/v1/setup/status", token="api-token")
        self.assertTrue(status["setup"]["completed"])


class SingleSourceTests(unittest.TestCase):
    """官方单源直载：分层发现、测试隔离与包源保护。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.wb = self.tmp / "wb"
        self.wb.mkdir()
        self.plugins = self.tmp / "plugins"

    def test_default_discovery_includes_official_bundles(self) -> None:
        with patch.dict("os.environ", {}, clear=False):
            os.environ.pop("FOLIOFORGE_PLUGINS_DIR", None)
            manifests = discover()
        for plugin_id in ("study_pack", "quick_inbox", "habit_pulse",
                          "calendar_sync", "info_feed", "device_bridge",
                          "snooker_rankings"):
            self.assertIn(plugin_id, manifests)
            self.assertIn(manifests[plugin_id].directory.parent,
                          (DEFAULT_PLUGINS_DIR, OFFICIAL_BUNDLES_DIR))

    def test_custom_plugins_dir_stays_isolated(self) -> None:
        self.plugins.mkdir()
        manifests = discover(self.plugins, {})
        self.assertEqual(manifests, {})

    def test_env_override_stays_isolated(self) -> None:
        self.plugins.mkdir()
        with patch.dict("os.environ",
                        {"FOLIOFORGE_PLUGINS_DIR": str(self.plugins)}):
            manifests = discover()
        self.assertEqual(manifests, {})

    def test_plugins_copy_overrides_bundle(self) -> None:
        self.plugins.mkdir()
        override = self.plugins / "study_pack"
        override.mkdir()
        payload = _manifest("study_pack", version="9.9.9")
        (override / "plugin.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        (override / "plugin.py").write_text("\n", encoding="utf-8")
        manifests = discover(self.plugins, {}, include_official_bundles=True)
        self.assertEqual(manifests["study_pack"].version, "9.9.9")
        self.assertEqual(manifests["study_pack"].directory, override)
        self.assertIn("quick_inbox", manifests)

    def test_restore_validates_without_copying(self) -> None:
        self.assertTrue(restore_official_bundle("study_pack", self.plugins))
        self.assertFalse((self.plugins / "study_pack").exists())
        self.assertFalse(restore_official_bundle("no_such_plugin",
                                                 self.plugins))

    def test_official_uninstall_never_touches_bundle(self) -> None:
        install_from_catalog("quick_inbox", data_dir=self.wb)
        bundle = ROOT / "registry" / "bundles" / "quick_inbox"
        before = {p.name: p.read_bytes()
                  for p in bundle.rglob("*") if p.is_file()}
        outcome = uninstall("quick_inbox", data_dir=self.wb)
        self.assertTrue(outcome["ok"])
        after = {p.name: p.read_bytes()
                 for p in bundle.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        state = json.loads((self.wb / "state" / "plugins.json").read_text(
            encoding="utf-8"))
        self.assertFalse(state["plugins"]["quick_inbox"]["enabled"])

    def test_reinstall_after_uninstall_reenables(self) -> None:
        install_from_catalog("habit_pulse", plugins_dir=self.plugins,
                             data_dir=self.wb)
        uninstall("habit_pulse", plugins_dir=self.plugins, data_dir=self.wb)
        install_from_catalog("habit_pulse", plugins_dir=self.plugins,
                             data_dir=self.wb, enable=True)
        state = json.loads((self.wb / "state" / "plugins.json").read_text(
            encoding="utf-8"))
        self.assertTrue(state["plugins"]["habit_pulse"]["enabled"])
        self.assertEqual(state["plugins"]["habit_pulse"]["source"], "install")

    def test_install_overrides_default_placeholder(self) -> None:
        # 默认安装区下注册表会预登记 default 占位条目；安装须显式启用。
        PluginRegistry(self.wb)
        install_from_catalog("habit_pulse", data_dir=self.wb, enable=True)
        state = json.loads((self.wb / "state" / "plugins.json").read_text(
            encoding="utf-8"))
        self.assertTrue(state["plugins"]["habit_pulse"]["enabled"])
        self.assertEqual(state["plugins"]["habit_pulse"]["source"], "install")


if __name__ == "__main__":
    unittest.main()
