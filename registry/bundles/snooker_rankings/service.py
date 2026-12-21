# -*- coding: utf-8 -*-
"""斯诺克排名数据服务：只读拉取 Pages 静态 JSON、30 分钟缓存与 stale 回退。

数据流刻意保持单向只读：

* 只由 8766 网关进程执行 :func:`build_payload`（插件路由标记
  ``gateway_only``，8765 只做本机转发）；
* 只请求已部署站点 ``data/{meta,rankings,schedule,one_year,invitationals}.json``，
  绝不访问 snooker.org；
* 全部 5 个文件作为同一快照原子替换到
  ``<工作区>/plugin_data/snooker_rankings/cache/``；
* 缓存未过期（默认 TTL 30 分钟）直接复用；任一文件拉取失败时回退上一次完整
  缓存并标记 ``stale``，无缓存时返回可降级的错误对象，不影响工作台其它功能。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock

PLUGIN_ID = "snooker_rankings"
UPSTREAM_FILES = ("meta", "rankings", "schedule", "one_year", "invitationals")
DEFAULT_TTL_SECONDS = 30 * 60
DEFAULT_TIMEOUT_SECONDS = 8.0
MAX_FILE_BYTES = 4 * 1024 * 1024
ATTRIBUTION = "Data source: snooker.org"
BASE_URL_ENV = "SNOOKER_RANKINGS_BASE_URL"
TTL_ENV = "SNOOKER_RANKINGS_TTL_SECONDS"
TIMEOUT_ENV = "SNOOKER_RANKINGS_TIMEOUT_SECONDS"

__all__ = [
    "ATTRIBUTION",
    "BASE_URL_ENV",
    "DEFAULT_TIMEOUT_SECONDS",
    "DEFAULT_TTL_SECONDS",
    "PLUGIN_ID",
    "TTL_ENV",
    "TIMEOUT_ENV",
    "UPSTREAM_FILES",
    "UpstreamError",
    "UpstreamNotConfigured",
    "UpstreamUnavailable",
    "build_payload",
    "build_summary",
    "cache_dir",
    "configured_base_url",
    "config_path",
    "health_cache",
    "load_snapshot",
    "plugin_data_dir",
    "read_local_config",
    "truthy_query",
]


class UpstreamError(RuntimeError):
    """上游静态 JSON 拉取或校验失败。"""


class UpstreamNotConfigured(UpstreamError):
    """没有配置上游 Pages 地址（环境变量与本地 config.json 均缺失）。"""


class UpstreamUnavailable(RuntimeError):
    """上游不可用且本地没有任何可用缓存。"""


def truthy_query(value: Any) -> bool:
    raw = value
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on")


def _env_number(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = str(os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(minimum, value)


def _normalize_base_url(raw: Any) -> str:
    text = str(raw or "").strip()
    parsed = urllib.parse.urlsplit(text)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise UpstreamError(
            "上游地址配置无效：必须是 http/https URL"
            "（SNOOKER_RANKINGS_BASE_URL 或 plugin_data/snooker_rankings/config.json）。")
    if not text.endswith("/"):
        text += "/"
    return text


def config_path(workspace: Any) -> Path:
    return plugin_data_dir(workspace) / "config.json"


def read_local_config(workspace: Any) -> dict[str, Any]:
    """读取 gitignored 的 <工作区>/plugin_data/snooker_rankings/config.json。"""
    path = config_path(workspace)
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def configured_base_url(base_url: str | None = None,
                        workspace: Any = None) -> str:
    """解析上游 Pages 地址：显式参数 > 环境变量 > 本地 config.json；不内置默认值。"""
    if base_url is not None and str(base_url).strip():
        return _normalize_base_url(base_url)
    env_raw = str(os.environ.get(BASE_URL_ENV) or "").strip()
    if env_raw:
        return _normalize_base_url(env_raw)
    if workspace is not None:
        local_raw = read_local_config(workspace).get("base_url")
        if local_raw is not None and str(local_raw).strip():
            return _normalize_base_url(local_raw)
    raise UpstreamNotConfigured(
        "未配置斯诺克上游地址：请设置环境变量 SNOOKER_RANKINGS_BASE_URL，"
        "或在 plugin_data/snooker_rankings/config.json 中配置 base_url（http/https）。")


def configured_ttl(ttl: float | int | None = None) -> float:
    if ttl is not None:
        try:
            return max(0.0, float(ttl))
        except (TypeError, ValueError):
            pass
    return float(_env_number(TTL_ENV, float(DEFAULT_TTL_SECONDS), minimum=0.0))


def configured_timeout(timeout: float | None = None) -> float:
    if timeout is not None:
        try:
            return max(0.5, float(timeout))
        except (TypeError, ValueError):
            pass
    return max(0.5, _env_number(TIMEOUT_ENV, DEFAULT_TIMEOUT_SECONDS, minimum=0.5))


def plugin_data_dir(workspace: Any) -> Path:
    root = Path(getattr(workspace, "root", workspace)).expanduser().resolve()
    return root / "plugin_data" / PLUGIN_ID


def cache_dir(workspace: Any) -> Path:
    return plugin_data_dir(workspace) / "cache"


def _iso_utc(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    try:
        return datetime.fromtimestamp(float(epoch), timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------- upstream ----
def _default_fetch_json(url: str, timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "FolioForge-SnookerRankings/1.0 (read-only static JSON)",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200) or 200)
            if status != 200:
                raise UpstreamError(f"HTTP {status}")
            raw = response.read(MAX_FILE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise UpstreamError(f"HTTP {exc.code} {exc.reason}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", None) or exc
        raise UpstreamError(f"请求失败：{reason}") from None
    if len(raw) > MAX_FILE_BYTES:
        raise UpstreamError("响应体过大")
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise UpstreamError("响应不是合法 JSON") from None
    if not isinstance(payload, dict):
        raise UpstreamError("JSON 顶层必须是对象")
    return payload


def fetch_all_docs(base_url: str, timeout: float,
                   fetch_fn: Callable[[str, float], dict[str, Any]] | None = None,
                   ) -> dict[str, dict[str, Any]]:
    fetch = fetch_fn or _default_fetch_json
    urls = {
        name: urllib.parse.urljoin(base_url, f"data/{name}.json")
        for name in UPSTREAM_FILES
    }
    docs: dict[str, dict[str, Any]] = {}
    errors: list[str] = []

    def _one(name: str) -> dict[str, Any]:
        payload = fetch(urls[name], timeout)
        if not isinstance(payload, dict):
            raise UpstreamError("JSON 顶层必须是对象")
        return payload

    with ThreadPoolExecutor(max_workers=len(urls)) as pool:
        futures = {pool.submit(_one, name): name for name in urls}
        for future in as_completed(futures):
            name = futures[future]
            try:
                docs[name] = future.result()
            except Exception as exc:  # noqa: BLE001 - 汇总为一次快照失败
                errors.append(f"{name}.json: {exc}")
    if errors:
        errors.sort()
        detail = "；".join(errors[:2])
        if len(errors) > 2:
            detail += f" 等 {len(errors)} 个文件"
        raise UpstreamError(detail)
    return docs


def validate_docs(docs: dict[str, Any]) -> None:
    missing = [name for name in UPSTREAM_FILES if not isinstance(docs.get(name), dict)]
    if missing:
        raise UpstreamError("缺少数据文件：" + "、".join(missing))
    rankings = docs["rankings"]
    players = rankings.get("players")
    if not isinstance(players, list) or not players:
        raise UpstreamError("rankings.json 缺少 players 列表")
    if not isinstance(rankings.get("events", []), list):
        raise UpstreamError("rankings.json 的 events 结构异常")


# ------------------------------------------------------------------ cache ----
def _cache_files(workspace: Any) -> dict[str, Path]:
    root = cache_dir(workspace)
    return {name: root / f"{name}.json" for name in UPSTREAM_FILES}


def _read_cache(workspace: Any) -> dict[str, Any] | None:
    files = _cache_files(workspace)
    if not all(path.is_file() for path in files.values()):
        return None
    docs: dict[str, Any] = {}
    try:
        for name, path in files.items():
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(payload, dict):
                return None
            docs[name] = payload
        state_path = cache_dir(workspace) / "state.json"
        state: dict[str, Any] = {}
        if state_path.is_file():
            raw_state = json.loads(state_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw_state, dict):
                state = raw_state
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return {"docs": docs, "state": state}


def _write_cache(workspace: Any, docs: dict[str, Any],
                 state: dict[str, Any]) -> None:
    files = _cache_files(workspace)
    for name, path in files.items():
        atomic_write_json(path, docs[name])
    atomic_write_json(cache_dir(workspace) / "state.json", state)


def _snapshot_result(docs: dict[str, Any], state: dict[str, Any], base: str,
                     ttl: float, now_ts: float, *, from_cache: bool,
                     stale: bool, stale_reason: str | None,
                     attempted_refresh: bool) -> dict[str, Any]:
    fetched_at = _as_float(state.get("fetched_at_epoch"))
    age = max(0, int(now_ts - fetched_at)) if fetched_at is not None else None
    return {
        "ok": True,
        "docs": docs,
        "source": {
            "provider": "snooker.org via GitHub Pages static JSON",
            "base_url": base,
            "site_url": base.rstrip("/") + "/",
            "fetched_at_epoch": fetched_at,
            "fetched_at_utc": _iso_utc(fetched_at) or state.get("fetched_at_utc"),
            "ttl_seconds": int(ttl),
            "age_seconds": age,
            "from_cache": bool(from_cache),
            "stale": bool(stale),
            "stale_reason": stale_reason,
            "attempted_refresh": bool(attempted_refresh),
            "files": list(UPSTREAM_FILES),
            "last_error": state.get("last_error"),
            "attribution": ATTRIBUTION,
        },
    }


def load_snapshot(workspace: Any, *, force: bool = False, now: float | None = None,
                  base_url: str | None = None, ttl: float | int | None = None,
                  timeout: float | None = None,
                  fetch_fn: Callable[[str, float], dict[str, Any]] | None = None,
                  ) -> dict[str, Any]:
    """Return a complete 5-file snapshot using the TTL cache or upstream refresh.

    Raises :class:`UpstreamUnavailable` when the refresh fails and no complete
    old cache exists.  When an old cache exists the failure is absorbed: the
    old snapshot is returned with ``source.stale = True``.
    """
    now_ts = time.time() if now is None else float(now)
    base = configured_base_url(base_url, workspace)
    ttl_v = configured_ttl(ttl)
    timeout_v = configured_timeout(timeout)
    cache_root = cache_dir(workspace)
    lock_path = cache_root / "refresh.lock"

    with FileLock(str(lock_path), tag="snooker-rankings-cache", timeout=20.0):
        cached = _read_cache(workspace)
        if cached is not None and not force:
            state = dict(cached["state"])
            fetched_at = _as_float(state.get("fetched_at_epoch"))
            same_base = str(state.get("base_url") or "") == base
            fresh = (
                fetched_at is not None
                and same_base
                and now_ts >= fetched_at
                and (now_ts - fetched_at) < ttl_v
            )
            if fresh:
                return _snapshot_result(
                    cached["docs"], state, base, ttl_v, now_ts,
                    from_cache=True, stale=False, stale_reason=None,
                    attempted_refresh=False,
                )
        try:
            docs = fetch_all_docs(base, timeout_v, fetch_fn)
            validate_docs(docs)
        except Exception as exc:  # noqa: BLE001 - 统一转为缓存回退/错误
            reason = str(exc) or type(exc).__name__
            if cached is not None:
                state = dict(cached["state"])
                state["last_attempt_epoch"] = now_ts
                state["last_attempt_utc"] = _iso_utc(now_ts)
                state["last_error"] = reason[:300]
                try:
                    atomic_write_json(cache_root / "state.json", state)
                except OSError:
                    pass
                return _snapshot_result(
                    cached["docs"], state, base, ttl_v, now_ts,
                    from_cache=True, stale=True, stale_reason=reason,
                    attempted_refresh=True,
                )
            raise UpstreamUnavailable(
                f"无法获取斯诺克数据且没有本地缓存：{reason}") from exc
        state = {
            "schema_version": 1,
            "base_url": base,
            "fetched_at_epoch": now_ts,
            "fetched_at_utc": _iso_utc(now_ts),
            "ttl_seconds": int(ttl_v),
            "last_attempt_epoch": now_ts,
            "last_attempt_utc": _iso_utc(now_ts),
            "last_error": None,
            "files": list(UPSTREAM_FILES),
        }
        _write_cache(workspace, docs, state)
        return _snapshot_result(
            docs, state, base, ttl_v, now_ts,
            from_cache=False, stale=False, stale_reason=None,
            attempted_refresh=True,
        )


# ---------------------------------------------------------------- summary ----
def _int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _clean_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _clean_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _player_ref(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    name = value.get("nameZh") or value.get("nameEn")
    if not name:
        return None
    return {
        "id": value.get("id"),
        "name_zh": value.get("nameZh"),
        "name_en": value.get("nameEn") or name,
        "flag": value.get("flag"),
    }


def _summary_players(rankings: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in _clean_list(rankings.get("players")):
        if not isinstance(raw, dict):
            continue
        temp_rank = _int(raw.get("provisionalRank"), 0)
        off_rank = _int(raw.get("officialRank"), temp_rank)
        if off_rank <= 0 and temp_rank <= 0:
            continue
        floor_total = _int(raw.get("floorTotal"), 0)
        floor_rank = _int(raw.get("floorRank"), 0)
        live_total = _int(raw.get("liveTotal"), 0)
        official_total = raw.get("officialTotal")
        official_total = _int(official_total, live_total) if official_total is not None else live_total
        country = str(raw.get("country") or "").strip()
        country_zh = str(raw.get("countryZh") or "").strip()
        # 与 snooker-live-rankings 的「中国军团」口径一致：country == China
        # （中国香港等单独地区不计入，避免与站点筛选不一致）。
        is_china = country.lower() == "china" or (not country and country_zh == "中国")
        out.append({
            "id": raw.get("id"),
            "name_zh": raw.get("nameZh") or "",
            "name_en": raw.get("nameEn") or "",
            "country": country,
            "country_zh": country_zh,
            "is_china": is_china,
            "points_reset": bool(raw.get("pointsReset")),
            "floor_total": floor_total,
            "defending_total": _int(raw.get("defendingTotal"), 0),
            "active_defending": _int(raw.get("activeDefending"), 0),
            "active_locked": _int(raw.get("activeLocked"), 0),
            "official": {
                "rank": off_rank,
                "rank_change": _int(raw.get("officialRankChange"), 0),
                "total": official_total,
                "change": _int(raw.get("officialChange"), 0),
                "floor_rank": floor_rank,
                "floor_rank_delta": (off_rank - floor_rank) if (off_rank and floor_rank) else 0,
                "live_total": live_total,
            },
            "temporary": {
                "rank": temp_rank,
                "rank_change": _int(raw.get("rankChange"), 0),
                "total": live_total,
                "change": _int(raw.get("liveChange"), 0),
                "floor_rank": floor_rank,
                "floor_rank_delta": (temp_rank - floor_rank) if (temp_rank and floor_rank) else 0,
            },
        })
    out.sort(key=lambda item: (item["official"]["rank"] or 9999,
                               item["temporary"]["rank"] or 9999,
                               _int(item.get("id"))))
    return out


def _event_brief(ev: dict[str, Any], *, kind: str = "upcoming") -> dict[str, Any]:
    deducts = _clean_dict(ev.get("deducts"))
    return {
        "kind": kind,
        "slug": ev.get("slug"),
        "name_zh": ev.get("nameZh") or ev.get("nameEn") or ev.get("slug") or "",
        "short_zh": ev.get("shortZh") or "",
        "dates_label": ev.get("datesLabel") or "",
        "start": ev.get("start"),
        "end": ev.get("end"),
        "deducts_label": deducts.get("labelZh") or None,
        "cutoff_date": ev.get("cutoffDate") or ev.get("end"),
        "discontinued": bool(ev.get("discontinued")),
        "renamed": bool(ev.get("renamed")),
        "estimated": bool(ev.get("estimated")),
    }


def _next_deductions(rankings: dict[str, Any], current_event: dict[str, Any] | None,
                     ) -> dict[str, Any]:
    events = [e for e in _clean_list(rankings.get("events")) if isinstance(e, dict)]
    upcoming = [
        e for e in events
        if not e.get("discontinued") and str(e.get("status") or "upcoming") == "upcoming"
    ]
    first_upcoming = upcoming[0] if upcoming else (events[0] if events else None)

    official_next: dict[str, Any] | None = None
    if current_event:
        official_next = {
            "kind": "active",
            "slug": current_event.get("slug"),
            "name_zh": current_event.get("name_zh"),
            "short_zh": current_event.get("short_zh"),
            "dates_label": current_event.get("dates_label"),
            "start": current_event.get("start"),
            "end": current_event.get("end"),
            "deducts_label": current_event.get("deducted_label"),
            "cutoff_date": current_event.get("start"),
            "discontinued": False,
            "renamed": False,
            "estimated": False,
            "note": "下一站开打后结算（正式榜尚未扣两年前同站分）",
        }
    temp_next: dict[str, Any] | None = None
    if first_upcoming is not None:
        temp_next = _event_brief(first_upcoming, kind="upcoming")
        temp_next["note"] = "后续待扣节点（按赛季末底盘口径）"
    if official_next is None:
        official_next = dict(temp_next) if temp_next else None
        if official_next:
            official_next["note"] = "下一待扣节点"
    if temp_next is None:
        temp_next = dict(official_next) if official_next else None
    return {"official": official_next, "temporary": temp_next}


def _special_events(rankings: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    sources = [
        ("current", _clean_list(rankings.get("events"))),
        ("next_season", _clean_list(_clean_dict(rankings.get("nextSeason")).get("events"))),
    ]
    for scope, events in sources:
        for ev in events:
            if not isinstance(ev, dict):
                continue
            badge = str(ev.get("badgeZh") or "")
            disc = bool(ev.get("discontinued"))
            renamed = bool(ev.get("renamed"))
            if not (disc or renamed or "停办" in badge or "更名" in badge):
                continue
            kind = "discontinued" if disc else ("renamed" if renamed else "other")
            name = ev.get("nameZh") or ev.get("nameEn") or ev.get("slug") or ""
            succ = _clean_dict(ev.get("successor"))
            renamed_from = _clean_dict(ev.get("renamedFrom"))
            key = (kind, str(name))
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "kind": kind,
                "scope": scope,
                "name_zh": name,
                "successor_zh": succ.get("nameZh") or succ.get("nameEn"),
                "renamed_from_zh": renamed_from.get("nameZh") or renamed_from.get("nameEn"),
                "badge_zh": badge or ("停办 · 纯扣无补" if disc else "更名续办"),
                "note_zh": ev.get("noteZh") or "",
                "cutoff_date": ev.get("cutoffDate") or ev.get("end"),
                "estimated": bool(ev.get("estimated")),
            })
    return out


def _invitational_event(ev: Any) -> dict[str, Any] | None:
    if not isinstance(ev, dict):
        return None
    rounds: list[dict[str, Any]] = []
    for rnd in _clean_list(ev.get("rounds")):
        if not isinstance(rnd, dict):
            continue
        matches = _clean_list(rnd.get("matches"))
        rounds.append({
            "name": rnd.get("name") or "",
            "name_zh": rnd.get("nameZh") or rnd.get("name") or "",
            "best_of": rnd.get("bestOf"),
            "matches": len(matches),
            "tbd": sum(1 for m in matches if isinstance(m, dict) and m.get("tbd")),
        })
    return {
        "key": ev.get("key"),
        "name_zh": ev.get("nameZh") or "",
        "name_en": ev.get("nameEn") or "",
        "status": ev.get("status") or "upcoming",
        "dates_label": ev.get("datesLabel") or "",
        "venue": ev.get("venue") or "",
        "city": ev.get("city") or "",
        "winner": _player_ref(ev.get("winner")),
        "runner_up": _player_ref(ev.get("runnerUp")),
        "score": ev.get("score"),
        "prize_pool": ev.get("prizePool"),
        "prize_winner": ev.get("prizeWinner"),
        "format_zh": ev.get("formatZh") or "",
        "defending_champion": _player_ref(ev.get("defendingChampion"))
        if isinstance(ev.get("defendingChampion"), dict) else None,
        "rounds": rounds,
        "page_generated_at": ev.get("pageGeneratedAt"),
    }


def _invitationals_summary(inv_doc: dict[str, Any], season_label: str,
                           base_url: str) -> dict[str, Any]:
    disclaimer = str(inv_doc.get("disclaimerZh") or
                     "邀请赛 / 三大赛专区：不计入世界排名积分 · 不参与扣分（仅作荣誉与赛程展示）。")
    link_url = (base_url.rstrip("/") + "/#invitational") if base_url else ""
    error_zh = inv_doc.get("errorZh")
    if error_zh:
        return {
            "ok": False,
            "error_zh": str(error_zh),
            "disclaimer_zh": disclaimer,
            "link_url": link_url,
        }
    tc = _clean_dict(inv_doc.get("tripleCrown"))
    events = {
        str(ev.get("key")): ev
        for ev in _clean_list(tc.get("events"))
        if isinstance(ev, dict) and ev.get("key")
    }
    masters = _invitational_event(events.get("masters"))
    uk = _invitational_event(events.get("uk"))
    world = _invitational_event(events.get("world"))
    players = [p for p in _clean_list(tc.get("players")) if isinstance(p, dict)]
    missing_labels = {"uk": "英锦赛", "masters": "大师赛", "world": "世锦赛"}
    one_away = []
    grand_count = 0
    for p in players:
        if p.get("status") == "grand_slam":
            grand_count += 1
        elif p.get("status") == "one_away":
            one_away.append({
                "name_zh": p.get("nameZh") or p.get("nameEn") or "",
                "name_en": p.get("nameEn") or "",
                "missing": [missing_labels.get(k, k) for k in _clean_list(p.get("missing"))],
            })
    history = []
    for g in _clean_list(tc.get("grandSlam"))[:8]:
        if not isinstance(g, dict):
            continue
        history.append({
            "name_zh": g.get("nameZh") or g.get("nameEn") or "",
            "total": _int(g.get("total"), 0),
            "uk": _int(g.get("uk"), 0),
            "masters": _int(g.get("masters"), 0),
            "world": _int(g.get("world"), 0),
        })
    return {
        "ok": True,
        "error_zh": None,
        "disclaimer_zh": disclaimer,
        "season_label": tc.get("seasonLabel") or season_label,
        "built_at_utc": inv_doc.get("builtAtUtc"),
        "link_url": link_url,
        "uk": uk,
        "masters": masters,
        "world": world,
        "grand_slam": {
            "field_count": len(players),
            "grand_slam_count": grand_count,
            "one_away": one_away,
            "history": history,
        },
    }


def build_summary(docs: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    """Turn the 5 raw upstream JSON documents into the plugin UI payload."""
    meta = _clean_dict(docs.get("meta"))
    rankings = _clean_dict(docs.get("rankings"))
    inv_doc = _clean_dict(docs.get("invitationals"))
    snapshot = _clean_dict(rankings.get("snapshot"))
    season = _clean_dict(rankings.get("season")) or _clean_dict(meta.get("season"))
    season_label = str(season.get("label") or "")
    recon = _clean_dict(meta.get("reconciliation")) or _clean_dict(rankings.get("reconciliation"))
    groups_raw = _clean_dict(recon.get("groups"))

    def _group(name: str) -> dict[str, Any]:
        item = _clean_dict(groups_raw.get(name))
        return {
            "ok": _int(item.get("ok"), 0),
            "checked": _int(item.get("checked"), 0),
            "mismatch_count": _int(item.get("mismatchCount"), 0),
            "max_abs_diff": _int(item.get("maxAbsDiff"), 0),
        }

    groups = {name: _group(name) for name in ("top20", "top64", "all")}
    checks = [c for c in _clean_list(recon.get("checks")) if isinstance(c, dict)]
    official_check = next(
        (c for c in checks if c.get("name") == "official_window_identity"), None)
    recon_ok = bool(recon.get("ok"))
    mismatch_count = _int(recon.get("mismatchCount"), 0)
    max_abs_diff = _int(groups["all"].get("max_abs_diff"), 0)
    recon_parts: list[str] = []
    for key, label in (("top20", "Top 20"), ("top64", "Top 64"), ("all", "全部")):
        g = groups[key]
        if g["checked"]:
            recon_parts.append(f"{label} {g['ok']}/{g['checked']}")
    if groups["all"]["checked"]:
        recon_parts.append(f"最大偏差 £{max_abs_diff:,}")

    ce_raw = rankings.get("currentEvent")
    current_event: dict[str, Any] | None = None
    if isinstance(ce_raw, dict) and (ce_raw.get("nameZh") or ce_raw.get("nameEn")):
        deducted = _clean_dict(ce_raw.get("deductedFrom"))
        current_event = {
            "slug": ce_raw.get("slug"),
            "name_zh": ce_raw.get("nameZh") or ce_raw.get("nameEn") or "",
            "short_zh": ce_raw.get("shortZh") or "",
            "dates_label": ce_raw.get("datesLabel") or "",
            "start": ce_raw.get("start"),
            "end": ce_raw.get("end"),
            "in_progress": bool(ce_raw.get("inProgress")),
            "round_zh": ce_raw.get("roundZh"),
            "status_note": ce_raw.get("statusNote") or "",
            "deducted_label": deducted.get("labelZh") or None,
        }
    auto_mode = "temporary" if (current_event and current_event["in_progress"]) else "official"
    if current_event:
        if current_event["in_progress"]:
            mode_hint = (f"{current_event['name_zh']}进行中：自动切到下站临时（T35）"
                         f"—— 已按本站结算口径预扣/计入")
        else:
            mode_hint = (f"无排名赛进行中：默认当前正式（T31）；下一站 "
                         f"{current_event['name_zh']} 尚未开打")
    else:
        mode_hint = "无进行中排名赛：默认当前正式（T31）"

    official_note = rankings.get("officialNote") or meta.get("officialNote") or ""
    official_updated_at = (rankings.get("officialUpdatedAt")
                           or meta.get("officialUpdatedAt")
                           or snapshot.get("officialUpdatedAt"))

    players = _summary_players(rankings)
    modes = {
        "official": {
            "key": "official", "label": "当前正式", "template": "T31",
            "note": official_note or "官方世界排名",
            "updated_at": official_updated_at,
            "description": "官网当前正式榜单：下一站尚未开打时不提前扣两年前同站分，也不加本站保底。",
        },
        "temporary": {
            "key": "temporary", "label": "下站临时", "template": "T35",
            "note": "已按下一站结算口径预计算",
            "updated_at": snapshot.get("generatedAtUtc"),
            "description": "官网临时榜单：已预扣下一站两年前同站分，并计入本站所得/资格赛保底。",
        },
    }

    return {
        "ok": True,
        "error": None,
        "source": {
            **source,
            "attribution": ATTRIBUTION,
        },
        "season": {"code": _int(season.get("code"), 0), "label": season_label},
        "snapshot": {
            "generated_at_utc": snapshot.get("generatedAtUtc"),
            "generated_at_beijing": snapshot.get("generatedAtBeijing"),
        },
        "official_note": official_note,
        "official_updated_at": official_updated_at,
        "reconciliation": {
            "ok": recon_ok,
            "status_label": "£0 对账通过" if recon_ok else "对账存在差异",
            "groups": groups,
            "mismatch_count": mismatch_count,
            "max_abs_diff": max_abs_diff,
            "official_window_ok": (bool(official_check.get("ok"))
                                   if official_check is not None else None),
            "summary": " · ".join(recon_parts),
        },
        "current_event": current_event,
        "auto_mode": auto_mode,
        "mode_hint": mode_hint,
        "modes": modes,
        "players": players,
        "next_deduction": _next_deductions(rankings, current_event),
        "special_events": _special_events(rankings),
        "invitationals": _invitationals_summary(inv_doc, season_label,
                                                str(source.get("base_url") or "")),
    }


def build_payload(workspace: Any, *, force: bool = False, now: float | None = None,
                  base_url: str | None = None, ttl: float | int | None = None,
                  timeout: float | None = None,
                  fetch_fn: Callable[[str, float], dict[str, Any]] | None = None,
                  ) -> dict[str, Any]:
    """Gateway entry: cached/refreshed snapshot -> summary payload (never raises)."""
    try:
        snapshot = load_snapshot(
            workspace, force=force, now=now, base_url=base_url, ttl=ttl,
            timeout=timeout, fetch_fn=fetch_fn,
        )
    except UpstreamNotConfigured as exc:
        return {
            "ok": False,
            "error": {"code": "upstream_not_configured", "message": str(exc)},
            "source": {
                "base_url": "", "site_url": "", "configured": False,
                "stale": False, "from_cache": False,
                "attribution": ATTRIBUTION,
            },
        }
    except UpstreamError as exc:
        return {
            "ok": False,
            "error": {"code": "upstream_invalid", "message": str(exc)},
            "source": {
                "base_url": "", "site_url": "", "configured": False,
                "stale": False, "from_cache": False,
                "attribution": ATTRIBUTION,
            },
        }
    except Exception as exc:  # noqa: BLE001 - 上游/配置异常转为可展示错误
        return {
            "ok": False,
            "error": {"code": "upstream_unavailable", "message": str(exc)},
            "source": {
                "base_url": "",
                "stale": False,
                "from_cache": False,
                "attribution": ATTRIBUTION,
            },
        }
    return build_summary(snapshot["docs"], snapshot["source"])


# ----------------------------------------------------------------- health ----
def health_cache(workspace: Any, *, now: float | None = None) -> dict[str, Any]:
    """Health probe: reads local cache/config metadata only, never touches the network."""
    now_ts = time.time() if now is None else float(now)
    cached = _read_cache(workspace)
    if cached is None:
        try:
            configured_base_url(None, workspace)
        except UpstreamNotConfigured:
            return {
                "status": "degraded",
                "summary": ("斯诺克排名尚未配置上游地址（SNOOKER_RANKINGS_BASE_URL "
                            "或 plugin_data/snooker_rankings/config.json）。"),
                "metrics": {"cached": False, "configured": False, "files": 0},
            }
        except UpstreamError as exc:
            return {
                "status": "degraded",
                "summary": f"斯诺克排名上游配置无效：{exc}",
                "metrics": {"cached": False, "configured": False,
                            "config_invalid": True, "files": 0},
            }
        return {
            "status": "degraded",
            "summary": "斯诺克排名尚无本地缓存；打开「斯诺克」页后由 8766 网关按需拉取。",
            "metrics": {"cached": False, "configured": True, "files": 0},
        }
    state = cached["state"]
    fetched_at = _as_float(state.get("fetched_at_epoch"))
    ttl = configured_ttl(state.get("ttl_seconds"))
    age = max(0, int(now_ts - fetched_at)) if fetched_at is not None else None
    stale = bool(age is None or age >= ttl)
    if stale:
        return {
            "status": "stale",
            "summary": (f"斯诺克排名缓存已过期（{age if age is not None else '?'}s ≥ "
                        f"{int(ttl)}s）" + (f"；最近一次上游错误：{state.get('last_error')}"
                                           if state.get("last_error") else "")),
            "metrics": {"cached": True, "age_seconds": age,
                        "ttl_seconds": int(ttl), "stale": True,
                        "files": len(UPSTREAM_FILES)},
        }
    return {
        "status": "healthy",
        "summary": f"斯诺克排名缓存可用（{age}s / {int(ttl)}s TTL，5 个只读 JSON）。",
        "metrics": {"cached": True, "age_seconds": age,
                    "ttl_seconds": int(ttl), "stale": False,
                    "files": len(UPSTREAM_FILES)},
    }
