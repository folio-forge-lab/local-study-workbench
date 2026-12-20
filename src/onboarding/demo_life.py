# -*- coding: utf-8 -*-
"""通用「生活与项目」演示数据（全部虚构，不涉及任何学习数据）。

与学习演示不同，这里只创建通用空间、资料文件、周期性生活待办、监控
事件与通知样例；不写 mastery / bricks / bank 等学习产物，因此不会触发
``study_pack`` 的自动启用逻辑。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..common.workspace import Workspace, now_iso, write_sessions_index
from ..contracts.models import CourseBinding, UpstreamSource
from .demo import (
    MARKER_REL,
    _marker_path,
    _now_iso,
    _read_json,
    _remove_dir,
    _restore_top,
    _sha256,
    _snapshot_top,
    _workspace_is_empty,
)
from .errors import OnboardingError

SPACES: list[dict[str, Any]] = [
    {
        "slug": "camping-weekend",
        "name": "周末山野露营",
        "category": "life",
        "domain": "生活",
        "semester": "2026 冬",
        "materials": [
            ("materials/计划/2026/露营装备清单.md",
             "# 露营装备清单（演示）\n\n"
             "- 帐篷 / 睡袋 / 防潮垫\n"
             "- 头灯与备用电池\n"
             "- 炉具、气罐与可折叠餐具\n"
             "- 急救包与常用药品\n\n"
             "> 出发前一晚按清单逐项勾选，缺件当天补齐。\n"),
            ("materials/行程/2026/营地行程.pdf", None),
        ],
    },
    {
        "slug": "site-redesign",
        "name": "个人网站改版",
        "category": "project",
        "domain": "项目",
        "semester": "2026 Q4",
        "materials": [
            ("materials/需求/2026/改版需求.md",
             "# 改版需求（演示）\n\n"
             "1. 首页聚焦「最近在做的事」；\n"
             "2. 文章列表支持按年份折叠；\n"
             "3. 移动端单列布局，首屏加载小于 2 秒。\n"),
            ("materials/设计/2026/页面草图.md",
             "# 页面草图（演示）\n\n"
             "- 顶部：站点名 + 三个锚点导航\n"
             "- 中部：项目卡片两列、窄屏单列\n"
             "- 底部：订阅入口与版权信息\n"),
        ],
    },
]


def _pdf_escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def minimal_pdf(title: str, lines: list[str]) -> bytes:
    """生成一页合法的最小 PDF（Base14 Helvetica，ASCII 文本）。"""
    content_lines = [f"BT /F1 18 Tf 72 760 Td ({_pdf_escape(title)}) Tj ET"]
    for index, line in enumerate(lines):
        content_lines.append(
            "BT /F1 12 Tf 72 %d Td (%s) Tj ET" % (730 - index * 20,
                                                  _pdf_escape(line)))
    stream = ("\n".join(content_lines) + "\n").encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    header = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    offsets: list[int] = []
    body = b""
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(header) + len(body))
        body += b"%d 0 obj\n" % index + obj + b"\nendobj\n"
    xref_pos = len(header) + len(body)
    xref = b"xref\n0 %d\n" % (len(objects) + 1)
    xref += b"%010d 65535 f \n" % 0
    for offset in offsets:
        xref += b"%010d 00000 n \n" % offset
    trailer = (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
               % (len(objects) + 1, xref_pos))
    return header + body + xref + trailer


def _due(now: datetime, days: int, clock: str) -> str:
    moment = (now + timedelta(days=days)).replace(
        hour=int(clock[:2]), minute=int(clock[3:]), second=0, microsecond=0)
    return moment.strftime("%Y-%m-%d %H:%M")


def _demo_ddls(now: datetime) -> list[dict[str, Any]]:
    return [
        {
            "id": 1,
            "course": "camping-weekend",
            "title": "每周采购与补给（演示）",
            "due": _due(now, 1, "19:00"),
            "status": "pending",
            "time_precision": "exact",
            "repeat": "weekly",
            "kind": "chore",
            "source_label": "demo",
            "note": "周期性生活琐事：完成后自动顺延到下一周。",
        },
        {
            "id": 2,
            "course": "camping-weekend",
            "title": "出发前检查装备（演示）",
            "due": _due(now, 4, "08:30"),
            "status": "pending",
            "time_precision": "exact",
            "kind": "event",
            "place": "山野营地",
            "source_label": "demo",
        },
        {
            "id": 3,
            "course": "site-redesign",
            "title": "完成首页原型评审（演示）",
            "due": _due(now, 7, "20:00"),
            "status": "pending",
            "time_precision": "exact",
            "kind": "task",
            "source_label": "demo",
        },
    ]


def _demo_events(now: datetime) -> list[dict[str, Any]]:
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    return [{
        "event_id": "evt-demo-outdoor-0001",
        "target": "户外营地公告（演示）",
        "course": "camping-weekend",
        "title": "营地入园时间调整通知（演示）",
        "url": "https://example.com/notices/camping-demo",
        "summary": "本周末营地开放时间调整为 08:00，请提前出发。",
        "published_at": now.strftime("%Y-%m-%d"),
        "detected_at": stamp,
        "status": "confirmed",
        "matched_keywords": ["营地"],
        "ddl_id": None,
        "due": "",
        "source_type": "html_selector",
    }]


def _demo_queue(now: datetime) -> list[dict[str, Any]]:
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    return [{
        "id": stamp.replace("-", "").replace(":", "").replace(" ", "") +
              "-demo0001",
        "target": "demo-channel",
        "content": "【演示】本周末露营出发前，记得核对装备清单。",
        "file_path": "",
        "image_path": "",
        "fallback_text": "",
        "priority": "normal",
        "webhook_sent_at": "",
        "webhook_type": "",
        "webhook_error": "",
        "timestamp": stamp,
        "status": "sent",
        "attempts": 1,
        "sent_at": stamp,
        "last_error": "",
        "last_cause": "",
        "origin": "demo",
        "tag": "Demo_Brief",
        "key": "demo:brief:life",
        "sender_opts": {},
        "updated": "",
        "reused": False,
        "archived": False,
        "archived_at": "",
        "archive_reason": "",
    }]


def _ensure_space(workspace: Workspace, spec: dict[str, Any]) -> None:
    slug = str(spec["slug"])
    inbox = workspace.root / "inbox" / slug
    inbox.mkdir(parents=True, exist_ok=True)
    paths = workspace.ensure_course_layout(slug)
    binding = CourseBinding(
        course_slug=slug,
        display_name=str(spec["name"]),
        domain=str(spec.get("domain") or ""),
        semester=str(spec.get("semester") or ""),
        category=str(spec.get("category") or ""),
        sources=[UpstreamSource(
            source_id="inbox", kind="lecture", layout="flat_dir",
            root=f"inbox/{slug}", prefix="", file_glob="*.md",
            enabled=True)],
    )
    binding.validate()
    stamp = now_iso()
    meta = binding.to_dict()
    meta["created_at"] = stamp
    meta["updated_at"] = stamp
    atomic_write_json(paths["course_meta"], meta)
    workspace.save_binding(binding)
    write_sessions_index(workspace, slug)
    for relative, text in spec.get("materials") or []:
        target = workspace.course_dir(slug) / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if text is None:
            target.write_bytes(minimal_pdf(
                "Demo Itinerary", [
                    "Camping weekend plan (fictional demo).",
                    "Day 1: arrive before 10:00, pitch tent.",
                    "Day 1: short hike, cook dinner at 18:00.",
                    "Day 2: pack up, leave no trace.",
                    "",
                    "This PDF is generated locally for preview testing.",
                ]))
        else:
            target.write_text(text, encoding="utf-8", newline="\n")


def load_life_demo(workspace: Workspace) -> dict[str, Any]:
    lock_path = workspace.root / "state" / ".onboarding.lock"
    with FileLock(str(lock_path), tag="onboarding", timeout=30.0):
        marker = _read_json(_marker_path(workspace), None)
        if isinstance(marker, dict) and marker.get("demo_slugs"):
            return {"ok": True, "already": True, "status": "already_loaded",
                    "demo": _demo_status(workspace)}
        if not _workspace_is_empty(workspace):
            raise OnboardingError(
                "当前工作区已有空间或待办。演示数据只能加载到空工作区；"
                "请先新建一个临时目录，或清空现有数据后再试。")
        before = _snapshot_top(workspace.root)
        slugs = [str(spec["slug"]) for spec in SPACES]
        now = datetime.now()
        try:
            for spec in SPACES:
                _ensure_space(workspace, spec)
            ddls = _demo_ddls(now)
            atomic_write_json(workspace.root / "ddls.json", ddls)
            events = _demo_events(now)
            atomic_write_json(workspace.root / "watch_events.json", {
                "schema_version": "1.0",
                "updated_at": _now_iso(),
                "events": events,
            })
            atomic_write_json(workspace.root / "watch_rules.json", {
                "schema_version": "1.1",
                "enabled": False,
                "notify": False,
                "timeout_sec": 10,
                "min_interval_sec": 900,
                "allow_past": False,
                "keywords": ["营地"],
                "targets": [{
                    "name": "户外营地公告（演示）",
                    "type": "html_selector",
                    "course": "camping-weekend",
                    "url": "https://example.com/notices/camping-demo",
                    "selector": "li.notice",
                    "keywords": ["营地"],
                }],
            })
            queue = _demo_queue(now)
            atomic_write_json(workspace.root / "notify_queue.json", {
                "version": 1, "items": queue})
            workspace_before = _read_json(workspace.root / "workspace.json", None)
            merged = dict(workspace_before) if isinstance(workspace_before, dict) \
                else {}
            merged.update({
                "workspace_name": "生活与项目演示工作区",
                "updated_at": _now_iso(),
            })
            atomic_write_json(workspace.root / "workspace.json", merged)
            marker = {
                "schema_version": "1.0",
                "kind": "life",
                "loaded_at": _now_iso(),
                "demo_slugs": slugs,
                "demo_ddl_keys": [
                    [str(item.get("course") or ""),
                     str(item.get("title") or ""),
                     str(item.get("due") or "")] for item in ddls],
                "demo_event_ids": [str(item.get("event_id") or "")
                                   for item in events],
                "demo_notify_ids": [str(item.get("id") or "")
                                    for item in queue],
                "upstream_dir": "",
                "watch_rules_sha256": _sha256(
                    workspace.root / "watch_rules.json"),
                "workspace_json_sha256": _sha256(
                    workspace.root / "workspace.json"),
                "created_workspace_json": workspace_before is None,
                "workspace_json_before": workspace_before
                if isinstance(workspace_before, dict) else None,
            }
            atomic_write_json(_marker_path(workspace), marker)
            return {
                "ok": True, "already": False, "status": "loaded",
                "kind": "life", "spaces": len(slugs),
                "ddls": len(ddls), "events": len(events),
                "warnings": [],
                "demo": _demo_status(workspace),
            }
        except Exception as exc:  # noqa: BLE001 - 失败时回滚到空库
            for slug in slugs:
                _remove_dir(workspace.root / "courses" / slug)
            _restore_top(workspace.root, before)
            try:
                _marker_path(workspace).unlink(missing_ok=True)
            except OSError:
                pass
            if isinstance(exc, OnboardingError):
                raise
            raise OnboardingError(f"加载演示数据失败：{exc}") from exc


def _demo_status(workspace: Workspace) -> dict[str, Any]:
    from .demo import demo_status
    return demo_status(workspace)
