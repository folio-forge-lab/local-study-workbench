# -*- coding: utf-8 -*-
"""通道绑定码（工作台侧）：与私有消息网关的通道绑定模块共用 state/channel_bind.json。

格式与哈希算法保持双端一致：
  hash = sha256(f"{secret}:{code}")；code 为 6 位数字；默认 5 分钟有效；
  动态白名单写入同一文件的 whitelist[channel] 列表。
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..common.atomic import atomic_write_json

BIND_TTL_SEC = 300
MAX_CODES = 24
CHANNEL_NAMES = ("wechat", "feishu", "web_push", "telegram", "email")
_STATE_LOCK = threading.Lock()


def bind_state_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / "state" / "channel_bind.json"


def _empty_state() -> dict[str, Any]:
    return {"schema_version": "1.0", "secret": "", "codes": [],
            "whitelist": {name: [] for name in CHANNEL_NAMES}}


def _normalize_state(payload: Any) -> dict[str, Any]:
    state = _empty_state()
    if not isinstance(payload, dict):
        return state
    state["secret"] = str(payload.get("secret") or "")
    codes = payload.get("codes")
    if isinstance(codes, list):
        state["codes"] = [row for row in codes if isinstance(row, dict)]
    whitelist = payload.get("whitelist")
    if isinstance(whitelist, dict):
        for name in list(whitelist.keys()):
            rows = whitelist.get(name)
            if isinstance(rows, list):
                state["whitelist"][name] = [
                    str(row).strip() for row in rows if str(row).strip()]
    return state


def load_bind_state(data_dir: str | Path) -> dict[str, Any]:
    path = bind_state_path(data_dir)
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        payload = {}
    return _normalize_state(payload)


def _save_state(data_dir: str | Path, state: dict[str, Any]) -> None:
    atomic_write_json(bind_state_path(data_dir), state)


def hash_bind_code(secret: str, code: str) -> str:
    return hashlib.sha256(("%s:%s" % (secret, code)).encode("utf-8")).hexdigest()


def _prune(state: dict[str, Any], now: float) -> None:
    kept = []
    for row in state.get("codes") or []:
        try:
            expires = float(row.get("expires_at") or 0)
        except (TypeError, ValueError):
            continue
        if expires < now - 60:
            continue
        kept.append(row)
    state["codes"] = kept[-MAX_CODES:]


def generate_bind_code(data_dir: str | Path, *, ttl: int = BIND_TTL_SEC,
                       now: float | None = None,
                       source: str = "workbench") -> dict[str, Any]:
    current = time.time() if now is None else float(now)
    ttl = max(30, min(900, int(ttl or BIND_TTL_SEC)))
    with _STATE_LOCK:
        state = load_bind_state(data_dir)
        secret = str(state.get("secret") or "").strip()
        if len(secret) < 16:
            secret = secrets.token_hex(24)
            state["secret"] = secret
        _prune(state, current)
        active = {str(row.get("hash") or "") for row in state["codes"]}
        code = ""
        for _attempt in range(8):
            candidate = "%06d" % secrets.randbelow(1_000_000)
            if hash_bind_code(secret, candidate) not in active:
                code = candidate
                break
        if not code:
            code = "%06d" % secrets.randbelow(1_000_000)
        expires_at = int(current + ttl)
        state["codes"].append({
            "hash": hash_bind_code(secret, code),
            "expires_at": expires_at,
            "created_at": datetime.fromtimestamp(current).astimezone()
            .isoformat(timespec="seconds"),
            "source": str(source or "workbench")[:24],
            "used_at": None,
        })
        state["codes"] = state["codes"][-MAX_CODES:]
        _save_state(data_dir, state)
    return {
        "ok": True,
        "code": code,
        "ttl_sec": ttl,
        "expires_in": ttl,
        "expires_at": expires_at,
        "expires_at_text": datetime.fromtimestamp(expires_at).strftime(
            "%Y-%m-%d %H:%M:%S"),
        "hint": "在任意已启用通道发送 /bind %s（5 分钟内有效）" % code,
    }


def verify_bind_code(data_dir: str | Path, code: str, *,
                     now: float | None = None) -> bool:
    value = str(code or "").strip()
    if len(value) != 6 or not value.isdigit():
        return False
    state = load_bind_state(data_dir)
    secret = str(state.get("secret") or "")
    if not secret:
        return False
    digest = hash_bind_code(secret, value)
    current = time.time() if now is None else float(now)
    for row in state.get("codes") or []:
        if row.get("used_at"):
            continue
        if str(row.get("hash") or "") != digest:
            continue
        try:
            return float(row.get("expires_at") or 0) > current
        except (TypeError, ValueError):
            continue
    return False


def consume_bind_code(data_dir: str | Path, code: str, channel: str,
                      sender_id: str, *, now: float | None = None
                      ) -> dict[str, Any]:
    channel = str(channel or "").strip().lower()
    sender = str(sender_id or "").strip()
    value = str(code or "").strip()
    if channel not in CHANNEL_NAMES:
        return {"ok": False, "reason": "unknown_channel"}
    if len(value) != 6 or not value.isdigit():
        return {"ok": False, "reason": "format"}
    current = time.time() if now is None else float(now)
    with _STATE_LOCK:
        state = load_bind_state(data_dir)
        secret = str(state.get("secret") or "")
        if not secret:
            return {"ok": False, "reason": "no_code"}
        digest = hash_bind_code(secret, value)
        matched = None
        expired = False
        for row in state.get("codes") or []:
            if row.get("used_at") or str(row.get("hash") or "") != digest:
                continue
            try:
                expires = float(row.get("expires_at") or 0)
            except (TypeError, ValueError):
                continue
            if expires <= current:
                expired = True
                continue
            matched = row
            break
        if matched is None:
            return {"ok": False, "reason": "expired" if expired else "invalid"}
        matched["used_at"] = datetime.fromtimestamp(current).astimezone()\
            .isoformat(timespec="seconds")
        matched["used_by"] = {"channel": channel, "sender_id": sender[:120]}
        rows = state["whitelist"].setdefault(channel, [])
        if sender and sender not in rows:
            rows.append(sender)
        _save_state(data_dir, state)
    return {"ok": True, "channel": channel, "sender_id": sender}


def active_codes(data_dir: str | Path, *,
                 now: float | None = None) -> list[dict[str, Any]]:
    current = time.time() if now is None else float(now)
    result = []
    for row in load_bind_state(data_dir).get("codes") or []:
        if row.get("used_at"):
            continue
        try:
            if float(row.get("expires_at") or 0) < current:
                continue
        except (TypeError, ValueError):
            continue
        result.append({"expires_at": row.get("expires_at"),
                       "created_at": row.get("created_at"),
                       "source": row.get("source")})
    return result
