# -*- coding: utf-8 -*-
"""便携 APP V1：单入口宿主、双路径 Studio 探测与便携包构建器（全离线）。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import app_launcher as root_launcher  # noqa: E402
import build_portable as portable  # noqa: E402
from src.common import desktop_launcher as launcher  # noqa: E402
from src.common import studio  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))


class _FakeProcess:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self.killed = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


class StudioDualPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()

    def _write_launcher(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "app_launcher.py"
        path.write_text("# fake launcher\n", encoding="utf-8")
        return path.resolve()

    def _env(self, value: str | None):
        old = os.environ.get(studio.STUDIO_HOME_ENV)
        if value is None:
            os.environ.pop(studio.STUDIO_HOME_ENV, None)
        else:
            os.environ[studio.STUDIO_HOME_ENV] = value
        self.addCleanup(self._restore_env, old)

    @staticmethod
    def _restore_env(old: str | None) -> None:
        if old is None:
            os.environ.pop(studio.STUDIO_HOME_ENV, None)
        else:
            os.environ[studio.STUDIO_HOME_ENV] = old

    def test_bundled_studio_preferred_over_sibling(self) -> None:
        self._env(None)
        repo = self.tmp / "repo"
        bundled = repo / "studio"
        sibling = self.tmp / "local-study-core"
        self._write_launcher(bundled)
        self._write_launcher(sibling)
        self.assertEqual(studio.find_launcher(repo),
                         (bundled / "app_launcher.py").resolve())
        self.assertEqual(studio.studio_home(repo), bundled.resolve())
        self.assertEqual(studio.studio_candidates(repo)[0], bundled.resolve())

    def test_sibling_studio_fallback_when_no_bundled(self) -> None:
        self._env(None)
        repo = self.tmp / "repo"
        repo.mkdir()
        sibling = self.tmp / "local-study-core"
        self._write_launcher(sibling)
        self.assertEqual(studio.find_launcher(repo),
                         (sibling / "app_launcher.py").resolve())
        self.assertEqual(studio.studio_home(repo), sibling.resolve())
        # 都不存在时返回 None，首选候选仍是内置 studio/
        other = self.tmp / "other"
        other.mkdir()
        bare = other / "bare"
        bare.mkdir()
        self.assertIsNone(studio.find_launcher(bare))
        self.assertEqual(studio.studio_home(bare), (bare / "studio").resolve())

    def test_env_override_wins_over_both_paths(self) -> None:
        repo = self.tmp / "repo"
        self._write_launcher(repo / "studio")
        self._write_launcher(self.tmp / "local-study-core")
        override = self.tmp / "custom-studio"
        override_launcher = self._write_launcher(override)
        self._env(str(override))
        self.assertEqual(studio.find_launcher(repo), override_launcher)

    def test_read_launcher_pid_from_winner_home(self) -> None:
        self._env(None)
        repo = self.tmp / "repo"
        bundled = repo / "studio"
        self._write_launcher(bundled)
        pid_file = bundled / "state" / "studio" / "launcher.pid"
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text("43210\n", encoding="utf-8")
        self.assertEqual(studio.read_launcher_pid(repo), 43210)
        pid_file.write_text("not-a-pid", encoding="utf-8")
        self.assertIsNone(studio.read_launcher_pid(repo))


class AppWindowCommandTests(unittest.TestCase):
    def test_windows_browser_prefers_edge_then_chrome(self) -> None:
        pf = Path("fake-pf")
        lad = Path("fake-lad")
        chrome = str(pf / "Google" / "Chrome" / "Application" / "chrome.exe")
        edge = str(lad / "Microsoft" / "Edge" / "Application" / "msedge.exe")
        env = {"PROGRAMFILES": str(pf), "PROGRAMFILES(X86)": "",
               "LOCALAPPDATA": str(lad)}
        found = launcher.find_app_browser(
            "win32", environ=env, which=lambda name: None,
            is_file=lambda path: str(path) in {edge, chrome})
        self.assertEqual(found, edge)
        found = launcher.find_app_browser(
            "win32", environ=env, which=lambda name: None,
            is_file=lambda path: str(path) == chrome)
        self.assertEqual(found, chrome)
        found = launcher.find_app_browser(
            "win32", environ=env,
            which=lambda name: "/usr/bin/msedge.exe"
            if name == "msedge.exe" else None,
            is_file=lambda path: False)
        self.assertEqual(found, "/usr/bin/msedge.exe")
        self.assertIsNone(launcher.find_app_browser(
            "win32", environ=env, which=lambda name: None,
            is_file=lambda path: False))

    def test_app_window_command_uses_loopback_app_flag(self) -> None:
        expected_url = "http://" + LOOPBACK + ":18765/"
        self.assertEqual(launcher.app_window_url(18765), expected_url)
        command = launcher.build_app_window_command("/opt/fake-edge", 18765)
        self.assertEqual(command[0], "/opt/fake-edge")
        self.assertIn("--app=" + expected_url, command)
        self.assertIn("--new-window", command)

    def test_launch_app_window_and_fallback(self) -> None:
        spawned: list[list[str]] = []
        opened: list[str] = []
        fake_proc = _FakeProcess(700)
        mode, proc = launcher.open_app_window(
            18765, browser_finder=lambda: "/opt/fake-edge",
            spawn=lambda args, **kwargs: (spawned.append(args), fake_proc)[1],
            opener=lambda url: opened.append(url))
        self.assertEqual(mode, "app")
        self.assertIs(proc, fake_proc)
        self.assertEqual(spawned[0][0], "/opt/fake-edge")
        self.assertIn("--app=" + launcher.app_window_url(18765), spawned[0])
        self.assertEqual(opened, [])
        mode = launcher.launch_app_window(
            18765, browser_finder=lambda: None,
            opener=lambda url: opened.append(url))
        self.assertEqual(mode, "browser")
        self.assertEqual(opened, [launcher.app_window_url(18765)])

        def failing_opener(url: str):
            raise RuntimeError("no browser")

        mode = launcher.launch_app_window(
            18765, browser_finder=lambda: None, opener=failing_opener)
        self.assertEqual(mode, "none")


class WorkspaceBootstrapTests(unittest.TestCase):
    def test_default_data_dir_is_repo_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(launcher.default_data_dir(tmp),
                             (Path(tmp).resolve() / "data"))

    def test_empty_dir_auto_initializes_pure_base_idempotently(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            first = launcher.bootstrap_workspace(data_dir)
            self.assertTrue(first["initialized"])
            self.assertTrue(first["setup_skipped"])
            self.assertFalse(first["wizard_required"])
            for rel in ("workspace.json", "courses.json", "semesters.json",
                        "state/setup.json", "state/plugins.json"):
                self.assertTrue((data_dir / rel).is_file(), rel)
            setup = json.loads((data_dir / "state" / "setup.json").read_text(
                encoding="utf-8"))
            self.assertTrue(setup["skipped"])
            self.assertEqual(setup["installed"], [])
            self.assertEqual(setup["mode"], "portable")
            courses = json.loads((data_dir / "courses.json").read_text(
                encoding="utf-8"))
            self.assertEqual(courses["courses"], [])
            # 官方插件单源直载：工作区不复制插件副本
            self.assertFalse((data_dir / "plugins").exists())
            self.assertTrue(
                (ROOT / "registry" / "bundles" / "study_pack" /
                 "plugin.json").is_file())
            setup_before = (data_dir / "state" / "setup.json").read_text(
                encoding="utf-8")
            second = launcher.bootstrap_workspace(data_dir)
            self.assertFalse(second["initialized"])
            self.assertFalse(second["wizard_required"])
            self.assertEqual(
                (data_dir / "state" / "setup.json").read_text(encoding="utf-8"),
                setup_before)

    def test_existing_initialized_workspace_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            state = data_dir / "state"
            state.mkdir(parents=True)
            (state / "setup.json").write_text(json.dumps({
                "schema_version": "1.0", "skipped": False,
                "installed": ["study_pack"], "mode": "api",
            }), encoding="utf-8")
            (data_dir / "courses.json").write_text(json.dumps({
                "schema_version": "1.0", "courses": [],
            }), encoding="utf-8")
            result = launcher.bootstrap_workspace(data_dir)
            self.assertFalse(result["initialized"])
            setup = json.loads((state / "setup.json").read_text(
                encoding="utf-8"))
            self.assertFalse(setup["skipped"])
            self.assertEqual(setup["installed"], ["study_pack"])


class PortSelectionTests(unittest.TestCase):
    def test_preferred_ports_when_free(self) -> None:
        self.assertEqual(
            launcher.select_ports(8765, 8766, port_check=lambda port: False),
            (8765, 8766))

    def test_auto_port_avoids_busy_and_studio_reserved(self) -> None:
        busy = {8765, 8766, 8767, 8768}
        web, gateway = launcher.select_ports(
            8765, 8766, auto_port=True,
            port_check=lambda port: port in busy, reserved=(8768,))
        self.assertEqual((web, gateway), (8769, 8770))
        web2, gateway2 = launcher.select_ports(
            8765, 8766, auto_port=True,
            port_check=lambda port: port == 8765, reserved=(8768,))
        self.assertEqual((web2, gateway2), (8767, 8766))

    def test_busy_port_without_auto_port_raises_friendly_error(self) -> None:
        with self.assertRaises(launcher.PortAllocationError) as ctx:
            launcher.select_ports(8765, 8766,
                                  port_check=lambda port: port == 8765)
        self.assertIn("已被占用", str(ctx.exception))
        self.assertIn("--auto-port", str(ctx.exception))


class AppHostTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / "data"
        self.probe_patch = patch.object(studio, "probe_studio",
                                        return_value=None)
        self.probe_patch.start()
        self.addCleanup(self.probe_patch.stop)
        self.killed: list[int] = []
        self.procs: dict[int, _FakeProcess] = {}
        self.spawned: list[tuple[str, int, _FakeProcess]] = []
        self._next_pid = 2000
        self.online = {"web": True, "gateway": True}

    def _spawn(self, name: str, data_dir, port: int) -> _FakeProcess:
        pid = self._next_pid
        self._next_pid += 1
        proc = _FakeProcess(pid)
        self.procs[pid] = proc
        self.spawned.append((name, port, proc))
        return proc

    def _kill_tree(self, pid: int) -> bool:
        self.killed.append(pid)
        proc = self.procs.get(pid)
        if proc is not None:
            proc.returncode = -9
        return True

    def _host(self, data_dir=None, **kwargs) -> launcher.AppHost:
        options = dict(
            web_port=28675, gateway_port=28676, auto_port=True,
            spawn=self._spawn,
            web_probe=lambda port: self.online["web"],
            gateway_probe=lambda port: self.online["gateway"],
            port_check=lambda port: False,
            kill_tree=self._kill_tree,
            wait_seconds=0.0)
        options.update(kwargs)
        return launcher.AppHost(data_dir or self.data_dir, **options)

    def test_single_instance_lock_and_bring_to_front(self) -> None:
        host = self._host()
        self.assertTrue(host.prepare())
        info = launcher.read_instance_info(self.data_dir)
        self.assertEqual(info["web_port"], 28675)
        self.assertEqual(info["gateway_port"], 28676)
        second = self._host()
        self.assertFalse(second.prepare())
        # 二次启动 stop 不得清理已有实例状态
        second.stop()
        self.assertIsNotNone(launcher.read_instance_info(self.data_dir))
        captured: list[list[str]] = []
        opened: list[str] = []
        result = launcher.bring_existing_instance_to_front(
            self.data_dir, browser_finder=lambda: "/opt/fake-edge",
            spawn=lambda args, **kwargs: captured.append(args),
            opener=lambda url: opened.append(url))
        self.assertTrue(result["ok"])
        self.assertEqual(result["port"], 28675)
        self.assertEqual(result["mode"], "app")
        self.assertIn("--app=" + launcher.app_window_url(28675),
                      captured[0])
        self.assertEqual(opened, [])
        host.stop()
        self.assertIsNone(launcher.read_instance_info(self.data_dir))

    def test_graceful_stop_kills_children_and_releases_lock(self) -> None:
        host = self._host()
        self.assertTrue(host.prepare())
        report = host.start_services()
        self.assertTrue(report["ready"])
        self.assertEqual(report["spawned"], ["web", "gateway"])
        web_pid = host._procs["web"].pid
        gateway_pid = host._procs["gateway"].pid
        self.assertEqual(host.status()["services"]["web"]["state"], "running")
        summary = host.stop()
        self.assertEqual(sorted(summary["stopped"]), ["gateway", "web"])
        self.assertIn(web_pid, self.killed)
        self.assertIn(gateway_pid, self.killed)
        self.assertEqual(host.status()["services"]["web"]["state"], "stopped")
        again = self._host()
        self.assertTrue(again.prepare())
        again.stop()

    def test_crashed_service_restarts_with_exponential_backoff_and_reset(self) -> None:
        host = self._host()
        self.assertTrue(host.prepare())
        host.start_services()

        def web_procs():
            return [proc for name, _port, proc in self.spawned if name == "web"]

        self.assertEqual(len(web_procs()), 1)
        # 首次崩溃 → 退避 2s
        web_procs()[-1].returncode = 1
        self.online["web"] = False
        host.monitor_once(now=100.0)
        self.assertEqual(len(web_procs()), 1)
        host.monitor_once(now=101.0)
        self.assertEqual(len(web_procs()), 1)
        host.monitor_once(now=102.0)
        self.assertEqual(len(web_procs()), 2)
        # 第二次崩溃 → 退避 5s
        self.online["web"] = False
        web_procs()[-1].returncode = 1
        host.monitor_once(now=200.0)
        host.monitor_once(now=204.0)
        self.assertEqual(len(web_procs()), 2)
        host.monitor_once(now=205.0)
        self.assertEqual(len(web_procs()), 3)
        # 第三次崩溃 → 退避 15s
        web_procs()[-1].returncode = 1
        host.monitor_once(now=300.0)
        host.monitor_once(now=314.0)
        self.assertEqual(len(web_procs()), 3)
        host.monitor_once(now=315.0)
        self.assertEqual(len(web_procs()), 4)
        # 第四次崩溃 → 退避封顶 60s
        web_procs()[-1].returncode = 1
        host.monitor_once(now=400.0)
        host.monitor_once(now=459.0)
        self.assertEqual(len(web_procs()), 4)
        host.monitor_once(now=460.0)
        self.assertEqual(len(web_procs()), 5)
        # 连续健康 60s → 退避序列重置回 2s
        self.online["web"] = True
        host.monitor_once(now=461.0)
        host.monitor_once(now=520.0)
        host.monitor_once(now=521.0)
        web_procs()[-1].returncode = 1
        self.online["web"] = False
        host.monitor_once(now=600.0)
        host.monitor_once(now=601.0)
        self.assertEqual(len(web_procs()), 5)
        host.monitor_once(now=602.0)
        self.assertEqual(len(web_procs()), 6)
        status = host.monitor_once(now=603.0)
        self.assertEqual(status["services"]["web"]["restarts"], 5)
        host.stop()

    def test_max_restarts_marks_service_failed(self) -> None:
        host = self._host(max_restarts=2)
        self.assertTrue(host.prepare())
        host.start_services()
        web = lambda: [proc for name, _p, proc in self.spawned  # noqa: E731
                       if name == "web"]
        self.online["web"] = False
        web()[-1].returncode = 1
        host.monitor_once(now=10.0)
        host.monitor_once(now=12.0)
        self.assertEqual(len(web()), 2)
        web()[-1].returncode = 1
        host.monitor_once(now=20.0)
        host.monitor_once(now=25.0)
        self.assertEqual(len(web()), 3)
        web()[-1].returncode = 1
        host.monitor_once(now=30.0)
        status = host.monitor_once(now=35.0)
        self.assertEqual(len(web()), 3)
        self.assertEqual(status["services"]["web"]["state"], "failed")
        host.stop()

    def test_restart_services_respawns_children(self) -> None:
        host = self._host()
        self.assertTrue(host.prepare())
        host.start_services()
        old_pids = {host._procs["web"].pid, host._procs["gateway"].pid}
        report = host.restart_services()
        self.assertTrue(report["ready"])
        new_pids = {host._procs["web"].pid, host._procs["gateway"].pid}
        self.assertTrue(old_pids.isdisjoint(new_pids))
        self.assertTrue(old_pids.issubset(set(self.killed)))
        host.stop()

    def test_studio_launched_during_session_is_closed_on_stop(self) -> None:
        with patch.object(studio, "probe_studio",
                          side_effect=[None, {"ok": True,
                                              "service": "note-studio"}]), \
                patch.object(studio, "read_launcher_pid", return_value=4242):
            host = self._host()
            self.assertTrue(host.prepare())
            host.start_services()
            summary = host.stop()
        self.assertTrue(summary["studio_stopped"])
        self.assertIn(4242, self.killed)

    def test_preexisting_studio_is_left_untouched_on_stop(self) -> None:
        running = {"ok": True, "service": "note-studio"}
        with patch.object(studio, "probe_studio", return_value=running), \
                patch.object(studio, "read_launcher_pid", return_value=4242):
            host = self._host()
            self.assertTrue(host.prepare())
            host.start_services()
            summary = host.stop()
        self.assertFalse(summary["studio_stopped"])
        self.assertNotIn(4242, self.killed)


class TrayAndEntryTests(unittest.TestCase):
    def test_tray_labels_and_graceful_degrade(self) -> None:
        self.assertEqual(launcher.tray_menu_labels(), [
            "打开主窗口", "打开 Note Studio（转笔记）", "打开数据目录",
            "重启后台服务", "退出",
        ])

        class DummyHost:
            web_port = 18765
            data_dir = ""

        tray = launcher.TrayController(DummyHost())
        self.assertEqual(tray.labels(), launcher.tray_menu_labels())
        with patch.object(launcher, "tray_available", return_value=False):
            self.assertFalse(tray.start())

    def test_open_studio_panel_and_data_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            opened_data: list[str] = []
            self.assertTrue(launcher.open_data_directory(
                tmp, opener=opened_data.append))
            self.assertEqual(Path(opened_data[0]).resolve(),
                             Path(tmp).resolve())
            spawned: list[list[str]] = []
            result = launcher.open_studio_panel(
                open_studio_fn=lambda port: {
                    "ok": True, "ready": True, "status": "already_running",
                    "url": f"http://localhost:{port}/"},
                browser_finder=lambda: "/opt/fake-edge",
                spawn=lambda args, **kwargs: spawned.append(args),
                opener=lambda url: None)
            self.assertTrue(result["ready"])
            self.assertEqual(result["window_mode"], "app")
            self.assertEqual(spawned[0][0], "/opt/fake-edge")
            not_ready = launcher.open_studio_panel(
                open_studio_fn=lambda port: {
                    "ok": True, "ready": False,
                    "message": "还没有找到 Note Studio。"})
            self.assertFalse(not_ready["ready"])

    def test_root_app_launcher_defaults_to_auto_port_host(self) -> None:
        with patch.object(launcher, "run_app", return_value=7) as run:
            code = root_launcher.main(["--no-browser", "--run-seconds", "1"])
        self.assertEqual(code, 7)
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["--no-browser", "--run-seconds", "1"])
        self.assertEqual(Path(kwargs["repo_root"]), ROOT.resolve())
        self.assertTrue(kwargs["auto_port_default"])
        parser = launcher._build_app_parser(True)
        self.assertTrue(parser.parse_args([]).auto_port)
        self.assertFalse(parser.parse_args(["--no-auto-port"]).auto_port)
        self.assertFalse(launcher._build_app_parser(False).parse_args([]).auto_port)


def _write_fake_studio(root: Path, *, leak: bool = False) -> Path:
    (root / "src" / "studio").mkdir(parents=True)
    (root / "app_launcher.py").write_text("# fake studio\n", encoding="utf-8")
    (root / "src" / "studio" / "server.py").write_text(
        "def create_studio_server(): pass\n", encoding="utf-8")
    (root / "config").mkdir()
    (root / "config" / "config.example.json").write_text("{}\n",
                                                          encoding="utf-8")
    (root / ".env.example").write_text("LOCAL_STUDY_FFMPEG=\n",
                                        encoding="utf-8")
    (root / "prompts").mkdir()
    (root / "prompts" / "note_template.md").write_text("# template\n",
                                                         encoding="utf-8")
    # 运行期 / 私有 / 垃圾文件：必须全部排除
    (root / "tests").mkdir()
    (root / "tests" / "test_studio.py").write_text("assert True\n",
                                                   encoding="utf-8")
    (root / "state" / "studio").mkdir(parents=True)
    (root / "state" / "studio" / "launcher.pid").write_text(
        "9999", encoding="utf-8")
    (root / ".env").write_text("PRIVATE=1\n", encoding="utf-8")
    (root / "config" / "config.local.json").write_text(
        '{"private": true}\n', encoding="utf-8")
    (root / "data").mkdir()
    (root / "data" / "user.json").write_text("{}\n", encoding="utf-8")
    (root / "output").mkdir()
    (root / "output" / "result.txt").write_text("x\n", encoding="utf-8")
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "x.pyc").write_bytes(b"\x00\x01")
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n",
                                         encoding="utf-8")
    if leak:
        # 运行时拼接探针，避免测试源码本身触发隐私门禁
        probe = "privacy-probe" + chr(64) + "suspicious-mail.test"
        (root / "src" / "leak.py").write_text(
            f'CONTACT = "{probe}"\n', encoding="utf-8")
    return root


class PortableBuilderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.studio_src = _write_fake_studio(self.tmp / "studio-src")

    def test_gitignore_excludes_dist(self) -> None:
        text = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("dist/", text)

    def test_build_with_studio_generated_entries_and_zero_privacy_hits(self) -> None:
        out = self.tmp / "FolioForge-Portable"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = portable.main([
                "--out", str(out), "--include-studio", str(self.studio_src),
                "--zip",
            ])
        self.assertEqual(code, 0)
        self.assertIn("0 处命中", stdout.getvalue())
        # 白名单核心文件
        for rel in ("app_launcher.py", "requirements.txt",
                    "src/common/desktop_launcher.py",
                    "src/common/studio.py", "registry/catalog.json",
                    "studio/app_launcher.py", "studio/src/studio/server.py",
                    "studio/config/config.example.json",
                    "studio/.env.example", "studio/prompts/note_template.md"):
            self.assertTrue((out / rel).is_file(), rel)
        # 生成双击入口与说明
        vbs = (out / portable.VBS_NAME).read_bytes().decode("ascii")
        self.assertIn("WScript.Shell", vbs)
        self.assertIn("pythonw.exe", vbs)
        self.assertIn("app_launcher.py", vbs)
        self.assertEqual(vbs.count("\r\n"), vbs.count("\n"))
        bat = (out / portable.BAT_NAME).read_text(encoding="ascii")
        self.assertIn("%~dp0", bat)
        self.assertIn("app_launcher.py", bat)
        self.assertIn("PYTHONUTF8", bat)
        readme = (out / portable.README_NAME).read_text(encoding="utf-8-sig")
        self.assertEqual(len(readme.strip().splitlines()), 3)
        self.assertIn("data/", readme)
        self.assertIn("删除整个文件夹", readme)
        # 顶层与 studio 子树的排除项
        top = {item.name for item in out.iterdir()}
        for forbidden in (".git", ".github", "tests", "state", "data",
                          "plugins", ".env", "__pycache__"):
            self.assertNotIn(forbidden, top)
        for rel in ("studio/tests", "studio/state", "studio/.env",
                    "studio/config/config.local.json", "studio/data",
                    "studio/output", "studio/.git"):
            self.assertFalse((out / rel).exists(), rel)
        junk = [item for item in out.rglob("*")
                if item.name in ("__pycache__", ".env", ".git")
                or item.suffix in (".pyc", ".log", ".sqlite")]
        self.assertEqual(junk, [])
        self.assertEqual(portable.scan_output(out), [])
        # zip 产物
        zip_path = self.tmp / "FolioForge-Portable.zip"
        self.assertTrue(zip_path.is_file())
        with zipfile.ZipFile(zip_path) as zf:
            names = set(zf.namelist())
        self.assertIn("FolioForge-Portable/app_launcher.py", names)
        self.assertIn("FolioForge-Portable/" + portable.VBS_NAME, names)
        self.assertIn("FolioForge-Portable/" + portable.README_NAME, names)

    def test_builder_whitelist_excludes_source_junk(self) -> None:
        src = self.tmp / "mini-src"
        (src / "src" / "__pycache__").mkdir(parents=True)
        (src / "registry").mkdir(parents=True)
        (src / "app_launcher.py").write_text("# app\n", encoding="utf-8")
        (src / "requirements.txt").write_text("", encoding="utf-8")
        (src / "src" / "core.py").write_text("VALUE = 1\n", encoding="utf-8")
        (src / "src" / ".env").write_text("SECRET=1\n", encoding="utf-8")
        (src / "src" / "debug.log").write_text("log\n", encoding="utf-8")
        (src / "src" / "cache.sqlite").write_bytes(b"sqlite")
        (src / "src" / "__pycache__" / "core.pyc").write_bytes(b"\x00")
        (src / "registry" / "catalog.json").write_text("{}\n",
                                                        encoding="utf-8")
        for rel in ("tests/test_x.py", "state/s.json", "data/d.csv",
                    "plugins/p/plugin.json", ".git/HEAD", ".env",
                    "docs/AUDIT_REPORT_2026.md"):
            target = src / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("x\n", encoding="utf-8")
        out = self.tmp / "mini-out"
        result = portable.build_portable(
            out, source_root=src, include_studio=self.studio_src)
        self.assertTrue(result["ok"])
        self.assertTrue((out / "app_launcher.py").is_file())
        self.assertTrue((out / "src" / "core.py").is_file())
        self.assertTrue((out / "registry" / "catalog.json").is_file())
        for rel in ("src/.env", "src/debug.log", "src/cache.sqlite",
                    "src/__pycache__/core.pyc", "tests", "state", "data",
                    "plugins", ".git", ".env"):
            self.assertFalse((out / rel).exists(), rel)
        self.assertEqual(portable.scan_output(out), [])

    def test_privacy_gate_fails_build_and_cleans_output(self) -> None:
        leaky_studio = _write_fake_studio(self.tmp / "leaky-studio",
                                          leak=True)
        out = self.tmp / "leaky-out"
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = portable.main([
                "--out", str(out), "--include-studio", str(leaky_studio)])
        self.assertEqual(code, 1)
        self.assertIn("隐私扫描未通过", stderr.getvalue())
        self.assertFalse(out.exists())
        findings = portable.scan_output(leaky_studio / "src")
        self.assertTrue(findings)
        self.assertTrue(all("masked" in item or item.get("label")
                            for item in findings))

    def test_dry_run_writes_nothing(self) -> None:
        out = self.tmp / "dry-out"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = portable.main([
                "--out", str(out), "--include-studio", str(self.studio_src),
                "--dry-run"])
        self.assertEqual(code, 0)
        self.assertFalse(out.exists())
        self.assertIn("[dry-run]", stdout.getvalue())
        self.assertIn("未写入任何文件", stdout.getvalue())

    def test_generated_vbs_python_embed_paths(self) -> None:
        out = self.tmp / "embed-out"
        python_embed = self.tmp / "py-embed"
        python_embed.mkdir()
        (python_embed / "python.exe").write_bytes(b"MZ")
        (python_embed / "python311._pth").write_text("python311.zip\n",
                                                      encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            result = portable.build_portable(
                out, include_studio=self.studio_src,
                python_embed=python_embed)
        self.assertTrue(result["python_included"])
        self.assertTrue((out / "python" / "python.exe").is_file())
        self.assertTrue((out / "python" / "python311._pth").is_file())
        self.assertTrue((out / "studio" / "app_launcher.py").is_file())
        self.assertEqual(portable.scan_output(out), [])


if __name__ == "__main__":
    unittest.main()
