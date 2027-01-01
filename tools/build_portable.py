#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FolioForge Windows 便携包构建器（纯白名单 + 构建后隐私门禁）。

用法：
    python tools/build_portable.py
    python tools/build_portable.py --out dist/FolioForge-Portable --zip
    python tools/build_portable.py --include-studio ../local-study-core --zip
    python tools/build_portable.py --python-embed <Python嵌入运行时目录> --zip
    python tools/build_portable.py --dry-run

白名单只收录运行必需文件：
    app_launcher.py、src/、registry/、requirements.txt，
    可选 studio/（传入 --include-studio）、可选 python/（传入 --python-embed）。

严格排除：.git/、.github/、tests/、state/、data/、plugins/、.env、
__pycache__/、*.pyc、*.log、*.sqlite、docs/*REPORT*.md 等运行期与私有内容。

构建完成后自动复用 ``tools/check_privacy.py`` 的规则扫描输出目录；
只要出现任意 1 条隐私命中即报错失败并清理本次生成的输出目录。
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

WORKBENCH_ENTRIES = ("app_launcher.py", "src", "registry", "requirements.txt")
STUDIO_ENTRIES = (
    "app_launcher.py", "src", "config/config.example.json", ".env.example",
    "prompts", "requirements.txt",
)
STUDIO_REQUIRED_ENTRIES = ("app_launcher.py", "src")
VBS_NAME = "启动 FolioForge.vbs"
BAT_NAME = "FolioForge.bat"
README_NAME = "README_PORTABLE.txt"
GENERATED_FILES = (VBS_NAME, BAT_NAME, README_NAME)

EXCLUDED_DIR_NAMES = {
    ".git", ".github", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".venv", ".venv_video", "venv", "node_modules",
    ".idea", ".vscode", ".qoder", ".qoder_profiles", ".secrets",
}
EXCLUDED_FILE_PATTERNS = (
    "*.pyc", "*.pyo", "*.log", "*.sqlite", "*.sqlite-*", "*.tmp", "*.lock",
)
EXCLUDED_FILE_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
# 官方 Python Embeddable 运行时属于可信二进制发行物：仅豁免二进制扫描，
# 其中的文本配置仍逐文件扫描。
BINARY_ALLOW_GLOBS = ("python/*",)

VBS_TEMPLATE = """Option Explicit
Dim fso, shell, root, py, q, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
q = Chr(34)
root = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = root
py = root & "\\python\\pythonw.exe"
If Not fso.FileExists(py) Then py = root & "\\python\\python.exe"
If fso.FileExists(py) Then
    cmd = q & py & q & " " & q & root & "\\app_launcher.py" & q
Else
    cmd = "pythonw.exe " & q & root & "\\app_launcher.py" & q
End If
shell.Run cmd, 0, False
"""

BAT_TEMPLATE = """@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PY=%~dp0python\\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0app_launcher.py" %*
if errorlevel 1 pause
"""

README_TEMPLATE = (
    "使用说明：双击「启动 FolioForge.vbs」即可启动（排障时双击 FolioForge.bat 查看日志）。\n"
    "数据位置：你的所有数据都保存在本文件夹的 data/ 目录中，备份或迁移时复制整个文件夹即可。\n"
    "卸载方法：先从系统托盘退出程序，然后直接删除整个文件夹即可，不留任何残余。\n"
)


class PortableBuildError(RuntimeError):
    """便携包构建失败（消息可直接展示给用户）。"""


def _excluded_name(name: str) -> bool:
    if name in EXCLUDED_FILE_NAMES:
        return True
    if name == ".env":
        return True
    if name.startswith(".env.") and name != ".env.example":
        return True
    lower = name.lower()
    return any(fnmatch.fnmatch(lower, pattern)
               for pattern in EXCLUDED_FILE_PATTERNS)


def _is_report_doc(parts: tuple[str, ...]) -> bool:
    if not parts:
        return False
    name = parts[-1].lower()
    return (fnmatch.fnmatch(name, "*report*.md")
            and any(part.lower() == "docs" for part in parts[:-1]))


def _walk_entries(root: Path, entries: tuple[str, ...], *,
                  required: tuple[str, ...] = ()) -> list[tuple[Path, str]]:
    """按白名单条目收集 (源文件, 输出相对路径) 列表。"""
    root = root.resolve()
    for entry in required:
        if not (root / entry).exists():
            raise PortableBuildError(f"缺少必要条目：{root / entry}")
    collected: list[tuple[Path, str]] = []
    for entry in entries:
        target = root / entry
        if not target.exists():
            continue
        if target.is_file():
            rel_parts = Path(entry).parts
            if _excluded_name(target.name) or _is_report_doc(rel_parts):
                continue
            collected.append((target, "/".join(rel_parts)))
            continue
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = sorted(d for d in dirnames
                                 if d not in EXCLUDED_DIR_NAMES)
            for fname in sorted(filenames):
                full = Path(dirpath) / fname
                rel_parts = full.relative_to(root).parts
                if _excluded_name(fname) or _is_report_doc(rel_parts):
                    continue
                collected.append((full, "/".join(rel_parts)))
    return collected


def _walk_tree(root: Path, prefix: str) -> list[tuple[Path, str]]:
    """完整复制一棵目录树（用于 python/ 嵌入运行时），仍应用排除规则。"""
    root = root.resolve()
    collected: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                             if d not in EXCLUDED_DIR_NAMES)
        for fname in sorted(filenames):
            if _excluded_name(fname):
                continue
            full = Path(dirpath) / fname
            rel = full.relative_to(root).as_posix()
            collected.append((full, f"{prefix}/{rel}"))
    return collected


def _load_checker():
    tools_dir = str(BASE / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import check_privacy  # noqa: PLC0415 - 复用同一套隐私规则实现
    return check_privacy


def _load_rules(checker):
    requested = checker.DEFAULT_RULES
    paths: list[Path] = []
    if checker.FALLBACK_RULES.is_file() and \
            checker.FALLBACK_RULES != requested:
        paths.append(checker.FALLBACK_RULES)
    if requested.is_file() and requested not in paths:
        paths.append(requested)
    if not paths:
        raise PortableBuildError(
            "未找到可用的隐私规则文件（tools/privacy_patterns.ci.txt 或外部规则）。")
    try:
        return checker.load_rules_merged(paths)
    except SystemExit as exc:
        raise PortableBuildError(f"隐私规则文件不可用：{exc}") from exc


def scan_output(out_dir: str | Path) -> list[dict[str, Any]]:
    """对输出目录执行隐私扫描；返回命中列表（只含打码片段，不回显原文）。"""
    checker = _load_checker()
    rules = _load_rules(checker)
    root = Path(out_dir).resolve()
    findings: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        try:
            size = path.stat().st_size
        except OSError as exc:
            findings.append({"path": rel, "line": 0,
                             "label": f"<读取失败 {type(exc).__name__}>"})
            continue
        if size > checker.MAX_FILE_BYTES:
            findings.append({"path": rel, "line": 0,
                             "label": f"文件过大未扫描（{size} bytes）"})
            continue
        try:
            text = checker.read_text(path)
        except OSError as exc:
            findings.append({"path": rel, "line": 0,
                             "label": f"<读取失败 {type(exc).__name__}>"})
            continue
        if text is None:
            if any(fnmatch.fnmatch(rel, pattern)
                   for pattern in BINARY_ALLOW_GLOBS):
                continue
            if any(fnmatch.fnmatch(rel, pattern)
                   for pattern in rules.allow_binary):
                continue
            findings.append({"path": rel, "line": 0,
                             "label": "二进制文件需人工确认"})
            continue
        check_external = not any(fnmatch.fnmatch(rel, pattern)
                                 for pattern in rules.allow_text)
        for label, masked, lineno, _how in checker.scan_text(
                text, rules, check_external=check_external):
            findings.append({"path": rel, "line": lineno,
                             "label": label, "masked": masked})
    return findings


def _collect_plan(source_root: Path, *, include_studio: Path | None,
                  python_embed: Path | None) -> dict[str, Any]:
    plan: list[tuple[Path, str]] = []
    for entry in WORKBENCH_ENTRIES:
        if not (source_root / entry).exists():
            raise PortableBuildError(f"源仓库缺少必要条目：{source_root / entry}")
    plan.extend(_walk_entries(source_root, WORKBENCH_ENTRIES))
    studio_files = 0
    if include_studio is not None:
        studio_root = include_studio.resolve()
        if not studio_root.is_dir():
            raise PortableBuildError(f"Note Studio 目录不存在：{studio_root}")
        studio_plan = _walk_entries(
            studio_root, STUDIO_ENTRIES, required=STUDIO_REQUIRED_ENTRIES)
        for full, rel in studio_plan:
            plan.append((full, "studio/" + rel))
        studio_files = len(studio_plan)
    python_files = 0
    if python_embed is not None:
        py_root = python_embed.resolve()
        if not py_root.is_dir():
            raise PortableBuildError(f"嵌入运行时目录不存在：{py_root}")
        if not (py_root / "python.exe").is_file():
            raise PortableBuildError(
                f"嵌入运行时目录缺少 python.exe：{py_root}")
        python_plan = _walk_tree(py_root, "python")
        plan.extend(python_plan)
        python_files = len(python_plan)
    return {
        "files": plan,
        "studio_included": include_studio is not None,
        "studio_files": studio_files,
        "python_included": python_embed is not None,
        "python_files": python_files,
    }


def _generated_payloads() -> dict[str, bytes]:
    return {
        VBS_NAME: VBS_TEMPLATE.replace("\n", "\r\n").encode("ascii"),
        BAT_NAME: BAT_TEMPLATE.replace("\n", "\r\n").encode("ascii"),
        README_NAME: README_TEMPLATE.replace("\n", "\r\n").encode("utf-8-sig"),
    }


def _cleanup_output(out: Path, existed_before: bool) -> None:
    try:
        if out.exists():
            shutil.rmtree(out)
        if existed_before:
            out.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


def build_portable(out_dir: str | Path, *,
                   source_root: str | Path | None = None,
                   include_studio: str | Path | None = None,
                   python_embed: str | Path | None = None,
                   make_zip: bool = False,
                   dry_run: bool = False) -> dict[str, Any]:
    source = (Path(source_root).expanduser().resolve()
              if source_root is not None else BASE)
    out = Path(out_dir).expanduser().resolve()
    studio_path = (Path(include_studio).expanduser().resolve()
                   if include_studio else None)
    py_path = (Path(python_embed).expanduser().resolve()
               if python_embed else None)
    plan = _collect_plan(source, include_studio=studio_path,
                         python_embed=py_path)
    files: list[tuple[Path, str]] = plan["files"]
    zip_path = out.parent / (out.name + ".zip") if make_zip else None
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "out": str(out),
            "files": len(files) + len(GENERATED_FILES),
            "source_files": len(files),
            "studio_included": plan["studio_included"],
            "studio_files": plan["studio_files"],
            "python_included": plan["python_included"],
            "python_files": plan["python_files"],
            "generated": list(GENERATED_FILES),
            "zip": str(zip_path) if zip_path else None,
            "privacy_findings": 0,
        }
    if out.exists():
        if not out.is_dir():
            raise PortableBuildError(f"输出路径不是目录：{out}")
        if any(out.iterdir()):
            raise PortableBuildError(
                f"输出目录已存在且非空：{out}（请先清空或换一个新目录）")
    existed_before = out.exists()
    try:
        out.mkdir(parents=True, exist_ok=True)
        for src_file, rel in files:
            target = out / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, target)
        for name, payload in _generated_payloads().items():
            (out / name).write_bytes(payload)
        findings = scan_output(out)
        scanned = sum(1 for item in out.rglob("*") if item.is_file())
        if findings:
            preview = "；".join(
                f"{item['path']}:{item['line']} {item['label']}"
                for item in findings[:8])
            raise PortableBuildError(
                f"便携包隐私扫描未通过：{len(findings)} 处命中（{preview}）。"
                "已清理本次输出目录。")
        zip_written = ""
        if zip_path is not None:
            tmp_zip = zip_path.with_name(zip_path.name + ".tmp")
            try:
                with zipfile.ZipFile(tmp_zip, "w",
                                     compression=zipfile.ZIP_DEFLATED) as zf:
                    for item in sorted(out.rglob("*")):
                        if item.is_file():
                            arcname = out.name + "/" + item.relative_to(
                                out).as_posix()
                            zf.write(item, arcname)
                tmp_zip.replace(zip_path)
            except OSError as exc:
                try:
                    tmp_zip.unlink()
                except OSError:
                    pass
                raise PortableBuildError(f"压缩包生成失败：{exc}") from exc
            zip_written = str(zip_path)
        return {
            "ok": True,
            "dry_run": False,
            "out": str(out),
            "files": scanned,
            "studio_included": plan["studio_included"],
            "studio_files": plan["studio_files"],
            "python_included": plan["python_included"],
            "python_files": plan["python_files"],
            "generated": list(GENERATED_FILES),
            "zip": zip_written,
            "privacy_scanned": scanned,
            "privacy_findings": 0,
        }
    except Exception:
        _cleanup_output(out, existed_before)
        raise


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
    parser = argparse.ArgumentParser(
        prog="build_portable.py",
        description="构建 FolioForge Windows 便携包（白名单打包 + 隐私门禁）")
    parser.add_argument("--out", default=str(BASE / "dist" / "FolioForge-Portable"),
                        help="输出目录（默认 dist/FolioForge-Portable，已被 .gitignore 排除）")
    parser.add_argument("--zip", action="store_true", dest="make_zip",
                        help="同时生成同名 .zip 压缩包")
    parser.add_argument("--include-studio", default="",
                        help="将 Note Studio 纯净源码打入便携包 studio/ 子目录")
    parser.add_argument("--python-embed", default="",
                        help="嵌入 Windows Embeddable Python 运行时到 python/ 子目录")
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印打包计划，不写入任何文件")
    args = parser.parse_args(argv)
    try:
        result = build_portable(
            args.out,
            include_studio=args.include_studio or None,
            python_embed=args.python_embed or None,
            make_zip=bool(args.make_zip),
            dry_run=bool(args.dry_run))
    except PortableBuildError as exc:
        print(f"构建失败：{exc}", file=sys.stderr)
        return 1
    if result.get("dry_run"):
        print(f"[dry-run] 输出目录：{result['out']}")
        print("[dry-run] 预计收录 %d 个文件（studio=%s / python=%s）" % (
            result["files"],
            "是" if result["studio_included"] else "否",
            "是" if result["python_included"] else "否"))
        print("[dry-run] 将生成：" + "、".join(result["generated"]))
        if result.get("zip"):
            print("[dry-run] 压缩包：" + result["zip"])
        print("[dry-run] 未写入任何文件。")
        return 0
    print(f"便携包已生成：{result['out']}")
    print("文件数：%d（studio=%s，python=%s）" % (
        result["files"],
        "已内置" if result["studio_included"] else "未内置",
        "已内置" if result["python_included"] else "未内置"))
    print("隐私扫描：扫描 %d 个文件，0 处命中" % result["privacy_scanned"])
    if result.get("zip"):
        print(f"压缩包：{result['zip']}")
    print("双击入口：" + VBS_NAME + "（无黑框）/ " + BAT_NAME + "（查看日志）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
