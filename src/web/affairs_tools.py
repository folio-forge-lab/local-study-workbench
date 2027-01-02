# -*- coding: utf-8 -*-
"""事务与监控的通用只读面板与智能解析（无模型依赖的确定性实现）。

* ``parse_notice``：整段通知 / 口语指令 -> 结构化字段预览（默认 300 秒有效）；
* ``confirm_notice``：核对通过后写入 DDL；
* ``latest_brief``：晨间简报最新快照；
* ``notify_detail``：通知队列逐条明细；
* ``sync_summary``：外部脚本 / 插件按通用 Schema 上报的轮询摘要。
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from ..common.atomic import atomic_write_json
from ..common.locking import FileLock
from ..notifier.queue import list_queue
from ..planner.ddl import add_ddl

PARSE_TTL_SEC = 300
PARSE_FILE = Path("state") / "affairs_parse.json"
SYNC_FILE = Path("state") / "sync_status.json"
DATE_RE = re.compile(r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})日?")
MONTH_DAY_RE = re.compile(r"(\d{1,2})月(\d{1,2})日")
TIME_RE = re.compile(r"(?:^|[^\d])([01]?\d|2[0-3])[:：]([0-5]\d)(?!\d)")
REL_DAY_RE = re.compile(r"(今天|明天|后天|今晚|明晚|今早|明早)")
REL_DAY_OFFSET = {"今天": 0, "明天": 1, "后天": 2,
                  "今晚": 0, "明晚": 1, "今早": 0, "明早": 1}
CN_CLOCK_RE = re.compile(
    r"(?P<period>凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里)?\s*"
    r"(?P<hour>[0-2]?\d)\s*(?:点|时)\s*"
    r"(?:(?P<half>半)|(?P<quarter>一刻)|(?P<minute>\d{1,2})\s*分?)?")
WEEKDAY_RE = re.compile(r"(下{0,1})(?:周|星期|礼拜)([一二三四五六日天])")
DAYS_LATER_RE = re.compile(r"(\d{1,2})\s*天(?:之)?内")
PLACE_RE = re.compile(r"(?:地点|教室|考场)[:：\s]*([^\s，。,；;、]{2,24})")
PERIOD_PATTERN = r"(?:凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里)"
CLOCK_PATTERN = (
    PERIOD_PATTERN + r"?\s*(?:"
    r"(?:[01]?\d|2[0-3])\s*[:：]\s*[0-5]\d"
    r"|(?:[0-2]?\d)\s*(?:点|时)\s*(?:半|一刻|\d{1,2}\s*分?)?"
    r")")
RANGE_SEP_PATTERN = r"(?:-|—|–|~|～|至|到)"
MID_DATE_PATTERN = (
    r"(?:20\d{2}[-/年]\d{1,2}[-/月]\d{1,2}日?"
    r"|\d{1,2}月\d{1,2}日"
    r"|今天|明天|后天|今晚|明晚|今早|明早)")
CLOCK_RANGE_RE = re.compile(
    r"(?P<left>" + CLOCK_PATTERN + r")\s*" + RANGE_SEP_PATTERN
    + r"\s*(?P<mid>" + MID_DATE_PATTERN + r")?\s*"
    + r"(?P<right>" + CLOCK_PATTERN + r")")
LEADING_RANGE_RE = re.compile(
    r"^\s*" + CLOCK_RANGE_RE.pattern + r"\s*(?:之?前|以前|截止)?\s*")
CLOCK_HM_RE = re.compile(
    r"(凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里)?\s*"
    r"([01]?\d|2[0-3])\s*[:：]\s*([0-5]\d)")
KIND_RULES = (
    ("exam", ("考试", "测验", "期中", "期末", "quiz", "小测")),
    ("homework", ("作业", "提交", "上交", "截止", "报告", "实验", "论文")),
    ("registration", ("报名", "选课", "确认", "登记")),
)
REPEAT_RULES = (
    ("daily", ("每天", "每日")),
    ("weekly", ("每周", "每星期", "每礼拜")),
    ("monthly", ("每月",)),
)
TITLE_PREFIX_RE = re.compile(
    r"^(?:【[^】]*】|\[[^\]]*\])?\s*(?:提醒我|帮我|记得|请|通知)\s*[:：]?\s*")
LEADING_DATE_RE = re.compile(
    r"^\s*(?:(?:20\d{2}[-/年]\d{1,2}[-/月]\d{1,2}日?)"
    r"|(?:\d{1,2}月\d{1,2}日)"
    r"|(?:今天|明天|后天|今晚|明晚|今早|明早)"
    r"|(?:每?下{0,1}(?:周|星期|礼拜)[一二三四五六日天])"
    r"|(?:\d{1,2}\s*天(?:之)?内))\s*")
LEADING_TIME_RE = re.compile(
    r"^\s*(?:(?:凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里)?\s*"
    r"(?:(?:\d{1,2})[:：]\d{2}"
    r"|(?:[0-2]?\d)\s*(?:点|时)\s*(?:半|一刻|\d{1,2}\s*分?)?))"
    r"\s*(?:之?前|以前|截止)?\s*")
WEEKDAY_INDEX = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4,
                 "六": 5, "日": 6, "天": 6}


class AffairsToolError(ValueError):
    """可直接展示给用户的解析 / 确认错误。"""


def _now(now: datetime | None) -> datetime:
    return now or datetime.now()


def _stamp(moment: datetime) -> str:
    return moment.astimezone().isoformat(timespec="seconds")


def _naive_pair(left: datetime, right: datetime) -> tuple[datetime, datetime]:
    if (left.tzinfo is None) != (right.tzinfo is None):
        return left.replace(tzinfo=None), right.replace(tzinfo=None)
    return left, right


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _norm(text: Any) -> str:
    return re.sub(r"[\s（）()【】\[\]_\-·.，,。;；:：/]+", "",
                  str(text or "")).casefold()


# ------------------------------------------------------------ 智能解析 ----
def _match_course(workspace, text: str) -> tuple[str, str]:
    """返回 (slug, 命中的原文)；按最长匹配选择课程。"""
    haystack = _norm(text)
    best: tuple[int, str, str] = (0, "", "")
    for binding in workspace.courses:
        for raw in (binding.display_name, binding.course_slug,
                    binding.prefix):
            needle = _norm(raw)
            if len(needle) < 2 or needle not in haystack:
                continue
            if len(needle) > best[0]:
                best = (len(needle), binding.course_slug, str(raw))
    return best[1], best[2]


def _match_kind(text: str) -> str:
    folded = str(text or "").casefold()
    for kind, tokens in KIND_RULES:
        if any(token.casefold() in folded for token in tokens):
            return kind
    return "notice"


def _match_repeat(text: str) -> str:
    for repeat, tokens in REPEAT_RULES:
        if any(token in text for token in tokens):
            return repeat
    return ""


def _extract_date(text: str, now: datetime,
                  warnings: list[str]) -> tuple[str, bool]:
    date_text = ""
    matched_relative = False
    match = DATE_RE.search(text)
    if match:
        year, month, day = (int(part) for part in match.groups())
        try:
            date_text = datetime(year, month, day).date().isoformat()
        except ValueError:
            warnings.append("识别到的日期不合法，请手动确认。")
    if not date_text:
        match = MONTH_DAY_RE.search(text)
        if match:
            month, day = int(match.group(1)), int(match.group(2))
            try:
                candidate = datetime(now.year, month, day).date()
                if candidate < now.date():
                    candidate = datetime(now.year + 1, month, day).date()
                date_text = candidate.isoformat()
            except ValueError:
                warnings.append("识别到的日期不合法，请手动确认。")
    if not date_text:
        match = REL_DAY_RE.search(text)
        if match:
            offset = REL_DAY_OFFSET[match.group(1)]
            date_text = (now.date() + timedelta(days=offset)).isoformat()
            matched_relative = True
    if not date_text:
        match = WEEKDAY_RE.search(text)
        if match:
            next_week = match.group(1) == "下"
            target = WEEKDAY_INDEX[match.group(2)]
            delta = (target - now.weekday()) % 7
            if next_week:
                delta += 7
            date_text = (now.date() + timedelta(days=delta)).isoformat()
            matched_relative = True
    if not date_text:
        match = DAYS_LATER_RE.search(text)
        if match:
            date_text = (now.date() + timedelta(
                days=int(match.group(1)))).isoformat()
            matched_relative = True
    return date_text, matched_relative


def _apply_period(hour: int, period: str) -> int:
    if period in ("下午", "晚上", "傍晚", "夜里") and hour < 12:
        return hour + 12
    if period == "中午" and hour < 6:
        return hour + 12
    if period == "凌晨" and hour == 12:
        return 0
    return hour


def _clock_parts(text: str) -> tuple[int, int, str] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    match = CLOCK_HM_RE.fullmatch(raw)
    if match:
        return (int(match.group(2)), int(match.group(3)),
                match.group(1) or "")
    clock = CN_CLOCK_RE.fullmatch(raw)
    if not clock:
        return None
    hour = int(clock.group("hour"))
    if clock.group("half"):
        minute = 30
    elif clock.group("quarter"):
        minute = 15
    elif clock.group("minute") is not None:
        minute = int(clock.group("minute"))
    else:
        minute = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute, clock.group("period") or ""


def _extract_time_range(text: str
                        ) -> tuple[str, str, bool, str] | None:
    """识别时间区间（如 10:10-12:00、14:00~16:30、上午9点至11点）。

    返回 (开始 HH:MM, 结束 HH:MM, 结束是否跨到次日, 区间内显式结束日期原文)。
    """
    match = CLOCK_RANGE_RE.search(text)
    if not match:
        return None
    left = _clock_parts(match.group("left"))
    right = _clock_parts(match.group("right"))
    if left is None or right is None:
        return None
    lh, lm, lperiod = left
    rh, rm, rperiod = right
    explicit_end_period = rperiod
    if not rperiod and lperiod:
        rperiod = lperiod
    lh = _apply_period(lh, lperiod)
    rh = _apply_period(rh, rperiod)
    lmin = lh * 60 + lm
    rmin = rh * 60 + rm
    rollover = False
    if rmin <= lmin:
        adjusted = (rh + 12) * 60 + rm
        if not explicit_end_period and rh < 12 and adjusted > lmin:
            rmin = adjusted
        else:
            rollover = True
    return (f"{lmin // 60:02d}:{lmin % 60:02d}",
            f"{rmin // 60:02d}:{rmin % 60:02d}", rollover,
            match.group("mid") or "")


def _extract_time_point(text: str) -> str:
    """识别单个时刻（中文钟点优先，其次 HH:MM），返回 HH:MM 或空串。"""
    clock = CN_CLOCK_RE.search(text)
    if clock:
        hour = int(clock.group("hour"))
        if clock.group("half"):
            minute = 30
        elif clock.group("quarter"):
            minute = 15
        elif clock.group("minute") is not None:
            minute = int(clock.group("minute"))
        else:
            minute = 0
        hour = _apply_period(hour, clock.group("period") or "")
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return f"{hour:02d}:{minute:02d}"
    match = TIME_RE.search(text)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
        before = text[max(0, match.start() - 4):match.start()]
        if re.search(r"(下午|晚上|傍晚|夜里)", before) and hour < 12:
            hour += 12
        elif "中午" in before and hour < 6:
            hour += 12
        return f"{hour:02d}:{minute:02d}"
    return ""


def _extract_schedule(text: str, now: datetime
                      ) -> tuple[str, str, bool, list[str]]:
    """返回 (start_at, due, 是否含具体时间, warnings)。"""
    warnings: list[str] = []
    date_text, matched_relative = _extract_date(text, now, warnings)
    window = _extract_time_range(text)
    if window is not None:
        start_hm, end_hm, rollover, mid_date = window
        if not date_text:
            date_text = now.date().isoformat()
            warnings.append("只识别到时间，日期按今天处理。")
        end_date_text = date_text
        explicit_end_date = ""
        if mid_date:
            explicit_end_date, _rel = _extract_date(mid_date, now, warnings)
        if explicit_end_date:
            end_date_text = explicit_end_date
        elif rollover:
            try:
                end_date = (datetime.fromisoformat(date_text).date()
                            + timedelta(days=1))
                end_date_text = end_date.isoformat()
            except ValueError:
                pass
        return (f"{date_text} {start_hm}", f"{end_date_text} {end_hm}",
                True, warnings)
    time_text = _extract_time_point(text)
    if not date_text and time_text:
        date_text = now.date().isoformat()
        warnings.append("只识别到时间，日期按今天处理。")
    if date_text and time_text:
        return "", f"{date_text} {time_text}", True, warnings
    if date_text:
        return "", date_text, False, warnings
    if matched_relative:
        warnings.append("未识别到具体截止时间，请手动补充。")
    return "", "", False, warnings


def _strip_title_when(text: str) -> str:
    """剥离标题开头的日期 / 具体时刻 / 时间区间短语（如「明天晚上8点」「上午9点至11点」）。"""
    value = str(text or "").strip()
    for _ in range(4):
        changed = False
        for pattern in (LEADING_DATE_RE, LEADING_RANGE_RE, LEADING_TIME_RE):
            match = pattern.match(value)
            if not match or not match.group(0).strip():
                continue
            rest = value[match.end():].lstrip(" ,，:：-—")
            value = rest
            changed = True
            if not value:
                break
        if not changed:
            break
    return value.strip()


def _extract_title(text: str) -> str:
    for line in str(text or "").splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if not line:
            continue
        line = TITLE_PREFIX_RE.sub("", line).strip()
        line = _strip_title_when(line)
        line = TITLE_PREFIX_RE.sub("", line).strip()
        if line:
            return line[:80]
    return str(text or "").strip()[:80]


def parse_fields(workspace, text: str, *,
                 now: datetime | None = None) -> dict[str, Any]:
    moment = _now(now)
    body = str(text or "").strip()
    if not body:
        raise AffairsToolError("请先粘贴通知或输入口语指令。")
    title = _extract_title(body)
    course, course_hint = _match_course(workspace, body)
    start_at, due, has_time, warnings = _extract_schedule(body, moment)
    kind = _match_kind(body)
    place_match = PLACE_RE.search(body)
    place = place_match.group(1).strip() if place_match else ""
    repeat = _match_repeat(body)
    if not due:
        warnings.append("未识别到截止时间；确认前请手动填写。")
    if not course:
        warnings.append("未匹配到既有空间；可留空或手动选择。")
    confidence = 0.2
    if due:
        confidence += 0.45
    if course:
        confidence += 0.25
    if kind != "notice":
        confidence += 0.1
    fields = {
        "title": title or "新待办",
        "course": course,
        "course_hint": course_hint,
        "start_at": start_at,
        "due": due,
        "kind": kind,
        "place": place,
        "note": body[:2000],
        "repeat": repeat,
        "time_precision": ("exact" if has_time
                           else "date_only" if due else ""),
        "source_label": "smart-parse",
    }
    return {
        "fields": fields,
        "confidence": round(min(1.0, confidence), 2),
        "warnings": warnings,
        "parsed_at": _stamp(moment),
        "text": body[:4000],
    }


# -------------------------------------------------------- 待确认存储 ----
def _parse_path(workspace) -> Path:
    return Path(workspace.root) / PARSE_FILE


def _load_pending(workspace) -> dict[str, Any]:
    payload = _read_json(_parse_path(workspace), {})
    if not isinstance(payload, dict):
        return {"schema_version": "1.0", "pending": []}
    pending = [dict(item) for item in payload.get("pending") or []
               if isinstance(item, dict)]
    return {"schema_version": "1.0", "pending": pending}


def _save_pending(workspace, payload: dict[str, Any]) -> None:
    atomic_write_json(_parse_path(workspace), {
        "schema_version": "1.0",
        "updated_at": _stamp(_now(None)),
        "pending": payload.get("pending") or [],
    })


def pending_parse_count(workspace) -> int:
    return len(_load_pending(workspace)["pending"])


def parse_notice(workspace, text: str, *, now: datetime | None = None,
                 ttl_sec: int = PARSE_TTL_SEC) -> dict[str, Any]:
    moment = _now(now)
    result = parse_fields(workspace, text, now=moment)
    token = "parse-" + secrets.token_hex(8)
    expires = moment + timedelta(seconds=max(1, int(ttl_sec)))
    record = {
        "token": token,
        "created_at": _stamp(moment),
        "expires_at": _stamp(expires),
        "semester": str(getattr(workspace, "semester_id", "") or ""),
        "fields": result["fields"],
        "text": result["text"],
        "confidence": result["confidence"],
        "warnings": result["warnings"],
    }
    path = _parse_path(workspace)
    with FileLock(str(path) + ".lock", tag="affairs-parse", timeout=10.0):
        payload = _load_pending(workspace)
        alive = []
        for item in payload["pending"]:
            try:
                expires = datetime.fromisoformat(str(item.get("expires_at")))
                left, right = _naive_pair(expires, moment)
                if left > right:
                    alive.append(item)
            except (TypeError, ValueError):
                continue
        alive.append(record)
        payload["pending"] = alive[-20:]
        _save_pending(workspace, payload)
    return {
        "ok": True,
        "token": token,
        "expires_at": record["expires_at"],
        "ttl_sec": max(1, int(ttl_sec)),
        "fields": result["fields"],
        "confidence": result["confidence"],
        "warnings": result["warnings"],
    }


ALLOWED_OVERRIDES = ("title", "course", "start_at", "due", "kind", "place",
                     "note", "repeat")


def confirm_notice(workspace, token: str, *,
                   overrides: Mapping[str, Any] | None = None,
                   now: datetime | None = None) -> dict[str, Any]:
    moment = _now(now)
    wanted = str(token or "").strip()
    if not wanted:
        raise AffairsToolError("缺少确认令牌，请重新解析。")
    path = _parse_path(workspace)
    with FileLock(str(path) + ".lock", tag="affairs-parse", timeout=10.0):
        payload = _load_pending(workspace)
        record = next((item for item in payload["pending"]
                       if item.get("token") == wanted), None)
        if record is None:
            raise AffairsToolError("确认信息不存在或已过期，请重新解析。")
        try:
            expires = datetime.fromisoformat(str(record.get("expires_at")))
        except (TypeError, ValueError):
            expires = moment - timedelta(seconds=1)
        left, right = _naive_pair(expires, moment)
        if left <= right:
            payload["pending"] = [item for item in payload["pending"]
                                  if item.get("token") != wanted]
            _save_pending(workspace, payload)
            raise AffairsToolError(
                "核对已超过 300 秒有效期，请重新解析后再确认。")
        fields = dict(record.get("fields") or {})
        for key, value in (overrides or {}).items():
            if key in ALLOWED_OVERRIDES and value is not None:
                fields[key] = str(value).strip()
        if not fields.get("title"):
            raise AffairsToolError("标题不能为空。")
        if not fields.get("due"):
            raise AffairsToolError("截止时间不能为空。")
        item = add_ddl(
            Path(workspace.root) / "ddls.json",
            course=fields.get("course") or "",
            title=fields.get("title") or "",
            due=fields.get("due") or "",
            start_at=fields.get("start_at") or "",
            kind=fields.get("kind") or "",
            place=fields.get("place") or "",
            note=fields.get("note") or "",
            repeat=fields.get("repeat") or "",
            semester=str(getattr(workspace, "semester_id", "") or ""),
            source_label=fields.get("source_label") or "smart-parse",
            time_precision=fields.get("time_precision") or "")
        payload["pending"] = [entry for entry in payload["pending"]
                              if entry.get("token") != wanted]
        _save_pending(workspace, payload)
    return {"ok": True, "item": item, "fields": fields}


# ------------------------------------------------------------ 只读面板 ----
def latest_brief(workspace, *, limit: int = 4000) -> dict[str, Any]:
    folder = Path(workspace.root) / "briefs"
    files = sorted(folder.glob("morning_brief_*.md")) if folder.is_dir() else []
    if not files:
        return {"exists": False, "name": "", "generated_at": "",
                "markdown": "", "text": "",
                "hint": "还没有晨间简报；可在「事务与监控」点「生成今日简报」。"}
    path = files[-1]
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        mtime = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    except OSError:
        return {"exists": False, "name": "", "generated_at": "",
                "markdown": "", "text": "", "hint": "简报文件暂时不可读。"}
    return {
        "exists": True,
        "name": path.name,
        "generated_at": mtime.isoformat(timespec="seconds"),
        "markdown": text[:max(0, limit)],
        "text": text[:max(0, limit)],
    }


def _status_bucket(status: str) -> str:
    status = str(status or "").lower()
    if status == "sent":
        return "sent"
    if status in ("dropped", "skipped", "archived"):
        return "dropped"
    if status in ("failed",):
        return "failed"
    return "queued"


def notify_detail(workspace, *, limit: int = 60) -> dict[str, Any]:
    items = list_queue(workspace.root)
    counts = {"total": len(items), "queued": 0, "sent": 0, "dropped": 0,
              "failed": 0}
    rows = []
    for item in items:
        bucket = _status_bucket(item.get("status"))
        counts[bucket] = counts.get(bucket, 0) + 1
        content = str(item.get("content") or "").replace("\r", " ")
        rows.append({
            "id": item.get("id"),
            "status": item.get("status") or "pending",
            "bucket": bucket,
            "priority": item.get("priority") or "normal",
            "origin": item.get("origin") or "",
            "tag": item.get("tag") or "",
            "timestamp": item.get("timestamp") or "",
            "updated": item.get("updated") or item.get("sent_at") or "",
            "preview": content[:240],
            "content": content[:4000],
            "last_error": item.get("last_error") or "",
            "last_cause": item.get("last_cause") or "",
        })
    rows.sort(key=lambda row: (str(row.get("updated") or ""),
                               str(row.get("timestamp") or ""),
                               str(row.get("id") or "")), reverse=True)
    return {"counts": counts, "items": rows[:max(0, limit)]}


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_sync_entry(raw: Mapping[str, Any]) -> dict[str, Any]:
    highlights = raw.get("highlights") or raw.get("alerts") or []
    if isinstance(highlights, str):
        highlights = [highlights]
    return {
        "source": str(raw.get("source") or raw.get("name") or "external"),
        "status": str(raw.get("status") or "unknown"),
        "last_run_at": str(raw.get("last_run_at")
                          or raw.get("last_poll_at") or ""),
        "next_run_at": str(raw.get("next_run_at") or ""),
        "items_found": int(raw.get("items_found") or 0),
        "new_items": _optional_int(
            raw.get("new_items", raw.get("new_count", raw.get("fresh")))),
        "unread": _optional_int(raw.get("unread")),
        "summary": str(raw.get("summary") or raw.get("message") or ""),
        "highlights": [str(item)[:200] for item in highlights][:8],
    }


def sync_summary(workspace) -> dict[str, Any]:
    """读取通用 ``state/sync_status.json``；宿主不绑定任何具体协议。"""
    path = Path(workspace.root) / SYNC_FILE
    payload = _read_json(path, {}) if path.is_file() else {}
    entries: list[dict[str, Any]] = []
    updated_at = ""
    if isinstance(payload, Mapping):
        updated_at = str(payload.get("updated_at") or "")
        raw_items = payload.get("sources")
        if isinstance(raw_items, list):
            entries = [_normalize_sync_entry(item)
                       for item in raw_items if isinstance(item, Mapping)]
        elif payload:
            entries = [_normalize_sync_entry(payload)]
    rules = _read_json(Path(workspace.root) / "watch_rules.json", {})
    events = _read_json(Path(workspace.root) / "watch_events.json", {})
    event_items = events.get("events") if isinstance(events, Mapping) else []
    event_items = event_items if isinstance(event_items, list) else []
    return {
        "schema_version": "1.0",
        "updated_at": updated_at,
        "entries": entries,
        "watch": {
            "enabled": bool(rules.get("enabled")) if isinstance(rules, Mapping)
            else False,
            "targets": len(rules.get("targets") or [])
            if isinstance(rules, Mapping) else 0,
            "recent_events": len(event_items),
        },
        "hint": "" if entries else
        "外部脚本或插件可在 state/sync_status.json 按通用 Schema 上报轮询摘要。",
    }


