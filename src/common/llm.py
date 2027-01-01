# -*- coding: utf-8 -*-
"""双模式 LLM 后端：OpenAI 兼容 HTTP 与本机 CLI 命令桥接。

``workspace.json`` 的 ``llm`` 旧版字段 ``{enabled, command, timeout}`` 会自动
迁移到 ``cli`` 模式；缺失字段一律回填默认值，老工作区无需手工迁移。

    "llm": {
      "enabled": false,
      "mode": "cli",              // cli | http
      "persona": "",
      "confirm_writes": true,
      "history_turns": 12,
      "history_ttl_min": 30,
      "http": {"base_url": "", "api_key": "", "model": "",
               "temperature": 0.7, "timeout": 60, "headers": {}},
      "cli": {"command": [], "timeout": 60}
    }

http 走标准 ``POST {base_url}/chat/completions``（云端 API 或本地 Ollama 的
``/v1`` 基址均可）；cli 把完整提示词经 stdin 交给任意命令，或替换命令模板里的
``{prompt}`` 占位符。本模块不内置任何供应商 SDK，也不写死任何具体 CLI 名称。
"""
from __future__ import annotations

import base64
import json
import mimetypes
import re
import shlex
import socket
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from .atomic import atomic_write_json
from .locking import FileLock
from .paths import expand_workspace_config_paths
from .subprocess_utils import silent_subprocess_kwargs
from .textio import decode_bytes, utf8_child_env

DEFAULT_TIMEOUT = 60.0
DEFAULT_HISTORY_TURNS = 12
DEFAULT_HISTORY_TTL_MIN = 30
MAX_MESSAGES = 80

DEFAULT_LLM_CONFIG: dict[str, Any] = {
    "enabled": False,
    "mode": "cli",
    "persona": "",
    "confirm_writes": True,
    "allow_light_write_without_confirm": True,
    "history_turns": DEFAULT_HISTORY_TURNS,
    "history_ttl_min": DEFAULT_HISTORY_TTL_MIN,
    "max_tool_steps": 6,
    "http": {
        "base_url": "",
        "api_key": "",
        "model": "",
        "primary_model": "",
        "fallback_models": [],
        "temperature": 0.7,
        "timeout": DEFAULT_TIMEOUT,
        "headers": {},
    },
    "cli": {
        "command": [],
        "timeout": DEFAULT_TIMEOUT,
    },
}


class LLMError(RuntimeError):
    """LLM 调用失败（消息可直接展示给用户，不含密钥原文）。"""


class LLMClient(Protocol):
    mode: str

    def complete(self, prompt: str, *, system: str = "") -> str: ...

    def complete_messages(self, messages: list[dict[str, Any]], *,
                          system: str = "",
                          attachments: list[str] | None = None) -> str: ...


def _bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in ("1", "true", "yes", "on", "是"):
        return True
    if text in ("0", "false", "no", "off", "否"):
        return False
    return default


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clamp_float(value: Any, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return max(low, min(high, number))


def _clean_text(value: Any, limit: int = 4000) -> str:
    return str(value or "").strip()[:limit]


def _command_list(value: Any) -> list[str]:
    if isinstance(value, str):
        try:
            return shlex.split(value, posix=True)
        except ValueError:
            return value.split()
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item).strip()]
    return []


def normalize_llm_config(raw: Any, *,
                         workspace_root: str | Path | None = None
                         ) -> dict[str, Any]:
    """回填默认值并兼容旧版字段，返回完整可写回的配置。"""
    raw = raw if isinstance(raw, dict) else {}
    if workspace_root is not None:
        expanded = expand_workspace_config_paths(
            {"llm": raw}, workspace_root)
        raw = expanded.get("llm") if isinstance(expanded, dict) else raw
        raw = raw if isinstance(raw, dict) else {}
    http_raw = raw.get("http") if isinstance(raw.get("http"), dict) else {}
    cli_raw = raw.get("cli") if isinstance(raw.get("cli"), dict) else {}

    legacy_command = raw.get("command")
    legacy_timeout = raw.get("timeout")
    command = _command_list(cli_raw.get("command")) or _command_list(legacy_command)
    cli_timeout = cli_raw.get("timeout")
    if cli_timeout is None:
        cli_timeout = legacy_timeout if legacy_timeout is not None else DEFAULT_TIMEOUT

    headers_raw = http_raw.get("headers")
    headers: dict[str, str] = {}
    if isinstance(headers_raw, dict):
        for key, value in headers_raw.items():
            name = str(key or "").strip()
            if name and "\n" not in name and "\r" not in name:
                headers[name] = str(value or "")

    base_url = _clean_text(http_raw.get("base_url"), 500)
    mode = str(raw.get("mode") or "").strip().lower()
    if mode not in ("cli", "http"):
        mode = "http" if base_url else "cli"
    model = _clean_text(http_raw.get("model"), 200)
    primary_model = (_clean_text(http_raw.get("primary_model"), 200)
                     or _clean_text(raw.get("primary_model"), 200)
                     or model)
    fallback_raw = http_raw.get("fallback_models")
    if fallback_raw is None:
        fallback_raw = raw.get("fallback_models")
    fallback_models: list[str] = []
    if isinstance(fallback_raw, str):
        fallback_raw = [part for part in fallback_raw.replace(";", ",").split(",")]
    if isinstance(fallback_raw, (list, tuple)):
        for item in fallback_raw:
            name = _clean_text(item, 200)
            if name and name != primary_model and name not in fallback_models:
                fallback_models.append(name)
            if len(fallback_models) >= 8:
                break

    return {
        "enabled": _bool(raw.get("enabled"), False),
        "mode": mode,
        "persona": _clean_text(raw.get("persona"), 1200),
        "confirm_writes": _bool(raw.get("confirm_writes"), True),
        "allow_light_write_without_confirm": _bool(
            raw.get("allow_light_write_without_confirm"), True),
        "history_turns": _clamp_int(raw.get("history_turns"),
                                    DEFAULT_HISTORY_TURNS, 1, 40),
        "history_ttl_min": _clamp_int(raw.get("history_ttl_min"),
                                      DEFAULT_HISTORY_TTL_MIN, 5, 24 * 60),
        "max_tool_steps": _clamp_int(raw.get("max_tool_steps"), 6, 1, 12),
        "http": {
            "base_url": base_url,
            "api_key": _clean_text(http_raw.get("api_key"), 500),
            "model": model,
            "primary_model": primary_model,
            "fallback_models": fallback_models,
            "temperature": _clamp_float(http_raw.get("temperature"), 0.7, 0.0, 2.0),
            "timeout": _clamp_float(http_raw.get("timeout"), DEFAULT_TIMEOUT, 5.0, 600.0),
            "headers": headers,
        },
        "cli": {
            "command": command,
            "timeout": _clamp_float(cli_timeout, DEFAULT_TIMEOUT, 5.0, 900.0),
        },
    }


def mask_llm_config(config: dict[str, Any]) -> dict[str, Any]:
    """接口回显用：密钥只露首尾，其余字段原样。"""
    masked = normalize_llm_config(config)
    key = masked["http"].pop("api_key", "")
    masked["http"]["has_api_key"] = bool(key)
    if key:
        masked["http"]["api_key_hint"] = (
            key[:3] + "…" + key[-2:] if len(key) > 8 else "…")
    return masked


def workspace_config_path(root: str | Path) -> Path:
    return Path(root).expanduser().resolve() / "workspace.json"


def read_workspace_config(root: str | Path, *,
                          expand: bool = True) -> dict[str, Any]:
    path = workspace_config_path(root)
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    if not expand:
        return payload
    return expand_workspace_config_paths(payload, root)


def load_llm_config(source: Any) -> dict[str, Any]:
    """接受 Workspace 实例或工作区根目录。"""
    if hasattr(source, "workspace"):
        raw = getattr(source, "workspace", None)
        root = getattr(source, "root", None)
        if isinstance(raw, dict) and root is not None:
            expanded = expand_workspace_config_paths(raw, root)
            raw = expanded if isinstance(expanded, dict) else raw
        return normalize_llm_config(raw.get("llm") if isinstance(raw, dict) else None)
    return normalize_llm_config(read_workspace_config(source).get("llm"))


def with_kept_api_key(raw: Any, existing: Any) -> Any:
    """表单只显示掩码时：``http.keep_api_key=true`` 且 key 为空则沿用旧密钥。"""
    if not isinstance(raw, dict):
        return raw
    http = raw.get("http")
    if not isinstance(http, dict) or not http.get("keep_api_key"):
        return raw
    if str(http.get("api_key") or "").strip():
        return raw
    old = normalize_llm_config(existing)["http"]["api_key"]
    if not old:
        return raw
    merged = json.loads(json.dumps(raw, ensure_ascii=False))
    merged["http"]["api_key"] = old
    return merged


def save_llm_config(root: str | Path, raw: Any) -> dict[str, Any]:
    """原子写回 workspace.json 的 llm 段，保留其它字段。"""
    root = Path(root).expanduser().resolve()
    state_dir = root / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    with FileLock(str(state_dir / ".config.lock"), tag="workspace-config",
                  timeout=10.0):
        payload = read_workspace_config(root, expand=False)
        if not payload:
            payload = {"schema_version": "1.0",
                       "workspace_name": root.name or "study-workspace"}
        raw = with_kept_api_key(raw, payload.get("llm"))
        config = normalize_llm_config(raw)
        payload["llm"] = config
        payload["updated_at"] = datetime.now().astimezone().isoformat(
            timespec="seconds")
        atomic_write_json(workspace_config_path(root), payload)
    return config


# ------------------------------------------------------------ HTTP 模式 ----
class HttpChatLLM:
    mode = "http"

    def __init__(self, config: dict[str, Any]) -> None:
        http = config.get("http") if isinstance(config.get("http"), dict) else {}
        base_url = str(http.get("base_url") or "").strip().rstrip("/")
        if not base_url:
            raise LLMError("HTTP 模式缺少 base_url")
        self.base_url = base_url
        self.model = str(http.get("model") or "").strip()
        self.primary_model = str(
            http.get("primary_model") or self.model or "").strip()
        self.fallback_models = [
            str(item).strip() for item in (http.get("fallback_models") or [])
            if str(item or "").strip()]
        self.api_key = str(http.get("api_key") or "").strip()
        self.temperature = float(http.get("temperature") or 0.7)
        self.timeout = float(http.get("timeout") or DEFAULT_TIMEOUT)
        self.headers = dict(http.get("headers") or {})
        self.endpoint = (base_url if base_url.endswith("/chat/completions")
                         else base_url + "/chat/completions")
        self.last_meta: dict[str, Any] = {}

    def _model_chain(self) -> list[str]:
        chain: list[str] = []
        for name in [self.primary_model, *self.fallback_models]:
            if name and name not in chain:
                chain.append(name)
        return chain

    def _payload(self, messages: list[dict[str, Any]],
                 system: str = "",
                 attachments: list[str] | None = None,
                 model: str | None = None) -> dict[str, Any]:
        image_items = []
        for raw in attachments or []:
            path = Path(str(raw or ""))
            if not path.is_file():
                continue
            mime = mimetypes.guess_type(path.name)[0] or ""
            if not mime.startswith("image/"):
                continue
            try:
                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            except OSError:
                continue
            image_items.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{encoded}"},
            })
        rows: list[dict[str, Any]] = []
        if system:
            rows.append({"role": "system", "content": system})
        for item in messages[-MAX_MESSAGES:]:
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "")
            if role in ("system", "user", "assistant") and content:
                rows.append({"role": role, "content": content})
        if image_items:
            for row in reversed(rows):
                if row.get("role") == "user":
                    row["content"] = [{"type": "text",
                                       "text": str(row.get("content") or "")}]
                    row["content"].extend(image_items)
                    break
        chosen = self.model if model is None else model
        if chosen:
            body: dict[str, Any] = {"model": chosen, "messages": rows}
        else:
            body = {"messages": rows}
        body["temperature"] = self.temperature
        return body

    def _complete_once(self, body_dict: dict[str, Any]
                       ) -> tuple[str, dict[str, Any]]:
        body = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        headers.update(self.headers)
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = urllib.request.Request(self.endpoint, data=body,
                                         headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = decode_bytes(exc.read())[:300]
            except Exception:  # noqa: BLE001
                detail = ""
            raise LLMError(
                f"HTTP {exc.code}：{detail or exc.reason}") from exc
        except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
            raise LLMError(f"HTTP 请求失败：{exc}") from exc
        try:
            data = json.loads(decode_bytes(raw))
        except json.JSONDecodeError as exc:
            raise LLMError("HTTP 响应不是 JSON") from exc
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LLMError("HTTP 响应缺少 choices")
        message = (choices[0] or {}).get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") in ("text", None):
                    parts.append(str(item.get("text") or ""))
                elif isinstance(item, str):
                    parts.append(item)
            content = "".join(parts)
        text = str(content or "").strip()
        if not text:
            raise LLMError("HTTP 响应内容为空")
        return text, data if isinstance(data, dict) else {}

    def complete_messages(self, messages: list[dict[str, Any]], *,
                          system: str = "",
                          attachments: list[str] | None = None) -> str:
        chain = self._model_chain() or [self.model]
        started = time.monotonic()
        errors: list[str] = []
        last_error: LLMError | None = None
        for index, model in enumerate(chain):
            body = self._payload(messages, system, attachments, model=model)
            try:
                text, data = self._complete_once(body)
            except LLMError as exc:
                last_error = exc
                errors.append("%s: %s" % (model or "default", exc))
                continue
            usage = data.get("usage") if isinstance(data, dict) else {}
            actual = str(data.get("model") or model or "") \
                if isinstance(data, dict) else (model or "")
            self.last_meta = {
                "model": actual,
                "fallback_used": index > 0,
                "fallback_chain": chain[:index + 1],
                "latency_ms": int((time.monotonic() - started) * 1000),
                "tokens": (usage.get("total_tokens")
                           if isinstance(usage, dict) else None),
                "prompt_tokens": (usage.get("prompt_tokens")
                                  if isinstance(usage, dict) else None),
                "completion_tokens": (usage.get("completion_tokens")
                                      if isinstance(usage, dict) else None),
                "error": "",
            }
            return text
        self.last_meta = {
            "model": chain[-1] if chain else "",
            "fallback_used": len(chain) > 1,
            "fallback_chain": chain,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "tokens": None,
            "error": "; ".join(errors)[:300],
        }
        raise last_error or LLMError("HTTP 请求失败")

    def complete(self, prompt: str, *, system: str = "") -> str:
        return self.complete_messages([{"role": "user", "content": prompt}],
                                      system=system)


# ------------------------------------------------------------- CLI 模式 ----
class CliChatLLM:
    mode = "cli"
    META_PREFIX = "__LLM_META__ "

    def __init__(self, config: dict[str, Any]) -> None:
        cli = config.get("cli") if isinstance(config.get("cli"), dict) else {}
        command = _command_list(cli.get("command"))
        if not command:
            raise LLMError("CLI 模式缺少 command")
        self.command = command
        self.timeout = float(cli.get("timeout") or DEFAULT_TIMEOUT)
        self.last_meta: dict[str, Any] = {}

    def _parse_meta(self, stderr_text: str, started: float) -> dict[str, Any]:
        meta: dict[str, Any] = {}
        for line in str(stderr_text or "").splitlines():
            text = line.strip()
            if text.startswith(self.META_PREFIX):
                try:
                    data = json.loads(text[len(self.META_PREFIX):])
                except ValueError:
                    continue
                if isinstance(data, dict):
                    meta = data
        meta.setdefault("stage", "")
        if not str(meta.get("model") or "").strip():
            meta["model"] = str(meta.get("stage") or "").strip() or "cli"
        meta.setdefault("fallback_used", bool(meta.get("fallback_used")))
        meta.setdefault("latency_ms", int((time.monotonic() - started) * 1000))
        meta.setdefault("tokens", None)
        meta.setdefault("error", "")
        return meta

    @classmethod
    def _strip_meta_lines(cls, stderr_text: str) -> str:
        """去掉 stderr 中的 ``__LLM_META__`` 协议行：它是桥接层内部元数据，
        绝不允许出现在用户可见的报错文本或 trace error 里。"""
        kept = [line for line in str(stderr_text or "").splitlines()
                if not line.strip().startswith(cls.META_PREFIX)]
        return "\n".join(kept).strip()

    @staticmethod
    def _friendly_cli_detail(detail: str) -> str:
        """把桥接层的原始失败行翻成简洁中文提示。"""
        text = str(detail or "").strip()
        low = text.lower()
        if not text:
            return "无错误输出"
        if "busy" in low or "qoder_busy.lock" in low:
            return "本机 CLI 正忙（另一个 Qoder 任务占用中），请稍后再试"
        if "timeout" in low or "timed out" in low or "超时" in text:
            return "本机 CLI 调用超时，请稍后重试"
        if "not_logged_in" in low or "not logged in" in low or "登录" in text:
            return "本机 Qoder 登录态失效，请重新登录后再试"
        if "quota_exhausted" in low or "额度" in text:
            return "本机 Qoder 额度不足，请稍后再试"
        lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
        joined = "；".join(line for line in lines if line)
        return joined[:160] or "无错误输出"

    def complete_messages(self, messages: list[dict[str, Any]], *,
                          system: str = "",
                          attachments: list[str] | None = None) -> str:
        lines: list[str] = []
        if system:
            lines.append(system)
            lines.append("")
        for item in messages[-MAX_MESSAGES:]:
            role = str(item.get("role") or "user").strip().lower()
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            label = {"system": "系统", "assistant": "助手",
                     "user": "用户"}.get(role, role)
            lines.append(f"{label}：{content}")
        prompt = "\n".join(lines).strip()
        if not prompt:
            raise LLMError("提示词为空")
        use_placeholder = any("{prompt}" in token for token in self.command)
        argv = [token.replace("{prompt}", prompt) for token in self.command] \
            if use_placeholder else list(self.command)
        for path in attachments or []:
            text = str(path or "").strip()
            if text:
                argv += ["--attachment", text]
        started = time.monotonic()
        try:
            completed = subprocess.run(
                argv,
                input=None if use_placeholder else prompt.encode("utf-8"),
                capture_output=True,
                timeout=self.timeout,
                env=utf8_child_env(),
                **silent_subprocess_kwargs(),
            )
        except subprocess.TimeoutExpired as exc:
            self.last_meta = {
                "stage": "timeout", "model": "cli", "fallback_used": False,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "tokens": None, "error": "本机 CLI 调用超时"}
            raise LLMError(f"本机 CLI 调用超时（{self.timeout:.0f} 秒），请稍后重试") from exc
        except OSError as exc:
            self.last_meta = {
                "stage": "launch_failed", "model": "cli", "fallback_used": False,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "tokens": None, "error": f"launch_failed: {exc}"[:200]}
            raise LLMError(f"CLI 命令无法启动：{exc}") from exc
        stderr_text = decode_bytes(completed.stderr)
        # 无论退出码如何都先解析并剥离 __LLM_META__，失败路径同样要回填
        # 真实的 stage/model/fallback_used，且报错文本绝不外泄 meta 行。
        self.last_meta = self._parse_meta(stderr_text, started)
        detail = self._strip_meta_lines(stderr_text)
        if completed.returncode != 0:
            friendly = self._friendly_cli_detail(detail)
            self.last_meta["error"] = friendly or "nonzero_exit"
            raise LLMError(
                f"CLI 命令返回码 {completed.returncode}：{friendly}")
        text = decode_bytes(completed.stdout).strip()
        if not text:
            self.last_meta["error"] = "empty_output"
            raise LLMError("CLI 命令没有输出")
        return text

    def complete(self, prompt: str, *, system: str = "") -> str:
        return self.complete_messages([{"role": "user", "content": prompt}],
                                      system=system)


def create_client(config: Any, *, require_enabled: bool = True,
                  workspace_root: str | Path | None = None
                  ) -> LLMClient | None:
    config = normalize_llm_config(config, workspace_root=workspace_root)
    if require_enabled and not config.get("enabled"):
        return None
    try:
        if config["mode"] == "http":
            if not config["http"]["base_url"]:
                return None
            return HttpChatLLM(config)
        return CliChatLLM(config)
    except (LLMError, ValueError, TypeError):
        return None


def client_for(workspace_or_config: Any) -> LLMClient | None:
    """Workspace 实例或已归一化配置 → 客户端；未启用返回 None。"""
    if hasattr(workspace_or_config, "workspace"):
        config = load_llm_config(workspace_or_config)
    else:
        config = normalize_llm_config(workspace_or_config)
    return create_client(config)


def is_enabled(workspace_or_config: Any) -> bool:
    return client_for(workspace_or_config) is not None


def test_llm(raw: Any, *, prompt: str = "这是一次连通性测试，请只回复 OK。",
             workspace_root: str | Path | None = None) -> dict[str, Any]:
    """对任意 llm 配置做一次真实调用；未启用也允许测试，便于向导先测后存。"""
    config = normalize_llm_config(raw, workspace_root=workspace_root)
    started = time.monotonic()
    try:
        client = create_client(config, require_enabled=False,
                               workspace_root=workspace_root)
        if client is None:
            raise LLMError("配置不完整：请填写 HTTP 基址或 CLI 命令")
        reply = client.complete(prompt)
    except LLMError as exc:
        return {"ok": False, "mode": config.get("mode") or "",
                "elapsed_ms": int((time.monotonic() - started) * 1000),
                "error": str(exc)[:400]}
    except Exception as exc:  # noqa: BLE001 - 测试接口不崩溃
        return {"ok": False, "mode": config.get("mode") or "",
                "elapsed_ms": int((time.monotonic() - started) * 1000),
                "error": f"{type(exc).__name__}: {exc}"[:400]}
    display = {"mode": config.get("mode") or ""}
    meta = getattr(client, "last_meta", None) or {}
    if config["mode"] == "http":
        display["model"] = (meta.get("model") if isinstance(meta, dict) else "")
        if not display["model"]:
            display["model"] = config["http"]["model"]
        if isinstance(meta, dict) and meta:
            display["fallback_used"] = bool(meta.get("fallback_used"))
            display["tokens"] = meta.get("tokens")
        display["base_url"] = config["http"]["base_url"]
    else:
        display["command"] = " ".join(
            Path(token).name if " " not in token else token
            for token in config["cli"]["command"][:4])
        if isinstance(meta, dict) and meta:
            display["model"] = str(meta.get("model") or "")
            display["fallback_used"] = bool(meta.get("fallback_used"))
    return {
        "ok": True,
        "mode": config.get("mode") or "",
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "reply": reply.strip()[:200],
        "detail": display,
    }
