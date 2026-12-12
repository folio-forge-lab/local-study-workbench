# -*- coding: utf-8 -*-
"""灵感剪藏视图：概览页最近 3 条卡片。"""
from __future__ import annotations

from . import store


def recent_widget(workspace) -> dict:
    data = store.summary(workspace, limit=3)
    stats = data.get("stats") or {}
    items = []
    for clip in data.get("clips") or []:
        kind = "链接" if clip["kind"] == "link" else "文本"
        tags = " ".join("#" + tag for tag in clip["tags"])
        meta = kind
        if tags:
            meta += " · " + tags
        created = str(clip.get("created_at") or "").replace("T", " ")[:16]
        if created:
            meta += " · " + created
        items.append({
            "title": clip["title"],
            "meta": meta,
            "clip_id": clip["id"],
        })
    return {
        "id": "recent_clips",
        "title": "最近剪藏",
        "tab": "clips",
        "stats": [
            {"label": "剪藏", "value": stats.get("total", 0)},
            {"label": "今日", "value": stats.get("today", 0)},
        ],
        "items": items,
        "empty": "还没有剪藏。去「剪藏」页记录一个想法或链接。",
    }
