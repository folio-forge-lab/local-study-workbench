# -*- coding: utf-8 -*-
"""工作区路径展开原语：占位符、相对路径与向后兼容的绝对路径。

支持在字符串任意位置出现的占位符::

* ``${WORKSPACE_ROOT}``：工作区根目录的绝对路径；
* ``${PARENT_ROOT}``：工作区根目录的父目录；
* ``${PYTHON_EXE}``：当前 Python 解释器（``sys.executable``）。

相对路径默认相对工作区根目录解析并规范化 ``..``；绝对路径（Windows
盘符、UNC、POSIX ``/`` 开头）原样/规范化保留；未知占位符保守保留原文；
空串 / ``None`` / 非字符串安全返回，不抛异常。
"""
from __future__ import annotations

import ntpath
import os
import posixpath
import re
import shlex
import sys
from typing import Any

_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_PATH_SUFFIXES = (
    ".py", ".exe", ".bat", ".cmd", ".com", ".sh", ".ps1", ".js", ".mjs",
    ".cjs",
)


def _root_abs(workspace_root: Any) -> str:
    if workspace_root is None:
        raw = ""
    elif isinstance(workspace_root, os.PathLike):
        raw = os.fspath(workspace_root)
    else:
        raw = str(workspace_root)
    raw = raw.strip()
    if not raw:
        raw = os.curdir
    raw = os.path.expanduser(raw)
    if not raw.startswith("/") and not _WINDOWS_DRIVE_RE.match(raw) \
            and not raw.startswith(("\\\\", "//")) \
            and not os.path.isabs(raw):
        raw = os.path.join(os.getcwd(), raw)
    return _normalize_absolute(raw)


def _normalize_absolute(value: str) -> str:
    if _WINDOWS_DRIVE_RE.match(value) or value.startswith("\\\\"):
        return ntpath.normpath(value)
    if value.startswith("/"):
        return posixpath.normpath(value)
    return os.path.normpath(value)


def _is_absolute_any(value: str) -> bool:
    if not value:
        return False
    if _WINDOWS_DRIVE_RE.match(value):
        return True
    if value.startswith(("\\\\", "//", "/")):
        return True
    return os.path.isabs(value)


def _join_root(root_abs: str, relative: str) -> str:
    return os.path.normpath(os.path.join(root_abs, relative))


def _expand_user_prefix(value: str) -> str:
    if value == "~" or value.startswith(("~/", "~\\")):
        try:
            expanded = os.path.expanduser(value)
        except Exception:  # noqa: BLE001 - 非本机用户目录保守保留
            return value
        if expanded != value:
            return expanded
    return value


def _placeholder_values(workspace_root: Any) -> dict[str, str]:
    root_abs = _root_abs(workspace_root)
    if root_abs.startswith("/"):
        parent = posixpath.dirname(root_abs) or root_abs
    else:
        parent = ntpath.dirname(root_abs) if _WINDOWS_DRIVE_RE.match(root_abs) \
            or root_abs.startswith("\\\\") else os.path.dirname(root_abs)
    return {
        "WORKSPACE_ROOT": root_abs,
        "PARENT_ROOT": parent,
        "PYTHON_EXE": str(sys.executable or ""),
    }


def _substitute(value: str, mapping: dict[str, str]
                ) -> tuple[str, bool, bool]:
    """替换已知占位符；返回 (结果, 是否替换过已知, 是否含未知占位符)。"""
    known_found = False
    unknown_found = False

    def _replace(match: re.Match[str]) -> str:
        nonlocal known_found, unknown_found
        name = match.group(1)
        if name in mapping:
            known_found = True
            return mapping[name]
        unknown_found = True
        return match.group(0)

    return _PLACEHOLDER_RE.sub(_replace, value), known_found, unknown_found


def resolve_workspace_path(raw: Any, workspace_root: Any) -> str:
    """把配置中的路径字符串展开为可直接消费的最终路径。

    * 占位符可在字符串任意位置；
    * 相对路径相对 ``workspace_root`` 解析并规范化 ``..``；
    * 绝对路径（Windows 盘符 / UNC / POSIX）保留（必要时规范化）；
    * 未知占位符保守保留原文，空值 / 非字符串安全返回。
    """
    if raw is None:
        return ""
    if isinstance(raw, os.PathLike):
        raw = os.fspath(raw)
    if not isinstance(raw, str):
        return raw
    if not raw or not raw.strip():
        return raw
    mapping = _placeholder_values(workspace_root)
    substituted, known_found, unknown_found = _substitute(raw, mapping)
    if unknown_found and not known_found:
        return raw
    if unknown_found:
        # 已知占位符已展开，未知占位符原样保留，不再尝试拼接路径。
        return substituted
    expanded_user = _expand_user_prefix(substituted)
    if expanded_user != substituted and _is_absolute_any(expanded_user):
        return _normalize_absolute(expanded_user)
    if not known_found:
        if _is_absolute_any(raw):
            return _normalize_absolute(raw)
        return _join_root(_root_abs(workspace_root), raw)
    if _is_absolute_any(substituted):
        return _normalize_absolute(substituted)
    return _join_root(_root_abs(workspace_root), substituted)


def _looks_like_path_token(token: str) -> bool:
    if not token:
        return False
    if _is_absolute_any(token):
        return True
    if token.startswith(("./", "../", ".\\", "..\\", "~/", "~\\")):
        return True
    if token.startswith("-"):
        return False
    if "://" in token:
        return False
    if any(ch in token for ch in ("'", '"', "(", ")", ";", "{", "}", "\n")):
        return False
    if "/" in token or "\\" in token:
        return True
    return token.lower().endswith(_PATH_SUFFIXES)


def resolve_workspace_command_token(raw: Any, workspace_root: Any) -> str:
    """展开命令列表里的单个 token：占位符/相对路径才处理，flag 原样保留。"""
    if raw is None:
        return ""
    if isinstance(raw, os.PathLike):
        raw = os.fspath(raw)
    if not isinstance(raw, str):
        return raw
    if not raw or not raw.strip():
        return raw
    mapping = _placeholder_values(workspace_root)
    substituted, known_found, unknown_found = _substitute(raw, mapping)
    if known_found:
        if raw.startswith("-") or ("=" in raw and "://" not in raw):
            return substituted
        if unknown_found:
            return substituted
        return resolve_workspace_path(raw, workspace_root)
    if unknown_found:
        return raw
    if _looks_like_path_token(raw):
        return resolve_workspace_path(raw, workspace_root)
    return raw


def resolve_workspace_command(command: Any, workspace_root: Any) -> list[str]:
    """展开 ``llm.cli.command``（列表或旧版命令字符串）中的路径项。"""
    if isinstance(command, str):
        text = command.strip()
        if not text:
            return []
        try:
            tokens = shlex.split(text, posix=True)
        except ValueError:
            tokens = text.split()
        return [resolve_workspace_command_token(token, workspace_root)
                for token in tokens if str(token).strip()]
    if isinstance(command, (list, tuple)):
        out: list[str] = []
        for item in command:
            if item is None:
                continue
            text = os.fspath(item) if isinstance(item, os.PathLike) \
                else str(item)
            if not text.strip():
                continue
            out.append(resolve_workspace_command_token(text, workspace_root))
        return out
    return []


def _expand_media_root_value(value: Any, workspace_root: Any) -> Any:
    if isinstance(value, str):
        return resolve_workspace_path(value, workspace_root)
    if isinstance(value, list):
        return [_expand_media_root_value(item, workspace_root)
                for item in value]
    return value


def expand_media_roots(value: Any, workspace_root: Any) -> Any:
    """展开 ``media_roots``：兼容 slug 字典与目录列表两种写法。"""
    if isinstance(value, dict):
        return {key: _expand_media_root_value(item, workspace_root)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_expand_media_root_value(item, workspace_root)
                for item in value]
    if isinstance(value, str):
        return resolve_workspace_path(value, workspace_root)
    return value


def expand_workspace_config_paths(payload: Any, workspace_root: Any) -> Any:
    """返回展开后的 workspace.json 载荷副本（不修改入参）。"""
    if not isinstance(payload, dict):
        return payload
    result = dict(payload)
    llm = result.get("llm")
    if isinstance(llm, dict):
        expanded_llm = dict(llm)
        cli = expanded_llm.get("cli")
        if isinstance(cli, dict):
            expanded_cli = dict(cli)
            if "command" in expanded_cli:
                expanded_cli["command"] = resolve_workspace_command(
                    expanded_cli.get("command"), workspace_root)
            expanded_llm["cli"] = expanded_cli
        if "command" in expanded_llm:
            expanded_llm["command"] = resolve_workspace_command(
                expanded_llm.get("command"), workspace_root)
        result["llm"] = expanded_llm
    if "media_roots" in result:
        result["media_roots"] = expand_media_roots(
            result.get("media_roots"), workspace_root)
    return result
