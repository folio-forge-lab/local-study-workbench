# -*- coding: utf-8 -*-
"""跨平台桌面快捷方式：内置几何图标 + Windows / macOS / Linux 启动器。

设计约束：

* 图标只用标准库生成（PNG 编码 + PNG-in-ICO），不依赖 Pillow 等重型图像库；
  矢量母版放在仓库 ``assets/workbench_icon.svg``；
* Windows 快捷方式目标固定为 ``pythonw.exe``，双击不会闪黑色命令行窗口；
* 桌面路径全部动态获取：Windows 通过 PowerShell
  ``[Environment]::GetFolderPath('Desktop')`` 兼容 OneDrive 重定向，
  Linux 优先 ``xdg-user-dir DESKTOP``，macOS 使用 ``~/Desktop``；
* 无图形桌面的 Linux（SSH / 无 DISPLAY）会优雅跳过并说明原因；
* 快捷方式里只写用户传入的 ``--data-dir`` 与仓库根目录，不写死任何盘符。
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any, Callable

from .atomic import atomic_write_bytes
from .subprocess_utils import silent_subprocess_kwargs

REPO_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = REPO_ROOT / "assets"
ICON_SVG = ASSETS_DIR / "workbench_icon.svg"
DEFAULT_NAME = "FolioForge Workbench"
DEFAULT_WEB_PORT = 8765
DEFAULT_GATEWAY_PORT = 8766
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)
LINUX_DESKTOP_FILENAME = "folioforge-workbench.desktop"


class DesktopShortcutError(RuntimeError):
    """快捷方式创建失败（消息可直接展示给用户）。"""


# ------------------------------------------------------------ 桌面目录 ----
def desktop_directory(platform: str | None = None) -> Path:
    """返回当前用户的真实桌面目录（跨平台，动态获取）。"""
    plat = platform or sys.platform
    if plat.startswith("win"):
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive",
                 "-Command", "[Environment]::GetFolderPath('Desktop')"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=20,
                **silent_subprocess_kwargs())
            candidate = (proc.stdout or "").strip()
            if proc.returncode == 0 and candidate:
                return Path(candidate)
        except OSError:
            pass
        return Path.home() / "Desktop"
    if plat == "darwin":
        return Path.home() / "Desktop"
    xdg = shutil.which("xdg-user-dir")
    if xdg:
        try:
            proc = subprocess.run([xdg, "DESKTOP"], capture_output=True,
                                  text=True, timeout=10,
                                  **silent_subprocess_kwargs())
            candidate = (proc.stdout or "").strip()
            if proc.returncode == 0 and candidate:
                return Path(candidate)
        except OSError:
            pass
    return Path.home() / "Desktop"


def has_graphical_session(platform: str | None = None,
                          environ: dict[str, str] | None = None) -> bool:
    """Linux 下判断是否存在图形会话；macOS / Windows 视为有。"""
    plat = platform or sys.platform
    if plat.startswith("win") or plat == "darwin":
        return True
    env = environ if environ is not None else os.environ
    return bool((env.get("DISPLAY") or "").strip()
                or (env.get("WAYLAND_DISPLAY") or "").strip())


# ------------------------------------------------------------ 图标生成 ----
def _chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def encode_png(width: int, height: int, rgba: bytes) -> bytes:
    """最小 PNG 编码器：8-bit RGBA、无过滤、zlib 压缩。"""
    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                          8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + _chunk(b"IEND", b""))


def _in_rounded_rect(x: float, y: float, x0: float, y0: float,
                     x1: float, y1: float, radius: float) -> bool:
    if x < x0 or x > x1 or y < y0 or y > y1:
        return False
    cx = min(max(x, x0 + radius), x1 - radius)
    cy = min(max(y, y0 + radius), y1 - radius)
    return (x - cx) ** 2 + (y - cy) ** 2 <= radius * radius


def _put(pixels: bytearray, width: int, x: int, y: int,
         r: int, g: int, b: int, a: int) -> None:
    index = (y * width + x) * 4
    sa = a / 255.0
    da = pixels[index + 3] / 255.0
    out = sa + da * (1.0 - sa)
    if out <= 0:
        return
    for offset, value in enumerate((r, g, b)):
        src = value * sa
        dst = pixels[index + offset] * da * (1.0 - sa)
        pixels[index + offset] = int(round((src + dst) / out))
    pixels[index + 3] = int(round(out * 255))


def render_icon_rgba(size: int, *, scale: int = 2) -> bytes:
    """渲染「渐变圆角方块 + 三根看板立柱」的几何图标（超采样抗锯齿）。"""
    big = size * scale
    px = bytearray(big * big * 4)
    radius = big * 0.22
    for y in range(big):
        for x in range(big):
            if not _in_rounded_rect(x + 0.5, y + 0.5, 0, 0, big, big, radius):
                continue
            t = (x + y) / (2.0 * max(1, big - 1))
            r = int(0x25 + (0x7C - 0x25) * t)
            g = int(0x63 + (0x3A - 0x63) * t)
            b = int(0xEB + (0xED - 0xEB) * t)
            _put(px, big, x, y, r, g, b, 255)
    margin = big * 0.24
    gap = big * 0.075
    col_w = (big - 2 * margin - 2 * gap) / 3.0
    bottom = big * 0.76
    for index, factor in enumerate((0.30, 0.46, 0.38)):
        x0 = margin + index * (col_w + gap)
        height = big * factor
        y0 = bottom - height
        corner = col_w * 0.32
        for yy in range(int(y0), int(bottom)):
            for xx in range(int(x0), int(x0 + col_w)):
                if _in_rounded_rect(xx + 0.5, yy + 0.5, x0, y0,
                                    x0 + col_w, bottom, corner):
                    _put(px, big, xx, yy, 255, 255, 255, 235)
    if scale == 1:
        return bytes(px)
    out = bytearray(size * size * 4)
    block = scale * scale
    for y in range(size):
        for x in range(size):
            total = [0, 0, 0, 0]
            for dy in range(scale):
                base_y = (y * scale + dy) * big
                for dx in range(scale):
                    idx = (base_y + x * scale + dx) * 4
                    for channel in range(4):
                        total[channel] += px[idx + channel]
            target = (y * size + x) * 4
            for channel in range(4):
                out[target + channel] = total[channel] // block
    return bytes(out)


def ico_from_pngs(pngs: list[tuple[int, bytes]]) -> bytes:
    """把多尺寸 PNG 打包为 ICO（Vista+ 原生支持 PNG 压缩条目）。"""
    count = len(pngs)
    header = struct.pack("<HHH", 0, 1, count)
    entries = bytearray()
    offset = 6 + 16 * count
    for size, data in pngs:
        side = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32,
                               len(data), offset)
        offset += len(data)
    return header + bytes(entries) + b"".join(data for _, data in pngs)


def ensure_icon(data_dir: str | Path, *,
                sizes: tuple[int, ...] = ICON_SIZES) -> dict[str, Path]:
    """在工作区 ``state/`` 下生成 .ico 与 256px .png（仓库不落生成物）。"""
    state_dir = Path(data_dir).expanduser().resolve() / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    pngs: list[tuple[int, bytes]] = []
    for size in sorted({int(s) for s in sizes if 8 <= int(s) <= 256}) or [256]:
        scale = 4 if size <= 24 else 2
        pngs.append((size, encode_png(size, size,
                                      render_icon_rgba(size, scale=scale))))
    ico_path = state_dir / "workbench_icon.ico"
    png_path = state_dir / "workbench_icon.png"
    atomic_write_bytes(ico_path, ico_from_pngs(pngs))
    if pngs:
        atomic_write_bytes(png_path, pngs[-1][1])
    return {"ico": ico_path, "png": png_path}


# ------------------------------------------------------------ 启动目标 ----
def resolve_python_launcher(platform: str | None = None,
                            executable: str | Path | None = None) -> Path:
    """Windows 必须用 pythonw.exe；POSIX 沿用当前解释器。"""
    plat = platform or sys.platform
    exe = Path(executable or sys.executable)
    if plat.startswith("win"):
        candidate = exe.with_name("pythonw.exe")
        if candidate.is_file():
            return candidate
        found = shutil.which("pythonw.exe") or shutil.which("pythonw")
        if found:
            return Path(found)
        raise DesktopShortcutError(
            "找不到 pythonw.exe：请使用官方 Python 安装包（自带 pythonw）。")
    return exe if exe.is_file() else Path(shutil.which("python3") or "python3")


def launcher_arguments(data_dir: str | Path, web_port: int,
                       gateway_port: int, *, app_window: bool = True) -> str:
    args = ["-m", "src.common.desktop_launcher",
            "--data-dir", str(Path(data_dir).expanduser().resolve()),
            "--web-port", str(int(web_port)),
            "--gateway-port", str(int(gateway_port))]
    if app_window:
        args.append("--app-window")
    return subprocess.list2cmdline(args)


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def build_windows_script(link_path: str | Path, pythonw: str | Path,
                         arguments: str, workdir: str | Path,
                         icon_path: str | Path,
                         description: str = "FolioForge 本地工作台",
                         desktop_dir: str | Path | None = None) -> str:
    """生成 PowerShell 脚本；未显式给 desktop_dir 时用真实桌面（OneDrive 兼容）。"""
    if desktop_dir is not None:
        desktop_line = "$desktop = " + _ps_quote(str(desktop_dir))
        link_line = "$linkPath = " + _ps_quote(str(link_path))
    else:
        desktop_line = "$desktop = [Environment]::GetFolderPath('Desktop')"
        link_line = ("$linkPath = Join-Path $desktop "
                     + _ps_quote(Path(link_path).name))
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        desktop_line,
        "if (-not $desktop -or -not (Test-Path -LiteralPath $desktop)) "
        "{ throw '找不到当前用户桌面目录' }",
        link_line,
        "$shell = New-Object -ComObject WScript.Shell",
        "$shortcut = $shell.CreateShortcut($linkPath)",
        "$shortcut.TargetPath = " + _ps_quote(str(pythonw)),
        "$shortcut.Arguments = " + _ps_quote(arguments),
        "$shortcut.WorkingDirectory = " + _ps_quote(str(workdir)),
        *(["$shortcut.IconLocation = " + _ps_quote(str(icon_path))]
          if icon_path else []),
        "$shortcut.Description = " + _ps_quote(description),
        "$shortcut.WindowStyle = 1",
        "$shortcut.Save()",
        "if (-not (Test-Path -LiteralPath $linkPath)) "
        "{ throw '快捷方式保存后未找到目标文件' }",
        "Write-Output $linkPath",
        "",
    ])


def _run_powershell(script: str, timeout: int = 60) -> subprocess.CompletedProcess:
    fd, path = tempfile.mkstemp(suffix=".ps1", prefix="folioforge-shortcut-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig") as stream:
            stream.write(script)
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-File", path],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout,
            **silent_subprocess_kwargs())
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def create_windows_shortcut(data_dir: str | Path, *, desktop_dir: str | Path,
                            name: str = DEFAULT_NAME, web_port: int = DEFAULT_WEB_PORT,
                            gateway_port: int = DEFAULT_GATEWAY_PORT,
                            pythonw: str | Path | None = None,
                            icon_path: str | Path | None = None,
                            runner: Callable[[str], subprocess.CompletedProcess] | None = None
                            ) -> dict[str, Any]:
    desktop = Path(desktop_dir).expanduser().resolve()
    desktop.mkdir(parents=True, exist_ok=True)
    link_path = desktop / (name.strip() + ".lnk")
    target = Path(pythonw) if pythonw else resolve_python_launcher("win32")
    if target.name.lower() != "pythonw.exe":
        raise DesktopShortcutError("Windows 快捷方式必须使用 pythonw.exe。")
    script = build_windows_script(
        link_path, target,
        launcher_arguments(data_dir, web_port, gateway_port),
        REPO_ROOT, icon_path or "",
        desktop_dir=desktop_dir)
    result = (runner or _run_powershell)(script)
    if getattr(result, "returncode", 1) != 0:
        detail = (getattr(result, "stderr", "") or
                  getattr(result, "stdout", "") or "").strip()
        raise DesktopShortcutError(f"PowerShell 创建快捷方式失败：{detail[:300]}")
    if not link_path.is_file():
        raise DesktopShortcutError(f"快捷方式未生成：{link_path}")
    return {"ok": True, "platform": "windows", "path": str(link_path),
            "target": str(target), "icon": str(icon_path or "")}


# ------------------------------------------------------------ POSIX 端 ----
def create_macos_shortcut(data_dir: str | Path, *, desktop_dir: str | Path,
                          name: str = DEFAULT_NAME, web_port: int = DEFAULT_WEB_PORT,
                          gateway_port: int = DEFAULT_GATEWAY_PORT,
                          python: str | Path | None = None) -> dict[str, Any]:
    desktop = Path(desktop_dir).expanduser().resolve()
    desktop.mkdir(parents=True, exist_ok=True)
    path = desktop / (name.strip() + ".command")
    exe = str(resolve_python_launcher("darwin", python))
    args = ["-m", "src.common.desktop_launcher",
            "--data-dir", str(Path(data_dir).expanduser().resolve()),
            "--web-port", str(int(web_port)),
            "--gateway-port", str(int(gateway_port)), "--app-window"]
    script = "\n".join([
        "#!/bin/bash",
        "cd " + shlex.quote(str(REPO_ROOT)) + " || exit 1",
        "exec " + shlex.quote(exe) + " "
        + " ".join(shlex.quote(part) for part in args) + ' "$@"',
        "",
    ])
    path.write_text(script, encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return {"ok": True, "platform": "darwin", "path": str(path)}


def _desktop_exec_quote(value: str) -> str:
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("`", "\\`").replace("$", "\\$")
    return '"' + escaped + '"'


def create_linux_shortcut(data_dir: str | Path, *, desktop_dir: str | Path,
                          name: str = DEFAULT_NAME, web_port: int = DEFAULT_WEB_PORT,
                          gateway_port: int = DEFAULT_GATEWAY_PORT,
                          python: str | Path | None = None,
                          icon_path: str | Path | None = None,
                          environ: dict[str, str] | None = None
                          ) -> dict[str, Any]:
    if not has_graphical_session("linux", environ):
        return {"ok": False, "skipped": True, "platform": "linux",
                "reason": "未检测到图形桌面环境（SSH / 无 DISPLAY），已跳过快捷方式创建。"}
    desktop = Path(desktop_dir).expanduser().resolve()
    desktop.mkdir(parents=True, exist_ok=True)
    path = desktop / LINUX_DESKTOP_FILENAME
    exe = str(resolve_python_launcher("linux", python))
    command = " ".join(_desktop_exec_quote(part) for part in (
        exe, "-m", "src.common.desktop_launcher",
        "--data-dir", str(Path(data_dir).expanduser().resolve()),
        "--web-port", str(int(web_port)),
        "--gateway-port", str(int(gateway_port)), "--app-window"))
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        "Name=" + str(name),
        "Comment=Local-first personal workbench",
        "Exec=" + command,
        "Path=" + str(REPO_ROOT),
    ]
    if icon_path:
        lines.append("Icon=" + str(icon_path))
    lines += ["Terminal=false", "StartupNotify=true", "Categories=Utility;", ""]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    path.chmod(0o755)
    gio = shutil.which("gio")
    if gio:
        try:
            subprocess.run([gio, "set", str(path), "metadata::trusted", "true"],
                           capture_output=True, timeout=10,
                           **silent_subprocess_kwargs())
        except OSError:
            pass
    return {"ok": True, "platform": "linux", "path": str(path)}


# ------------------------------------------------------------ 统一入口 ----
def create_desktop_shortcut(data_dir: str | Path, *, name: str = DEFAULT_NAME,
                            web_port: int = DEFAULT_WEB_PORT,
                            gateway_port: int = DEFAULT_GATEWAY_PORT,
                            platform: str | None = None,
                            desktop_dir: str | Path | None = None,
                            icon_sizes: tuple[int, ...] = ICON_SIZES,
                            windows_runner=None,
                            python_launcher: str | Path | None = None
                            ) -> dict[str, Any]:
    plat = (platform or sys.platform).lower()
    desktop = Path(desktop_dir) if desktop_dir else desktop_directory(plat)
    icons = ensure_icon(data_dir, sizes=icon_sizes)
    if plat.startswith("win"):
        return create_windows_shortcut(
            data_dir, desktop_dir=desktop, name=name, web_port=web_port,
            gateway_port=gateway_port, pythonw=python_launcher,
            icon_path=icons["ico"], runner=windows_runner)
    if plat == "darwin":
        return create_macos_shortcut(
            data_dir, desktop_dir=desktop, name=name, web_port=web_port,
            gateway_port=gateway_port, python=python_launcher)
    if plat.startswith("linux"):
        return create_linux_shortcut(
            data_dir, desktop_dir=desktop, name=name, web_port=web_port,
            gateway_port=gateway_port, python=python_launcher,
            icon_path=icons["png"])
    raise DesktopShortcutError(f"暂不支持的平台：{plat}")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    parser = argparse.ArgumentParser(
        prog="python -m src.common.desktop_shortcut",
        description="在当前用户桌面创建工作台快捷方式（跨平台）")
    parser.add_argument("--data-dir", default="",
                        help="工作区目录（默认 $STUDY_WORKBENCH_DATA_DIR 或 ./my-workbench）")
    parser.add_argument("--name", default=DEFAULT_NAME, help="快捷方式名称")
    parser.add_argument("--web-port", type=int, default=DEFAULT_WEB_PORT)
    parser.add_argument("--gateway-port", type=int, default=DEFAULT_GATEWAY_PORT)
    parser.add_argument("--desktop", default="",
                        help="覆盖桌面目录（默认自动获取当前用户桌面）")
    parser.add_argument("--json", action="store_true", help="输出机器可读结果")
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir or
                    (os.environ.get("STUDY_WORKBENCH_DATA_DIR") or "")
                    or "my-workbench").expanduser().resolve()
    try:
        result = create_desktop_shortcut(
            data_dir, name=args.name, web_port=args.web_port,
            gateway_port=args.gateway_port,
            desktop_dir=args.desktop or None)
    except DesktopShortcutError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result.get("skipped"):
        print(result.get("reason") or "已跳过。")
    else:
        print(f"桌面快捷方式已创建：{result['path']}")
        print("双击即可自动探活、按需拉起 Web / Gateway 并打开工作台。")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
