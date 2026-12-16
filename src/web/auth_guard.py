# -*- coding: utf-8 -*-
"""Web 访问密钥防爆破与轮换宽限（device_bridge 安全底座）。

* 鉴权失败限流：同一来源在 15 分钟内连续校验失败达到 5 次即锁定 15 分钟，
  锁定期间返回 HTTP 429（附带 Retry-After）；成功校验会清零连续失败计数。
* 本机回环豁免：直连回环地址（不带转发头）不计数、不锁定，避免本机调试误锁；
  经本机反向代理 / 隧道转发而来的请求按转发头中的真实来源 IP 计数。
* Token 轮换：生成新 ``state/web_token.txt`` 时把旧 Token 的 SHA-256 哈希与
  可配置宽限截止时间写入 ``state/web_token_rotation.json``；宽限期内旧 Token
  仍可通过鉴权，到期后自动失效，不保存旧 Token 明文。
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..common.atomic import atomic_write_json, atomic_write_text

AUTH_FAIL_LIMIT = 5
AUTH_FAIL_WINDOW_SEC = 15 * 60
AUTH_LOCK_SEC = 15 * 60
TOKEN_GRACE_DEFAULT_SEC = 0
TOKEN_GRACE_MAX_SEC = 3600
TOKEN_GRACE_ENV = "WORKBENCH_TOKEN_ROTATION_GRACE_SEC"
TOKEN_ROTATION_FILE = Path("state") / "web_token_rotation.json"
TOKEN_FILE = Path("state") / "web_token.txt"
_TOKEN_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def _iso(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).astimezone().isoformat(
            timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat(
            timespec="seconds")


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def normalize_grace_seconds(value: Any, *,
                            default: int | None = None) -> int:
    """把轮换宽限秒数规范到 0..TOKEN_GRACE_MAX_SEC；非法值抛出 ValueError。"""
    if value is None:
        if default is not None:
            candidate = default
        else:
            raw = os.environ.get(TOKEN_GRACE_ENV, "").strip()
            if not raw:
                return TOKEN_GRACE_DEFAULT_SEC
            try:
                return normalize_grace_seconds(raw)
            except ValueError:
                return TOKEN_GRACE_DEFAULT_SEC
    else:
        candidate = value
    if isinstance(candidate, bool):
        raise ValueError("grace_seconds 必须为整数秒")
    try:
        if isinstance(candidate, float):
            if not candidate.is_integer():
                raise ValueError
            seconds = int(candidate)
        elif isinstance(candidate, int):
            seconds = candidate
        else:
            text = str(candidate).strip()
            if not re.fullmatch(r"[+-]?\d+", text):
                raise ValueError
            seconds = int(text, 10)
    except (TypeError, ValueError):
        raise ValueError(
            "grace_seconds 必须为 0–%d 的整数秒" % TOKEN_GRACE_MAX_SEC
        ) from None
    if seconds < 0 or seconds > TOKEN_GRACE_MAX_SEC:
        raise ValueError(
            "grace_seconds 必须为 0–%d 的整数秒" % TOKEN_GRACE_MAX_SEC)
    return seconds


def default_token_grace_seconds() -> int:
    try:
        return normalize_grace_seconds(None)
    except ValueError:
        return TOKEN_GRACE_DEFAULT_SEC


def token_file(root: str | Path) -> Path:
    return Path(root) / TOKEN_FILE


def rotation_file(root: str | Path) -> Path:
    return Path(root) / TOKEN_ROTATION_FILE


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def load_rotation_state(root: str | Path) -> dict[str, Any]:
    """读取轮换状态（仅含旧 Token 哈希，不保存旧 Token 明文）。"""
    payload = _read_json(rotation_file(root), {})
    if not isinstance(payload, dict):
        payload = {}
    previous_hash = str(payload.get("previous_token_sha256") or "").strip()
    if not _TOKEN_HASH_RE.match(previous_hash.lower()):
        previous_hash = ""
    grace_seconds = max(0, int(_as_float(payload.get("grace_seconds"), 0)))
    rotated_ts = _as_float(payload.get("rotated_at_ts"), 0.0)
    grace_until_ts = _as_float(payload.get("grace_until_ts"), 0.0)
    if grace_until_ts <= 0 and rotated_ts > 0:
        grace_until_ts = rotated_ts + grace_seconds
    rotated_at = str(payload.get("rotated_at") or "").strip()
    if not rotated_at and rotated_ts > 0:
        rotated_at = _iso(rotated_ts)
    grace_until_at = str(payload.get("grace_until") or "").strip()
    if not grace_until_at and grace_until_ts > 0:
        grace_until_at = _iso(grace_until_ts)
    return {
        "previous_token_sha256": previous_hash.lower(),
        "grace_seconds": grace_seconds,
        "rotated_at_ts": rotated_ts,
        "rotated_at": rotated_at,
        "grace_until_ts": grace_until_ts,
        "grace_until_at": grace_until_at,
    }


def public_rotation_status(root: str | Path, *,
                           now: float | None = None) -> dict[str, Any]:
    """面向设置面板 / API 的脱敏轮换状态。"""
    state = load_rotation_state(root)
    moment = time.time() if now is None else float(now)
    has_previous = bool(state["previous_token_sha256"])
    grace_until_ts = state["grace_until_ts"]
    active = bool(has_previous and grace_until_ts > moment)
    remaining = max(0, int(math.ceil(grace_until_ts - moment))) if active \
        else 0
    expires_at = state["grace_until_at"] if (has_previous and grace_until_ts
                                             > 0) else state["rotated_at"]
    return {
        "active": active,
        "grace_seconds": state["grace_seconds"],
        "remaining_sec": remaining,
        "rotated_at": state["rotated_at"],
        "rotated_at_ts": state["rotated_at_ts"],
        "grace_until_ts": grace_until_ts if active else 0,
        "grace_until_at": state["grace_until_at"] if active else "",
        "previous_token_expires_at": expires_at,
    }


def is_previous_token_valid(state: dict[str, Any], supplied: str, *,
                            now: float | None = None) -> bool:
    if not supplied or not isinstance(state, dict):
        return False
    previous_hash = str(state.get("previous_token_sha256") or "")
    grace_until_ts = _as_float(state.get("grace_until_ts"), 0.0)
    moment = time.time() if now is None else float(now)
    if not _TOKEN_HASH_RE.match(previous_hash) or grace_until_ts <= moment:
        return False
    digest = hashlib.sha256(supplied.encode("utf-8")).hexdigest()
    return secrets.compare_digest(digest, previous_hash)


def rotate_access_token(root: str | Path, *,
                        grace_seconds: Any = None,
                        now: float | None = None) -> dict[str, Any]:
    """生成新访问 Token 并记录旧 Token 的宽限窗口（默认立即失效）。"""
    base = Path(root)
    grace = normalize_grace_seconds(grace_seconds)
    moment = time.time() if now is None else float(now)
    old_token = ""
    try:
        old_token = token_file(base).read_text(encoding="utf-8").strip()
    except OSError:
        old_token = ""
    new_token = secrets.token_urlsafe(24)
    previous_hash = ""
    if old_token and grace > 0:
        previous_hash = hashlib.sha256(
            old_token.encode("utf-8")).hexdigest()
    grace_until_ts = moment + grace if previous_hash else moment
    meta = {
        "schema_version": "1.0",
        "rotated_at": _iso(moment),
        "rotated_at_ts": moment,
        "grace_seconds": int(grace),
        "grace_until": _iso(grace_until_ts) if previous_hash else "",
        "grace_until_ts": grace_until_ts if previous_hash else 0,
        "previous_token_sha256": previous_hash,
    }
    # 先落盘轮换元数据，再原子替换新 Token 文件；任一步失败都不会留下明文旧 Token。
    atomic_write_json(rotation_file(base), meta)
    atomic_write_text(token_file(base), new_token + "\n")
    status = public_rotation_status(base, now=moment)
    return {
        "token": new_token,
        "grace_seconds": int(grace),
        "grace_active": bool(status["active"]),
        "grace_until_ts": status["grace_until_ts"],
        "grace_until_at": status["grace_until_at"],
        "rotated_at": status["rotated_at"],
        "previous_token_expires_at": status["previous_token_expires_at"],
        "previous_token_hash_stored": bool(previous_hash),
    }


# ------------------------------------------------------------ 失败限流 ----
class AuthRateLimiter:
    """按来源统计连续鉴权失败；窗口内达到阈值后锁定固定时长。"""

    def __init__(self, *, max_failures: int = AUTH_FAIL_LIMIT,
                 window_sec: float = AUTH_FAIL_WINDOW_SEC,
                 lock_sec: float = AUTH_LOCK_SEC,
                 now: Callable[[], float] | None = None) -> None:
        self.max_failures = max(1, int(max_failures))
        self.window_sec = max(1.0, float(window_sec))
        self.lock_sec = max(1.0, float(lock_sec))
        self.now = now or time.time
        self._lock = threading.Lock()
        self._entries: dict[str, dict[str, Any]] = {}

    def _prune(self, moment: float) -> None:
        if len(self._entries) < 256:
            return
        cutoff = moment - self.window_sec
        stale = []
        for key, entry in self._entries.items():
            locked_until = float(entry.get("locked_until") or 0.0)
            failures = entry.get("failures") or []
            if locked_until <= moment and (not failures or
                                           failures[-1] <= cutoff):
                stale.append(key)
        for key in stale:
            self._entries.pop(key, None)

    def retry_after(self, key: str) -> int:
        """锁定中返回剩余秒数（至少 1），未锁定返回 0。"""
        now = float(self.now())
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return 0
            locked_until = float(entry.get("locked_until") or 0.0)
            if locked_until > now:
                return max(1, int(math.ceil(locked_until - now)))
            if locked_until > 0:
                self._entries.pop(key, None)
                return 0
            cutoff = now - self.window_sec
            failures = deque(t for t in (entry.get("failures") or [])
                             if t > cutoff)
            if failures:
                entry["failures"] = failures
            else:
                self._entries.pop(key, None)
            return 0

    def record_failure(self, key: str) -> int:
        """记录一次失败；达到阈值触发锁定时返回 Retry-After 秒数，否则 0。"""
        now = float(self.now())
        with self._lock:
            self._prune(now)
            entry = self._entries.get(key)
            if entry is None:
                entry = {"failures": deque(), "locked_until": 0.0}
                self._entries[key] = entry
            locked_until = float(entry.get("locked_until") or 0.0)
            if locked_until > now:
                return max(1, int(math.ceil(locked_until - now)))
            if locked_until > 0:
                entry = {"failures": deque(), "locked_until": 0.0}
                self._entries[key] = entry
            cutoff = now - self.window_sec
            failures = deque(t for t in (entry.get("failures") or [])
                             if t > cutoff)
            failures.append(now)
            if len(failures) >= self.max_failures:
                entry["failures"] = deque()
                entry["locked_until"] = now + self.lock_sec
                return max(1, int(math.ceil(self.lock_sec)))
            entry["failures"] = failures
            return 0

    def record_success(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._entries.clear()
            else:
                self._entries.pop(key, None)


# ------------------------------------------------------------ 来源解析 ----
def normalize_ip(value: Any) -> str:
    text = str(value or "").strip().strip('"')
    if text.lower().startswith("for="):
        text = text[4:].strip().strip('"')
    if text.startswith("["):
        end = text.find("]")
        if end > 0:
            text = text[1:end]
    elif text.count(":") == 1 and "." in text:
        host, _, port = text.rpartition(":")
        if port.isdigit():
            text = host
    text = text.split("%", 1)[0].strip()
    if not text:
        return ""
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return ""
    if parsed.version == 6 and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return str(parsed)


def is_loopback_ip(value: Any) -> bool:
    normalized = normalize_ip(value)
    if not normalized:
        return False
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _first_forwarded(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    first = text.split(",", 1)[0].strip()
    if first.lower().startswith("for="):
        first = first[4:].strip().strip('"')
    return first


def resolve_auth_source(peer_ip: str,
                        headers: Any) -> tuple[str, bool]:
    """返回 (限流来源键, 是否豁免)。

    直连回环（无任何转发来源头）豁免；回环对端若携带 Cloudflare / 反向代理
    转发头，则按转发头中的真实客户端地址计数，防止公网隧道流量全部归并到
    本机回环而绕过防爆破。
    """
    peer = normalize_ip(peer_ip) or str(peer_ip or "unknown").strip() \
        or "unknown"
    table: dict[str, str] = {}
    if headers is not None:
        try:
            items = headers.items()
        except AttributeError:
            items = []
        for key, value in items:
            if value is not None:
                table[str(key).strip().lower()] = str(value).strip()
    raw_source = ""
    for name in ("cf-connecting-ip", "true-client-ip", "x-forwarded-for",
                 "x-real-ip", "forwarded"):
        raw_source = table.get(name, "")
        if raw_source:
            break
    proxy_marked = any(table.get(name) for name in (
        "forwarded", "x-forwarded-for", "x-real-ip", "x-forwarded-host",
        "x-forwarded-proto", "cf-connecting-ip", "cf-ray", "cf-visitor",
        "true-client-ip", "x-original-forwarded-for"))
    if is_loopback_ip(peer):
        if not proxy_marked:
            return peer, True
        candidate = _first_forwarded(raw_source) if raw_source else ""
        parsed = normalize_ip(candidate)
        if parsed:
            return parsed, False
        # 无法解析时按代理 + 设备指纹（UA + 代理头摘要）聚合，避免退化为全局豁免。
        marker_text = "|".join("%s=%s" % (name, table.get(name, ""))
                               for name in sorted(table) if name in {
                                   "forwarded", "x-forwarded-for",
                                   "x-real-ip", "x-forwarded-host",
                                   "x-forwarded-proto", "cf-connecting-ip",
                                   "cf-ray", "cf-visitor", "true-client-ip",
                                   "x-original-forwarded-for"})
        fingerprint = "%s|%s|%s" % (table.get("user-agent", ""),
                                    candidate, marker_text)
        digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:24]
        return "proxy:" + digest, False
    return peer, False
