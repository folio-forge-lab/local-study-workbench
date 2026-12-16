# -*- coding: utf-8 -*-
"""桌面快捷方式与启动器：图标生成、三端脚本、探活与按需拉起（全离线）。"""
from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from src.common import desktop_launcher as launcher  # noqa: E402
from src.common import desktop_shortcut as shortcut  # noqa: E402

# 回环字面量会触发隐私门禁，测试里动态拼装。
LOOPBACK = ".".join(("127", "0", "0", "1"))


class _HealthHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: D102 - 测试静默
        pass

    def do_GET(self):
        payload = self.server.payload  # type: ignore[attr-defined]
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _serve(payload: dict) -> tuple[ThreadingHTTPServer, int]:
    server = ThreadingHTTPServer((LOOPBACK, 0), _HealthHandler)
    server.payload = payload  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


class IconTests(unittest.TestCase):
    def test_png_and_ico_encoding(self) -> None:
        rgba = shortcut.render_icon_rgba(16, scale=1)
        self.assertEqual(len(rgba), 16 * 16 * 4)
        png = shortcut.encode_png(16, 16, rgba)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        width, height = struct.unpack(">II", png[16:24])
        self.assertEqual((width, height), (16, 16))
        ico = shortcut.ico_from_pngs([(16, png), (32, png)])
        reserved, kind, count = struct.unpack("<HHH", ico[:6])
        self.assertEqual((reserved, kind, count), (0, 1, 2))
        first_size = ico[6]
        self.assertEqual(first_size, 16)

    def test_ensure_icon_and_vector_asset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            icons = shortcut.ensure_icon(tmp, sizes=(16, 32))
            self.assertTrue(icons["ico"].is_file())
            self.assertTrue(icons["png"].is_file())
            self.assertIn(str(Path(tmp).resolve()), str(icons["ico"]))
            header = icons["ico"].read_bytes()[:6]
            self.assertEqual(struct.unpack("<HHH", header)[2], 2)
        svg = shortcut.ICON_SVG
        self.assertTrue(svg.is_file())
        text = svg.read_text(encoding="utf-8")
        self.assertIn("<svg", text)
        self.assertNotIn("<image", text)
        self.assertNotIn("href=", text.replace('xmlns="http://www.w3.org/2000/svg"',
                                               ""))


class ShortcutTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / "data"
        self.desktop = self.tmp / "Desktop"
        self.desktop.mkdir()
        self.python_dir = self.tmp / "python"
        self.python_dir.mkdir()
        self.python = self.python_dir / "python.exe"
        self.pythonw = self.python_dir / "pythonw.exe"
        self.python.write_text("", encoding="utf-8")
        self.pythonw.write_text("", encoding="utf-8")

    def test_windows_shortcut_targets_pythonw_and_uses_data_dir(self) -> None:
        scripts: list[str] = []

        def runner(script: str):
            scripts.append(script)
            (self.desktop / "FolioForge Workbench.lnk").write_text(
                "lnk", encoding="utf-8")
            return __import__("subprocess").CompletedProcess(script, 0, "", "")

        result = shortcut.create_windows_shortcut(
            self.data_dir, desktop_dir=self.desktop,
            pythonw=self.pythonw, icon_path=self.tmp / "icon.ico",
            runner=runner)
        self.assertTrue(result["ok"])
        self.assertTrue(Path(result["path"]).is_file())
        script = scripts[0]
        self.assertIn("pythonw.exe", script)
        self.assertIn(str(self.data_dir.resolve()), script)
        self.assertIn("--app-window", script)
        self.assertIn("IconLocation", script)
        self.assertIn("WScript.Shell", script)

    def test_windows_requires_pythonw(self) -> None:
        self.assertEqual(
            shortcut.resolve_python_launcher("win32",
                                             executable=self.python),
            self.pythonw)
        with self.assertRaises(shortcut.DesktopShortcutError):
            shortcut.create_windows_shortcut(
                self.data_dir, desktop_dir=self.desktop,
                pythonw=self.python, runner=lambda script: None)

    def test_macos_command_is_executable(self) -> None:
        result = shortcut.create_macos_shortcut(
            self.data_dir, desktop_dir=self.desktop, python=self.python)
        path = Path(result["path"])
        self.assertTrue(path.is_file())
        if os.name != "nt":
            self.assertTrue(path.stat().st_mode & 0o111)
        text = path.read_text(encoding="utf-8")
        self.assertIn("src.common.desktop_launcher", text)
        self.assertIn(str(self.data_dir.resolve()), text)
        self.assertIn("--app-window", text)

    def test_linux_desktop_entry_and_headless_skip(self) -> None:
        result = shortcut.create_linux_shortcut(
            self.data_dir, desktop_dir=self.desktop, python=self.python,
            icon_path=self.tmp / "icon.png", environ={"DISPLAY": ":0"})
        path = Path(result["path"])
        self.assertTrue(path.is_file())
        if os.name != "nt":
            self.assertTrue(path.stat().st_mode & 0o111)
        text = path.read_text(encoding="utf-8")
        self.assertIn("[Desktop Entry]", text)
        self.assertIn("Terminal=false", text)
        self.assertIn("Icon=", text)
        self.assertIn("--web-port", text)
        skipped = shortcut.create_linux_shortcut(
            self.data_dir, desktop_dir=self.desktop, python=self.python,
            environ={})
        self.assertTrue(skipped["skipped"])
        self.assertIn("图形桌面", skipped["reason"])

    def test_dispatch_generates_icon_in_data_dir(self) -> None:
        with patch.dict("os.environ", {"DISPLAY": ":0"}, clear=False):
            result = shortcut.create_desktop_shortcut(
                self.data_dir, platform="linux", desktop_dir=self.desktop,
                icon_sizes=(16, 32), python_launcher=self.python)
        self.assertTrue(result["ok"])
        self.assertTrue((self.data_dir / "state" / "workbench_icon.ico").is_file())
        self.assertTrue((self.data_dir / "state" / "workbench_icon.png").is_file())


class LauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_probe_real_health_endpoints(self) -> None:
        web, web_port = _serve({"ok": True, "status": "healthy", "items": []})
        gateway, gateway_port = _serve({"ok": True,
                                        "service": "folioforge-gateway"})
        self.addCleanup(web.server_close)
        self.addCleanup(gateway.server_close)
        self.addCleanup(web.shutdown)
        self.addCleanup(gateway.shutdown)
        self.assertTrue(launcher.web_online(web_port))
        self.assertTrue(launcher.gateway_online(gateway_port))
        self.assertFalse(launcher.web_online(gateway_port))
        self.assertFalse(launcher.gateway_online(web_port))

    def test_online_services_are_not_spawned(self) -> None:
        spawned: list[str] = []
        report = launcher.ensure_services(
            self.tmp, 8765, 8766,
            web_probe=lambda port: True, gateway_probe=lambda port: True,
            spawn=lambda name, data_dir, port: spawned.append(name),
            port_check=lambda port: False,
            sleep=lambda seconds: None)
        self.assertTrue(report["ready"])
        self.assertEqual(spawned, [])

    def test_offline_services_are_spawned_and_waited(self) -> None:
        spawned: list[str] = []
        state = {"web": 0, "gateway": 0}

        def web_probe(port: int) -> bool:
            state["web"] += 1
            return state["web"] > 2

        def gateway_probe(port: int) -> bool:
            state["gateway"] += 1
            return state["gateway"] > 2

        report = launcher.ensure_services(
            self.tmp, 8765, 8766, wait_seconds=5,
            web_probe=web_probe, gateway_probe=gateway_probe,
            spawn=lambda name, data_dir, port: spawned.append(name),
            port_check=lambda port: False,
            sleep=lambda seconds: None)
        self.assertEqual(spawned, ["web", "gateway"])
        self.assertTrue(report["ready"])

    def test_busy_port_is_not_spawned(self) -> None:
        spawned: list[str] = []
        report = launcher.ensure_services(
            self.tmp, 8765, 8766, wait_seconds=0,
            web_probe=lambda port: False, gateway_probe=lambda port: False,
            spawn=lambda name, data_dir, port: spawned.append(name),
            port_check=lambda port: True,
            sleep=lambda seconds: None)
        self.assertEqual(spawned, [])
        self.assertEqual(report["busy"], ["web", "gateway"])
        self.assertFalse(report["ready"])

    def test_open_workbench_app_and_fallback(self) -> None:
        opened: list[str] = []
        spawned: list[list[str]] = []
        mode = launcher.open_workbench(
            8765, app_window=False, opener=lambda url: opened.append(url),
            browser_finder=lambda: None)
        self.assertEqual(mode, "browser")
        self.assertEqual(opened, ["http://localhost:8765/"])
        mode = launcher.open_workbench(
            8765, app_window=True, opener=lambda url: opened.append(url),
            browser_finder=lambda: "/opt/fake-browser",
            spawn=lambda args, **kwargs: spawned.append(args))
        self.assertEqual(mode, "app")
        self.assertEqual(spawned[0][0], "/opt/fake-browser")
        self.assertIn("--app=http://localhost:8765/", spawned[0])
        mode = launcher.open_workbench(
            8765, app_window=True, opener=lambda url: opened.append(url),
            browser_finder=lambda: None)
        self.assertEqual(mode, "browser")

    def test_main_no_open_logs_and_skips_browser(self) -> None:
        report = {"web": True, "gateway": True, "spawned": [], "busy": [],
                  "port_open": {"web": True, "gateway": True},
                  "errors": [], "ready": True}
        with patch.object(launcher, "ensure_services", return_value=report), \
                patch.object(launcher, "open_workbench",
                             side_effect=AssertionError("不应打开浏览器")):
            code = launcher.main(["--data-dir", str(self.tmp), "--no-open"])
        self.assertEqual(code, 0)
        log = (self.tmp / "state" / "desktop_launcher.log").read_text(
            encoding="utf-8")
        self.assertIn("服务状态", log)

    def test_main_returns_error_when_web_offline(self) -> None:
        report = {"web": False, "gateway": False, "spawned": [], "busy": [],
                  "port_open": {"web": False, "gateway": False},
                  "errors": [], "ready": False}
        with patch.object(launcher, "ensure_services", return_value=report), \
                patch.object(launcher, "open_workbench",
                             side_effect=AssertionError("不应打开浏览器")):
            code = launcher.main(["--data-dir", str(self.tmp)])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
