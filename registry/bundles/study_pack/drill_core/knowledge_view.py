# -*- coding: utf-8 -*-
"""章节知识点精要聚合与轻量已读状态（只读聚合 + 独立旁挂进度）。

职责：

  * ``GET /api/drill/kp_digest``：按章（按节分组）或按节聚合知识点精要，
    顺序为 定义/基本概念 → 定理/公式 → 常用方法/步骤 → 易错点/考前暗示 →
    典型短例题；严格过滤 excluded / 空白砖 / 模板碎片 / Whisper 碎句，
    对无砖 KP 诚实返回 gap 与讲次/页码锚点；
  * ``GET /api/drill/kp_read_state`` / ``POST /api/drill/kp_read``：
    以独立旁挂 ``plugin_data/study_pack/kp_read_state.json`` 记录小节
    已过 / 待回头看与最后浏览位置（FileLock + 原子写），绝不写
    ``mastery.json`` / ``drill_state.json`` / ``kp_sources.json``。

讲次归属只读取 ``kp_sources.json`` 与 ``kp_lecture_overrides.json``（覆盖
优先），砖块只读 ``bricks/*.bricks.json``，不修改任何上游数据。
"""
from __future__ import annotations

import collections
import difflib
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock

from .sources import load_kp_overrides
from .store import read_json as _read_json, stamp as _stamp

SCHEMA_VERSION = "1.0"
READ_STATE_REL = Path("plugin_data") / "study_pack" / "kp_read_state.json"
READ_STATUSES = ("unseen", "skimmed", "flagged")
GROUP_ORDER = ("definition", "theorem", "method", "pitfall", "example")
GROUP_LABELS = {
    "definition": "定义 / 基本概念",
    "theorem": "定理 / 公式",
    "method": "常用方法 / 步骤",
    "pitfall": "易错点 / 考前暗示",
    "example": "典型短例题",
}
GROUP_CAPS = {
    "definition": 8, "theorem": 8, "method": 6, "pitfall": 8, "example": 4,
}
KP_MATCH_THRESHOLD = 0.60
KP_MAX_BRICKS = 3

GENERIC_TITLE_RE = re.compile(
    r"^(?:解题思路|考前暗示|课堂直觉|本节知识点|板书|易错点|课程说明|"
    r"本讲对应|本讲核心|课程导览|知识地图|本章小结|Proof Strategy|"
    r"证明思路|本段目标|高频红线|边界条件|\d*[.．、]?\s*作业讲评|"
    r"yaml 代码实现|text 代码实现)")
PROOF_TITLE_RE = re.compile(r"Proof\s*Strategy|证明思路|推导思路|解题思路")
SKIP_TITLE_RE = re.compile(
    r"^(?:本节知识点概要|本段目标|课件/板书主干|本讲核心脉络与考查要求|"
    r"[\d.\s]*核心结论|🕸|五、纵向知识网络)")
HIGHLIGHT_TITLE_RE = re.compile(r"^高频红线")
SUMMARY_BLOCK_RE = re.compile(r"考前核心重点|高频红线|核心结论|纵向知识网络|🕸")

# ---- 教材锚点解析（与 textbook_tree 同口径，只读复用） ----
CHSEC_RE = re.compile(
    r"第([一二三四五六七八九十百\d]+)章\s*[·•,，、]?\s*(?:§\s*)?(\d+)(?:\.\d+)?")
CHSEC_CN_RE = re.compile(r"第([一二三四五六七八九十百\d]+)章\s*第\s*(\d+)\s*节")
SECT_CSP_RE = re.compile(r"§\s*(\d+)\.(\d+)")
PRINTED_RE = re.compile(
    r"(?:印刷页|印刷页码|印刷本页|教材页|教材第)\s*[:：]?\s*(\d{1,3})"
    r"(?:\s*[-–—~至]\s*(\d{1,3}))?")
SEC_SIMPLE_RE = re.compile(r"(?:教材\s*)?§\s*(\d+)(?:\s|）|\)|$|，|,)")
CN_FALLBACK = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
               "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}
PARTICLE_RE = re.compile(r"[的之与及⇔⇒⟹→、，,;；]+")
STOP_WORDS = (
    "定义", "定理", "公式", "命题", "推论", "引理", "性质", "方法", "步骤",
    "问题", "计算", "求解", "证明", "例题", "总结", "常用", "基本", "核心",
    "结论", "条件", "结构", "判别", "判定", "应用", "概念", "含义", "作用",
    "情形", "分析", "讨论", "技巧", "学习",
)
STOP_BIGRAMS = frozenset({
    "什么", "如何", "为什", "怎么", "三种", "两种", "可以", "一个", "以及",
    "通过", "进行", "得到", "利用", "关于", "对于",
})

_BUNDLE_CACHE: dict[str, tuple[tuple, dict[str, Any]]] = {}
_ANCHOR_CACHE: dict[str, tuple[tuple, dict[str, str]]] = {}


# ============================================================ 通用小工具 ====
def _now_stamp() -> str:
    return _stamp(datetime.now())


def _brick_no(brick_id: str) -> str:
    raw = str(brick_id or "")
    return "#" + raw.rsplit("#", 1)[-1] if "#" in raw else (f"#{raw}" if raw else "")


def _chapter_num(token: str) -> int:
    token = str(token or "")
    if token.isdigit():
        return int(token)
    if token in CN_FALLBACK:
        return CN_FALLBACK[token]
    return 0


def _clean_lecture_title(raw: str, stem: str = "") -> str:
    title = str(raw or "").strip() or str(stem or "").strip()
    title = re.sub(r"^(?:高等数学[^_]*|高数|线性代数[^_]*)_\d{4}-\d{2}-\d{2}_",
                   "", title)
    title = re.sub(r"^第\d+(?:[-–]\d+)?节[_·\s]*", "", title)
    title = title.replace("_", " ").strip()
    if len(title) > 42:
        title = title[:41].rstrip() + "…"
    return title or "课堂讲次"


def _format_anchor(date: str, lecture_title: str, brick_no: str = "") -> str:
    parts = [str(date or "").strip(), str(lecture_title or "").strip()]
    if brick_no:
        parts.append(str(brick_no).strip())
    return " · ".join(p for p in parts if p)


def _clean_plain_title(text: str) -> str:
    s = str(text or "").strip()
    s = re.sub(r"（\s*(?:复习|(?:教材)?印刷页|教材\s*§|课堂例题)[^（）]*）", "", s)
    s = re.sub(r"（[^（）]*(?:印刷页|教材\s*§|课堂例题)[^（）]*）", "", s)
    s = re.sub(r"^(?:定义|定理|命题|推论|引理|例题|例|习题|反例)\s*"
               r"(?:[0-9一二三四五六七八九十]+(?:[.．\-]\d+)*)?\s*[：:、.]?\s*", "", s)
    s = s.replace("复习", "")
    return re.sub(r"\s+", "", s).casefold()


def _body_text(brick: dict) -> str:
    raw = str(brick.get("body_md") or "")
    if not raw.strip():
        raw = str(brick.get("body_tex") or "")
    raw = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", raw)
    raw = re.sub(r"<[^>]+>", "", raw)
    raw = re.sub(r"[#*>`\-_|\[\]()]", " ", raw)
    return re.sub(r"\s+", "", raw)


def _clean_latex(s: str) -> str:
    s = str(s or "")
    s = re.sub(r"\\(?:boldsymbol|mathbf|mathrm|text|operatorname|left|right|"
               r"displaystyle|frac|dfrac|tfrac|lim|limits)\b", "", s)
    s = re.sub(r"\\[A-Za-z]+", " ", s)
    for ch in ("$", "{", "}", "^", "_", "\\"):
        s = s.replace(ch, " ")
    return s


def _strip_particles(s: str) -> str:
    return PARTICLE_RE.sub(" ", s)


def _strip_noise(s: str) -> str:
    s = _strip_particles(s)
    for word in STOP_WORDS:
        s = s.replace(word, " ")
    return s


def _terms(text: str) -> set[str]:
    cleaned = _strip_noise(_clean_latex(text))
    out: set[str] = set()
    for chunk in re.findall(r"[\u4e00-\u9fff]+", cleaned):
        for idx in range(len(chunk) - 1):
            bg = chunk[idx:idx + 2]
            if bg not in STOP_BIGRAMS:
                out.add(bg)
    for word in re.findall(r"[A-Za-z]{2,}", cleaned):
        out.add(word.casefold())
    return out


def _norm_text(s: str) -> str:
    return re.sub(
        r"[\s，。、；：:,.!?！？（）()\[\]【】《》\"'‘’“”·—\-_/\\]+", "",
        str(s or "")).casefold()


# ============================================================ 砖块装载 ====
def _bundle_stamp(bricks_dir: Path, lectures: list[dict]) -> tuple:
    stamp_rows: list[tuple] = []
    for lec in lectures:
        name = str(lec.get("bricks_file") or "")
        if not name:
            stem = str(lec.get("lecture_stem") or "")
            name = f"{stem}.bricks.json" if stem else ""
        if not name:
            continue
        path = bricks_dir / name
        try:
            st = path.stat()
            stamp_rows.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    return tuple(stamp_rows)


def _course_bundle(workspace: Any, slug: str) -> dict[str, Any]:
    """装载课程砖块索引与全部砖块正文（按文件 mtime 缓存）。"""
    paths = workspace.paths(slug)
    bricks_dir = Path(paths["bricks_dir"])
    index = _read_json(Path(paths["bricks_index"]), {})
    lectures = [lec for lec in index.get("lectures") or []
                if isinstance(lec, dict)]
    stamp = _bundle_stamp(bricks_dir, lectures)
    cache_key = str(bricks_dir.resolve())
    cached = _BUNDLE_CACHE.get(cache_key)
    if cached and cached[0] == stamp:
        return cached[1]
    lecture_by_stem: dict[str, dict[str, Any]] = {}
    lecture_by_date: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for lec in lectures:
        stem = str(lec.get("lecture_stem") or "").strip()
        date = str(lec.get("date") or "").strip()
        meta = {
            "stem": stem,
            "date": date,
            "raw_title": str(lec.get("title") or "").strip(),
            "title": _clean_lecture_title(lec.get("title") or stem, stem),
            "source_kind": str(lec.get("source_kind") or ""),
        }
        if stem:
            lecture_by_stem[stem] = meta
        if date:
            lecture_by_date[date].append(meta)
    bricks: dict[str, dict[str, Any]] = {}
    by_date: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    by_block: dict[tuple[str, str], list[dict[str, Any]]] = collections.defaultdict(list)
    order = 0
    for lec in lectures:
        name = str(lec.get("bricks_file") or "")
        if not name:
            stem = str(lec.get("lecture_stem") or "")
            name = f"{stem}.bricks.json" if stem else ""
        if not name:
            continue
        payload = _read_json(bricks_dir / name, {})
        rows = payload.get("bricks") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            continue
        stem = str(lec.get("lecture_stem") or payload.get("lecture_stem") or "")
        meta = lecture_by_stem.get(stem) or {
            "stem": stem,
            "date": str(payload.get("date") or lec.get("date") or ""),
            "title": _clean_lecture_title(stem, stem),
            "source_kind": str(lec.get("source_kind") or ""),
        }
        for brick in rows:
            if not isinstance(brick, dict):
                continue
            bid = str(brick.get("brick_id") or "")
            if not bid:
                continue
            row = dict(brick)
            row["_order"] = order
            order += 1
            row["_stem"] = str(brick.get("lecture_stem") or stem)
            row["_date"] = str(brick.get("date") or meta["date"] or "")
            row["_lecture_title"] = meta["title"]
            row["_block"] = _top_block(row.get("section"))
            bricks[bid] = row
            if row["_date"]:
                by_date[row["_date"]].append(row)
            by_block[(row["_stem"], row["_block"])].append(row)
    bundle = {
        "lectures": lectures,
        "lecture_by_stem": lecture_by_stem,
        "lecture_by_date": dict(lecture_by_date),
        "bricks": bricks,
        "by_date": dict(by_date),
        "by_block": dict(by_block),
    }
    _BUNDLE_CACHE[cache_key] = (stamp, bundle)
    return bundle


def _top_block(section: Any) -> str:
    text = str(section or "")
    match = re.match(r"^\s*(\d+)[.、]", text)
    if match:
        return "n" + match.group(1)
    return "h:" + text[:24]


# ====================================================== 教材节锚点映射 ====
def _section_tables(tree: dict) -> tuple[dict, dict, dict, dict]:
    chapters_by_key: dict[str, dict] = {}
    chapters_by_num: dict[int, dict] = {}
    sections_by_id: dict[str, dict] = {}
    page_to_section: dict[int, str] = {}
    for ch in tree.get("chapters") or []:
        if not isinstance(ch, dict):
            continue
        ch_id = str(ch.get("chapter_id") or "")
        num = int(ch.get("number") or 0)
        key = str(ch.get("chapter_key") or "")
        if key:
            chapters_by_key[key] = ch
        if num:
            chapters_by_num[num] = ch
        for sec in ch.get("sections") or []:
            if not isinstance(sec, dict):
                continue
            sid = str(sec.get("section_id") or "")
            if not sid:
                continue
            sections_by_id[sid] = sec
            try:
                start = int(sec.get("printed_page_start") or 0)
                end = int(sec.get("printed_page_end") or start)
            except (TypeError, ValueError):
                continue
            if 0 < start <= end and end - start <= 120:
                for page in range(start, end + 1):
                    page_to_section[page] = sid
    return chapters_by_key, chapters_by_num, sections_by_id, page_to_section


def _resolve_section(chapter_token: str, section_num: int,
                     chapters_by_key: dict, chapters_by_num: dict) -> str:
    num = _chapter_num(chapter_token)
    ch = chapters_by_num.get(num)
    if ch is None and chapter_token:
        ch = chapters_by_key.get("第" + chapter_token + "章")
    if ch is None:
        return ""
    for sec in ch.get("sections") or []:
        if isinstance(sec, dict) and int(sec.get("number_int") or 0) == section_num:
            return str(sec.get("section_id") or "")
    return ""


def _text_anchors(text: str, ctx: dict, lecture_chapter: str = "") -> set[str]:
    hay = str(text or "")
    out: set[str] = set()
    for match in CHSEC_RE.finditer(hay):
        sid = _resolve_section(match.group(1), int(match.group(2)),
                               ctx["chapters_by_key"], ctx["chapters_by_num"])
        if sid:
            out.add(sid)
    for match in CHSEC_CN_RE.finditer(hay):
        sid = _resolve_section(match.group(1), int(match.group(2)),
                               ctx["chapters_by_key"], ctx["chapters_by_num"])
        if sid:
            out.add(sid)
    if "第" not in hay or not re.search(r"第[一二三四五六七八九十百\d]+章", hay):
        for match in SECT_CSP_RE.finditer(hay):
            sid = _resolve_section(match.group(1), int(match.group(2)),
                                   ctx["chapters_by_key"], ctx["chapters_by_num"])
            if sid:
                out.add(sid)
    for match in PRINTED_RE.finditer(hay):
        start = int(match.group(1))
        end_raw = match.group(2)
        pages = [start]
        if end_raw:
            try:
                end = int(end_raw)
                if 0 < end - start <= 30:
                    pages = list(range(start, end + 1))
            except ValueError:
                pass
        for page in pages:
            sid = ctx["page_to_section"].get(page)
            if sid:
                out.add(sid)
    if lecture_chapter:
        for match in SEC_SIMPLE_RE.finditer(hay):
            sid = _resolve_section(lecture_chapter[-1:], int(match.group(1)),
                                   ctx["chapters_by_key"], ctx["chapters_by_num"])
            if sid:
                out.add(sid)
    return out


def _heading_anchors(heading: str, ctx: dict) -> set[str]:
    hay = str(heading or "")
    out: set[str] = set()
    for match in CHSEC_RE.finditer(hay):
        sid = _resolve_section(match.group(1), int(match.group(2)),
                               ctx["chapters_by_key"], ctx["chapters_by_num"])
        if sid:
            out.add(sid)
    for match in CHSEC_CN_RE.finditer(hay):
        sid = _resolve_section(match.group(1), int(match.group(2)),
                               ctx["chapters_by_key"], ctx["chapters_by_num"])
        if sid:
            out.add(sid)
    if not re.search(r"第[一二三四五六七八九十百\d]+章", hay):
        for match in SECT_CSP_RE.finditer(hay):
            sid = _resolve_section(match.group(1), int(match.group(2)),
                                   ctx["chapters_by_key"], ctx["chapters_by_num"])
            if sid:
                out.add(sid)
    for match in PRINTED_RE.finditer(hay):
        start = int(match.group(1))
        end_raw = match.group(2)
        pages = [start]
        if end_raw:
            try:
                end = int(end_raw)
                if 0 < end - start <= 30:
                    pages = list(range(start, end + 1))
            except ValueError:
                pass
        for page in pages:
            sid = ctx["page_to_section"].get(page)
            if sid:
                out.add(sid)
    return out


def _compute_anchors(tree: dict, bundle: dict) -> dict[str, str]:
    """给砖块映射教材小节：显式页码/§ 锚点 + 顶层小节块传播 + 讲次主归属兜底。"""
    tree_stamp = (
        str(tree.get("generated_at") or ""),
        len(tree.get("chapters") or []),
        sum(len(ch.get("sections") or []) for ch in tree.get("chapters") or []
            if isinstance(ch, dict)),
    )
    cache_key = str(id(bundle))
    cached = _ANCHOR_CACHE.get(cache_key)
    if cached and cached[0] == tree_stamp:
        return cached[1]
    chapters_by_key, chapters_by_num, _sections, page_to_section = \
        _section_tables(tree)
    ctx = {"chapters_by_key": chapters_by_key,
           "chapters_by_num": chapters_by_num,
           "page_to_section": page_to_section}
    brick_list = list(bundle["bricks"].values())
    by_stem: dict[str, list[dict]] = collections.defaultdict(list)
    for brick in brick_list:
        by_stem[brick["_stem"]].append(brick)
    anchors: dict[str, str] = {}
    for stem, rows in by_stem.items():
        rows.sort(key=lambda b: int(b.get("_order") or 0))
        chapter_counter: collections.Counter = collections.Counter()
        for brick in rows:
            hay = " ".join([
                str(brick.get("title") or ""),
                str(brick.get("body_md") or "")[:800],
                str(brick.get("section") or ""),
            ])
            for match in re.finditer(r"第([一二三四五六七八九十百\d]+)章", hay):
                chapter_counter["第" + match.group(1) + "章"] += 1
        lecture_chapter = ""
        if chapter_counter:
            top_key, top_n = chapter_counter.most_common(1)[0]
            nums = _chapter_num(top_key[1:-1]) if len(top_key) > 2 else 0
            if nums and top_n >= max(1, len(chapter_counter)):
                lecture_chapter = top_key
            elif nums:
                lecture_chapter = top_key
        blocks: dict[str, list[dict]] = collections.OrderedDict()
        for brick in rows:
            blocks.setdefault(str(brick.get("_block") or ""), []).append(brick)
        unanchored_blocks: list[list[dict]] = []
        for _block_key, block_rows in blocks.items():
            head_anchors: set[str] = set()
            summary_anchors: set[str] = set()
            votes: collections.Counter = collections.Counter()
            for brick in block_rows:
                heading = str(brick.get("section") or "")
                heading_hits = _heading_anchors(heading, ctx)
                head_anchors |= heading_hits
                hay = " ".join([
                    str(brick.get("title") or ""),
                    str(brick.get("body_md") or "")[:800],
                ])
                explicit = _text_anchors(hay, ctx, lecture_chapter)
                title = str(brick.get("title") or "")
                if SKIP_TITLE_RE.search(title) or "本节知识点概要" in title:
                    summary_anchors |= explicit
                for sid in explicit:
                    votes[sid] += 4
                for sid in heading_hits:
                    votes[sid] += 3
            target = ""
            if len(head_anchors) == 1:
                target = next(iter(head_anchors))
            elif len(summary_anchors) == 1:
                target = next(iter(summary_anchors))
            elif votes:
                top, count = votes.most_common(1)[0]
                if count >= 4 and count / max(1, sum(votes.values())) >= 0.6:
                    target = top
            if target:
                for brick in block_rows:
                    anchors[brick["brick_id"]] = target
                continue
            unanchored_blocks.append(block_rows)
            for brick in block_rows:
                hay = " ".join([
                    str(brick.get("title") or ""),
                    str(brick.get("body_md") or "")[:800],
                ])
                explicit = _text_anchors(hay, ctx, lecture_chapter)
                if len(explicit) == 1:
                    anchors[brick["brick_id"]] = next(iter(explicit))
        if unanchored_blocks:
            lecture_votes = collections.Counter(
                anchors[b["brick_id"]] for b in rows
                if b["brick_id"] in anchors)
            if lecture_votes:
                top, count = lecture_votes.most_common(1)[0]
                total = sum(lecture_votes.values())
                if count >= 2 and count / max(1, total) >= 0.6:
                    for block_rows in unanchored_blocks:
                        if any(b["brick_id"] in anchors for b in block_rows):
                            continue
                        for brick in block_rows:
                            anchors[brick["brick_id"]] = top
    _ANCHOR_CACHE[cache_key] = (tree_stamp, anchors)
    return anchors


# ============================================================ 去噪判断 ====
def _is_generic_title(title: str) -> bool:
    return bool(GENERIC_TITLE_RE.search(str(title or "")))


def _is_proof_title(title: str) -> bool:
    return bool(PROOF_TITLE_RE.search(str(title or "")))


def _is_substantive(brick: dict) -> bool:
    """空白砖 / 纯标题砖 / Whisper [听原声] 碎句 / note-code 脚手架一律剔除。"""
    raw_body = str(brick.get("body_md") or "").strip()
    if not raw_body:
        raw_body = str(brick.get("body_tex") or "").strip()
    if not raw_body:
        return False
    hay = str(brick.get("title") or "") + " " + raw_body
    if "[听原声]" in hay or "听原声" in hay:
        return False
    if str(brick.get("kind") or "") not in GROUP_ORDER:
        return False
    cleaned = _body_text(brick)
    if len(cleaned) < 8 or re.fullmatch(r"[-—=_.]+", cleaned):
        return False
    title_clean = re.sub(r"[#*>`\-_|\[\]()\s]+", "", str(brick.get("title") or ""))
    if title_clean and cleaned == title_clean:
        return False
    return True


# ========================================================== KP 讲次数据 ====
def _kp_lecture_dates(kp_id: str, kp: dict,
                      overrides: dict[str, dict]) -> list[str]:
    dates: list[str] = []
    override = overrides.get(str(kp_id or ""))
    if override:
        for key in ("lecture_date", "lecture_dates"):
            value = override.get(key)
            for item in (value if isinstance(value, list) else [value]):
                date = str(item or "").strip()
                if date and date not in dates:
                    dates.append(date)
    else:
        comp = kp.get("compendium") if isinstance(kp, dict) else None
        comp = comp if isinstance(comp, dict) else {}
        for key in ("lecture_date", "lecture_dates"):
            value = comp.get(key)
            for item in (value if isinstance(value, list) else [value]):
                date = str(item or "").strip()
                if date and date not in dates:
                    dates.append(date)
        for add in comp.get("additional_lectures") or []:
            if isinstance(add, dict):
                date = str(add.get("lecture_date") or "").strip()
                if date and date not in dates:
                    dates.append(date)
    if not dates and isinstance(kp, dict):
        for source in kp.get("sources") or []:
            if not isinstance(source, dict):
                continue
            hay = " ".join([
                str(source.get("session_id") or ""),
                str(source.get("notes_markdown") or ""),
                str(source.get("notes_pdf") or ""),
            ])
            for match in re.finditer(r"(\d{4}-\d{2}-\d{2})", hay):
                date = match.group(1)
                if date not in dates:
                    dates.append(date)
    return dates


def _pick_lecture_meta(date: str, kp: dict, overrides: dict | None,
                       bundle: dict) -> dict[str, Any]:
    """把讲次锚点解析为人类可读的 {date, title, stem}（不露冗长文件名）。"""
    override = (overrides or {}).get(str(kp.get("kp_id") or "")) or {}
    comp = kp.get("compendium") if isinstance(kp.get("compendium"), dict) else {}
    candidates = bundle["lecture_by_date"].get(str(date), []) or []
    raw_title = (str(override.get("lecture_title") or "").strip()
                 or str(comp.get("lecture_title") or "").strip())
    selected = None
    if candidates:
        comp_title = str(comp.get("lecture_title") or "").strip()
        if comp_title:
            wanted = _norm_text(_clean_latex(comp_title))
            for meta in candidates:
                norm_meta = _norm_text(_clean_latex(meta["title"]))
                if wanted and (wanted in norm_meta or norm_meta in wanted):
                    selected = meta
                    break
        if selected is None:
            non_exercise = [m for m in candidates
                            if "习题" not in m["title"]
                            and m.get("source_kind") != "recitation"]
            selected = non_exercise[0] if non_exercise else candidates[0]
    if selected:
        return {"date": str(date or selected.get("date") or ""),
                "title": str(selected.get("title") or ""),
                "stem": str(selected.get("stem") or "")}
    return {"date": str(date or ""),
            "title": _clean_lecture_title(raw_title or str(date or ""), ""),
            "stem": ""}


def _kp_page(sec: dict, kp: dict, tree: dict) -> dict[str, Any]:
    textbook = kp.get("textbook") if isinstance(kp.get("textbook"), dict) else {}
    offset = _textbook_offset(tree)
    printed_start = textbook.get("printed_page_start")
    printed_end = textbook.get("printed_page_end")
    if not isinstance(printed_start, int) or printed_start <= 0:
        printed_start = sec.get("printed_page_start")
        printed_end = sec.get("printed_page_end")
    phys_start = textbook.get("physical_page_start")
    phys_end = textbook.get("physical_page_end")
    if not isinstance(phys_start, int) or phys_start <= 0:
        if isinstance(printed_start, int):
            phys_start = printed_start - offset
            phys_end = (printed_end - offset) if isinstance(printed_end, int) else phys_start
        else:
            phys_start = sec.get("physical_page_start")
            phys_end = sec.get("physical_page_end")
    return {
        "printed_page_start": printed_start,
        "printed_page_end": printed_end,
        "physical_page_start": phys_start,
        "physical_page_end": phys_end,
    }


def _textbook_offset(tree: dict) -> int:
    tb = tree.get("textbook") if isinstance(tree.get("textbook"), dict) else {}
    raw = tb.get("page_offset")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    for ch in tree.get("chapters") or []:
        if not isinstance(ch, dict):
            continue
        p = ch.get("printed_page_start")
        ph = ch.get("physical_page_start")
        if isinstance(p, int) and isinstance(ph, int) and p and ph:
            return p - ph
    return 0


# ============================================================ KP↔砖匹配 ====
def _brick_match_text(brick: dict) -> str:
    return " ".join([
        str(brick.get("title") or ""),
        " ".join(str(h) for h in (brick.get("kp_hints") or [])),
    ])


def _score_kp_brick(kp_name: str, brick: dict, df: dict[str, int],
                    total: int) -> float:
    if _is_generic_title(str(brick.get("title") or "")):
        return 0.0
    kt = _terms(kp_name)
    kn_raw = _norm_text(_clean_latex(kp_name))
    kn_strip = _norm_text(_strip_noise(_clean_latex(kp_name)))
    hay_raw = _clean_latex(_brick_match_text(brick))
    for key in (kn_strip, kn_raw):
        if len(key) >= 2 and (key in _norm_text(_strip_noise(hay_raw))
                              or key in _norm_text(hay_raw)):
            return 1.0
    if not kt:
        return 0.0
    tt = _terms(_brick_match_text(brick))

    def weight(token: str) -> float:
        return math.log((total + 1) / (df.get(token, 0) + 1)) + 0.5

    total_w = sum(weight(t) for t in kt)
    hit_w = sum(weight(t) for t in kt if t in tt)
    coverage = hit_w / total_w if total_w else 0.0
    if coverage >= 0.72 and len(kt & tt) >= 1:
        return 0.70 + 0.30 * coverage
    return 0.0


def _match_kps_to_bricks(kps: list[tuple[str, dict]],
                         lecturer_bricks: dict[str, list[dict]],
                         anchored: list[dict]) -> tuple[dict[str, list[dict]],
                                                         dict[str, str]]:
    """返回 (kp_id -> 匹配砖列表, brick_id -> 主归属 kp_id)。

    每个 KP 只在「自己的讲次日期」与「本节教材页/§ 显式锚定的砖」内匹配，
    绝不跨讲次/跨章拿无关砖硬凑；无命中即诚实留空（gap）。
    """
    anchored_ok = [brick for brick in anchored if _is_substantive(brick)]
    per_kp: dict[str, list[dict]] = {}
    union: dict[str, dict] = {}
    for kid, kp in kps:
        own: dict[str, dict] = {}
        for date in _kp_lecture_dates(str(kp.get("kp_id") or ""), kp,
                                      kp.get("_overrides") or {}):
            for brick in lecturer_bricks.get(date, []):
                if _is_substantive(brick):
                    own[brick["brick_id"]] = brick
        for brick in anchored_ok:
            own[brick["brick_id"]] = brick
        per_kp[kid] = list(own.values())
        union.update(own)
    df: collections.Counter = collections.Counter()
    for brick in union.values():
        for token in _terms(_brick_match_text(brick)):
            df[token] += 1
    pairs: list[tuple[float, str, dict]] = []
    total = len(union)
    for kid, kp in kps:
        name = str(kp.get("name") or "")
        if not name.strip():
            continue
        for brick in per_kp.get(kid) or []:
            score = _score_kp_brick(name, brick, df, total)
            if score >= KP_MATCH_THRESHOLD:
                pairs.append((score, kid, brick))
    pairs.sort(key=lambda row: (-row[0], row[1], row[2]["brick_id"]))
    matched: dict[str, list[dict]] = collections.defaultdict(list)
    owner: dict[str, str] = {}
    for score, kid, brick in pairs:
        if len(matched[kid]) >= KP_MAX_BRICKS:
            continue
        bid = brick["brick_id"]
        if any(b["brick_id"] == bid for b in matched[kid]):
            continue
        matched[kid].append(brick)
        if bid not in owner:
            owner[bid] = kid
    return dict(matched), owner


# ========================================================== 精要条目装配 ====
def _lecture_payload(brick: dict) -> dict[str, Any]:
    video = brick.get("video_ref") if isinstance(brick.get("video_ref"), dict) else {}
    start_sec = video.get("start_sec")
    try:
        start_sec = float(start_sec) if start_sec is not None else None
    except (TypeError, ValueError):
        start_sec = None
    return {
        "date": str(brick.get("_date") or ""),
        "title": str(brick.get("_lecture_title") or ""),
        "stem": str(brick.get("_stem") or ""),
        "video": {
            "start_sec": start_sec,
            "timestamp_label": str(brick.get("timestamp_label") or ""),
            "original_name": str(video.get("original_name") or ""),
        },
    }


def _item_from_brick(brick: dict, group: str, *,
                     title_override: str = "") -> dict[str, Any]:
    lecture = _lecture_payload(brick)
    title = title_override or str(brick.get("title") or "")
    no = _brick_no(brick.get("brick_id") or "")
    return {
        "brick_id": str(brick.get("brick_id") or ""),
        "brick_no": no,
        "kind": str(brick.get("kind") or group),
        "group": group,
        "title": title,
        "raw_title": str(brick.get("title") or ""),
        "body_md": str(brick.get("body_md") or brick.get("body_tex") or ""),
        "section_heading": str(brick.get("section") or ""),
        "collapsible": group == "example",
        "proof_md": "",
        "lecture": {"date": lecture["date"], "title": lecture["title"],
                    "stem": lecture["stem"]},
        "video": lecture["video"],
        "anchor": _format_anchor(lecture["date"], lecture["title"], no),
        "kp_id": "",
        "kp_name": "",
    }


def _host_context_title(section_heading: str) -> str:
    text = _plain_title_text(section_heading)
    if not text:
        return ""
    text = re.sub(r"（[^（）]*）", " ", text)
    text = re.sub(r"^\d+(?:\.\d+)*[.\s、]*", "", text).strip()
    text = re.sub(r"在\s*处", " ", text)
    text = re.sub(r"^[的之]\s*", "", text.strip())
    text = re.sub(r"[：:，,、\s]+$", "", text).strip()
    text = re.sub(r"\s+", " ", text)
    split = re.match(r"^(.+?)[：:]\s*(.+)$", text)
    if split:
        left = split.group(1).strip()
        right = re.sub(r"^(?:在\s*处|的|在|处)+\s*", "", split.group(2)).strip()
        right = re.sub(r"^[的之]\s*", "", right)
        text = f"{left}：{right}" if len(right) >= 2 else left
    return text[:32]


def _same_block(brick: dict, other: dict) -> bool:
    return (brick.get("_stem") == other.get("_stem")
            and brick.get("_block") == other.get("_block"))


def _assemble_section_items(section_bricks: list[dict], *,
                            kp_owners: dict[str, str],
                            kp_names: dict[str, str]) -> tuple[list[dict], dict[str, int]]:
    """把砖块按逻辑顺序装成 5 组，剔除模板碎片并折叠证明/例题。"""
    ordered = sorted(section_bricks, key=lambda b: (
        int(b.get("_order") or 0)))
    specific_by_lecture: list[dict] = []
    proof_bricks: list[dict] = []
    pitfall_templates: list[dict] = []
    items_by_group: dict[str, list[dict]] = {key: [] for key in GROUP_ORDER}
    item_lookup: dict[str, dict] = {}
    stats = {"raw": len(ordered), "dropped_noise": 0, "dropped_template": 0,
             "dropped_duplicate": 0}
    for brick in ordered:
        if not _is_substantive(brick):
            stats["dropped_noise"] += 1
            continue
        kind = str(brick.get("kind") or "")
        title = str(brick.get("title") or "")
        if kind == "method" and _is_generic_title(title):
            if _is_proof_title(title) and _body_text(brick):
                proof_bricks.append(brick)
            else:
                stats["dropped_template"] += 1
            continue
        if kind == "pitfall" and _is_generic_title(title):
            if SKIP_TITLE_RE.search(title) or "本讲核心脉络" in title:
                stats["dropped_template"] += 1
                continue
            pitfall_templates.append(brick)
            continue
        group = kind if kind in GROUP_ORDER else ""
        if not group:
            stats["dropped_noise"] += 1
            continue
        item = _item_from_brick(brick, group)
        items_by_group[group].append(item)
        item_lookup[brick["brick_id"]] = item
        specific_by_lecture.append(brick)
    # 证明思路/解题思路 折叠挂到同一讲同一小节块中最近的具名条目
    for proof in proof_bricks:
        body_text = _body_text(proof)
        if len(body_text) < 20:
            stats["dropped_template"] += 1
            continue
        host_item = None
        host_order = -1
        for brick in specific_by_lecture:
            if not _same_block(proof, brick):
                continue
            order = int(brick.get("_order") or 0)
            if order <= int(proof.get("_order") or 0) and order > host_order:
                host_order = order
                host_item = item_lookup.get(brick["brick_id"])
        if host_item is None:
            for brick in specific_by_lecture:
                if _same_block(proof, brick) and brick["brick_id"] in item_lookup:
                    host_item = item_lookup[brick["brick_id"]]
                    break
        if host_item is None:
            stats["dropped_template"] += 1
            continue
        text = str(proof.get("body_md") or proof.get("body_tex") or "").strip()
        existing = host_item.get("proof_md") or ""
        host_item["proof_md"] = (existing + "\n\n" + text) if existing else text
    # 通用易错/考前暗示模板砖：补上下文标题后并入易错组
    for brick in pitfall_templates:
        title = str(brick.get("title") or "")
        body_text = _body_text(brick)
        if SUMMARY_BLOCK_RE.search(str(brick.get("section") or "")):
            stats["dropped_template"] += 1
            continue
        if HIGHLIGHT_TITLE_RE.search(title):
            item = _item_from_brick(brick, "pitfall",
                                    title_override="高频红线 · 考前易错清单")
            items_by_group["pitfall"].append(item)
            item_lookup[brick["brick_id"]] = item
            continue
        context_title = ""
        host_item = None
        host_order = -1
        for other in specific_by_lecture:
            if not _same_block(brick, other):
                continue
            order = int(other.get("_order") or 0)
            if order <= int(brick.get("_order") or 0) and order > host_order:
                host_order = order
                host_item = item_lookup.get(other["brick_id"])
        if host_item is not None:
            context_title = f"易错 · {_short_title(host_item.get('raw_title') or host_item.get('title'))}"
        if not context_title:
            context_title = _host_context_title(str(brick.get("section") or ""))
            context_title = ("易错 · " + context_title) if context_title else ""
        if not context_title:
            lecture_title = str(brick.get("_lecture_title") or "").strip()
            context_title = ("易错 · " + lecture_title) if lecture_title else ""
        if not context_title or (len(body_text) < 24 and host_item is None):
            stats["dropped_template"] += 1
            continue
        item = _item_from_brick(brick, "pitfall", title_override=context_title)
        items_by_group["pitfall"].append(item)
        item_lookup[brick["brick_id"]] = item
    # 去重 + 排序 + 截断（重复标题/近似正文合并，保留先出现者并继承证明与归属）
    def dedupe(rows: list[dict]) -> list[dict]:
        kept: list[dict] = []
        key_map: dict[str, dict] = {}
        bodies: list[tuple[str, dict]] = []
        for item in rows:
            title_key = _clean_plain_title(item.get("title"))
            body_text = _body_text({"body_md": item.get("body_md")})
            duplicate_of = None
            if title_key and title_key in key_map:
                duplicate_of = key_map[title_key]
            elif body_text:
                for old_text, old_item in bodies:
                    if abs(len(old_text) - len(body_text)) > max(
                            12, len(body_text) // 3):
                        continue
                    ratio = difflib.SequenceMatcher(
                        None, old_text[:360], body_text[:360]).ratio()
                    if ratio >= 0.9:
                        duplicate_of = old_item
                        break
            if duplicate_of is not None:
                stats["dropped_duplicate"] += 1
                if item.get("proof_md") and not (duplicate_of.get("proof_md") or "").strip():
                    duplicate_of["proof_md"] = item["proof_md"]
                if item.get("kp_name") and not duplicate_of.get("kp_name"):
                    duplicate_of["kp_name"] = item["kp_name"]
                    duplicate_of["kp_id"] = item["kp_id"]
                continue
            if title_key:
                key_map[title_key] = item
            if body_text:
                bodies.append((body_text, item))
            kept.append(item)
        return kept

    final_groups: list[dict[str, Any]] = []
    for group in GROUP_ORDER:
        rows = dedupe(items_by_group[group])
        if group == "pitfall":
            rows.sort(key=lambda it: (
                0 if not _is_template_item(it) else 1,
                str(it["lecture"].get("date") or ""),
                str(it["anchor"] or ""),
            ))
        rows = rows[:GROUP_CAPS[group]]
        for item in rows:
            owner = kp_owners.get(item["brick_id"]) or ""
            if owner:
                item["kp_id"] = owner
                item["kp_name"] = kp_names.get(owner, "")
        final_groups.append({
            "key": group,
            "label": GROUP_LABELS[group],
            "count": len(rows),
            "items": rows,
        })
    return final_groups, stats


def _is_template_item(item: dict) -> bool:
    return bool(_is_generic_title(str(item.get("raw_title") or "")))


def _plain_title_text(text: Any) -> str:
    s = str(text or "")
    s = re.sub(r"\$\$\s*\$\$", " ", s)
    s = re.sub(r"\$\$[\s\S]*?\$\$", " ", s)
    s = s.replace("$$", " ")
    s = re.sub(r"\$[^$]*?\$", " ", s)
    if "$" in s:
        s = s.split("$", 1)[0]
    s = re.sub(r"\\\([\s\S]*?\\\)", " ", s)
    s = re.sub(r"\\\[[\s\S]*?\\\]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _short_title(raw: Any, limit: int = 30) -> str:
    text = _plain_title_text(raw)
    match = re.match(
        r"^((?:定义|定理|命题|推论|引理|例题|例|习题|反例)\s*"
        r"[0-9一二三四五六七八九十]+(?:[.．\-]\d+)*)", text)
    prefix = match.group(1) if match else ""
    rest = text[len(prefix):].strip(" ：:、.·-—") if prefix else text
    rest = re.sub(r"^（[^（）]*）$", "", rest).strip()
    rest = re.sub(r"（[^（）]*(?:教材|印刷页|讲义|课堂例题|回放)[^（）]*）", "", rest).strip()
    rest = re.sub(r"^[的之]\s*", "", rest).strip()
    if len(rest) < 2 and prefix:
        rest = ""
    combined = ((prefix + " " + rest) if prefix and rest else (prefix or rest)).strip()
    if len(combined) > limit:
        combined = combined[:limit - 1].rstrip() + "…"
    return combined


# ============================================================ 章节精要 ====
def _build_section_digest(workspace: Any, slug: str, tree: dict,
                          chapter: dict, sec: dict, *,
                          by_kp: dict, overrides: dict,
                          bundle: dict, anchors: dict[str, str],
                          read_map: dict[str, dict],
                          include_excluded: bool,
                          cheatsheet_meta: dict[str, Any]) -> dict[str, Any]:
    sid = str(sec.get("section_id") or "")
    ch_id = str(chapter.get("chapter_id") or "")
    offset = _textbook_offset(tree)
    tb = tree.get("textbook") if isinstance(tree.get("textbook"), dict) else {}
    pdf_file = str(tb.get("pdf_file") or "")
    kp_ids = []
    for raw in sec.get("kp_ids") or []:
        kid = str(raw or "").strip()
        if kid and kid not in kp_ids:
            kp_ids.append(kid)
    selected_kps: list[tuple[str, dict]] = []
    excluded_count = 0
    for kid in kp_ids:
        kp = by_kp.get(kid) if isinstance(by_kp.get(kid), dict) else {}
        scope = str(kp.get("exam_scope") or "")
        if scope == "excluded" and not include_excluded:
            excluded_count += 1
            continue
        kp = dict(kp)
        kp["kp_id"] = kid
        kp["_overrides"] = overrides
        selected_kps.append((kid, kp))
    kp_names = {kid: str(kp.get("name") or kid) for kid, kp in selected_kps}
    anchored = [bundle["bricks"][bid] for bid, anchor_sid in anchors.items()
                if anchor_sid == sid and bid in bundle["bricks"]]
    matched_kps, brick_owner = _match_kps_to_bricks(
        selected_kps, bundle["by_date"], anchored)
    section_bricks: dict[str, dict] = {}
    for brick in anchored:
        section_bricks[brick["brick_id"]] = brick
    by_block = bundle.get("by_block") or {}
    for bricks in matched_kps.values():
        for brick in bricks:
            section_bricks[brick["brick_id"]] = brick
            # 同讲同一小节块内的证明/易错/伴随条目补入阅读上下文
            key = (str(brick.get("_stem") or ""), str(brick.get("_block") or ""))
            for sibling in by_block.get(key, []):
                if _is_substantive(sibling):
                    section_bricks[sibling["brick_id"]] = sibling
    groups, stats = _assemble_section_items(
        list(section_bricks.values()),
        kp_owners=brick_owner,
        kp_names=kp_names)
    item_count = sum(group["count"] for group in groups)
    # KP 清单（含覆盖/缺口与锚点）
    kp_entries: list[dict[str, Any]] = []
    lecture_anchors: dict[str, dict[str, Any]] = {}
    for kid, kp in selected_kps:
        name = str(kp.get("name") or kid)
        dates = _kp_lecture_dates(kid, kp, overrides)
        primary = _pick_lecture_meta(dates[0], kp, overrides, bundle) if dates else {
            "date": "", "title": "", "stem": ""}
        page = _kp_page(sec, kp, tree)
        kind_rank = {"definition": 0, "theorem": 1, "method": 2,
                     "pitfall": 3, "example": 4}
        hits = sorted(matched_kps.get(kid) or [],
                      key=lambda b: (kind_rank.get(str(b.get("kind") or ""), 9),
                                     str(b.get("_date") or ""),
                                     int(b.get("_order") or 0)))
        covered = bool(hits)
        if covered:
            lead = hits[0]
            no = _brick_no(lead.get("brick_id") or "")
            anchor_text = _format_anchor(primary["date"], primary["title"], no)
            brick_nos = [_brick_no(b.get("brick_id") or "") for b in hits]
            gap_reason = ""
            lecture = {"date": primary["date"], "title": primary["title"],
                       "stem": primary["stem"]}
        else:
            brick_nos = []
            page_text = ""
            if page.get("printed_page_start"):
                end = page.get("printed_page_end") or page["printed_page_start"]
                page_text = (f"教材 p.{page['printed_page_start']}"
                             + (f"–{end}" if end != page["printed_page_start"] else ""))
            anchor_parts = [primary["date"], primary["title"], page_text or "暂无对应砖"]
            anchor_text = " · ".join(p for p in anchor_parts if p)
            gap_reason = "关联讲次暂无匹配知识砖（诚实留白，可刷本节题或查讲义）"
            lecture = {"date": primary["date"], "title": primary["title"],
                       "stem": primary["stem"]}
        kp_entries.append({
            "kp_id": kid,
            "name": name,
            "scope": str(kp.get("exam_scope") or ""),
            "priority": str(kp.get("exam_priority") or ""),
            "covered": covered,
            "gap": not covered,
            "gap_reason": gap_reason,
            "anchor": anchor_text,
            "lecture": lecture,
            "page": page,
            "matched_brick_ids": [str(b.get("brick_id") or "") for b in hits],
            "matched_brick_nos": brick_nos,
        })
    # 条目涉及的讲次作为本节的回放/讲义锚点（含 12 月讲义判定）
    for group in groups:
        for item in group["items"]:
            lecture = item.get("lecture") or {}
            key = str(lecture.get("stem") or lecture.get("date") or "")
            if not key:
                continue
            bucket = lecture_anchors.setdefault(key, {
                "date": str(lecture.get("date") or ""),
                "title": str(lecture.get("title") or ""),
                "stem": str(lecture.get("stem") or ""),
                "brick_nos": [],
                "has_video": False,
                "video": {},
            })
            no = str(item.get("brick_no") or "")
            if no and no not in bucket["brick_nos"]:
                bucket["brick_nos"].append(no)
            video = item.get("video") or {}
            if video.get("original_name") and not bucket["video"]:
                bucket["video"] = video
                bucket["has_video"] = True
    lecture_list = sorted(lecture_anchors.values(),
                          key=lambda row: (row["date"], row["stem"]))
    for row in lecture_list:
        row["brick_nos"] = row["brick_nos"][:12]
        if not row["title"]:
            row["title"] = _clean_lecture_title(row.get("stem") or "", "")
    has_december = any(str(row.get("date") or "")[5:7] == "12"
                       for row in lecture_list)
    gap_kps = [row for row in kp_entries if row["gap"]]
    covered_kps = [row for row in kp_entries if row["covered"]]
    scope = str(sec.get("exam_scope") or sec.get("status") or "")
    section_gap = item_count == 0
    gap_note = ""
    if section_gap:
        first_page = sec.get("printed_page_start")
        last_page = sec.get("printed_page_end") or first_page
        page_text = (f"教材 p.{first_page}–{last_page}" if first_page and last_page
                     and last_page != first_page else
                     (f"教材 p.{first_page}" if first_page else "教材页码未知"))
        lecture_text = "、".join(
            f"{r['date']} {r['title']}" for r in lecture_list[:2] if r["date"])
        if not lecture_text:
            seen_lec: set[tuple[str, str]] = set()
            bits: list[str] = []
            for row in kp_entries:
                lecture = row.get("lecture") or {}
                date = str(lecture.get("date") or "")
                title = str(lecture.get("title") or "")
                if not date or (date, title) in seen_lec:
                    continue
                seen_lec.add((date, title))
                bits.append(f"{date} {title}".strip())
            lecture_text = "、".join(bits[:2])
        gap_note = (f"本节暂无匹配到可核验的知识砖（{page_text}"
                    + (f" · 关联讲次：{lecture_text}" if lecture_text else "")
                    + "），已诚实标为缺口，未用跨章无关砖拼凑。")
    read_info = read_map.get(sid) or {}
    practice = {
        "practice_total": int(
            sec.get("practice_count") if sec.get("practice_count") is not None
            else len(sec.get("practice_items") or [])),
        "answer_total": int(sec.get("answer_count") or 0),
        "exam_count": int(sec.get("exam_count") or 0),
        "exam_core_count": int(sec.get("exam_core_count") or 0),
        "past_exam_ref_count": int(sec.get("past_exam_ref_count") or 0),
    }
    printed_start = sec.get("printed_page_start")
    printed_end = sec.get("printed_page_end") or printed_start
    phys_start = sec.get("physical_page_start")
    if not isinstance(phys_start, int) and isinstance(printed_start, int):
        phys_start = printed_start - offset
    phys_end = sec.get("physical_page_end")
    if not isinstance(phys_end, int) and isinstance(printed_end, int):
        phys_end = printed_end - offset
    return {
        "section_id": sid,
        "chapter_id": ch_id,
        "chapter_title": str(chapter.get("display_title") or chapter.get("title") or ""),
        "number": str(sec.get("number") or ""),
        "number_int": int(sec.get("number_int") or 0),
        "title": str(sec.get("title") or ""),
        "display_title": str(sec.get("display_title") or sec.get("title") or ""),
        "starred": bool(sec.get("starred")),
        "exam_scope": scope,
        "status": scope,
        "out_of_scope": bool(chapter.get("is_out_of_scope")
                             or scope in ("excluded", "out_of_scope")),
        "excluded_kp_count": excluded_count,
        "kp_total": len(selected_kps),
        "kp_covered": len(covered_kps),
        "gap_kp_count": len(gap_kps),
        "gap": section_gap,
        "gap_note": gap_note,
        "has_december_lecture": has_december,
        "printed_page_start": printed_start,
        "printed_page_end": printed_end,
        "physical_page_start": phys_start,
        "physical_page_end": phys_end,
        "page_offset": offset,
        "textbook_link": {
            "printed_page_start": printed_start,
            "printed_page_end": printed_end,
            "physical_page_start": phys_start,
            "physical_page_end": phys_end,
            "page_offset": offset,
            "offset_verified": bool(tb.get("offset_verified")),
            "pdf_file": pdf_file,
            "pdf_url": "",
            "title": str(tb.get("title") or ""),
        },
        "practice": practice,
        "cheatsheet": cheatsheet_meta,
        "read_status": str(read_info.get("status") or "unseen"),
        "updated_at": str(read_info.get("updated_at") or ""),
        "lecture_anchors": lecture_list,
        "groups": groups,
        "item_count": item_count,
        "stats": stats,
        "kps": kp_entries,
        "gap_kps": gap_kps,
    }


# ============================================================ 已读状态 ====
def read_state_path(workspace: Any) -> Path:
    return Path(workspace.root) / READ_STATE_REL


def load_read_payload(workspace: Any) -> dict[str, Any]:
    payload = _read_json(read_state_path(workspace), {})
    courses = payload.get("courses") if isinstance(payload.get("courses"), dict) else {}
    return {
        "schema_version": str(payload.get("schema_version") or SCHEMA_VERSION),
        "updated_at": str(payload.get("updated_at") or ""),
        "courses": courses,
    }


def course_read_state(workspace: Any, slug: str) -> dict[str, dict]:
    """返回该课程各小节的读取状态：section_id -> {status, updated_at}。"""
    payload = load_read_payload(workspace)
    course = payload["courses"].get(str(slug or "")) or {}
    sections = course.get("sections") if isinstance(course, dict) else {}
    out: dict[str, dict] = {}
    if not isinstance(sections, dict):
        return out
    for sid, row in sections.items():
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "unseen")
        if status not in READ_STATUSES:
            status = "unseen"
        out[str(sid)] = {"status": status,
                         "updated_at": str(row.get("updated_at") or "")}
    return out


def kp_read_state(workspace: Any, slug: str) -> dict[str, Any]:
    workspace.binding(slug)
    sections = course_read_state(workspace, slug)
    payload = load_read_payload(workspace)
    course = payload["courses"].get(str(slug or "")) or {}
    last_viewed = course.get("last_viewed") if isinstance(course, dict) else None
    last_viewed = last_viewed if isinstance(last_viewed, dict) else {}
    skimmed = sorted(sid for sid, row in sections.items()
                     if row["status"] == "skimmed")
    flagged = sorted(sid for sid, row in sections.items()
                     if row["status"] == "flagged")
    return {
        "ok": True,
        "course": slug,
        "sections": sections,
        "skimmed_sections": skimmed,
        "flagged_sections": flagged,
        "skimmed_count": len(skimmed),
        "flagged_count": len(flagged),
        "last_viewed": {
            "chapter_id": str(last_viewed.get("chapter_id") or ""),
            "section_id": str(last_viewed.get("section_id") or ""),
            "updated_at": str(last_viewed.get("updated_at") or ""),
        },
        "updated_at": str(payload.get("updated_at") or ""),
    }


def mark_kp_read(workspace: Any, slug: str, *,
                 section_id: str,
                 status: str = "",
                 chapter_id: str = "",
                 viewed: bool = True) -> dict[str, Any]:
    """更新旁挂 kp_read_state.json（FileLock + 原子写）。

    ``status`` 为空或 "view" 时只记录最后浏览位置；否则校验为
    unseen / skimmed / flagged 并写入。不触碰 mastery / drill_state。
    """
    binding = workspace.binding(slug)
    slug = binding.course_slug
    sid = str(section_id or "").strip()
    if not sid:
        raise ValueError("缺少 section_id 参数。")
    status_raw = str(status or "").strip().lower()
    if status_raw in ("", "view"):
        new_status = ""
    elif status_raw in READ_STATUSES:
        new_status = status_raw
    else:
        raise ValueError("status 只支持 unseen / skimmed / flagged。")
    tree = _read_json(
        Path(workspace.paths(slug)["knowledge_map_dir"]) / "textbook_tree.json",
        {})
    resolved_chapter = str(chapter_id or "").strip()
    found_section = None
    found_chapter = None
    if isinstance(tree, dict) and isinstance(tree.get("chapters"), list):
        for ch in tree.get("chapters") or []:
            if not isinstance(ch, dict):
                continue
            for sec in ch.get("sections") or []:
                if isinstance(sec, dict) and str(sec.get("section_id") or "") == sid:
                    found_section = sec
                    found_chapter = ch
                    break
            if found_section is not None:
                break
        if found_section is None:
            raise ValueError(f"未知教材小节：{sid!r}。")
        resolved_chapter = str(found_chapter.get("chapter_id") or resolved_chapter)
    elif not resolved_chapter:
        resolved_chapter = sid.split("-", 1)[0]
    path = read_state_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = _now_stamp()
    with FileLock(str(path) + ".lock", tag="kp-read-state", timeout=10.0):
        payload = load_read_payload(workspace)
        courses = payload["courses"]
        course = courses.setdefault(slug, {})
        if not isinstance(course, dict):
            course = {}
            courses[slug] = course
        sections = course.get("sections")
        if not isinstance(sections, dict):
            sections = {}
            course["sections"] = sections
        entry = sections.get(sid)
        entry = dict(entry) if isinstance(entry, dict) else {}
        if new_status:
            entry["status"] = new_status
            entry["updated_at"] = now
        else:
            entry.setdefault("status", "unseen")
        if found_section is not None or "status" in entry:
            sections[sid] = entry
        if viewed:
            course["last_viewed"] = {
                "chapter_id": resolved_chapter,
                "section_id": sid,
                "updated_at": now,
            }
        course["updated_at"] = now
        payload["schema_version"] = SCHEMA_VERSION
        payload["updated_at"] = now
        atomic_write_json(path, payload)
    final_status = str((sections.get(sid) or {}).get("status") or "unseen")
    if final_status not in READ_STATUSES:
        final_status = "unseen"
    return {
        "ok": True,
        "course": slug,
        "section_id": sid,
        "chapter_id": resolved_chapter,
        "read_status": final_status,
        "last_viewed": course.get("last_viewed") or {},
        "updated_at": now,
    }


# ============================================================ 对外端点 ====
def _cheatsheet_meta(workspace: Any, slug: str) -> dict[str, Any]:
    paths = workspace.paths(slug)
    md_path = Path(paths["cheatsheets_dir"]) / f"{slug}_cheatsheet.md"
    meta: dict[str, Any] = {
        "md_available": md_path.is_file(),
        "course": slug,
        "pdf_available": False,
        "pdf_url": "",
        "title": "",
    }
    try:
        from .. import compendiums as compendiums_mod
        rows = compendiums_mod.list_entries(workspace, slug)
    except Exception:  # noqa: BLE001 - 合订本索引缺失不影响精要聚合
        rows = []
    sheets = [row for row in rows if row.get("kind") == "cheatsheet"]
    if sheets:
        pick = next((row for row in sheets if "冲刺" in str(row.get("title") or "")),
                    sheets[0])
        meta["pdf_available"] = True
        meta["pdf_url"] = str(pick.get("pdf_url") or "")
        meta["title"] = str(pick.get("title") or "")
    return meta


def kp_digest(workspace: Any, slug: str, *,
              chapter_id: str = "", section_id: str = "",
              include_excluded: bool = False) -> dict[str, Any]:
    """GET /api/drill/kp_digest 的聚合实现（只读）。"""
    binding = workspace.binding(slug)
    slug = binding.course_slug
    paths = workspace.paths(slug)
    tree = _read_json(Path(paths["knowledge_map_dir"]) / "textbook_tree.json", {})
    if not isinstance(tree, dict) or not isinstance(tree.get("chapters"), list) \
            or not tree.get("chapters"):
        raise ValueError("本课暂无教材目录树（textbook_tree.json），无法生成知识点精要。")
    chapter_id = str(chapter_id or "").strip()
    section_id = str(section_id or "").strip()
    if not chapter_id and not section_id:
        raise ValueError("需要 chapter_id 或 section_id。")
    chapters = [ch for ch in tree.get("chapters") or [] if isinstance(ch, dict)]
    chapters_by_id = {str(ch.get("chapter_id") or ""): ch for ch in chapters}
    target_chapter = None
    target_section = None
    if section_id:
        for ch in chapters:
            for sec in ch.get("sections") or []:
                if isinstance(sec, dict) and str(sec.get("section_id") or "") == section_id:
                    target_chapter = ch
                    target_section = sec
                    break
            if target_section is not None:
                break
        if target_section is None or target_chapter is None:
            raise ValueError(f"未知教材小节：{section_id!r}。")
        chapter_id = str(target_chapter.get("chapter_id") or "")
        scope = "section"
    else:
        target_chapter = chapters_by_id.get(chapter_id)
        if target_chapter is None:
            raise ValueError(f"未知教材章：{chapter_id!r}。")
        scope = "chapter"
    km = _read_json(paths["kp_sources"], {})
    by_kp = km.get("by_kp_id") if isinstance(km, dict) else {}
    by_kp = by_kp if isinstance(by_kp, dict) else {}
    overrides = load_kp_overrides(Path(paths["knowledge_map_dir"]))
    bundle = _course_bundle(workspace, slug)
    anchors = _compute_anchors(tree, bundle)
    read_map = course_read_state(workspace, slug)
    cheatsheet = _cheatsheet_meta(workspace, slug)
    if scope == "section":
        section_rows = [(target_chapter, target_section)]
    else:
        section_rows = [(target_chapter, sec)
                        for sec in target_chapter.get("sections") or []
                        if isinstance(sec, dict)]
    digest_sections = [
        _build_section_digest(
            workspace, slug, tree, ch, sec,
            by_kp=by_kp, overrides=overrides, bundle=bundle,
            anchors=anchors, read_map=read_map,
            include_excluded=bool(include_excluded),
            cheatsheet_meta=cheatsheet)
        for ch, sec in section_rows
    ]
    # 章级未归节 KP（不进具体小节、但属本章知识体系；合并讲次覆盖后一并返回）
    chapter_extra_kps: list[dict[str, Any]] = []
    if scope == "chapter" and target_chapter is not None:
        section_kp_set = {kid for _ch, sec in section_rows
                          for kid in (sec.get("kp_ids") or [])}
        extra_ids: list[str] = []
        for raw in target_chapter.get("kp_ids") or []:
            kid = str(raw or "").strip()
            if kid and kid not in section_kp_set and kid not in extra_ids:
                extra_ids.append(kid)
        extra_sel: list[tuple[str, dict]] = []
        for kid in extra_ids:
            kp = by_kp.get(kid) if isinstance(by_kp.get(kid), dict) else {}
            sep_scope = str(kp.get("exam_scope") or "")
            if sep_scope == "excluded" and not include_excluded:
                continue
            kp = dict(kp)
            kp["kp_id"] = kid
            kp["_overrides"] = overrides
            extra_sel.append((kid, kp))
        if extra_sel:
            ch_section_ids = {str(sec.get("section_id") or "")
                              for _ch, sec in section_rows}
            chapter_anchored = [
                bundle["bricks"][bid] for bid, anchor_sid in anchors.items()
                if anchor_sid in ch_section_ids and bid in bundle["bricks"]]
            extra_matched, extra_owner = _match_kps_to_bricks(
                extra_sel, bundle.get("by_date") or {}, chapter_anchored)
            fallback_sec = {
                "printed_page_start": target_chapter.get("printed_page_start"),
                "printed_page_end": target_chapter.get("printed_page_end"),
                "physical_page_start": target_chapter.get("physical_page_start"),
                "physical_page_end": target_chapter.get("physical_page_end"),
            }
            kind_rank = {"definition": 0, "theorem": 1, "method": 2,
                         "pitfall": 3, "example": 4}
            for kid, kp in extra_sel:
                name = str(kp.get("name") or kid)
                dates = _kp_lecture_dates(kid, kp, overrides)
                primary = _pick_lecture_meta(dates[0], kp, overrides, bundle) \
                    if dates else {"date": "", "title": "", "stem": ""}
                page = _kp_page(fallback_sec, kp, tree)
                hits = sorted(extra_matched.get(kid) or [], key=lambda b: (
                    kind_rank.get(str(b.get("kind") or ""), 9),
                    str(b.get("_date") or ""), int(b.get("_order") or 0)))
                covered = bool(hits)
                page_text = ""
                if page.get("printed_page_start"):
                    end = page.get("printed_page_end") or page["printed_page_start"]
                    page_text = (
                        f"教材 p.{page['printed_page_start']}"
                        + (f"–{end}" if end != page["printed_page_start"] else ""))
                if covered:
                    lead = hits[0]
                    anchor_text = _format_anchor(
                        primary["date"], primary["title"],
                        _brick_no(lead.get("brick_id") or ""))
                else:
                    anchor_text = " · ".join(p for p in (
                        primary["date"], primary["title"],
                        page_text or "暂无对应砖") if p)
                chapter_extra_kps.append({
                    "kp_id": kid,
                    "name": name,
                    "scope": str(kp.get("exam_scope") or ""),
                    "priority": str(kp.get("exam_priority") or ""),
                    "covered": covered,
                    "gap": not covered,
                    "gap_reason": "" if covered else
                    "关联讲次暂无匹配知识砖（诚实留白，可查讲义或刷章题）",
                    "anchor": anchor_text,
                    "lecture": {"date": primary["date"],
                                "title": primary["title"],
                                "stem": primary["stem"]},
                    "page": page,
                    "matched_brick_ids": [
                        str(b.get("brick_id") or "") for b in hits],
                    "matched_brick_nos": [
                        _brick_no(b.get("brick_id") or "") for b in hits],
                })
    tb = tree.get("textbook") if isinstance(tree.get("textbook"), dict) else {}
    textbook_meta = {
        "title": str(tb.get("title") or ""),
        "pdf_file": str(tb.get("pdf_file") or ""),
        "total_pages": tb.get("total_pages"),
        "page_offset": _textbook_offset(tree),
        "offset_formula": str(tb.get("offset_formula") or ""),
        "offset_verified": bool(tb.get("offset_verified")),
        "notes_hint": str(tree.get("notes_hint") or ""),
    }
    chapter_meta = None
    if target_chapter is not None:
        chapter_meta = {
            "chapter_id": str(target_chapter.get("chapter_id") or ""),
            "number": int(target_chapter.get("number") or 0),
            "title": str(target_chapter.get("title") or ""),
            "display_title": str(target_chapter.get("display_title")
                                 or target_chapter.get("title") or ""),
            "printed_page_start": target_chapter.get("printed_page_start"),
            "printed_page_end": target_chapter.get("printed_page_end"),
            "physical_page_start": target_chapter.get("physical_page_start"),
            "physical_page_end": target_chapter.get("physical_page_end"),
            "exam_scope": str(target_chapter.get("exam_scope")
                              or target_chapter.get("status") or ""),
            "is_out_of_scope": bool(target_chapter.get("is_out_of_scope")),
            "kp_total": sum(sec["kp_total"] for sec in digest_sections),
            "kp_covered": sum(sec["kp_covered"] for sec in digest_sections),
            "gap_kp_count": sum(sec["gap_kp_count"] for sec in digest_sections),
            "sections_total": len(digest_sections),
            "sections_with_bricks": sum(
                1 for sec in digest_sections if not sec["gap"]),
            "skimmed_sections": sum(
                1 for sec in digest_sections
                if sec["read_status"] == "skimmed"),
            "flagged_sections": sum(
                1 for sec in digest_sections
                if sec["read_status"] == "flagged"),
            "extra_kp_total": len(chapter_extra_kps),
            "extra_kp_covered": sum(
                1 for kp in chapter_extra_kps if kp["covered"]),
        }
    summary = {
        "kp_total": sum(sec["kp_total"] for sec in digest_sections),
        "kp_covered": sum(sec["kp_covered"] for sec in digest_sections),
        "gap_kp_count": sum(sec["gap_kp_count"] for sec in digest_sections),
        "item_count": sum(sec["item_count"] for sec in digest_sections),
        "gap_sections": sum(1 for sec in digest_sections if sec["gap"]),
        "has_december_lecture": any(
            sec["has_december_lecture"] for sec in digest_sections),
        "extra_kp_total": len(chapter_extra_kps),
        "extra_kp_covered": sum(
            1 for kp in chapter_extra_kps if kp["covered"]),
    }
    return {
        "ok": True,
        "course": slug,
        "scope": scope,
        "chapter_id": chapter_id,
        "section_id": section_id,
        "include_excluded": bool(include_excluded),
        "generated_at": _now_stamp(),
        "textbook": textbook_meta,
        "cheatsheet": cheatsheet,
        "chapter": chapter_meta,
        "sections": digest_sections,
        "chapter_extra_kps": chapter_extra_kps,
        "summary": summary,
    }


def section_lecture_summary(workspace: Any, slug: str,
                            tree: dict | None = None) -> dict[str, dict[str, Any]]:
    """给 tree_view 用的轻量小节摘要：有效 KP 数 / 12 月讲义 / 已读状态。

    返回 section_id -> {kp_count, has_december_lecture, read_status, updated_at}。
    """
    paths = workspace.paths(slug)
    tree = tree if isinstance(tree, dict) else _read_json(
        Path(paths["knowledge_map_dir"]) / "textbook_tree.json", {})
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(tree, dict) or not isinstance(tree.get("chapters"), list):
        return out
    km = _read_json(paths["kp_sources"], {})
    by_kp = km.get("by_kp_id") if isinstance(km, dict) else {}
    by_kp = by_kp if isinstance(by_kp, dict) else {}
    overrides = load_kp_overrides(Path(paths["knowledge_map_dir"]))
    bundle = _course_bundle(workspace, slug)
    anchors = _compute_anchors(tree, bundle)
    anchor_dates: dict[str, set[str]] = collections.defaultdict(set)
    for bid, sid in anchors.items():
        brick = bundle["bricks"].get(bid)
        if brick and brick.get("_date"):
            anchor_dates[sid].add(str(brick["_date"]))
    read_map = course_read_state(workspace, slug)
    for ch in tree.get("chapters") or []:
        if not isinstance(ch, dict):
            continue
        for sec in ch.get("sections") or []:
            if not isinstance(sec, dict):
                continue
            sid = str(sec.get("section_id") or "")
            if not sid:
                continue
            kp_ids = [str(k) for k in sec.get("kp_ids") or [] if str(k)]
            effective = 0
            dates: set[str] = set(anchor_dates.get(sid) or set())
            for kid in kp_ids:
                kp = by_kp.get(kid) if isinstance(by_kp.get(kid), dict) else {}
                if str(kp.get("exam_scope") or "") == "excluded":
                    continue
                effective += 1
                dates.update(_kp_lecture_dates(kid, kp, overrides))
            read_info = read_map.get(sid) or {}
            status = str(read_info.get("status") or "unseen")
            if status not in READ_STATUSES:
                status = "unseen"
            out[sid] = {
                "kp_count": effective,
                "kp_total": len(kp_ids),
                "excluded_kp_count": len(kp_ids) - effective,
                "has_december_lecture": any(d[5:7] == "12" for d in dates if len(d) >= 7),
                "read_status": status,
                "updated_at": str(read_info.get("updated_at") or ""),
            }
    return out
