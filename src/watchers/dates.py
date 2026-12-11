# -*- coding: utf-8 -*-
"""通用中英文日期 / 截止时间提取（纯标准库，无模型依赖）。"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

EN_MONTHS = {
    month: index for index, month in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun",
         "jul", "aug", "sep", "oct", "nov", "dec"], 1)
}

DEADLINE_HINT_RE = re.compile(
    r"(截止时间|截止|到期|截收|结束时间|提交时间|考试时间|报名|"
    r"due\s*date|deadline|due|until)", re.I)

TIME_TAIL = (
    r"(?:[^0-9上下午晚中]{0,8}(?P<ampre>上午|下午|中午|晚上|傍晚)?\s*"
    r"(?P<hh>\d{1,2})[:：](?P<mi>\d{2})\s*"
    r"(?P<ampost>上午|下午|中午|晚上|傍晚|AM|PM|am|pm)?)?")

PATTERN_YMD = re.compile(
    r"(?<!\d)(?P<y>\d{4})\s*[-/.年]\s*(?P<m>\d{1,2})\s*[-/.月]\s*"
    r"(?P<d>\d{1,2})\s*日?" + TIME_TAIL)
PATTERN_MDY = re.compile(
    r"(?<!\d)(?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4})" + TIME_TAIL)
PATTERN_EN_MDY = re.compile(
    r"(?P<mon>[A-Za-z]{3,9})\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?,?\s*"
    r"(?P<y>\d{4})" + TIME_TAIL, re.I)
PATTERN_EN_DMY = re.compile(
    r"(?<!\d)(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+(?P<mon>[A-Za-z]{3,9})\.?,?\s*"
    r"(?P<y>\d{4})" + TIME_TAIL, re.I)
PATTERN_MD_CJK = re.compile(
    r"(?<!\d)(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*日?号?" + TIME_TAIL)
PATTERN_MD_SLASH = re.compile(
    r"(?<!\d)(?P<m>\d{1,2})[-/](?P<d>\d{1,2})(?!\d|[-/]\d)" + TIME_TAIL)

_INFER_WINDOW_DAYS = 180


def _hour_minute(groups: dict) -> tuple[int, int] | None:
    raw_hour, raw_minute = groups.get("hh"), groups.get("mi")
    if not raw_hour or not raw_minute:
        return None
    try:
        hour, minute = int(raw_hour), int(raw_minute)
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    tag = str(groups.get("ampost") or groups.get("ampre") or "").lower()
    if tag in ("下午", "晚上", "傍晚", "pm") and hour < 12:
        hour += 12
    elif tag in ("上午", "am") and hour == 12:
        hour = 0
    return hour, minute


def _build_date(year: int, month: int, day: int, groups: dict,
                with_time: bool) -> datetime | None:
    try:
        base = datetime(year, month, day)
    except ValueError:
        return None
    hm = _hour_minute(groups)
    if with_time and hm:
        return base.replace(hour=hm[0], minute=hm[1])
    return base.replace(hour=23, minute=59)


def _parse_match(match: re.Match[str], kind: str,
                 now: datetime) -> tuple[str, bool] | None:
    groups = match.groupdict()
    explicit_year = True
    if kind in ("en_mdy", "en_dmy"):
        month = EN_MONTHS.get(str(groups.get("mon") or "")[:3].lower())
        if not month:
            return None
        day = int(groups["d"])
        year = int(groups["y"])
    elif kind == "md":
        month, day = int(groups["m"]), int(groups["d"])
        year = now.year
        explicit_year = False
    else:
        year, month, day = int(groups["y"]), int(groups["m"]), int(groups["d"])
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    with_time = bool(groups.get("hh") and groups.get("mi"))
    due = _build_date(year, month, day, groups, with_time)
    if due is None:
        return None
    if not explicit_year and due.date() < now.date() - timedelta(days=1):
        try:
            candidate = due.replace(year=due.year + 1)
        except ValueError:
            return None
        if (candidate - now) > timedelta(days=_INFER_WINDOW_DAYS):
            return None
        due = candidate
    if with_time:
        return due.strftime("%Y-%m-%d %H:%M"), True
    return due.strftime("%Y-%m-%d"), False


_PATTERNS = (
    ("ymd", PATTERN_YMD),
    ("mdy", PATTERN_MDY),
    ("en_mdy", PATTERN_EN_MDY),
    ("en_dmy", PATTERN_EN_DMY),
    ("md", PATTERN_MD_CJK),
    ("md", PATTERN_MD_SLASH),
)


def extract_due(text: str, now: datetime | None = None) -> str:
    """从任意文本中提取截止时间；返回 ``YYYY-MM-DD[ HH:MM]`` 或空串。

    优先取「截止/截止时间/due/deadline/考试/报名」等提示词之后的日期，
    找不到提示词时回退到文本中的第一个日期。无年份的月日按「今年；
    已过去则顺延到明年」推断（最多顺延 180 天）。
    """
    now = now or datetime.now()
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
    if not raw:
        return ""
    scopes = [raw]
    hint = DEADLINE_HINT_RE.search(raw)
    if hint:
        scopes.insert(0, raw[hint.end(): hint.end() + 80])
    for scope in scopes:
        for kind, pattern in _PATTERNS:
            for match in pattern.finditer(scope):
                parsed = _parse_match(match, kind, now)
                if parsed:
                    return parsed[0]
    return ""


def parse_due(value: str) -> datetime | None:
    """解析契约中的 due 字符串（带时间或仅日期，日期补到当日 23:59）。"""
    raw = str(value or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if fmt == "%Y-%m-%d":
            return parsed.replace(hour=23, minute=59)
        return parsed
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def due_is_past(due: str, now: datetime | None = None) -> bool:
    parsed = parse_due(due)
    if parsed is None:
        return False
    return parsed < (now or datetime.now())


def normalize_published(raw: str) -> str:
    """把 RSS/Atom/GitHub 的发布时间归一为 ``YYYY-MM-DD``；失败时保留原文。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        return parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError, IndexError):
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    match = re.search(
        r"(?<!\d)(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})", text)
    if match:
        return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}-" \
               f"{int(match.group(3)):02d}"
    return text[:40]
