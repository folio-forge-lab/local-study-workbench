# -*- coding: utf-8 -*-
"""snooker_rankings 插件：网关只读拉取、TTL 缓存 / stale 回退、摘要与前端资产。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

from _demo_support import REGISTRY_BUNDLES  # noqa: E402
from src.common.workspace import Workspace  # noqa: E402
from src.gateway import create_server as create_gateway  # noqa: E402
from src.plugins import PluginRegistry  # noqa: E402
from src.web.server import create_web_server  # noqa: E402
from plugins.snooker_rankings import service  # noqa: E402

LOOPBACK = ".".join(("127", "0", "0", "1"))
DEFAULT_BASE = "https://example.invalid/snooker-live-rankings/"
NOW = 1_800_000_000.0


def _player(pid, rank, name_zh, name_en, *, country="England",
            country_zh="英格兰", temp_rank=None, off_total=None,
            off_change=0, off_rchange=0, live_total=None, live_change=0,
            rank_change=0, defending=0, active_def=0, active_locked=0,
            floor=None, floor_rank=None, floor_delta=0):
    return {
        "id": pid, "nameZh": name_zh, "nameEn": name_en,
        "country": country, "countryZh": country_zh,
        "officialRank": rank, "officialRankChange": off_rchange,
        "officialTotal": off_total if off_total is not None else live_total,
        "officialChange": off_change,
        "provisionalRank": temp_rank if temp_rank is not None else rank,
        "rankChange": rank_change,
        "liveTotal": live_total if live_total is not None else off_total,
        "liveChange": live_change,
        "defendingTotal": defending, "activeDefending": active_def,
        "activeLocked": active_locked,
        "floorTotal": floor if floor is not None else (live_total or 0) - defending,
        "floorRank": floor_rank if floor_rank is not None else rank,
        "floorRankDelta": floor_delta,
        "pointsReset": False,
    }


def fixture_docs(*, in_progress: bool = False, invitationals_error: str | None = None):
    players = [
        _player(2469, 1, "吴宜泽", "Wu Yize", country="China", country_zh="中国",
                off_total=1395900, off_change=55000, live_total=1382700,
                live_change=55000, defending=84400, active_def=13200,
                floor=1298300, floor_rank=1),
        _player(946, 2, "赵心童", "Zhao Xintong", country="China", country_zh="中国",
                off_total=1305300, off_change=9000, live_total=1305300,
                defending=500000, floor=805300, floor_rank=5, floor_delta=-3),
        _player(12, 3, "贾德·特鲁姆普", "Judd Trump", off_total=1122550,
                off_change=0, off_rchange=1, live_total=1113550,
                defending=253000, active_def=9000, floor=869550,
                floor_rank=2, floor_delta=1),
        _player(154, 4, "尼尔·罗伯逊", "Neil Robertson", country="Australia",
                country_zh="澳大利亚", off_total=1098350, off_change=3600,
                live_total=1085150, defending=263600, active_def=11200,
                floor=834750, floor_rank=4),
        _player(39, 8, "凯伦·威尔逊", "Kyren Wilson", temp_rank=9,
                off_total=846350, off_change=7800, live_total=746350,
                defending=209400, active_def=100000, floor=536950,
                floor_rank=10, floor_delta=-2),
        _player(202, 9, "马克·艾伦", "Mark Allen", country="Northern Ireland",
                country_zh="北爱尔兰", temp_rank=8, off_total=835000,
                rank_change=1, live_total=835000, defending=120000,
                floor=715000, floor_rank=9),
        _player(224, 23, "丁俊晖", "Ding Junhui", country="China", country_zh="中国",
                off_total=321600, off_change=-9000, live_total=327000,
                defending=109000, active_locked=5400, floor=218000,
                floor_rank=27, floor_delta=-4),
        _player(9001, 31, "中国小将", "CN Rookie", country="China", country_zh="中国",
                off_total=200000, live_total=200000, defending=20000,
                floor=180000, floor_rank=30, floor_delta=1),
        _player(9002, 37, "中国新星", "CN Star", country="China", country_zh="中国",
                off_total=150000, live_total=150000, floor=150000, floor_rank=37),
    ]
    rankings = {
        "schemaVersion": 1,
        "season": {"code": 2026, "label": "2026/27"},
        "officialUpdatedAt": "2026-12-20T21:10:00Z",
        "officialNote": "Updated after the Example Open",
        "snapshot": {
            "generatedAtUtc": "2026-12-20T21:32:00Z",
            "generatedAtBeijing": "2026-12-21 05:32",
            "officialListUpdatedAfter": {
                "eventId": 1, "nameEn": "Example Open", "nameZh": "示例公开赛",
                "generatedAtUtc": "2026-12-20T21:10:00Z",
            },
        },
        "currentEvent": {
            "id": 1838, "slug": "german-masters", "nameZh": "德国大师赛",
            "nameEn": "German Masters", "shortZh": "德国赛",
            "datesLabel": "2027-01-25 ~ 01-31", "start": "2027-01-25",
            "end": "2027-01-31", "inProgress": in_progress,
            "statusNote": "snapshot note",
            "deductedFrom": {"eventId": 1838, "labelZh": "2025 德国大师赛"},
        },
        "events": [
            {"id": 1840, "slug": "welsh-open", "nameZh": "威尔士公开赛",
             "shortZh": "威尔士赛", "datesLabel": "2027-02-08 ~ 02-14",
             "start": "2027-02-08", "end": "2027-02-14", "status": "upcoming",
             "discontinued": False, "renamed": False, "estimated": False,
             "deducts": {"labelZh": "2025 威尔士公开赛"}},
        ],
        "nextSeason": {
            "season": {"code": 2027, "label": "2027/28"},
            "events": [
                {"slug": "saudi-arabia-masters", "nameZh": "沙特大师赛",
                 "discontinued": True, "renamed": False, "estimated": True,
                 "cutoffDate": "2027-08-16", "badgeZh": "停办 · 纯扣无补",
                 "noteZh": "已停办，同档期由中国公开赛替代（冠军奖金更低）"},
                {"slug": "xian-grand-prix", "nameZh": "西安大奖赛",
                 "discontinued": False, "renamed": True, "estimated": True,
                 "cutoffDate": "2027-09-28", "badgeZh": "更名续办（深圳公开赛）",
                 "successor": {"slug": "shenzhen-open", "nameZh": "深圳公开赛"},
                 "noteZh": "西安大奖赛迁址更名为深圳公开赛"},
            ],
        },
        "players": players,
    }
    meta = {
        "schemaVersion": 1,
        "season": {"code": 2026, "label": "2026/27"},
        "updatedAtUtc": "2026-12-21T04:20:02Z",
        "officialUpdatedAt": "2026-12-20T21:10:00Z",
        "officialNote": "Updated after the Example Open",
        "reconciliation": {
            "ok": True, "tolerance": 0,
            "groups": {
                "top20": {"ok": 5, "checked": 5, "mismatchCount": 0, "maxAbsDiff": 0},
                "top64": {"ok": 8, "checked": 8, "mismatchCount": 0, "maxAbsDiff": 0},
                "all": {"ok": 9, "checked": 9, "mismatchCount": 0, "maxAbsDiff": 0},
            },
            "mismatchCount": 0, "pointsResetPlayers": [],
            "overridesApplied": [],
            "checks": [{"name": "official_window_identity", "ok": True,
                        "detail": "officialTotal - activeDefending + activeLocked == liveTotal"},
                       {"name": "live_cutoff_identity", "ok": True}],
        },
        "stats": {"players": 9, "invitationalPages": 11},
    }
    invitationals = {
        "schemaVersion": 1,
        "season": {"code": 2026, "label": "2026/27"},
        "builtAtUtc": "2026-12-21T04:20:02Z",
        "attribution": "Data source: snooker.org",
        "disclaimerZh": "邀请赛 / 三大赛专区：不计入世界排名积分 · 不参与扣分（仅作荣誉与赛程展示）。",
        "errorZh": invitationals_error,
        "tripleCrown": {
            "seasonLabel": "2026/27",
            "noteZh": "三大赛仅作荣誉展示，不计入/不扣减世界排名积分。",
            "grandSlamNoteZh": "满贯口径说明",
            "events": [
                {"key": "uk", "nameZh": "英锦赛", "nameEn": "UK Championship",
                 "status": "completed", "datesLabel": "2026-11-28 ~ 12-06",
                 "winner": {"id": 12, "nameEn": "Judd Trump", "nameZh": "贾德·特鲁姆普"},
                 "runnerUp": {"id": 2469, "nameEn": "Wu Yize", "nameZh": "吴宜泽"},
                 "score": "10-6", "prizeWinner": 312500},
                {"key": "masters", "nameZh": "大师赛", "nameEn": "Masters",
                 "status": "upcoming", "datesLabel": "2027-01-10 ~ 01-17",
                 "venue": "Alexandra Palace", "city": "London",
                 "prizePool": 1015000, "prizeWinner": 350000,
                 "formatZh": "首轮至半决赛 11 局 6 胜（Best of 11），决赛 19 局 10 胜（Best of 19）",
                 "rounds": [
                     {"name": "Round 1", "nameZh": "16 强（首轮）", "bestOf": 11,
                      "matches": [{"tbd": False}] * 8},
                     {"name": "Quarterfinals", "nameZh": "1/4 决赛", "bestOf": 11,
                      "matches": [{"tbd": True, "player1": None, "player2": None}] * 4},
                     {"name": "Semifinals", "nameZh": "半决赛", "bestOf": 11,
                      "matches": [{"tbd": True}] * 2},
                     {"name": "Final", "nameZh": "决赛", "bestOf": 19,
                      "matches": [{"tbd": True}]},
                 ]},
                {"key": "world", "nameZh": "世锦赛", "nameEn": "World Championship",
                 "status": "upcoming", "datesLabel": "2027-04-17 ~ 05-03",
                 "defendingChampion": {"id": 2469, "nameEn": "Wu Yize",
                                       "nameZh": "吴宜泽", "year": 2026}},
            ],
            "players": [
                {"pid": 39, "nameZh": "凯伦·威尔逊", "nameEn": "Kyren Wilson",
                 "status": "one_away", "total": 2, "missing": ["uk"]},
                {"pid": 946, "nameZh": "赵心童", "nameEn": "Zhao Xintong",
                 "status": "one_away", "total": 2, "missing": ["masters"]},
                {"pid": 5, "nameZh": "罗尼·奥沙利文", "nameEn": "Ronnie O'Sullivan",
                 "status": "grand_slam", "total": 23, "missing": []},
            ],
            "grandSlam": [
                {"nameZh": "罗尼·奥沙利文", "total": 23, "uk": 8, "masters": 8, "world": 7},
                {"nameZh": "斯蒂芬·亨德利", "total": 18, "uk": 5, "masters": 6, "world": 7},
            ],
        },
        "invitationals": {"honours": [], "championshipLeague": {"stages": []}},
    }
    return {
        "meta": meta,
        "rankings": rankings,
        "schedule": {"schemaVersion": 1, "remaining": []},
        "one_year": {"schemaVersion": 1, "players": []},
        "invitationals": invitationals,
    }


class FakeFetcher:
    def __init__(self, docs, *, fail=None):
        self.docs = docs
        self.fail = fail
        self.calls: list[tuple[str, float]] = []
        self.lock = threading.Lock()

    def __call__(self, url, timeout):
        with self.lock:
            self.calls.append((url, timeout))
        if self.fail is not None:
            if isinstance(self.fail, Exception):
                raise self.fail
            if self.fail(url):
                raise TimeoutError("simulated timeout")
        name = url.rsplit("/", 1)[-1]
        if not name.endswith(".json"):
            raise AssertionError(f"unexpected url: {url}")
        key = name[:-5]
        if key not in self.docs:
            raise AssertionError(f"unexpected upstream file: {url}")
        return json.loads(json.dumps(self.docs[key]))


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        # 与 Workspace.open 的 resolve() 对齐，避免 Windows 临时目录 8.3 短路径（如 RUNNER~1）比较失真
        self.root = Path(self._tmp.name).resolve()
        self.workspace = Workspace.open(self.root)
        self.docs = fixture_docs()

    def test_ttl_cache_stale_fallback_and_no_snooker_org_scraping(self):
        fake = FakeFetcher(self.docs)
        first = service.build_payload(
            self.workspace, now=NOW, base_url=DEFAULT_BASE, fetch_fn=fake)
        self.assertTrue(first["ok"])
        self.assertFalse(first["source"]["from_cache"])
        self.assertFalse(first["source"]["stale"])
        self.assertEqual(first["source"]["ttl_seconds"], 1800)
        self.assertEqual(first["source"]["fetched_at_epoch"], NOW)
        self.assertEqual(len(fake.calls), 5)
        urls = sorted(url for url, _ in fake.calls)
        self.assertEqual(urls, sorted(
            f"{DEFAULT_BASE}data/{name}.json" for name in service.UPSTREAM_FILES))
        self.assertTrue(all("snooker.org" not in url for url, _ in fake.calls))
        self.assertTrue(all(timeout == 8.0 for _, timeout in fake.calls))
        cache_files = sorted(p.name for p in service.cache_dir(self.workspace).glob("*.json"))
        self.assertEqual(cache_files, ["invitationals.json", "meta.json",
                                       "one_year.json", "rankings.json",
                                       "schedule.json", "state.json"])

        # 未过 TTL（30 分钟）：直接复用缓存，不再请求上游
        cached = service.build_payload(
            self.workspace, now=NOW + 60, base_url=DEFAULT_BASE, fetch_fn=fake)
        self.assertTrue(cached["ok"])
        self.assertTrue(cached["source"]["from_cache"])
        self.assertFalse(cached["source"]["stale"])
        self.assertEqual(len(fake.calls), 5)
        self.assertEqual(cached["source"]["age_seconds"], 60)

        # 过了 TTL 且上游失败：回退完整旧缓存并标 stale，不覆盖缓存
        stale_fake = FakeFetcher(self.docs, fail=TimeoutError("simulated timeout"))
        stale = service.build_payload(
            self.workspace, now=NOW + 1801, base_url=DEFAULT_BASE,
            fetch_fn=stale_fake)
        self.assertTrue(stale["ok"])
        self.assertTrue(stale["source"]["stale"])
        self.assertTrue(stale["source"]["from_cache"])
        self.assertIn("simulated timeout", stale["source"]["stale_reason"])
        self.assertEqual(stale["source"]["fetched_at_epoch"], NOW)
        self.assertEqual(len(stale_fake.calls), 5)
        state = json.loads((service.cache_dir(self.workspace) / "state.json")
                           .read_text(encoding="utf-8"))
        self.assertEqual(state["fetched_at_epoch"], NOW)
        self.assertIn("simulated timeout", state["last_error"])
        self.assertEqual(stale["players"][0]["name_zh"], "吴宜泽")

        # 上游恢复后（或强制刷新）：写回新快照并清空 stale
        ok_fake = FakeFetcher(self.docs)
        fresh = service.build_payload(
            self.workspace, now=NOW + 1900, base_url=DEFAULT_BASE,
            fetch_fn=ok_fake)
        self.assertFalse(fresh["source"]["stale"])
        self.assertFalse(fresh["source"]["from_cache"])
        self.assertEqual(fresh["source"]["fetched_at_epoch"], NOW + 1900)
        self.assertEqual(len(ok_fake.calls), 5)

        # ?refresh=1 等价 force：TTL 内也重新拉取
        force = service.build_payload(
            self.workspace, force=True, now=NOW + 1910,
            base_url=DEFAULT_BASE, fetch_fn=ok_fake)
        self.assertEqual(len(ok_fake.calls), 10)
        self.assertEqual(force["source"]["fetched_at_epoch"], NOW + 1910)

    def test_partial_failure_falls_back_without_touching_cache(self):
        fake = FakeFetcher(self.docs)
        service.build_payload(self.workspace, now=NOW, base_url=DEFAULT_BASE,
                              fetch_fn=fake)
        before = {p.name: p.read_bytes()
                  for p in service.cache_dir(self.workspace).glob("*.json")}
        broken = FakeFetcher(self.docs, fail=lambda url: url.endswith("rankings.json"))
        stale = service.build_payload(self.workspace, force=True, now=NOW + 5,
                                      base_url=DEFAULT_BASE, fetch_fn=broken)
        self.assertTrue(stale["ok"])
        self.assertTrue(stale["source"]["stale"])
        self.assertIn("rankings.json", stale["source"]["stale_reason"])
        after = {p.name: p.read_bytes()
                 for p in service.cache_dir(self.workspace).glob("*.json")}
        # 除 state.json 记录 last_error 外，5 份业务缓存逐字节不变
        for name in ("meta.json", "rankings.json", "schedule.json",
                     "one_year.json", "invitationals.json"):
            self.assertEqual(before[name], after[name], name)

    def test_no_cache_failure_returns_degraded_payload(self):
        fake = FakeFetcher(self.docs, fail=TimeoutError("network down"))
        payload = service.build_payload(self.workspace, now=NOW,
                                        base_url=DEFAULT_BASE, fetch_fn=fake)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "upstream_unavailable")
        self.assertIn("没有本地缓存", payload["error"]["message"])
        self.assertFalse(service.cache_dir(self.workspace).joinpath("rankings.json").exists())

    def test_bad_upstream_shape_is_rejected(self):
        bad = fixture_docs()
        bad["rankings"]["players"] = []
        fake = FakeFetcher(bad)
        payload = service.build_payload(self.workspace, now=NOW,
                                        base_url=DEFAULT_BASE, fetch_fn=fake)
        self.assertFalse(payload["ok"])
        self.assertIn("players", payload["error"]["message"])

    def test_summary_modes_players_events_invitationals(self):
        docs = fixture_docs()
        summary = service.build_summary(docs, {
            "base_url": DEFAULT_BASE, "site_url": DEFAULT_BASE,
            "fetched_at_utc": "2026-12-21T05:00:00Z", "ttl_seconds": 1800,
            "age_seconds": 30, "from_cache": True, "stale": False,
        })
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["auto_mode"], "official")
        self.assertIn("当前正式（T31）", summary["mode_hint"])
        self.assertEqual(summary["reconciliation"]["status_label"], "£0 对账通过")
        self.assertEqual(summary["reconciliation"]["official_window_ok"], True)
        self.assertIn("全部 9/9", summary["reconciliation"]["summary"])
        self.assertEqual(summary["season"]["label"], "2026/27")
        self.assertEqual(summary["modes"]["official"]["updated_at"],
                         "2026-12-20T21:10:00Z")
        self.assertEqual(summary["snapshot"]["generated_at_beijing"], "2026-12-21 05:32")

        by_id = {p["id"]: p for p in summary["players"]}
        self.assertEqual(len(by_id), 9)
        wu = by_id[2469]
        self.assertTrue(wu["is_china"])
        self.assertEqual(wu["official"]["rank"], 1)
        self.assertEqual(wu["official"]["total"], 1395900)
        self.assertEqual(wu["official"]["change"], 55000)
        self.assertEqual(wu["official"]["live_total"], 1382700)
        self.assertEqual(wu["temporary"]["total"], 1382700)
        self.assertEqual(wu["floor_total"], 1298300)
        kyren = by_id[39]
        self.assertFalse(kyren["is_china"])
        self.assertEqual(kyren["official"]["rank"], 8)
        self.assertEqual(kyren["temporary"]["rank"], 9)
        self.assertEqual(kyren["official"]["total"], 846350)
        ding = by_id[224]
        self.assertTrue(ding["is_china"])
        self.assertEqual(ding["official"]["total"], 321600)
        self.assertEqual(ding["temporary"]["total"], 327000)
        self.assertEqual(ding["active_locked"], 5400)
        self.assertEqual(by_id[9002]["temporary"]["rank"], 37)
        # 中国选手：吴宜泽 / 赵心童 / 丁俊晖 / 中国小将 / 中国新星
        self.assertEqual(sum(1 for p in summary["players"] if p["is_china"]), 5)

        # 下一待扣节点：官方口径 = 下一站（德国大师赛），临时口径 = 后续第一站（威尔士公开赛）
        self.assertEqual(summary["next_deduction"]["official"]["name_zh"], "德国大师赛")
        self.assertEqual(summary["next_deduction"]["official"]["deducts_label"], "2025 德国大师赛")
        self.assertEqual(summary["next_deduction"]["temporary"]["name_zh"], "威尔士公开赛")
        self.assertEqual(summary["next_deduction"]["temporary"]["deducts_label"], "2025 威尔士公开赛")

        # 停办 / 更名提醒：沙特大师赛停办 + 西安大奖赛更名续办（深圳公开赛）
        special = {(e["kind"], e["name_zh"]): e for e in summary["special_events"]}
        sam = special[("discontinued", "沙特大师赛")]
        self.assertIn("停办", sam["badge_zh"])
        self.assertEqual(sam["cutoff_date"], "2027-08-16")
        xgp = special[("renamed", "西安大奖赛")]
        self.assertEqual(xgp["successor_zh"], "深圳公开赛")
        self.assertIn("更名续办（深圳公开赛）", xgp["badge_zh"])

        # 三大赛入口卡
        inv = summary["invitationals"]
        self.assertTrue(inv["ok"])
        self.assertIn("不计入世界排名积分", inv["disclaimer_zh"])
        self.assertTrue(inv["link_url"].endswith("#invitational"))
        self.assertEqual(inv["masters"]["status"], "upcoming")
        self.assertEqual(inv["masters"]["prize_pool"], 1015000)
        self.assertEqual(inv["masters"]["rounds"][1]["tbd"], 4)
        self.assertEqual(inv["uk"]["winner"]["name_zh"], "贾德·特鲁姆普")
        self.assertEqual(inv["grand_slam"]["grand_slam_count"], 1)
        one_away = {x["name_zh"]: x["missing"] for x in inv["grand_slam"]["one_away"]}
        self.assertEqual(one_away["凯伦·威尔逊"], ["英锦赛"])
        self.assertEqual(one_away["赵心童"], ["大师赛"])

        # 比赛进行中 → 自动切换临时口径
        live = service.build_summary(fixture_docs(in_progress=True), {
            "base_url": DEFAULT_BASE, "ttl_seconds": 1800})
        self.assertEqual(live["auto_mode"], "temporary")
        self.assertTrue(live["current_event"]["in_progress"])
        self.assertIn("下站临时（T35）", live["mode_hint"])

        # invitationals.errorZh：优雅降级，不影响排名摘要
        degraded = service.build_summary(
            fixture_docs(invitationals_error="source page unavailable"), {
                "base_url": DEFAULT_BASE, "ttl_seconds": 1800})
        self.assertTrue(degraded["ok"])
        self.assertFalse(degraded["invitationals"]["ok"])
        self.assertIn("source page unavailable", degraded["invitationals"]["error_zh"])
        self.assertEqual(len(degraded["players"]), 9)

    def test_upstream_not_configured_and_base_url_resolution(self):
        fake = FakeFetcher(self.docs)
        # 未配置环境变量且本地无 config.json：不发起任何请求，返回 upstream_not_configured
        with patch.dict(os.environ, {service.BASE_URL_ENV: ""}):
            payload = service.build_payload(self.workspace, now=NOW, fetch_fn=fake)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "upstream_not_configured")
        self.assertIn("SNOOKER_RANKINGS_BASE_URL", payload["error"]["message"])
        self.assertFalse(payload["source"]["configured"])
        self.assertEqual(len(fake.calls), 0)
        self.assertFalse(service.cache_dir(self.workspace).joinpath("rankings.json").exists())
        with patch.dict(os.environ, {service.BASE_URL_ENV: ""}):
            health = service.health_cache(self.workspace, now=NOW)
        self.assertEqual(health["status"], "degraded")
        self.assertIn("未配置上游地址", health["summary"])
        self.assertFalse(health["metrics"]["configured"])

        # gitignored 本地 config.json：未带末尾斜杠也可规范化；env 优先于本地配置
        cfg = self.root / "plugin_data" / "snooker_rankings" / "config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({
            "base_url": DEFAULT_BASE.rstrip("/"),
        }), encoding="utf-8")
        with patch.dict(os.environ, {service.BASE_URL_ENV: ""}):
            self.assertEqual(service.config_path(self.workspace), cfg)
            self.assertEqual(service.configured_base_url(None, self.workspace), DEFAULT_BASE)
            configured = service.build_payload(self.workspace, now=NOW, fetch_fn=fake)
        self.assertTrue(configured["ok"])
        self.assertEqual(configured["source"]["base_url"], DEFAULT_BASE)
        self.assertEqual(len(fake.calls), 5)
        with patch.dict(os.environ, {service.BASE_URL_ENV: "http://example.invalid/env-base"}):
            self.assertEqual(service.configured_base_url(None, self.workspace),
                             "http://example.invalid/env-base/")

        # 非法协议：env / 本地配置均被拒绝，不发起请求
        with patch.dict(os.environ, {service.BASE_URL_ENV: "ftp://example.invalid/x"}):
            with self.assertRaises(service.UpstreamError):
                service.configured_base_url(None, self.workspace)
            bad_env = service.build_payload(self.workspace, force=True, now=NOW,
                                            fetch_fn=fake)
        self.assertEqual(bad_env["error"]["code"], "upstream_invalid")
        cfg.write_text(json.dumps({"base_url": "file:///etc/passwd"}),
                       encoding="utf-8")
        with patch.dict(os.environ, {service.BASE_URL_ENV: ""}):
            bad_cfg = service.build_payload(self.workspace, force=True, now=NOW,
                                            fetch_fn=fake)
        self.assertEqual(bad_cfg["error"]["code"], "upstream_invalid")
        self.assertEqual(len(fake.calls), 5)

    def test_health_cache_never_fetches(self):
        before = service.health_cache(self.workspace, now=NOW)
        self.assertEqual(before["status"], "degraded")
        fake = FakeFetcher(self.docs)
        service.build_payload(self.workspace, now=NOW, base_url=DEFAULT_BASE,
                              fetch_fn=fake)
        ok = service.health_cache(self.workspace, now=NOW + 60)
        self.assertEqual(ok["status"], "healthy")
        self.assertEqual(ok["metrics"]["files"], 5)
        expired = service.health_cache(self.workspace, now=NOW + 1900)
        self.assertEqual(expired["status"], "stale")
        self.assertEqual(len(fake.calls), 5)  # 健康探针零网络请求

    def test_default_fetch_forwards_timeout_and_wraps_errors(self):
        class Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, _limit=None):
                return b'{"ok": true}'

        with patch.object(service.urllib.request, "urlopen",
                          return_value=Resp()) as mocked:
            out = service._default_fetch_json(
                "https://example.invalid/snooker/data/meta.json", 3.5)
        self.assertEqual(out, {"ok": True})
        self.assertEqual(mocked.call_args.kwargs.get("timeout"), 3.5)
        with patch.object(service.urllib.request, "urlopen",
                          side_effect=TimeoutError("timed out")):
            with self.assertRaises(service.UpstreamError) as ctx:
                service._default_fetch_json(
                    "https://example.invalid/snooker/data/meta.json", 3.5)
        self.assertIn("timed out", str(ctx.exception))


class PluginIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.wb = self.root / "wb"
        self.wb.mkdir()
        (self.wb / "state").mkdir(exist_ok=True)
        (self.wb / "state" / "gateway_token.txt").write_text(
            "snooker-test-token\n", encoding="utf-8")
        registry = PluginRegistry(self.wb)
        self.assertTrue(registry.toggle("snooker_rankings")["plugin"]["enabled"])
        self.docs = fixture_docs()
        self.fake = FakeFetcher(self.docs)
        self._fetch_patch = patch.object(
            service, "_default_fetch_json",
            side_effect=lambda url, timeout: self.fake(url, timeout))
        self._fetch_patch.start()
        self.addCleanup(self._fetch_patch.stop)
        self._env_patch = patch.dict(os.environ, {
            "SNOOKER_RANKINGS_BASE_URL": DEFAULT_BASE,
            "SNOOKER_RANKINGS_TTL_SECONDS": "1800",
        })
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

        self.web = create_web_server(self.wb, host="localhost", port=0)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        self.web_base = f"http://{LOOPBACK}:{self.web.server_address[1]}"

        self.gateway = create_gateway(self.wb, host="localhost", port=0)
        threading.Thread(target=self.gateway.serve_forever,
                         daemon=True).start()
        self.addCleanup(self.gateway.server_close)
        self.addCleanup(self.gateway.shutdown)
        self.gateway_base = f"http://{LOOPBACK}:{self.gateway.server_address[1]}"
        self._gw_env = patch.dict(os.environ, {
            "STUDY_GATEWAY_URL": self.gateway_base,
        })
        self._gw_env.start()
        self.addCleanup(self._gw_env.stop)

    def _json(self, base, path, *, token=None):
        headers = {}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(base + path, headers=headers,
                                         method="GET")
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_web_proxies_gateway_only_route_and_gateway_fetches_upstream(self):
        data = self._json(self.web_base, "/api/snooker_rankings/summary")
        self.assertTrue(data["ok"])
        self.assertEqual(data["source"]["base_url"], DEFAULT_BASE)
        self.assertEqual(len(self.fake.calls), 5)
        self.assertTrue(all("snooker.org" not in url for url, _ in self.fake.calls))
        self.assertTrue(all(url.startswith(DEFAULT_BASE + "data/")
                            for url, _ in self.fake.calls))
        ids = {p["id"] for p in data["players"]}
        self.assertIn(2469, ids)
        # 同一请求走网关直连（带 Bearer）命中同一份本地缓存，不重复抓取
        direct = self._json(self.gateway_base, "/api/snooker_rankings/summary",
                            token="snooker-test-token")
        self.assertTrue(direct["ok"])
        self.assertTrue(direct["source"]["from_cache"])
        self.assertEqual(len(self.fake.calls), 5)
        # 网关未带 Token 时拒绝
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._json(self.gateway_base, "/api/snooker_rankings/summary")
        self.assertEqual(ctx.exception.code, 401)
        # Web 侧 ?refresh=1 转发到网关强制刷新
        forced = self._json(self.web_base,
                            "/api/snooker_rankings/summary?refresh=1")
        self.assertTrue(forced["ok"])
        self.assertFalse(forced["source"]["from_cache"])
        self.assertEqual(len(self.fake.calls), 10)

    def test_stale_fallback_via_http_sets_stale_flag(self):
        first = self._json(self.web_base, "/api/snooker_rankings/summary")
        self.assertFalse(first["source"]["stale"])
        state_path = service.cache_dir(Workspace.open(self.wb)) / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["fetched_at_epoch"] = time.time() - 3600
        state_path.write_text(json.dumps(state), encoding="utf-8")
        self.fake.fail = TimeoutError("upstream timeout")
        stale = self._json(self.web_base, "/api/snooker_rankings/summary")
        self.assertTrue(stale["ok"])
        self.assertTrue(stale["source"]["stale"])
        self.assertIn("upstream timeout", stale["source"]["stale_reason"])
        self.assertEqual(stale["players"][0]["name_zh"], "吴宜泽")

    def test_web_without_gateway_returns_503_and_never_fetches_upstream(self):
        import socket
        probe = socket.socket()
        probe.bind((LOOPBACK, 0))
        closed_port = probe.getsockname()[1]
        probe.close()
        with patch.dict(os.environ, {
            "STUDY_GATEWAY_URL": f"http://{LOOPBACK}:{closed_port}",
        }):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._json(self.web_base, "/api/snooker_rankings/summary")
        self.assertEqual(ctx.exception.code, 503)
        body = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertEqual(body["error"]["code"], "gateway_unreachable")
        # 8765 只转发，绝不在 Web 进程自己抓上游
        self.assertEqual(len(self.fake.calls), 0)

    def test_http_upstream_not_configured_is_graceful(self):
        with patch.dict(os.environ, {service.BASE_URL_ENV: ""}):
            payload = self._json(self.web_base, "/api/snooker_rankings/summary")
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "upstream_not_configured")
        self.assertEqual(len(self.fake.calls), 0)
        self.assertFalse(service.cache_dir(Workspace.open(self.wb))
                         .joinpath("rankings.json").exists())

    def test_plugin_toggle_removes_route_and_assets_tab_metadata(self):
        plugins = self._json(self.web_base, "/api/plugins?probe=0")
        tabs = [t for t in plugins["nav_tabs"] if t["id"] == "snooker"]
        self.assertEqual(len(tabs), 1)
        self.assertEqual(tabs[0]["plugin_id"], "snooker_rankings")
        self.assertEqual(tabs[0]["render"], "web/snooker.js")
        registry = PluginRegistry(self.wb)
        self.assertFalse(registry.toggle("snooker_rankings")["plugin"]["enabled"])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._json(self.web_base, "/api/snooker_rankings/summary")
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            self._json(self.gateway_base, "/api/snooker_rankings/summary",
                       token="snooker-test-token")
        self.assertEqual(ctx2.exception.code, 404)
        # 停用后导航标签消失，但核心健康接口与其它功能不受影响
        after_disable = self._json(self.web_base, "/api/plugins?probe=0")
        self.assertFalse(any(t["id"] == "snooker"
                             for t in after_disable["nav_tabs"]))
        health = self._json(self.web_base, "/api/health")
        self.assertTrue(health["ok"])
        # 重新启用后缓存仍在（停用不清数据）
        self.assertTrue(registry.toggle("snooker_rankings")["plugin"]["enabled"])
        data = self._json(self.web_base, "/api/snooker_rankings/summary")
        self.assertTrue(data["ok"])
        self.assertEqual(len(self.fake.calls), 5)

    def test_plugin_javascript_asset_is_served_and_has_no_banned_literals(self):
        request = urllib.request.Request(
            self.web_base + "/plugin-assets/snooker_rankings/web/snooker.js")
        with urllib.request.urlopen(request, timeout=20) as response:
            js = response.read().decode("utf-8")
        for needle in ("不计排名积分", "Data source: snooker.org",
                       "内嵌查看完整 WST 榜单", "独立窗口打开",
                       "localStorage", "当前正式", "下站临时",
                       "Top 16", "Top 32", "stale", "gateway_unreachable",
                       "upstream_not_configured", "SNOOKER_RANKINGS_BASE_URL",
                       "plugin_data/snooker_rankings/config.json"):
            self.assertIn(needle, js)
        for banned in ("#d30038", "localhost:8766", "DEFAULT_BASE_URL",
                       ".githubusercontent"):
            self.assertNotIn(banned, js)
        plugin_json = json.loads((REGISTRY_BUNDLES / "snooker_rankings" /
                                  "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin_json["id"], "snooker_rankings")
        self.assertFalse(plugin_json["default_enabled"])
        self.assertEqual(plugin_json["host_api"], "1.6")
        handlers = plugin_json["api_handlers"]
        self.assertEqual(handlers[0]["path"], "/api/snooker_rankings/summary")
        self.assertTrue(handlers[0]["gateway_only"])

    def test_gateway_only_flag_is_exposed_by_registry_routes(self):
        registry = PluginRegistry(self.wb)
        routes = [r for r in registry.api_routes()
                  if r["plugin_id"] == "snooker_rankings"]
        self.assertEqual(len(routes), 1)
        self.assertTrue(routes[0]["gateway_only"])
        manifest = registry.manifest("snooker_rankings")
        self.assertIsNotNone(manifest)
        self.assertIn("gateway_only", manifest.api_handlers[0])
        self.assertTrue(manifest.api_handlers[0]["gateway_only"])


if __name__ == "__main__":
    unittest.main()
