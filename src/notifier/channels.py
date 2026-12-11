# -*- coding: utf-8 -*-
"""多通道发送器：bark / webhook / telegram / smtp。

不包含任何桌面聊天客户端的 UI 自动化；所有通道均为标准 HTTP / SMTP。
凭证可通过环境变量或 workspace.json 配置，环境变量优先。
"""
from __future__ import annotations

import json
import os
import smtplib
import urllib.error
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote, urlsplit

from ..common.workspace import Workspace
from . import queue as queue_mod

CHANNEL_NAMES = ("bark", "webhook", "telegram", "smtp")
DEFAULT_TIMEOUT = 10


class NotifierError(RuntimeError):
    pass


class HttpTransport(Protocol):
    def request(self, method: str, url: str, payload: dict | None = None,
                headers: dict[str, str] | None = None,
                timeout: float = 10) -> tuple[int, str]: ...


class UrllibTransport:
    def request(self, method: str, url: str, payload: dict | None = None,
                headers: dict[str, str] | None = None,
                timeout: float = 10) -> tuple[int, str]:
        body = None if payload is None else json.dumps(
            payload, ensure_ascii=False).encode("utf-8")
        merged = {"User-Agent": "FolioForge-Notifier/1.0", **(headers or {})}
        if body is not None:
            merged.setdefault("Content-Type", "application/json")
        request = urllib.request.Request(
            url, data=body, headers=merged, method=method.upper())
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, response.read(2000).decode(
                    "utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read(2000).decode("utf-8", "replace") if exc.fp else ""
            return exc.code, detail


def _notifier_config(workspace: Workspace) -> dict[str, Any]:
    config = workspace.workspace.get("notifier")
    return config if isinstance(config, dict) else {}


def _channel_config(workspace: Workspace, name: str) -> dict[str, Any]:
    config = _notifier_config(workspace)
    channels = config.get("channels") if isinstance(config.get("channels"), dict) else {}
    raw = channels.get(name) if isinstance(channels.get(name), dict) else {}
    return dict(raw)


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def resolve_channel(name: str, workspace: Workspace) -> dict[str, Any]:
    cfg = _channel_config(workspace, name)
    notifier_cfg = _notifier_config(workspace)
    try:
        timeout = int(cfg.get("timeout") or notifier_cfg.get("timeout_sec")
                      or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    disabled = cfg.get("enabled") is False
    if name == "bark":
        key = _env("STUDY_BARK_KEY") or str(cfg.get("key") or "").strip()
        base = _env("STUDY_BARK_URL") or str(
            cfg.get("base_url") or "https://api.day.app").strip()
        method = str(cfg.get("method") or "POST").upper()
        return {"name": name, "enabled": bool(key) and not disabled,
                "key": key, "base_url": base.rstrip("/"), "method": method,
                "timeout": timeout, "missing": [] if key else ["key"]}
    if name == "webhook":
        url = _env("STUDY_WEBHOOK_URL") or str(cfg.get("url") or "").strip()
        return {"name": name, "enabled": bool(url) and not disabled,
                "url": url, "timeout": timeout,
                "missing": [] if url else ["url"]}
    if name == "telegram":
        token = _env("STUDY_TELEGRAM_BOT_TOKEN") or str(
            cfg.get("bot_token") or "").strip()
        chat = _env("STUDY_TELEGRAM_CHAT_ID") or str(
            cfg.get("chat_id") or "").strip()
        api_base = _env("STUDY_TELEGRAM_API_BASE") or str(
            cfg.get("api_base") or "https://api.telegram.org").strip()
        missing = []
        if not token:
            missing.append("bot_token")
        if not chat:
            missing.append("chat_id")
        return {"name": name, "enabled": not missing and not disabled,
                "bot_token": token, "chat_id": chat,
                "api_base": api_base.rstrip("/"), "timeout": timeout,
                "missing": missing}
    if name == "smtp":
        host = _env("STUDY_SMTP_HOST") or str(cfg.get("host") or "").strip()
        try:
            port = int(_env("STUDY_SMTP_PORT") or cfg.get("port") or 465)
        except (TypeError, ValueError):
            port = 465
        user = _env("STUDY_SMTP_USER") or str(cfg.get("user") or "").strip()
        password = _env("STUDY_SMTP_PASSWORD") or str(cfg.get("password") or "")
        sender = _env("STUDY_SMTP_FROM") or str(
            cfg.get("from") or user).strip()
        raw_to = _env("STUDY_SMTP_TO") or cfg.get("to") or []
        if isinstance(raw_to, str):
            recipients = [item.strip() for item in raw_to.split(",")
                          if item.strip()]
        else:
            recipients = [str(item).strip() for item in raw_to if str(item).strip()]
        missing = []
        if not host:
            missing.append("host")
        if not sender:
            missing.append("from")
        if not recipients:
            missing.append("to")
        return {"name": name, "enabled": not missing and not disabled,
                "host": host, "port": port, "user": user,
                "password": password, "from": sender, "to": recipients,
                "ssl": bool(cfg.get("ssl", port == 465)),
                "starttls": bool(cfg.get("starttls", port != 465)),
                "timeout": timeout, "missing": missing}
    raise NotifierError(f"未知通道：{name!r}（可选 {CHANNEL_NAMES}）")


def _title(item: dict[str, Any]) -> str:
    sender_opts = item.get("sender_opts")
    if isinstance(sender_opts, dict):
        title = str(sender_opts.get("title") or "").strip()
        if title:
            return title
    return str(item.get("tag") or "FolioForge 通知")


def _send_smtp(cfg: dict[str, Any], title: str, text: str,
               smtp_factory=None) -> None:
    message = EmailMessage()
    message["Subject"] = title
    message["From"] = cfg["from"]
    message["To"] = ", ".join(cfg["to"])
    message.set_content(text)
    factory = smtp_factory or (smtplib.SMTP_SSL if cfg.get("ssl")
                               else smtplib.SMTP)
    client = factory(cfg["host"], cfg["port"], timeout=cfg.get("timeout", 10))
    try:
        if cfg.get("starttls") and not cfg.get("ssl"):
            try:
                client.starttls()
            except smtplib.SMTPNotSupportedError:
                pass
        if cfg.get("user"):
            client.login(cfg["user"], cfg.get("password") or "")
        client.send_message(message)
    finally:
        try:
            client.quit()
        except Exception:  # noqa: BLE001
            pass


def send_item(item: dict[str, Any], channel: str, cfg: dict[str, Any], *,
              transport: HttpTransport | None = None,
              smtp_factory=None) -> dict[str, Any]:
    if not cfg.get("enabled"):
        missing = cfg.get("missing") or []
        return {"ok": False, "cause": "channel_unavailable",
                "error": f"通道 {channel} 未配置" +
                         (f"（缺少 {', '.join(missing)}）" if missing else "")}
    title = _title(item)
    text = str(item.get("content") or "")
    transport = transport or UrllibTransport()
    try:
        if channel == "webhook":
            status, body = transport.request(
                "POST", cfg["url"],
                {"title": title, "content": text,
                 "priority": queue_mod.normalize_priority(
                     item.get("priority")),
                 "tag": item.get("tag") or "",
                 "timestamp": item.get("timestamp") or ""},
                timeout=cfg["timeout"])
            return {"ok": 200 <= int(status) < 300, "status_code": int(status),
                    "detail": body[:200]}
        if channel == "bark":
            if cfg["method"] == "GET":
                url = (f"{cfg['base_url']}/{cfg['key']}/{quote(title)}/"
                       f"{quote(text[:500])}")
                status, body = transport.request("GET", url,
                                                 timeout=cfg["timeout"])
            else:
                status, body = transport.request(
                    "POST", f"{cfg['base_url']}/{cfg['key']}",
                    {"title": title, "body": text,
                     "group": str(item.get("tag") or "FolioForge")},
                    timeout=cfg["timeout"])
            return {"ok": 200 <= int(status) < 300, "status_code": int(status),
                    "detail": body[:200]}
        if channel == "telegram":
            status, body = transport.request(
                "POST",
                f"{cfg['api_base']}/bot{cfg['bot_token']}/sendMessage",
                {"chat_id": cfg["chat_id"],
                 "text": f"{title}\n\n{text}",
                 "disable_web_page_preview": True},
                timeout=cfg["timeout"])
            return {"ok": 200 <= int(status) < 300, "status_code": int(status),
                    "detail": body[:200]}
        if channel == "smtp":
            _send_smtp(cfg, title, text, smtp_factory=smtp_factory)
            return {"ok": True, "status_code": None, "detail": "smtp sent"}
    except Exception as exc:  # noqa: BLE001 - 统一转为发送失败
        return {"ok": False, "cause": "transport_error",
                "error": f"{type(exc).__name__}: {exc}"[:300]}
    raise NotifierError(f"未知通道：{channel!r}")


def _mask_endpoint(name: str, cfg: dict[str, Any]) -> str:
    if name == "webhook":
        parts = urlsplit(cfg.get("url") or "")
        return f"{parts.scheme}://{parts.hostname or '?'}/…" if parts.hostname \
            else "（未配置）"
    if name == "bark":
        return f"{cfg.get('base_url')}/***"
    if name == "telegram":
        return f"{cfg.get('api_base')}/bot***"
    if name == "smtp":
        return f"{cfg.get('host') or '?'}:{cfg.get('port')}"
    return ""


def describe_channels(workspace: Workspace) -> list[dict[str, Any]]:
    rows = []
    for name in CHANNEL_NAMES:
        cfg = resolve_channel(name, workspace)
        rows.append({
            "name": name,
            "enabled": cfg["enabled"],
            "missing": cfg.get("missing") or [],
            "endpoint": _mask_endpoint(name, cfg),
        })
    return rows


def flush(data_dir: str | Path, workspace: Workspace, *, channel: str | None = None,
          limit: int = 10, dry_run: bool = False,
          now: datetime | None = None,
          transport: HttpTransport | None = None,
          smtp_factory=None) -> dict[str, Any]:
    data_dir = Path(data_dir)
    queue_mod.sweep_expired(data_dir, now=now)
    payload = queue_mod.load_queue(data_dir)
    queued = [item for item in payload["items"]
              if item.get("status") == "queued" and not item.get("archived")]
    queued.sort(key=lambda item: (
        queue_mod.PRIORITY_RANK.get(
            queue_mod.normalize_priority(item.get("priority")), 1),
        str(item.get("timestamp") or ""), str(item.get("id") or "")))
    selected = queued[:max(1, int(limit))]
    notifier_cfg = _notifier_config(workspace)
    default = notifier_cfg.get("default") or "webhook"
    default_channel = str(default[0] if isinstance(default, list) and default
                          else default)
    results: list[dict[str, Any]] = []
    sent = failed = 0
    for item in selected:
        name = channel or ""
        if not name:
            target = str(item.get("target") or "")
            name = target if target in CHANNEL_NAMES else default_channel
        if name not in CHANNEL_NAMES:
            name = default_channel
        cfg = resolve_channel(name, workspace)
        if dry_run:
            results.append({"item_id": item.get("id"), "channel": name,
                            "enabled": cfg["enabled"], "dry_run": True})
            continue
        if not cfg["enabled"]:
            queue_mod.apply_send_result(
                data_dir, str(item.get("id")), ok=False,
                error=f"通道 {name} 未配置", cause="channel_unavailable",
                count_attempt=False, now=now)
            failed += 1
            results.append({"item_id": item.get("id"), "channel": name,
                            "ok": False, "cause": "channel_unavailable"})
            continue
        outcome = send_item(item, name, cfg, transport=transport,
                            smtp_factory=smtp_factory)
        updated = queue_mod.apply_send_result(
            data_dir, str(item.get("id")), ok=bool(outcome.get("ok")),
            error=str(outcome.get("error") or ""),
            cause=str(outcome.get("cause") or
                      ("" if outcome.get("ok") else "send_failed")),
            now=now)
        if outcome.get("ok"):
            sent += 1
        else:
            failed += 1
        results.append({
            "item_id": item.get("id"),
            "channel": name,
            "ok": bool(outcome.get("ok")),
            "status": updated.get("status"),
            "status_code": outcome.get("status_code"),
            "error": outcome.get("error", ""),
        })
    return {
        "ok": True,
        "task": "notifier-flush",
        "dry_run": dry_run,
        "counts": {"selected": len(selected), "sent": sent, "failed": failed},
        "items": results,
    }
