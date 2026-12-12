# -*- coding: utf-8 -*-
"""灵感剪藏网关快捷指令：/clip、/clips。"""
from __future__ import annotations

from typing import Any

from . import store

CLIP_USAGE = "用法：/clip <文本或链接>\n示例：/clip 周六去露营带相机｜/clip https://example.com"


def gateway_clip(workspace, args: list[str] | None = None) -> dict[str, Any]:
    content = " ".join(str(item) for item in (args or [])
                       if str(item).strip()).strip()
    if not content:
        return {"ok": False, "message": CLIP_USAGE, "result": {}}
    clip = store.create(workspace, content)
    tags = " ".join("#" + tag for tag in clip["tags"])
    extra = ""
    if clip["kind"] == "link" and clip["title"] == clip["url"]:
        extra = "\n网页标题正在后台抓取，稍后刷新「剪藏」页即可看到。"
    message = f"已剪藏 [{clip['id']}] {clip['title']}"
    if tags:
        message += f"\n标签：{tags}"
    return {"ok": True, "message": message + extra,
            "result": {"clip": clip}}


def gateway_clips(workspace, args: list[str] | None = None) -> dict[str, Any]:
    clips = store.list_clips(workspace, limit=5)
    if not clips:
        return {"ok": True,
                "message": "还没有剪藏。用 /clip <内容或链接> 记录第一条。",
                "result": {"clips": []}}
    lines = [f"最近剪藏（{len(clips)} 条）："]
    for index, clip in enumerate(clips, start=1):
        kind = "链接" if clip["kind"] == "link" else "文本"
        tags = " ".join("#" + tag for tag in clip["tags"])
        line = f"{index}. [{kind}] {clip['title']}"
        if tags:
            line += f" · {tags}"
        lines.append(line)
    return {"ok": True, "message": "\n".join(lines),
            "result": {"clips": clips}}
