# -*- coding: utf-8 -*-
"""资讯与公告聚合：目录、条目、订阅与加待办状态。

状态文件统一落在 ``<工作区>/state/``：

* ``feed_catalog.json``       分组 / 信源 / quick_links（首次从示例初始化）
* ``feed_items.json``         同步后的条目（首次从示例初始化）
* ``feed_subscriptions.json`` 用户订阅勾选
* ``feed_added.json``         已加待办的条目映射（去重）
* ``feed_read.json``          已阅收纳（按条目 id 持久化，同步不覆盖）

样例文件位于插件目录 ``feed_*.example.json``，只含中性示例数据。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from src.common.atomic import atomic_write_json
from src.common.locking import FileLock
from src.common.workspace import Workspace
from src.watchers.dates import parse_due

PLUGIN_ID = "info_feed"
SCHEMA_VERSION = "1.0"
STATE_DIR = Path("state")
CATALOG_FILE = STATE_DIR / "feed_catalog.json"
ITEMS_FILE = STATE_DIR / "feed_items.json"
SUBS_FILE = STATE_DIR / "feed_subscriptions.json"
ADDED_FILE = STATE_DIR / "feed_added.json"
READ_FILE = STATE_DIR / "feed_read.json"
EXAMPLE_CATALOG = "feed_catalog.example.json"
EXAMPLE_ITEMS = "feed_items.example.json"
CATEGORIES = ("教务", "学术", "就业", "活动", "通知", "其他")
SOURCE_TYPES = {"web": "网页", "rss": "RSS", "local_push": "本地推送"}
QUICK_TYPES = ("calendar_widget", "link", "widget")
RECENT_DAYS = 14
MAX_ITEMS = 5000
MAX_TEXT = 4000
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")

# ------------------------------------------------------------ 通知通道 ----
CHANNEL_COURSE = "course_site"
CHANNEL_EMAIL = "email"
NOTIFY_CHANNELS = (CHANNEL_COURSE, CHANNEL_EMAIL)
CHANNEL_LABELS = {CHANNEL_COURSE: "教学网", CHANNEL_EMAIL: "邮箱"}
CHANNEL_MERGED_LABEL = "教学网 · 邮件同步"
NOTIFY_GROUP_ID = "notify"
NOTIFY_GROUP_NAME = "学习通知"
NOTIFY_SOURCE_IDS = {CHANNEL_COURSE: "notify_course",
                     CHANNEL_EMAIL: "notify_mail"}
NOTIFY_SOURCES = (
    {"id": "notify_course", "name": "教学网通知", "type": "local_push",
     "default_subscribed": True},
    {"id": "notify_mail", "name": "邮箱同步", "type": "local_push",
     "default_subscribed": True},
)
BUILTIN_NOTIFY_SOURCES = {
    "notify_course": {"id": "notify_course", "name": "教学网通知",
                      "type": "local_push",
                      "type_label": SOURCE_TYPES["local_push"],
                      "group_id": NOTIFY_GROUP_ID,
                      "group_name": NOTIFY_GROUP_NAME},
    "notify_mail": {"id": "notify_mail", "name": "邮箱同步",
                    "type": "local_push",
                    "type_label": SOURCE_TYPES["local_push"],
                    "group_id": NOTIFY_GROUP_ID,
                    "group_name": NOTIFY_GROUP_NAME},
}
TIER_ACTION = "action"
TIER_INFO = "info"
TIER_SYSTEM = "system"
TIERS = (TIER_ACTION, TIER_INFO)
ACTION_KINDS = ("assignment", "assignment_update", "graded",
                "content_assign", "exam", "quiz")
ACTION_TEXT_RE = re.compile(
    r"(考试|调课|停课|补课|改期|缓考|补考|截止|截至|提交|作业|测验|实验报告|DDL)",
    re.I)
KIND_SCOPE = "exam_scope"
KIND_EXAM = "exam"
KIND_ANNOUNCEMENT = "announcement"
KIND_LABELS = {
    "announcement": "公告",
    "exam": "考试",
    "exam_scope": "考试范围",
    "assignment": "作业",
    "assignment_update": "作业改期",
    "graded": "作业/测验",
    "content_assign": "作业附件",
    "quiz": "测验",
    "mail": "邮件",
}
SCOPE_TEXT_RE = re.compile(
    r"(命题范围|考试范围|复习范围|考查范围|考察范围|考试大纲|复习提纲|考试说明)")
EXAM_TEXT_RE = re.compile(
    r"(期末考试|期中考试|考试信息|考试时间|考试安排|考场|考试地点|考试通知|缓考|补考)")
TIME_PRECISIONS = ("exact", "period", "date_only", "fallback")
WINDOW_DAYS = 2
SIGNUP_WORDS = ("报名", "登记", "问卷", "扫码", "填写", "注册", "申请", "提交")
CATEGORY_WORDS = {
    "教务": ("选课", "考试", "成绩", "缓考", "培养方案", "学籍", "注册", "毕业",
             "学位", "教学", "课程", "作业", "测验", "截止"),
    "学术": ("讲座", "论坛", "报告", "学术", "研讨", "论文", "科研", "沙龙"),
    "就业": ("招聘", "就业", "实习", "宣讲", "职业", "求职"),
    "活动": ("活动", "比赛", "报名", "社团", "志愿", "演出", "展览"),
    "通知": ("通知", "公告", "安排", "提醒"),
}
_TITLE_FWD_RE = re.compile(
    r"^\s*(?:转发|回复|转交|Fwd|Re|Fw|FW)\s*[:：]\s*", re.I)
_DECOR_TOKEN = (
    r"(?:教学网(?:通知|提醒|公告)?|新作业(?:发布|提醒|通知)?|"
    r"新公告(?:提醒|通知)?|作业(?:提交|发布)?(?:提醒|通知)|"
    r"提交提醒|截止提醒|发布提醒|课程(?:公告|通知|提醒)|"
    r"教务(?:通知|公告|提醒)|教务处|教务部|邮件(?:通知|提醒|同步)?|"
    r"通知|提醒)")
_TITLE_BRACKET_PREFIX_RE = re.compile(
    r"^\s*[【\[(（]\s*" + _DECOR_TOKEN + r"\s*[】\])）]\s*[:：\-—|·]?\s*")
_TITLE_BARE_PREFIX_RE = re.compile(
    r"^\s*" + _DECOR_TOKEN + r"\s*[:：\-—|·]\s*")
_TITLE_BRACKET_SUFFIX_RE = re.compile(
    r"\s*[-—|·]?\s*[【\[(（]\s*" + _DECOR_TOKEN + r"\s*[】\])）]\s*$")
_TITLE_BARE_SUFFIX_RE = re.compile(
    r"(?:\s*[-—|·:：]\s*|\s+)" + _DECOR_TOKEN + r"\s*$")
_KEY_STRIP_RE = re.compile(
    r"[\s\u3000（）()【】\[\]《》<>_\-—–·.,，。!！?？:：;；\"'“”‘’|/\\]+")
_NOTIFY_DATE_Y = re.compile(
    r"(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?"
    r"\s*(?:(上午|下午|晚上)?\s*(\d{1,2})\s*[:：]\s*(\d{2}))?")
_NOTIFY_DATE_M = re.compile(
    r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*日"
    r"\s*(?:(上午|下午|晚上)?\s*(\d{1,2})\s*[:：]\s*(\d{2}))?")

_HOST_APIS: dict[str, Any] = {}


class FeedError(ValueError):
    """资讯数据不合法（消息可直接展示给用户）。"""


def _now() -> datetime:
    return datetime.now()


def _stamp(moment: datetime | None = None) -> str:
    return (moment or _now()).astimezone().isoformat(timespec="seconds")


def _plugin_dir() -> Path:
    return Path(__file__).resolve().parent


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(workspace: Workspace, path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", tag="info-feed", timeout=10.0):
        atomic_write_json(path, payload)


def state_path(workspace: Workspace, name: str) -> Path:
    return Path(workspace.root) / STATE_DIR / name


def _example_payload(name: str) -> Any:
    path = _plugin_dir() / name
    payload = _read_json(path, None)
    if payload is None:
        raise FeedError(f"插件缺少示例文件：{name}")
    return payload


# ------------------------------------------------------------ 目录规范 ----
def _clean_text(value: Any, limit: int = 120) -> str:
    return str(value or "").strip()[:limit]


def _safe_url(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith(("https://", "http://")):
        return text[:500]
    return ""


def normalize_course(value: Any) -> str:
    return _KEY_STRIP_RE.sub("", str(value or "")).casefold()


def normalize_title(value: Any, course: Any = "") -> str:
    """规范化通知标题：去掉「教学网通知 / 新作业提醒」等前后缀与课程名前缀。"""
    text = " ".join(str(value or "").split())
    text = _TITLE_FWD_RE.sub("", text)
    for _ in range(3):
        updated = _TITLE_BRACKET_PREFIX_RE.sub("", text)
        updated = _TITLE_BARE_PREFIX_RE.sub("", updated)
        if updated == text:
            break
        text = updated
    for _ in range(2):
        updated = _TITLE_BRACKET_SUFFIX_RE.sub("", text)
        updated = _TITLE_BARE_SUFFIX_RE.sub("", updated)
        if updated == text:
            break
        text = updated
    course_text = str(course or "").strip()
    if course_text:
        escaped = re.escape(course_text)
        text = re.sub(
            r"^\s*[【\[(（]?\s*" + escaped
            + r"\s*[】\])）]?\s*[:：\-—|·]?\s*", "", text, flags=re.I)
    return text.strip(" \t\r\n-—·|:：,，;；")


def normalize_title_key(value: Any, course: Any = "") -> str:
    return _KEY_STRIP_RE.sub("", normalize_title(value, course)).casefold()


def _parse_when(value: Any, now: datetime | None = None) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    match = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", text)
    if match:
        try:
            return datetime(int(match.group(1)), int(match.group(2)),
                            int(match.group(3)))
        except ValueError:
            pass
    return now or _now()


def _course_key(course: Any, course_id: Any) -> str:
    return normalize_course(course_id) or normalize_course(course)


def notification_base_key(course: Any = "", course_id: Any = "",
                          title: Any = "") -> str:
    seed = "%s|%s" % (_course_key(course, course_id),
                      normalize_title_key(title, course))
    return "nf-base-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]


def notification_dedup_key(course: Any = "", course_id: Any = "",
                           title: Any = "", when: Any = None,
                           now: datetime | None = None) -> str:
    bucket = _parse_when(when, now=now).date().toordinal() // WINDOW_DAYS
    seed = "%s|%s|%d" % (_course_key(course, course_id),
                         normalize_title_key(title, course), bucket)
    return "nf-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:20]


def _parse_deadline_dt(value: Any) -> datetime | None:
    """解析 YYYY-MM-DD[ HH:MM[:SS]] 形式的截止时间；仅日期按当天 23:59 处理。"""
    text = str(value or "").strip()
    if not text:
        return None
    match = re.match(
        r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::\d{2})?)?",
        text)
    if not match:
        return None
    try:
        year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
        if match.group(4) is not None:
            return datetime(year, month, day, int(match.group(4)),
                            int(match.group(5)))
        return datetime(year, month, day, 23, 59)
    except ValueError:
        return None


def deadline_expired(value: Any, now: datetime | None = None) -> bool:
    parsed = _parse_deadline_dt(value)
    if parsed is None:
        return False
    return parsed < (now or _now())


def channel_label(channels: Any) -> str:
    values = [item for item in (channels or []) if item in NOTIFY_CHANNELS]
    if CHANNEL_COURSE in values and CHANNEL_EMAIL in values:
        return CHANNEL_MERGED_LABEL
    if CHANNEL_COURSE in values:
        return CHANNEL_LABELS[CHANNEL_COURSE]
    if CHANNEL_EMAIL in values:
        return CHANNEL_LABELS[CHANNEL_EMAIL]
    return ""


def infer_tier(payload: dict[str, Any], now: datetime | None = None) -> str:
    tier = str(payload.get("tier") or "").strip().lower()
    if tier == TIER_SYSTEM:
        return TIER_SYSTEM
    moment = now or _now()
    if deadline_expired(payload.get("deadline"), now=moment):
        return TIER_INFO
    if tier in (TIER_ACTION, TIER_INFO):
        return tier
    kind = str(payload.get("kind") or "").strip().lower()
    if kind in (KIND_SCOPE, "course_info"):
        return TIER_INFO
    if kind in ACTION_KINDS or str(payload.get("deadline") or "").strip():
        return TIER_ACTION
    text = " ".join(str(payload.get(key) or "") for key in
                    ("title", "summary", "email_summary"))
    if not str(payload.get("event_time") or "").strip() \
            and SCOPE_TEXT_RE.search(text):
        return TIER_INFO
    if ACTION_TEXT_RE.search(text):
        return TIER_ACTION
    return TIER_INFO


def _dt_value(year: int, month: int, day: int, meridiem: str,
              hour: str, minute: str) -> str:
    try:
        current = datetime(year, month, day)
    except ValueError:
        return ""
    if hour and minute:
        hh = int(hour)
        if meridiem in ("下午", "晚上") and hh < 12:
            hh += 12
        if meridiem == "上午" and hh == 12:
            hh = 0
        if not 0 <= hh <= 23:
            return ""
        return current.strftime("%Y-%m-%d") + " %02d:%s" % (hh, minute)
    return current.strftime("%Y-%m-%d")


_MERIDIEM_WORD = r"上午|下午|中午|晚上|傍晚|凌晨|早上|早晨"
_DATE_HEAD_RE = re.compile(
    r"(?P<y>20\d{2})\s*[-/.年]\s*(?P<m1>\d{1,2})\s*[-/.月]\s*"
    r"(?P<d1>\d{1,2})\s*[日号]?"
    r"|(?<!\d)(?P<m2>\d{1,2})\s*月\s*(?P<d2>\d{1,2})\s*[日号]?")
_WEEKDAY_TAIL_RE = re.compile(
    r"\s*[（(]?\s*(?:星期|周|礼拜)[一二三四五六日天]\s*[)）]?")
_TIME_AT_RE = re.compile(
    r"\s*[，,]?\s*(?P<mer>" + _MERIDIEM_WORD + r")?\s*(?P<h>\d{1,2})"
    r"(?:(?:[:：])(?P<mi>\d{2})|点(?:(?P<mi2>\d{1,2})分?|(?P<half>半))?)")
_RANGE_SEP_AT_RE = re.compile(r"\s*(?:[-–—~～至到])\s*")
_DEADLINE_CONTEXT_RE = re.compile(
    r"截止|截至|止于|前完成|报名|登记|申请|提交|deadline|due", re.I)
_DEADLINE_STRONG_RE = re.compile(r"截止|截至|止于|deadline|due", re.I)
_DEADLINE_FALLBACK_RE = re.compile(r"截止|报名|登记|申请")


def _resolve_notice_date(year: int, month: int, day: int, now: datetime,
                         explicit_year: bool) -> date | None:
    try:
        base = date(year, month, day)
    except ValueError:
        return None
    if explicit_year:
        return base
    if base < now.date() - timedelta(days=1):
        try:
            candidate = base.replace(year=base.year + 1)
        except ValueError:
            return None
        if candidate - now.date() > timedelta(days=180):
            return None
        base = candidate
    return base


def _apply_meridiem(hour: int, meridiem: str) -> int | None:
    mer = str(meridiem or "")
    if not 0 <= hour <= 23:
        return None
    if mer in ("下午", "晚上", "傍晚", "夜里") and hour < 12:
        hour += 12
    elif mer in ("上午", "早上", "早晨", "凌晨") and hour == 12:
        hour = 0
    elif mer == "中午" and hour < 6:
        hour += 12
    return hour if 0 <= hour <= 23 else None


def _clock_from_match(match: re.Match[str]) -> dict[str, Any] | None:
    if not match:
        return None
    raw_hour = int(match.group("h"))
    minute_s = match.group("mi") or match.group("mi2")
    if match.group("half"):
        minute_s = "30"
    if minute_s is None:
        minute_s = "0"
    try:
        minute = int(minute_s)
    except (TypeError, ValueError):
        return None
    if not (0 <= raw_hour <= 23 and 0 <= minute <= 59):
        return None
    mer = match.group("mer") or ""
    hour = _apply_meridiem(raw_hour, mer)
    if hour is None:
        return None
    return {"hour": hour, "minute": minute, "mer": mer, "raw_hour": raw_hour,
            "end": match.end()}


def _date_from_match(match: re.Match[str], now: datetime
                     ) -> tuple[date | None, bool]:
    if match.group("y"):
        year = int(match.group("y"))
        month, day = int(match.group("m1")), int(match.group("d1"))
        explicit = True
    else:
        month, day = int(match.group("m2")), int(match.group("d2"))
        year = now.year
        explicit = False
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None, explicit
    return _resolve_notice_date(year, month, day, now, explicit), explicit


def _span_text(day: date, clock: dict[str, Any] | None) -> str:
    if clock:
        return "%s %02d:%02d" % (day.isoformat(), clock["hour"], clock["minute"])
    return day.isoformat()


def _announcement_date_candidates(source: str, now: datetime
                                  ) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    consumed_until = -1
    for match in _DATE_HEAD_RE.finditer(source):
        if match.start() < consumed_until:
            continue
        start_day, _explicit = _date_from_match(match, now)
        if start_day is None:
            continue
        cursor = match.end()
        weekday = _WEEKDAY_TAIL_RE.match(source, cursor)
        if weekday:
            cursor = weekday.end()
        start_clock = _clock_from_match(_TIME_AT_RE.match(source, cursor))
        end_day: date | None = None
        end_clock: dict[str, Any] | None = None
        if start_clock is not None:
            cursor = start_clock["end"]
            sep = _RANGE_SEP_AT_RE.match(source, cursor)
            if sep:
                probe = sep.end()
                second_date_match = _DATE_HEAD_RE.match(source, probe)
                second_day = None
                if second_date_match:
                    second_day, _ = _date_from_match(second_date_match, now)
                    if second_day is not None:
                        probe = second_date_match.end()
                        weekday2 = _WEEKDAY_TAIL_RE.match(source, probe)
                        if weekday2:
                            probe = weekday2.end()
                second_clock = _clock_from_match(
                    _TIME_AT_RE.match(source, probe))
                if second_clock is not None:
                    end_day = second_day or start_day
                    if not second_clock["mer"] and start_clock["mer"]:
                        sh = start_clock["hour"]
                        eh_raw = second_clock["raw_hour"]
                        em = second_clock["minute"]
                        if start_clock["mer"] in ("下午", "晚上", "傍晚", "夜里") \
                                and eh_raw < 12:
                            cand = eh_raw + 12
                            eh = cand if (cand, em) > (
                                sh, start_clock["minute"]) else eh_raw
                        elif start_clock["mer"] in ("上午", "早上", "早晨") \
                                and eh_raw <= 12 and (eh_raw, em) <= (
                                    sh, start_clock["minute"]):
                            cand = eh_raw + 12
                            eh = cand if cand < 24 and (cand, em) > (
                                sh, start_clock["minute"]) else eh_raw
                        else:
                            eh = eh_raw
                        second_clock = dict(second_clock, hour=eh)
                    if second_clock["hour"] < start_clock["hour"] or (
                            second_clock["hour"] == start_clock["hour"]
                            and second_clock["minute"] < start_clock["minute"]):
                        if second_day is None:
                            end_day = end_day + timedelta(days=1)
                    cursor = second_clock["end"]
                    end_clock = second_clock
        if start_clock is None:
            sep = _RANGE_SEP_AT_RE.match(source, cursor)
            if sep:
                second_date_match = _DATE_HEAD_RE.match(source, sep.end())
                if second_date_match:
                    second_day, _ = _date_from_match(second_date_match, now)
                    if second_day is not None and second_day >= start_day:
                        end_day = second_day
                        cursor = second_date_match.end()
        out.append({
            "start_idx": match.start(), "end_idx": cursor,
            "start_day": start_day, "start_clock": start_clock,
            "end_day": end_day if end_clock is not None or (
                end_day is not None and start_clock is None) else None,
            "end_clock": end_clock,
            "start_iso": _span_text(start_day, start_clock),
            "end_iso": _span_text(
                end_day, end_clock) if end_day is not None else "",
            "has_time": bool(start_clock is not None or end_clock is not None),
        })
        consumed_until = max(consumed_until, cursor)
    return out


def parse_notice_schedule(text: Any, now: datetime | None = None
                          ) -> dict[str, Any]:
    """提取活动时间（含 HH:MM-HH:MM 时间段/日期段）与截止时间。

    返回 ``{event_time, event_end, deadline, time_precision, has_time}``；
    时间段只写起止，不伪装成截止时间；无年份月日已过去时顺延到明年（最长 180 天）。
    """
    source = str(text or "").replace("\u00a0", " ")
    moment = now or _now()
    candidates = _announcement_date_candidates(source, moment)
    events: list[dict[str, Any]] = []
    deadlines: list[dict[str, Any]] = []
    for cand in candidates:
        context = source[max(0, cand["start_idx"] - 28):
                         min(len(source), cand["end_idx"] + 28)]
        strong = bool(_DEADLINE_STRONG_RE.search(context))
        if cand["end_iso"] and not strong:
            events.append(cand)
        elif _DEADLINE_CONTEXT_RE.search(context):
            deadlines.append(cand)
        else:
            events.append(cand)
    if not deadlines and candidates and _DEADLINE_FALLBACK_RE.search(source):
        for cand in candidates:
            if not cand["end_iso"]:
                deadlines.append(cand)
                break
    event_time = event_end = deadline = ""
    if events:
        event_time = events[0]["start_iso"]
        event_end = events[0]["end_iso"]
    if deadlines:
        deadline = deadlines[0]["start_iso"]
    precision = ""
    if any(":" in value for value in (event_time, event_end, deadline)):
        precision = "exact"
    elif any(value for value in (event_time, event_end, deadline)):
        precision = "date_only"
    return {"event_time": event_time, "event_end": event_end,
            "deadline": deadline, "time_precision": precision,
            "has_time": precision == "exact"}


def parse_notice_dates(text: Any, now: datetime | None = None
                       ) -> tuple[str, str]:
    """兼容入口：返回 (event_time, deadline)；时间段请用 parse_notice_schedule。"""
    schedule = parse_notice_schedule(text, now=now)
    return schedule["event_time"], schedule["deadline"]


def _notify_category(payload: dict[str, Any], text: str) -> str:
    category = _clean_text(payload.get("category"), 20)
    if category in CATEGORIES:
        return category
    for name, words in CATEGORY_WORDS.items():
        if any(word in text for word in words):
            return name
    return "通知"


def _notify_location(payload: dict[str, Any], text: str) -> str:
    location = _clean_text(payload.get("location"), 120)
    if location:
        return location
    for pattern in (
            r"(?:地点|地址|举办地点|活动地点)\s*[:：]\s*"
            r"([^\s，。；;、]{2,30})",
            r"在\s*([^，。；;\s]{2,24}?)(?:举行|举办|开展)"):
        match = re.search(pattern, text)
        if match:
            return match.group(1).strip()[:60]
    return ""


def _normalize_channels(raw: dict[str, Any]) -> list[str]:
    listed = raw.get("channels") if isinstance(raw.get("channels"), list) \
        else [raw.get("channel")]
    found = {str(value or "").strip().lower() for value in listed}
    return [channel for channel in NOTIFY_CHANNELS if channel in found]


def normalize_catalog(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    groups: list[dict[str, Any]] = []
    seen_groups: set[str] = set()
    seen_sources: set[str] = set()
    for raw_group in raw.get("groups") or []:
        if not isinstance(raw_group, dict):
            continue
        group_id = _clean_text(raw_group.get("id"), 40)
        if not group_id or group_id in seen_groups:
            continue
        seen_groups.add(group_id)
        sources: list[dict[str, Any]] = []
        for raw_source in raw_group.get("sources") or []:
            if not isinstance(raw_source, dict):
                continue
            source_id = _clean_text(raw_source.get("id"), 40)
            if not source_id or source_id in seen_sources:
                continue
            seen_sources.add(source_id)
            source_type = _clean_text(raw_source.get("type"), 20).lower()
            try:
                interval = max(1, min(int(
                    raw_source.get("fetch_interval_min")
                    or raw_source.get("interval_min") or 60), 1440))
            except (TypeError, ValueError):
                interval = 60
            sources.append({
                "id": source_id,
                "name": _clean_text(raw_source.get("name"), 80) or source_id,
                "type": source_type if source_type in SOURCE_TYPES else "web",
                "type_label": SOURCE_TYPES.get(source_type,
                                               SOURCE_TYPES["web"]),
                "default_subscribed": bool(
                    raw_source.get("default_subscribed")),
                "url": _safe_url(raw_source.get("url")),
                "category": _clean_text(raw_source.get("category"), 20),
                "fetch_interval_min": interval,
                "custom": bool(raw_source.get("custom")),
            })
        groups.append({
            "id": group_id,
            "name": _clean_text(raw_group.get("name"), 80) or group_id,
            "sources": sources,
        })
    quick_links: list[dict[str, Any]] = []
    seen_links: set[str] = set()
    for raw_link in raw.get("quick_links") or []:
        if not isinstance(raw_link, dict):
            continue
        link_id = _clean_text(raw_link.get("id"), 40)
        link_type = _clean_text(raw_link.get("type"), 20).lower()
        if not link_id or link_id in seen_links or link_type not in QUICK_TYPES:
            continue
        seen_links.add(link_id)
        url = _safe_url(raw_link.get("url"))
        widget_id = _clean_text(raw_link.get("widget_id"), 40)
        if link_type == "link" and not url:
            continue
        if link_type == "widget" and not widget_id:
            continue
        quick_links.append({
            "id": link_id,
            "label": _clean_text(raw_link.get("label"), 60) or link_id,
            "type": link_type,
            "url": url,
            "widget_id": widget_id,
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _clean_text(raw.get("updated_at"), 40),
        "groups": groups,
        "quick_links": quick_links,
    }


def _source_index(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for group in catalog["groups"]:
        for source in group["sources"]:
            item = dict(source)
            item["group_id"] = group["id"]
            item["group_name"] = group["name"]
            index[source["id"]] = item
    return index


# ------------------------------------------------------------ 状态初始化 ----
def ensure_state(workspace: Workspace) -> dict[str, Any]:
    """首次访问时从示例文件初始化 state/ 下的状态文件。"""
    catalog_path = state_path(workspace, CATALOG_FILE.name)
    items_path = state_path(workspace, ITEMS_FILE.name)
    subs_path = state_path(workspace, SUBS_FILE.name)
    added_path = state_path(workspace, ADDED_FILE.name)
    read_path = state_path(workspace, READ_FILE.name)
    if not catalog_path.is_file():
        catalog = normalize_catalog(_example_payload(EXAMPLE_CATALOG))
        _write_json(workspace, catalog_path, catalog)
    else:
        catalog = normalize_catalog(_read_json(catalog_path, {}))
    if not items_path.is_file():
        raw_items = _example_payload(EXAMPLE_ITEMS)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "items": _normalize_items(
                raw_items.get("items") if isinstance(raw_items, dict)
                else raw_items, _source_index(catalog))["items"],
        }
        _write_json(workspace, items_path, payload)
    if not subs_path.is_file():
        defaults = [source["id"] for group in catalog["groups"]
                    for source in group["sources"]
                    if source["default_subscribed"]]
        _write_json(workspace, subs_path, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "source_ids": defaults,
        })
    if not added_path.is_file():
        _write_json(workspace, added_path, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "items": {},
        })
    if not read_path.is_file():
        _write_json(workspace, read_path, {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _stamp(),
            "items": {},
        })
    return {
        "catalog": catalog_path,
        "items": items_path,
        "subscriptions": subs_path,
        "added": added_path,
        "read": read_path,
    }


def load_catalog(workspace: Workspace) -> dict[str, Any]:
    ensure_state(workspace)
    return normalize_catalog(
        _read_json(state_path(workspace, CATALOG_FILE.name), {}))


def save_catalog(workspace: Workspace, raw: Any) -> dict[str, Any]:
    """整体写入目录；保留有效订阅，旧信源全部失效时按默认信源回填。"""
    ensure_state(workspace)
    catalog_path = state_path(workspace, CATALOG_FILE.name)
    previous_catalog = normalize_catalog(_read_json(catalog_path, {}))
    catalog = normalize_catalog(raw)
    if not catalog["groups"]:
        raise FeedError("目录至少需要一个分组。")
    # 通知通道分组一旦启用就随目录同步保留，避免外部目录覆盖把通知流信源清掉。
    old_notify = next((group for group in previous_catalog["groups"]
                       if group["id"] == NOTIFY_GROUP_ID), None)
    if old_notify is not None and not any(
            group["id"] == NOTIFY_GROUP_ID for group in catalog["groups"]):
        catalog["groups"].append(old_notify)
    old_source_ids = {source["id"] for group in previous_catalog["groups"]
                      for source in group["sources"]}
    subs_path = state_path(workspace, SUBS_FILE.name)
    previous_payload = _read_json(subs_path, {})
    previous = [str(item) for item in
                (previous_payload.get("source_ids")
                 if isinstance(previous_payload, dict) else []) or []]
    catalog["updated_at"] = _stamp()
    _write_json(workspace, catalog_path, catalog)
    known = set(_source_index(catalog))
    valid = [source_id for source_id in previous if source_id in known]
    if previous_catalog["groups"]:
        for group in catalog["groups"]:
            for source in group["sources"]:
                if source["id"] in old_source_ids \
                        or not source["default_subscribed"]:
                    continue
                if source["id"] not in valid:
                    valid.append(source["id"])
    if previous and not valid:
        valid = [source["id"] for group in catalog["groups"]
                 for source in group["sources"]
                 if source["default_subscribed"]]
    save_subscriptions(workspace, valid)
    return catalog


def ensure_notify_sources(workspace: Workspace) -> dict[str, Any]:
    """确保通知通道（教学网 / 邮箱）的信源分组存在，并订阅默认新信源。"""
    catalog = load_catalog(workspace)
    group = next((row for row in catalog["groups"]
                  if row["id"] == NOTIFY_GROUP_ID), None)
    changed = False
    if group is None:
        catalog["groups"].append({
            "id": NOTIFY_GROUP_ID, "name": NOTIFY_GROUP_NAME,
            "sources": [],
        })
        group = catalog["groups"][-1]
        changed = True
    existing = {source["id"] for source in group["sources"]}
    for source in NOTIFY_SOURCES:
        if source["id"] not in existing:
            group["sources"].append(dict(source))
            changed = True
    if changed:
        catalog = normalize_catalog(catalog)
        catalog["updated_at"] = _stamp()
        _write_json(workspace, state_path(workspace, CATALOG_FILE.name),
                    catalog)
        subs = set(load_subscriptions(workspace))
        subs.update(source["id"] for source in NOTIFY_SOURCES)
        save_subscriptions(workspace, sorted(subs))
    return catalog


def load_items(workspace: Workspace) -> list[dict[str, Any]]:
    ensure_state(workspace)
    payload = _read_json(state_path(workspace, ITEMS_FILE.name), {})
    raw = payload.get("items") if isinstance(payload, dict) else []
    catalog = load_catalog(workspace)
    normalized = _normalize_items(raw, _source_index(catalog))
    return normalized["items"]


def _normalize_items(raw_items: Any, sources: dict[str, dict[str, Any]]
                     ) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for raw in raw_items or []:
        if not isinstance(raw, dict):
            continue
        item_id = _clean_text(raw.get("id"), 80)
        source_id = _clean_text(raw.get("source_id"), 40)
        title = _clean_text(raw.get("title"), 200)
        if not item_id or item_id in seen:
            continue
        source = sources.get(source_id) or BUILTIN_NOTIFY_SOURCES.get(source_id)
        if source is None:
            warnings.append(f"条目 {item_id} 的信源不存在，已跳过")
            continue
        if not title:
            continue
        seen.add(item_id)
        category = _clean_text(raw.get("category"), 20)
        if category not in CATEGORIES:
            category = "其他"
        published = _clean_text(raw.get("published_at"), 40)
        event = _clean_text(raw.get("event_time"), 40)
        event_end = _clean_text(raw.get("event_end"), 40)
        deadline = _clean_text(raw.get("deadline"), 40)
        feed_date = ""
        for value in (event, published, deadline):
            match = DATE_RE.match(value)
            if match:
                feed_date = match.group(1)
                break
        if not feed_date:
            feed_date = date.today().isoformat()
        channels = _normalize_channels(raw)
        tier = _clean_text(raw.get("tier"), 12).lower()
        if tier not in TIERS:
            tier = ""
        kind = _clean_text(raw.get("kind"), 32)
        kind_label = _clean_text(raw.get("kind_label"), 24) or \
            KIND_LABELS.get(kind.lower(), kind)
        time_precision = _clean_text(raw.get("time_precision"), 12).lower()
        items.append({
            "id": item_id,
            "source_id": source_id,
            "source_name": source["name"],
            "source_type": source["type"],
            "group_id": source["group_id"],
            "group_name": source["group_name"],
            "category": category,
            "title": title,
            "published_at": published,
            "event_time": event,
            "event_end": event_end,
            "time_precision": time_precision,
            "location": _clean_text(raw.get("location"), 120),
            "deadline": deadline,
            "due_at": _clean_text(raw.get("due_at") or deadline, 40),
            "requires_signup": bool(raw.get("requires_signup")),
            "summary": _clean_text(raw.get("summary"), MAX_TEXT),
            "url": _safe_url(raw.get("url")),
            "date": feed_date,
            "channels": channels,
            "channel_label": channel_label(channels),
            "dedup_key": _clean_text(raw.get("dedup_key"), 80),
            "base_key": _clean_text(raw.get("base_key"), 80),
            "course": _clean_text(raw.get("course"), 80),
            "course_id": _clean_text(raw.get("course_id"), 80),
            "tier": tier,
            "kind": kind,
            "kind_label": kind_label,
            "email_summary": _clean_text(raw.get("email_summary"), MAX_TEXT),
            "email_body": _clean_text(raw.get("email_body"), MAX_TEXT),
            "email_url": _safe_url(raw.get("email_url")),
        })
        if len(items) >= MAX_ITEMS:
            warnings.append(f"条目超过 {MAX_ITEMS} 条，已截断")
            break
    items.sort(key=lambda row: (row["date"], row["id"]))
    return {"items": items, "warnings": warnings}


# ------------------------------------------------------------ 订阅状态 ----
def load_subscriptions(workspace: Workspace) -> list[str]:
    ensure_state(workspace)
    payload = _read_json(state_path(workspace, SUBS_FILE.name), {})
    raw = payload.get("source_ids") if isinstance(payload, dict) else []
    catalog = load_catalog(workspace)
    known = set(_source_index(catalog))
    return sorted({str(item) for item in raw or [] if str(item) in known})


def save_subscriptions(workspace: Workspace,
                       source_ids: Iterable[Any]) -> list[str]:
    catalog = load_catalog(workspace)
    known = set(_source_index(catalog))
    wanted = sorted({str(item).strip() for item in source_ids or []
                     if str(item).strip() in known})
    _write_json(workspace, state_path(workspace, SUBS_FILE.name), {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _stamp(),
        "source_ids": wanted,
    })
    return wanted


def _upsert_watch_target(root: Path, target: dict[str, Any], *,
                         enable: bool = True) -> None:
    """把自定义订阅源同步写入 watch_rules.json（保留其它监控目标）。"""
    rules_path = Path(root) / "watch_rules.json"
    rules = _read_json(rules_path, {})
    if not isinstance(rules, dict):
        rules = {}
    rules.setdefault("schema_version", "1.1")
    rules.setdefault("enabled", False)
    rules.setdefault("notify", True)
    rules.setdefault("timeout_sec", 10)
    rules.setdefault("min_interval_sec", 900)
    rules.setdefault("keywords", [])
    rules.setdefault("targets", [])
    raw_targets = rules.get("targets")
    targets = ([dict(item) for item in (raw_targets or [])
                if isinstance(item, dict)]
               if isinstance(raw_targets, list) else [])
    name = str(target.get("name") or "").strip()
    replaced = False
    for index, item in enumerate(targets):
        if str(item.get("name") or "").strip() == name:
            targets[index] = target
            replaced = True
            break
    if not replaced:
        targets.append(target)
    rules["targets"] = targets
    if enable:
        rules["enabled"] = True
    rules["updated_at"] = _stamp()
    try:
        atomic_write_json(rules_path, rules)
    except OSError:
        pass


def save_custom_source(workspace: Workspace, payload: Any) -> dict[str, Any]:
    """保存自定义 RSS / 网页源到 feed_catalog.json、订阅表与监控配置。"""
    payload = payload if isinstance(payload, dict) else {}
    name = _clean_text(payload.get("name"), 80)
    url = _safe_url(payload.get("url"))
    if not name:
        raise FeedError("请填写自定义订阅源名称。")
    if not url:
        raise FeedError("请填写合法的 http(s) 订阅地址。")
    category = _clean_text(payload.get("category"), 20) or "自定义订阅"
    try:
        interval = max(1, min(int(
            payload.get("fetch_interval_min")
            or payload.get("interval_min") or 60), 1440))
    except (TypeError, ValueError):
        interval = 60
    source_type = str(payload.get("type") or "").strip().lower()
    if source_type not in ("rss", "web"):
        source_type = ("rss" if re.search(
            r"(\.xml|\.rss|\.atom|\.json|/feed|/rss)(?:$|[?#])", url, re.I)
            else "web")
    source_id = "custom_" + hashlib.sha1(
        url.encode("utf-8")).hexdigest()[:8]
    catalog = load_catalog(workspace)
    group = next((item for item in catalog["groups"]
                  if item["name"] == category), None)
    if group is None:
        group_id = "custom_" + hashlib.sha1(
            category.encode("utf-8")).hexdigest()[:6]
        if any(item["id"] == group_id for item in catalog["groups"]):
            group_id = "custom_" + hashlib.sha1(
                (category + "|" + url).encode("utf-8")).hexdigest()[:6]
        group = {"id": group_id, "name": category, "sources": []}
        catalog["groups"].append(group)
    for item in catalog["groups"]:
        item["sources"] = [source for source in item.get("sources") or []
                           if source.get("id") != source_id]
    source_entry = {
        "id": source_id,
        "name": name,
        "type": source_type,
        "default_subscribed": True,
        "url": url,
        "category": category,
        "fetch_interval_min": interval,
        "custom": True,
    }
    group["sources"].append(source_entry)
    catalog["updated_at"] = _stamp()
    _write_json(workspace, state_path(workspace, CATALOG_FILE.name),
                normalize_catalog(catalog))
    subscriptions = set(load_subscriptions(workspace))
    subscriptions.add(source_id)
    save_subscriptions(workspace, sorted(subscriptions))
    watcher_target: dict[str, Any] = {
        "name": f"feed:{name}",
        "type": "rss" if source_type == "rss" else "html_selector",
        "url": url,
        "min_interval_sec": interval * 60,
        "custom": True,
        "enabled": True,
        "source_id": source_id,
    }
    if source_type == "web":
        watcher_target["selector"] = _clean_text(
            payload.get("selector"), 80) or "a"
    _upsert_watch_target(Path(workspace.root), watcher_target)
    view_data = view(workspace, filter_mode="all")
    saved_source = dict(source_entry)
    saved_source["type_label"] = SOURCE_TYPES.get(source_type,
                                                  SOURCE_TYPES["web"])
    return {
        "ok": True,
        "source": saved_source,
        "source_id": source_id,
        "groups": view_data["groups"],
        "counts": view_data["counts"],
        "watch_target": watcher_target,
        "message": f"已保存并订阅自定义信源（监控规则已启用）：{name}",
    }


def delete_custom_source(workspace: Workspace,
                         payload: Any) -> dict[str, Any]:
    """删除自定义订阅源：同步清理订阅表、watch_rules 与已抓取条目。"""
    payload = payload if isinstance(payload, dict) else {}
    source_id = _clean_text(payload.get("source_id") or payload.get("id"), 40)
    if not source_id:
        raise FeedError("缺少 source_id 参数。")
    catalog = load_catalog(workspace)
    found: dict[str, Any] | None = None
    kept_groups: list[dict[str, Any]] = []
    for group in catalog["groups"]:
        kept_sources = []
        for source in group.get("sources") or []:
            if source.get("id") == source_id:
                found = source
            else:
                kept_sources.append(source)
        if kept_sources or group.get("id") == NOTIFY_GROUP_ID:
            kept_group = dict(group)
            kept_group["sources"] = kept_sources
            kept_groups.append(kept_group)
    if found is None:
        raise FeedError("未找到该订阅源。")
    if not found.get("custom"):
        raise FeedError("只能删除自定义订阅源。")
    catalog["groups"] = kept_groups
    catalog["updated_at"] = _stamp()
    _write_json(workspace, state_path(workspace, CATALOG_FILE.name),
                normalize_catalog(catalog))
    save_subscriptions(workspace, [sid for sid in load_subscriptions(workspace)
                                   if sid != source_id])
    rules_path = Path(workspace.root) / "watch_rules.json"
    rules = _read_json(rules_path, {})
    if isinstance(rules, dict):
        found_url = str(found.get("url") or "")
        kept_targets = []
        for target in rules.get("targets") or []:
            if not isinstance(target, dict):
                continue
            if str(target.get("source_id") or "") == source_id:
                continue
            if target.get("custom") and found_url and \
                    str(target.get("url") or "") == found_url:
                continue
            kept_targets.append(target)
        rules["targets"] = kept_targets
        rules["updated_at"] = _stamp()
        try:
            atomic_write_json(rules_path, rules)
        except OSError:
            pass
    items_path = state_path(workspace, ITEMS_FILE.name)
    items_payload = _read_json(items_path, {})
    if isinstance(items_payload, dict) and isinstance(items_payload.get("items"), list):
        kept_items = [item for item in items_payload["items"]
                      if not (isinstance(item, dict)
                              and str(item.get("source_id") or "") == source_id)]
        if len(kept_items) != len(items_payload["items"]):
            items_payload["items"] = kept_items
            items_payload["updated_at"] = _stamp()
            _write_json(workspace, items_path, items_payload)
    view_data = view(workspace, filter_mode="all")
    return {
        "ok": True,
        "removed": source_id,
        "groups": view_data["groups"],
        "counts": view_data["counts"],
        "message": f"已删除自定义订阅源：{found.get('name') or source_id}",
    }


def preview_custom_source(workspace: Workspace,
                          payload: Any) -> dict[str, Any]:
    """立即抓取一次自定义订阅源（演练模式，不写入事件或待办）。"""
    payload = payload if isinstance(payload, dict) else {}
    source_id = _clean_text(payload.get("source_id") or payload.get("id"), 40)
    if not source_id:
        raise FeedError("缺少 source_id 参数。")
    catalog = load_catalog(workspace)
    source = next((src for group in catalog["groups"]
                   for src in group.get("sources") or []
                   if src.get("id") == source_id), None)
    if source is None:
        raise FeedError("未找到该订阅源。")
    if not source.get("url"):
        raise FeedError("该订阅源没有可抓取的地址。")
    try:
        from src.watchers import run_watch
        result = run_watch(workspace.root, targets=[f"feed:{source['name']}"],
                           force=True, dry_run=True)
    except Exception as exc:  # noqa: BLE001 - 抓取失败折叠成可读结果
        message = f"抓取失败：{exc}"
        return {"ok": False, "source_id": source_id, "fetched": 0,
                "events": 0, "message": message, "warnings": [str(exc)]}
    reports = [row for row in result.get("targets") or []
               if isinstance(row, dict)]
    fetched = sum(int(row.get("fetched") or 0) for row in reports)
    events = sum(int(row.get("events") or 0) for row in reports)
    errors = [str(row.get("error")) for row in reports if row.get("error")]
    warnings = [str(item) for item in result.get("warnings") or []
                if str(item).strip()]
    errors.extend(warnings)
    ok = bool(reports) and all(row.get("status") != "error" for row in reports) \
        and not errors
    message = (f"抓取到 {fetched} 条，匹配 {events} 条" if ok
               else "抓取失败：" + ("；".join(errors) or "没有可用结果"))
    return {"ok": ok, "source_id": source_id, "fetched": fetched,
            "events": events, "message": message, "warnings": errors}


# ------------------------------------------------------------ 已阅收纳 ----
def load_read(workspace: Workspace) -> dict[str, dict[str, Any]]:
    ensure_state(workspace)
    payload = _read_json(state_path(workspace, READ_FILE.name), {})
    items = payload.get("items") if isinstance(payload, dict) else {}
    if not isinstance(items, dict):
        return {}
    return {str(key): dict(value) for key, value in items.items()
            if isinstance(value, dict)}


def _save_read(workspace: Workspace, items: dict[str, Any]) -> None:
    _write_json(workspace, state_path(workspace, READ_FILE.name), {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _stamp(),
        "items": items,
    })


def mark_read(workspace: Workspace, item_id: str, *, read: bool = True,
              now: datetime | None = None) -> dict[str, Any]:
    """标记 / 取消已阅；只写 feed_read.json，同步与目录更新不会重置。"""
    wanted = _clean_text(item_id, 80)
    if not wanted:
        raise FeedError("缺少 item_id 参数。")
    items = load_read(workspace)
    if read:
        if _find_item(workspace, wanted) is None:
            raise FeedError("未找到对应的资讯条目。")
        items[wanted] = {"read_at": _stamp(now)}
    else:
        items.pop(wanted, None)
    _save_read(workspace, items)
    return {"ok": True, "item_id": wanted, "read": bool(read),
            "read_count": len(items), "unread": unread_count(workspace)}


def unread_count(workspace: Workspace) -> int:
    items = load_items(workspace)
    read_map = load_read(workspace)
    return sum(1 for item in items if item["id"] not in read_map)


def mark_all_read(workspace: Workspace, *, channel: str = "",
                  now: datetime | None = None) -> dict[str, Any]:
    """一键全部已读；可按通知通道（教学网 / 邮箱）限定范围。"""
    channel = str(channel or "").strip().lower()
    if channel not in NOTIFY_CHANNELS:
        channel = ""
    items = load_items(workspace)
    read_items = load_read(workspace)
    stamp = _stamp(now)
    marked = 0
    for item in items:
        if channel and channel not in item["channels"]:
            continue
        if item["id"] in read_items:
            continue
        read_items[item["id"]] = {"read_at": stamp}
        marked += 1
    if marked:
        _save_read(workspace, read_items)
    return {"ok": True, "marked": marked, "read_count": len(read_items),
            "unread": unread_count(workspace), "channel": channel}


# ------------------------------------------------------------ 待办映射 ----
def load_added(workspace: Workspace) -> dict[str, dict[str, Any]]:
    ensure_state(workspace)
    payload = _read_json(state_path(workspace, ADDED_FILE.name), {})
    items = payload.get("items") if isinstance(payload, dict) else {}
    if not isinstance(items, dict):
        return {}
    return {str(key): dict(value) for key, value in items.items()
            if isinstance(value, dict)}


def _save_added(workspace: Workspace, items: dict[str, Any]) -> None:
    _write_json(workspace, state_path(workspace, ADDED_FILE.name), {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _stamp(),
        "items": items,
    })


def _find_item(workspace: Workspace, item_id: str) -> dict[str, Any] | None:
    wanted = _clean_text(item_id, 80)
    return next((row for row in load_items(workspace)
                 if row["id"] == wanted), None)


def _ddl_kind_for_item(item: dict[str, Any]) -> str:
    kind = str(item.get("kind") or "").strip().lower()
    if kind in (KIND_EXAM, KIND_SCOPE):
        return "event"
    return ""


def _resolve_ddl_schedule(item: dict[str, Any], *, auto: bool,
                          now: datetime | None = None
                          ) -> tuple[str, str, str, str]:
    """返回 (due, start_at, time_precision, kind)。

    考试/活动时间段优先用 event_end 作结束（due）、event_time 作开始（start_at），
    不再把考试结束时刻伪装成「截止」；只有 deadline 才按截止语义处理。
    走日期/明日兜底时 time_precision 一律标 fallback，绝不冒充 exact。
    """
    precision = str(item.get("time_precision") or "").strip().lower()
    if precision not in TIME_PRECISIONS:
        precision = ""
    kind = _ddl_kind_for_item(item)
    event_time = str(item.get("event_time") or "").strip()
    event_end = str(item.get("event_end") or "").strip()
    start_at = ""
    deadline = str(item.get("deadline") or "").strip()
    if deadline:
        candidate = deadline if ":" in deadline else deadline[:10] + " 23:59"
        if parse_due(candidate) is not None:
            if event_time and ":" in event_time and event_time < candidate:
                start_at = event_time
            return (candidate, start_at,
                    precision or ("exact" if ":" in candidate else "date_only"),
                    kind)
    if event_time or event_end:
        if event_end:
            if ":" in event_end:
                due = event_end
                if event_time and ":" in event_time and event_time < due:
                    start_at = event_time
                return due, start_at, precision or "exact", kind
            if event_time and ":" in event_time and event_time[:10] == event_end[:10]:
                start_at = event_time
            return (event_end[:10] + " 23:59", start_at,
                    precision or "date_only", kind)
        if ":" in event_time:
            return event_time, "", precision or "exact", kind
        return event_time[:10] + " 23:59", "", precision or "date_only", kind
    if not auto:
        published = str(item.get("published_at") or "").strip()
        if published:
            candidate = (published if ":" in published
                         else published[:10] + " 23:59")
            if parse_due(candidate) is not None:
                return candidate, "", "fallback", kind
        return ((now or _now()).strftime("%Y-%m-%d 23:59"), "", "fallback", kind)
    return ((now or _now()) + timedelta(days=1)).strftime("%Y-%m-%d 23:59"), \
        "", "fallback", kind


def _todo_due(item: dict[str, Any],
              now: datetime | None = None) -> str:
    return _resolve_ddl_schedule(item, auto=False, now=now)[0]


def _action_due(item: dict[str, Any],
                now: datetime | None = None) -> str:
    """强行动类自动转 DDL 的截止时间：优先显式截止 / 活动时间，否则明天 23:59。"""
    return _resolve_ddl_schedule(item, auto=True, now=now)[0]


def _due_match_key(value: Any) -> str:
    """规范化截止时间用于判重：YYYY-MM-DD 与 YYYY-MM-DD 23:59 视为同一截止日。"""
    raw = str(value or "").strip()
    if not raw:
        return ""
    parsed = parse_due(raw)
    if parsed is None:
        return raw
    return parsed.strftime("%Y-%m-%d %H:%M")


def _course_is_archived(workspace: Workspace, course: Any,
                        now: datetime | None = None) -> bool:
    course_text = str(course or "").strip()
    if not course_text:
        return False
    moment = now or _now()
    if isinstance(moment, datetime) and moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    try:
        from src.common import course_archive
        states, archive_ws = course_archive.states_for_ddls_path(
            Path(workspace.root) / "ddls.json", moment)
        if archive_ws is None:
            archive_ws = workspace
            states = course_archive.resolve_course_states(
                workspace, now=moment)
        info = course_archive.state_for_course_ref(
            course_text, states, archive_ws)
    except Exception:  # noqa: BLE001 - 归档探测失败按未归档处理
        return False
    return bool(info and info.get("archived")
                and not info.get("review_active"))


def _find_matching_ddl(workspace: Workspace, item: dict[str, Any],
                       due: str) -> int:
    """工作台里已有同课程 / 同标题 / 同截止的待办时直接关联，避免重复建 DDL。"""
    try:
        from src.contracts.models import load_ddls
        rows = load_ddls(Path(workspace.root) / "ddls.json")
    except Exception:  # noqa: BLE001 - 读取失败按未命中处理
        return 0
    title_key = normalize_title_key(item.get("title"), item.get("course"))
    course_key = normalize_course(item.get("course"))
    due_key = _due_match_key(due)
    for row in rows:
        if row.status not in ("pending", "pending_confirm"):
            continue
        if _due_match_key(row.due) != due_key:
            continue
        if normalize_title_key(row.title, row.course) != title_key:
            continue
        if course_key and normalize_course(row.course) != course_key:
            continue
        return int(row.id or 0)
    return 0


def bind_host_api(root: str | Path, host_api: Any) -> None:
    _HOST_APIS[str(Path(root).resolve())] = host_api


def host_api_for(root: str | Path) -> Any:
    return _HOST_APIS.get(str(Path(root).resolve()))


def add_to_todo(workspace: Workspace, item_id: str, *, host_api: Any = None,
                now: datetime | None = None, auto: bool = False
                ) -> dict[str, Any]:
    item = _find_item(workspace, item_id)
    if item is None:
        raise FeedError("未找到对应的资讯条目。")
    course_archived = _course_is_archived(
        workspace, item.get("course"), now=now)
    added = load_added(workspace)
    existing = added.get(item["id"])
    if existing:
        return {"ok": True, "already": True, "item_id": item["id"],
                "ddl_id": int(existing.get("ddl_id") or 0),
                "added_at": str(existing.get("added_at") or ""),
                "course_archived": course_archived,
                "auto": bool(existing.get("auto"))}
    due, start_at, time_precision, kind = _resolve_ddl_schedule(
        item, auto=auto, now=now)
    link = item.get("url") or item.get("email_url") or ""
    label = item.get("channel_label") or item.get("source_name") or ""
    note_parts = [item.get("summary") or "",
                  ("来源：%s" % label) if label else ""]
    if item.get("location"):
        note_parts.append(f"地点：{item['location']}")
    note = "；".join(part for part in note_parts if part)[:4000]
    matched = _find_matching_ddl(workspace, item, due)
    if matched:
        entry = {"ddl_id": matched, "added_at": _stamp(now), "linked": True}
        if auto:
            entry["auto"] = True
        added[item["id"]] = entry
        _save_added(workspace, added)
        return {"ok": True, "already": True, "linked": True,
                "item_id": item["id"], "ddl_id": matched, "due": due,
                "start_at": start_at, "time_precision": time_precision,
                "title": item["title"],
                "course_archived": course_archived}
    api = host_api or host_api_for(workspace.root)
    location = str(item.get("location") or "").strip()
    if api is not None and hasattr(api, "add_ddl"):
        row = api.add_ddl(title=item["title"], due=due, note=note,
                          link=link, course=item.get("course") or "",
                          semester=workspace.semester_id,
                          source_label="info_feed", start_at=start_at,
                          kind=kind, time_precision=time_precision,
                          location=location)
    else:
        from src.planner.ddl import add_ddl
        row = add_ddl(Path(workspace.root) / "ddls.json",
                      course=item.get("course") or "",
                      title=item["title"], due=due, note=note, link=link,
                      semester=workspace.semester_id,
                      source_label="info_feed", start_at=start_at,
                      kind=kind, time_precision=time_precision,
                      location=location)
    ddl_id = int(row.get("id") or 0)
    entry = {"ddl_id": ddl_id, "added_at": _stamp(now)}
    if auto:
        entry["auto"] = True
    added[item["id"]] = entry
    _save_added(workspace, added)
    return {"ok": True, "already": False, "item_id": item["id"],
            "ddl_id": ddl_id, "due": due, "start_at": start_at,
            "time_precision": time_precision, "title": item["title"],
            "course_archived": course_archived,
            "auto": bool(auto)}


# ------------------------------------------------------------ 视图与同步 ----
def summary(workspace: Workspace, *, now: datetime | None = None
            ) -> dict[str, Any]:
    """轻量未读摘要：供前台唤醒 / 切网恢复时刷新未读角标与最新未读条目。"""
    moment = now or _now()
    today = moment.date().isoformat()
    items = load_items(workspace)
    read_map = load_read(workspace)
    unread_items: list[dict[str, Any]] = []
    unread_channels = {CHANNEL_COURSE: 0, CHANNEL_EMAIL: 0}
    unread_today = 0
    for item in items:
        if item["id"] in read_map:
            continue
        channels = [str(name) for name in (item.get("channels") or [])]
        for name in channels:
            if name in unread_channels:
                unread_channels[name] += 1
        if str(item.get("date") or "") == today:
            unread_today += 1
        unread_items.append({
            "id": item["id"],
            "title": item["title"],
            "source_id": item["source_id"],
            "date": item.get("date", ""),
            "channels": channels,
            "url": item.get("url", ""),
        })
    unread_items.sort(key=lambda row: str(row.get("date") or ""),
                      reverse=True)
    return {
        "ok": True,
        "summary": True,
        "counts": {
            "total": len(items),
            "read": len(read_map),
            "unread": len(unread_items),
            "unread_today": unread_today,
            "unread_channels": unread_channels,
        },
        "unread_items": unread_items[:5],
        "generated_at": _stamp(moment),
    }


def semester_context(workspace: Workspace) -> dict[str, Any]:
    entry = workspace.semester_entry()
    return {
        "id": workspace.semester_id,
        "display_name": str(entry.get("display_name")
                            or workspace.semester_id),
        "start_date": str(entry.get("start_date") or ""),
        "teaching_week": workspace.teaching_week(),
    }


def view(workspace: Workspace, *, filter_mode: str = "subscribed",
         query: str = "", show_read: bool = False, channel: str = "",
         unread_only: bool = False, now: datetime | None = None
         ) -> dict[str, Any]:
    filter_mode = "all" if str(filter_mode).lower() == "all" else "subscribed"
    channel = str(channel or "").strip().lower()
    if channel not in NOTIFY_CHANNELS:
        channel = ""
    keyword = str(query or "").strip().casefold()
    moment = now or _now()
    today = moment.date()
    catalog = load_catalog(workspace)
    items = load_items(workspace)
    subscriptions = set(load_subscriptions(workspace))
    added = load_added(workspace)
    read_map = load_read(workspace)
    sources = _source_index(catalog)
    recent_cutoff = (today - timedelta(days=RECENT_DAYS)).isoformat()
    recent_counts: dict[str, int] = {}
    unread_total = 0
    unread_channels = {CHANNEL_COURSE: 0, CHANNEL_EMAIL: 0}
    for item in items:
        if item["date"] >= recent_cutoff:
            recent_counts[item["source_id"]] = recent_counts.get(
                item["source_id"], 0) + 1
        if item["id"] in read_map:
            continue
        unread_total += 1
        for name in item.get("channels") or []:
            if name in unread_channels:
                unread_channels[name] += 1
    groups_out = []
    subscribed_sources = 0
    total_sources = 0
    for group in catalog["groups"]:
        sources_out = []
        subscribed_in_group = 0
        for source in group["sources"]:
            total_sources += 1
            subscribed = source["id"] in subscriptions
            if subscribed:
                subscribed_sources += 1
                subscribed_in_group += 1
            sources_out.append({
                "id": source["id"],
                "name": source["name"],
                "type": source["type"],
                "type_label": source["type_label"],
                "default_subscribed": source["default_subscribed"],
                "url": source.get("url", ""),
                "category": source.get("category", ""),
                "fetch_interval_min": source.get("fetch_interval_min", 60),
                "custom": bool(source.get("custom")),
                "subscribed": subscribed,
                "recent_count": recent_counts.get(source["id"], 0),
            })
        groups_out.append({
            "id": group["id"],
            "name": group["name"],
            "sources": sources_out,
            "subscribed_count": subscribed_in_group,
            "source_count": len(sources_out),
        })
    visible: list[dict[str, Any]] = []
    today_count = 0
    for item in items:
        source = sources.get(item["source_id"]) \
            or BUILTIN_NOTIFY_SOURCES.get(item["source_id"])
        if source is None:
            continue
        subscribed = item["source_id"] in subscriptions
        if filter_mode == "subscribed" and not subscribed:
            continue
        if channel and channel not in item["channels"]:
            continue
        haystack = " ".join((item["title"], item["source_name"],
                             item["location"], item["course"],
                             item["summary"])).casefold()
        if keyword and keyword not in haystack:
            continue
        read_entry = read_map.get(item["id"]) or {}
        is_read = item["id"] in read_map
        if is_read and (unread_only or not show_read):
            continue
        if item["date"] == today.isoformat():
            today_count += 1
        row = dict(item)
        row.update({
            "source_name": source["name"],
            "source_type": source["type"],
            "group_id": source["group_id"],
            "group_name": source["group_name"],
            "subscribed": subscribed,
            "added": item["id"] in added,
            "added_ddl_id": int((added.get(item["id"]) or {}).get("ddl_id")
                                or 0),
            "added_at": str((added.get(item["id"]) or {}).get("added_at")
                            or ""),
            "added_auto": bool((added.get(item["id"]) or {}).get("auto")),
            "read": is_read,
            "read_at": str(read_entry.get("read_at") or ""),
            "unread": not is_read,
            "due_at": str(row.get("due_at") or row.get("deadline") or ""),
        })
        visible.append(row)

    def sort_key(row: dict[str, Any]) -> tuple[int, int]:
        try:
            day = date.fromisoformat(row["date"])
        except ValueError:
            day = today
        if day >= today:
            return (0, day.toordinal())
        return (1, -day.toordinal())

    visible.sort(key=sort_key)
    return {
        "ok": True,
        "semester": semester_context(workspace),
        "groups": groups_out,
        "quick_links": catalog["quick_links"],
        "items": visible,
        "filter": filter_mode,
        "query": str(query or ""),
        "show_read": bool(show_read),
        "channel": channel,
        "unread_only": bool(unread_only),
        "source_types": SOURCE_TYPES,
        "categories": list(CATEGORIES),
        "channels": {
            CHANNEL_COURSE: CHANNEL_LABELS[CHANNEL_COURSE],
            CHANNEL_EMAIL: CHANNEL_LABELS[CHANNEL_EMAIL],
            "merged": CHANNEL_MERGED_LABEL,
        },
        "counts": {
            "total": len(items),
            "visible": len(visible),
            "today": today_count,
            "read": len(read_map),
            "unread": unread_total,
            "unread_channels": unread_channels,
            "subscribed_sources": subscribed_sources,
            "sources": total_sources,
        },
        "generated_at": _stamp(moment),
    }


def sync_items(workspace: Workspace, raw_items: Any, *,
               replace: bool = False) -> dict[str, Any]:
    catalog = load_catalog(workspace)
    sources = _source_index(catalog)
    normalized = _normalize_items(raw_items, sources)
    warnings = list(normalized["warnings"])
    incoming = normalized["items"]
    existing = [] if replace else load_items(workspace)
    by_id = {row["id"]: row for row in existing}
    added = updated = 0
    for row in incoming:
        if row["id"] in by_id:
            updated += 1
        else:
            added += 1
        by_id[row["id"]] = row
    merged = sorted(by_id.values(), key=lambda row: (row["date"], row["id"]))
    if len(merged) > MAX_ITEMS:
        merged = merged[-MAX_ITEMS:]
        warnings.append(f"条目超过 {MAX_ITEMS} 条，已保留最新部分")
    _write_json(workspace, state_path(workspace, ITEMS_FILE.name), {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _stamp(),
        "items": merged,
    })
    return {"ok": True, "added": added, "updated": updated,
            "total": len(merged), "warnings": warnings}


def _save_notify_items(workspace: Workspace, items: list[dict[str, Any]],
                       *, now: datetime | None = None) -> list[dict[str, Any]]:
    catalog = load_catalog(workspace)
    normalized = _normalize_items(items, _source_index(catalog))["items"]
    _write_json(workspace, state_path(workspace, ITEMS_FILE.name), {
        "schema_version": SCHEMA_VERSION,
        "updated_at": _stamp(now),
        "items": normalized,
    })
    return normalized


def _merge_channels(existing: Any, incoming: Any) -> list[str]:
    found = set(existing or []) | set(incoming or [])
    return [name for name in NOTIFY_CHANNELS if name in found]


def ingest_notification(workspace: Workspace, payload: Any, *,
                        host_api: Any = None,
                        now: datetime | None = None) -> dict[str, Any]:
    """接收 Bot 通知卡片：跨源幂等合并 + 强行动类自动联动 DDL。

    相同 dedup_key（或同 base_key 且发布时间在近似时间窗口内）的教学网 / 邮箱
    两张卡片会合并成同一条目，来源标签变为「教学网 · 邮件同步」，未读只计 1 次。
    """
    payload = payload if isinstance(payload, dict) else {}
    moment = now or _now()
    tier = infer_tier(payload, now=moment)
    if tier == TIER_SYSTEM:
        return {
            "ok": True, "action": "ignored", "reason": "system_ops",
            "item_id": "", "dedup_key": "", "channels": [],
            "channel_label": "", "tier": TIER_SYSTEM, "ddl_id": 0,
            "ddl_created": False, "unread": unread_count(workspace),
        }
    channel = str(payload.get("channel") or "").strip().lower()
    if channel not in NOTIFY_CHANNELS:
        raise FeedError("不支持的来源通道（仅支持 course_site / email）。")
    title = _clean_text(payload.get("title"), 200)
    if not title:
        raise FeedError("缺少通知标题。")
    course = _clean_text(payload.get("course"), 80)
    course_id = _clean_text(payload.get("course_id"), 80)
    summary = _clean_text(payload.get("summary"), MAX_TEXT) or title
    email_summary = _clean_text(payload.get("email_summary"), MAX_TEXT)
    email_body = _clean_text(payload.get("email_body"), MAX_TEXT)
    published = _clean_text(payload.get("published_at"), 40) \
        or moment.strftime("%Y-%m-%d %H:%M")
    deadline = _clean_text(payload.get("deadline"), 40)
    event_time = _clean_text(payload.get("event_time"), 40)
    event_end = _clean_text(payload.get("event_end"), 40)
    time_precision = _clean_text(payload.get("time_precision"), 12).lower()
    if time_precision not in TIME_PRECISIONS:
        time_precision = ""
    due_at = _clean_text(payload.get("due_at") or deadline, 40)
    if not deadline and not event_time and not event_end:
        plan = parse_notice_schedule("\n".join((title, summary)), now=moment)
        deadline = plan["deadline"]
        event_time = plan["event_time"]
        event_end = plan["event_end"]
        if not time_precision:
            time_precision = plan["time_precision"]
    if not time_precision:
        if any(":" in value for value in (deadline, event_time, event_end)):
            time_precision = "exact"
        elif any((deadline, event_time, event_end)):
            time_precision = "date_only"
    if tier == TIER_ACTION and deadline_expired(deadline, now=moment):
        tier = TIER_INFO
    url = _safe_url(payload.get("url"))
    email_url = _safe_url(payload.get("email_url"))
    if channel == CHANNEL_EMAIL:
        email_summary = email_summary or summary
        email_url = email_url or url
        url = ""
    dedup_key = _clean_text(payload.get("dedup_key"), 80) \
        or notification_dedup_key(course, course_id, title,
                                  when=published, now=moment)
    base_key = _clean_text(payload.get("base_key"), 80) \
        or notification_base_key(course, course_id, title)
    kind = _clean_text(payload.get("kind"), 32)
    kind_key = kind.lower()
    kind_label = _clean_text(payload.get("kind_label"), 24) \
        or KIND_LABELS.get(kind_key, kind)
    text = " ".join((title, summary))
    location = _notify_location(payload, text)
    category = _notify_category(payload, " ".join((title, summary, course)))
    requires_signup = bool(payload.get("requires_signup")) \
        or any(word in text for word in SIGNUP_WORDS)
    catalog = ensure_notify_sources(workspace)
    sources = _source_index(catalog)
    source_id = _clean_text(payload.get("source_id"), 40)
    if source_id not in sources:
        source_id = NOTIFY_SOURCE_IDS[channel]
    source = sources.get(source_id) or BUILTIN_NOTIFY_SOURCES[source_id]

    lock = FileLock(
        str(state_path(workspace, "feed_notify.json")) + ".lock",
        tag="info-feed-notify", timeout=10.0)
    with lock:
        items = load_items(workspace)
        by_id = {row["id"]: row for row in items}
        existing = None
        if dedup_key and ("feed-" + dedup_key) in by_id:
            existing = by_id["feed-" + dedup_key]
        if existing is None and dedup_key:
            existing = next((row for row in items
                             if row.get("dedup_key") == dedup_key), None)
        if existing is None and base_key:
            moment_ts = _parse_when(published, now=moment)
            candidates: list[tuple[float, dict[str, Any]]] = []
            for row in items:
                if not row.get("channels"):
                    continue
                row_base = row.get("base_key") or notification_base_key(
                    row.get("course"), row.get("course_id"), row.get("title"))
                if row_base != base_key:
                    continue
                row_ts = _parse_when(
                    row.get("published_at") or row.get("date"), now=moment)
                delta = abs((moment_ts - row_ts).total_seconds())
                if delta <= WINDOW_DAYS * 86400:
                    candidates.append((delta, row))
            if candidates:
                candidates.sort(key=lambda pair: pair[0])
                existing = candidates[0][1]

        action = "created"
        if existing is not None:
            merged = dict(existing)
            changes = False
            old_channels = list(merged.get("channels") or [])
            channels = _merge_channels(old_channels, [channel])
            if channels != old_channels:
                merged["channels"] = channels
                merged["channel_label"] = channel_label(channels)
                changes = True
            if not merged.get("dedup_key") and dedup_key:
                merged["dedup_key"] = dedup_key
                changes = True
            if not merged.get("base_key") and base_key:
                merged["base_key"] = base_key
                changes = True
            if course and not merged.get("course"):
                merged["course"] = course
                changes = True
            if course_id and not merged.get("course_id"):
                merged["course_id"] = course_id
                changes = True
            if channel == CHANNEL_EMAIL and email_summary \
                    and email_summary != merged.get("email_summary"):
                merged["email_summary"] = email_summary
                changes = True
            if email_url and not merged.get("email_url"):
                merged["email_url"] = email_url
                changes = True
            if email_body and not merged.get("email_body"):
                merged["email_body"] = email_body
                changes = True
            if channel == CHANNEL_COURSE and url \
                    and not merged.get("url"):
                merged["url"] = url
                changes = True
            if channel == CHANNEL_COURSE and summary \
                    and summary != merged.get("summary") \
                    and (merged.get("summary") in (
                        "", merged.get("title"), merged.get("email_summary"))
                        or len(summary) > len(str(merged.get("summary") or ""))):
                merged["summary"] = summary
                changes = True
            if deadline and merged.get("deadline") != deadline:
                merged["deadline"] = deadline
                changes = True
            if due_at and merged.get("due_at") != due_at:
                merged["due_at"] = due_at
                changes = True
            if event_time and merged.get("event_time") != event_time:
                merged["event_time"] = event_time
                changes = True
            if event_end and merged.get("event_end") != event_end:
                merged["event_end"] = event_end
                changes = True
            if time_precision and merged.get("time_precision") != time_precision:
                merged["time_precision"] = time_precision
                changes = True
            if tier == TIER_ACTION and kind_key != KIND_SCOPE \
                    and str(merged.get("kind") or "").lower() != KIND_SCOPE \
                    and merged.get("tier") != TIER_ACTION:
                merged["tier"] = TIER_ACTION
                changes = True
            elif not merged.get("tier"):
                merged["tier"] = tier
                changes = True
            if merged.get("tier") == TIER_ACTION and deadline_expired(
                    merged.get("deadline"), now=moment):
                merged["tier"] = TIER_INFO
                changes = True
            if kind and kind != merged.get("kind"):
                old_kind = str(merged.get("kind") or "").strip().lower()
                if not old_kind or old_kind == KIND_ANNOUNCEMENT \
                        or kind_key == KIND_SCOPE:
                    merged["kind"] = kind
                    changes = True
            if kind_label and str(merged.get("kind") or "").lower() == kind_key \
                    and merged.get("kind_label") != kind_label:
                merged["kind_label"] = kind_label
                changes = True
            if kind_key == KIND_SCOPE and not deadline and not event_time \
                    and not event_end and merged.get("tier") != TIER_INFO:
                merged["tier"] = TIER_INFO
                changes = True
            if category and merged.get("category") in ("", "其他", "通知") \
                    and merged.get("category") != category:
                merged["category"] = category
                changes = True
            if requires_signup and not merged.get("requires_signup"):
                merged["requires_signup"] = True
                changes = True
            if location and not merged.get("location"):
                merged["location"] = location
                changes = True
            if changes:
                items = [merged if row["id"] == existing["id"] else row
                         for row in items]
                _save_notify_items(workspace, items, now=moment)
                action = "merged"
            else:
                action = "duplicate"
            stored_item = merged
        else:
            item = {
                "id": "feed-" + dedup_key,
                "source_id": source_id,
                "group_id": source["group_id"],
                "category": category,
                "title": title,
                "published_at": published,
                "event_time": event_time,
                "event_end": event_end,
                "time_precision": time_precision,
                "location": location,
                "deadline": deadline,
                "due_at": due_at,
                "requires_signup": requires_signup,
                "summary": summary,
                "url": url,
                "channels": [channel],
                "dedup_key": dedup_key,
                "base_key": base_key,
                "course": course,
                "course_id": course_id,
                "tier": tier,
                "kind": kind,
                "kind_label": kind_label,
                "email_summary": email_summary,
                "email_body": email_body,
                "email_url": email_url,
            }
            items.append(item)
            normalized = _save_notify_items(workspace, items, now=moment)
            stored_item = next((row for row in normalized
                                if row["id"] == item["id"]), item)
        item_id = str(stored_item.get("id") or "")
        ddl_id = 0
        ddl_created = False
        if stored_item.get("tier") == TIER_ACTION:
            res = add_to_todo(workspace, item_id, host_api=host_api,
                              now=moment, auto=True)
            ddl_id = int(res.get("ddl_id") or 0)
            ddl_created = not res.get("already")
        normalized_now = load_items(workspace)
        current = next((row for row in normalized_now
                        if row["id"] == item_id), stored_item)
        return {
            "ok": True,
            "action": action,
            "item_id": item_id,
            "dedup_key": current.get("dedup_key") or dedup_key,
            "base_key": current.get("base_key") or base_key,
            "channels": list(current.get("channels") or []),
            "channel_label": current.get("channel_label")
            or channel_label(current.get("channels")),
            "tier": current.get("tier") or tier,
            "ddl_id": ddl_id,
            "ddl_created": ddl_created,
            "unread": unread_count(workspace),
            "item": {
                "id": item_id,
                "title": current.get("title") or title,
                "course": current.get("course") or course,
                "published_at": current.get("published_at") or published,
                "event_time": current.get("event_time") or event_time,
                "event_end": current.get("event_end") or event_end,
                "deadline": current.get("deadline") or deadline,
                "time_precision": current.get("time_precision")
                or time_precision,
                "kind": current.get("kind") or kind,
                "kind_label": current.get("kind_label") or kind_label,
                "summary": current.get("summary") or summary,
                "url": current.get("url") or "",
                "email_summary": current.get("email_summary") or "",
                "channels": list(current.get("channels") or []),
                "channel_label": current.get("channel_label") or "",
            },
        }


# ------------------------------------------------------------ 健康探针 ----
def health(workspace: Workspace) -> dict[str, Any]:
    try:
        paths = ensure_state(workspace)
        catalog = load_catalog(workspace)
        items = load_items(workspace)
        subscriptions = load_subscriptions(workspace)
    except (FeedError, OSError, ValueError) as exc:
        return {"status": "error",
                "summary": f"资讯存储不可用：{exc}"}
    return {
        "status": "healthy",
        "summary": (f"资讯存储可用：{len(catalog['groups'])} 个分组 / "
                    f"{sum(len(g['sources']) for g in catalog['groups'])} 个信源 / "
                    f"{len(items)} 条资讯；已订阅 {len(subscriptions)} 个信源。"),
        "metrics": {
            "groups": len(catalog["groups"]),
            "sources": sum(len(g["sources"]) for g in catalog["groups"]),
            "items": len(items),
            "subscribed": len(subscriptions),
            "state_dir": str(Path(paths["catalog"]).parent),
        },
    }
