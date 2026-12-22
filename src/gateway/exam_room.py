# -*- coding: utf-8 -*-
"""按学号确定性解析考场：读本地私有 student_id + DDL 公告正文，不调用 LLM。

学号只从本地私有配置读取（``workspace.json.assistant.student_id`` 或环境变量
``STUDY_STUDENT_ID``，由外部桥接注入），不在返回值、日志或外部提示词里
回显原文。规则无法唯一确定时返回明确 status，绝不猜测。
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

from ..contracts.models import load_ddls

STUDENT_ID_ENV_KEYS = ("STUDY_STUDENT_ID",)

# 考场/教室形态：二教306、一教101教室、理教201、A101 等。
ROOM_RE = re.compile(
    r"(?:(?:[一二三四五六七八九十]{1,3}|\d{1,3})\s*(?:教|楼|馆|号院|座)\s*[A-Za-z]?\s*\d{1,4}"
    r"|[A-Za-z]\s*\d{2,4})")
_NUM = r"(?P<num>\d{3,12})"
_CMP_OPS = (
    (r"小于等于|小于或等于|不大于|不超过|≤|<=|低于", "<="),
    (r"大于等于|大于或等于|不小于|不低于|≥|>=|高于", ">="),
    (r"小于|<|低于", "<"),
    (r"大于|>|高于|超过", ">"),
)
_CMP_RE = re.compile(
    r"(?:学号|编号|号)?\s*(?:" + "|".join(op for op, _ in _CMP_OPS)
    + r")\s*[#＃]?\s*" + _NUM)
_RANGE_RE = re.compile(r"(?<!\d)(?P<low>\d{3,12})\s*(?:[-–—~～至到])\s*(?P<high>\d{3,12})(?!\d)")
_DEFAULT_RE = re.compile(r"(?:其余|其他|剩余|余下|其它的|其他的)")
_CLAUSE_SPLIT_RE = re.compile(r"[，,。；;\n\r!！?？]+")


def _clean_text(value: Any) -> str:
    return unicodedata.normalize("NFKC", str(value or ""))


def _clean_room(text: str) -> str:
    room = re.sub(r"\s+", "", str(text or ""))
    return room


def _find_room(clause: str) -> str:
    match = ROOM_RE.search(clause)
    if match:
        return _clean_room(match.group(0))
    # 兜底：紧跟在「在/到/去/考场/地点」后面的短词（仅当含数字或「教/楼/馆」时认）。
    tail = re.search(
        r"(?:在|到|去|至|于|考场|地点|教室)\s*[:：]?\s*([^\s，,。；;、]{2,16})", clause)
    if tail:
        token = _clean_room(tail.group(1))
        token = re.sub(r"(?:教室|考场|考试|进行|参加)+$", "", token)
        if token and (re.search(r"\d", token) or re.search(r"[教楼馆]", token)):
            return token
    return ""


def _cmp_kind(token: str) -> str:
    for pattern, op in _CMP_OPS:
        if re.fullmatch(pattern, token):
            return op
    return ""


def parse_room_rules(text: Any) -> list[dict[str, Any]]:
    """把公告正文解析成规则列表（不读学号、不判断命中）。"""
    raw = _clean_text(text)
    rules: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()

    def add(rule: dict[str, Any]) -> None:
        key = (rule.get("kind"), rule.get("op"), rule.get("value"),
               rule.get("low"), rule.get("high"), rule.get("room"))
        if rule.get("room") and key not in seen:
            seen.add(key)
            rules.append(rule)

    for clause in _CLAUSE_SPLIT_RE.split(raw):
        clause = clause.strip()
        if not clause:
            continue
        room = _find_room(clause)
        if not room:
            continue
        matched_cmp = False
        for op_match in _CMP_RE.finditer(clause):
            token = op_match.group(0)
            cmp_match = re.search(
                r"(小于等于|小于或等于|不大于|不超过|≤|<=|低于|大于等于|大于或等于|"
                r"不小于|不低于|≥|>=|高于|小于|<|大于|>|超过)", token)
            if not cmp_match:
                continue
            op = _cmp_kind(cmp_match.group(1))
            if not op:
                continue
            value = int(op_match.group("num"))
            add({"kind": "cmp", "op": op, "value": value, "room": room,
                 "raw": clause})
            matched_cmp = True
        if matched_cmp:
            continue
        range_match = _RANGE_RE.search(clause)
        if range_match:
            low = int(range_match.group("low"))
            high = int(range_match.group("high"))
            if low <= high:
                add({"kind": "range", "low": low, "high": high, "room": room,
                     "raw": clause})
            continue
        if _DEFAULT_RE.search(clause):
            add({"kind": "default", "room": room, "raw": clause})
    return rules


def _rule_matches(rule: dict[str, Any], sid: int) -> bool:
    kind = rule.get("kind")
    if kind == "cmp":
        op = rule.get("op")
        value = int(rule.get("value") or 0)
        if op == "<=":
            return sid <= value
        if op == "<":
            return sid < value
        if op == ">=":
            return sid >= value
        if op == ">":
            return sid > value
        return False
    if kind == "range":
        return int(rule.get("low") or 0) <= sid <= int(rule.get("high") or 0)
    return False


def resolve_exam_room_from_text(text: Any, *, student_id: Any = None
                                ) -> dict[str, Any]:
    """纯函数：按公告正文 + 学号返回解析结果（不读文件、不落日志）。"""
    rules = parse_room_rules(text)
    if not rules:
        return {"ok": False, "status": "unresolved", "location": "",
                "matched_rule": "", "confidence": "none",
                "message": "公告正文里没有找到可确定解析的考场分配规则。"}
    sid_text = re.sub(r"\s+", "", str(student_id or ""))
    if not sid_text or not sid_text.isdigit():
        return {"ok": False, "status": "no_student_id", "location": "",
                "matched_rule": "", "confidence": "none",
                "message": "未配置本地私有 student_id，无法按学号确定考场。"}
    sid = int(sid_text)
    matched = [rule for rule in rules
               if rule.get("kind") in ("cmp", "range") and _rule_matches(rule, sid)]
    rooms = []
    for rule in matched:
        if rule["room"] not in rooms:
            rooms.append(rule["room"])
    if len(rooms) > 1:
        return {"ok": False, "status": "ambiguous", "location": "",
                "matched_rule": "",
                "candidates": rooms,
                "confidence": "none",
                "message": "多条学号规则同时命中且考场不同，需要人工确认。"}
    if len(rooms) == 1:
        rule_text = "；".join(str(rule.get("raw") or "") for rule in matched)
        return {"ok": True, "status": "resolved", "location": rooms[0],
                "matched_rule": rule_text[:300], "confidence": "high",
                "message": "按学号规则确定考场：%s" % rooms[0]}
    defaults = [rule for rule in rules if rule.get("kind") == "default"]
    default_rooms = []
    for rule in defaults:
        if rule["room"] not in default_rooms:
            default_rooms.append(rule["room"])
    if len(default_rooms) > 1:
        return {"ok": False, "status": "ambiguous", "location": "",
                "matched_rule": "", "candidates": default_rooms,
                "confidence": "none",
                "message": "「其余」规则给出多个不同考场，需要人工确认。"}
    if len(default_rooms) == 1:
        return {"ok": True, "status": "resolved", "location": default_rooms[0],
                "matched_rule": str(defaults[0].get("raw") or "")[:300],
                "confidence": "high",
                "message": "按「其余」规则确定考场：%s" % default_rooms[0]}
    return {"ok": False, "status": "unresolved", "location": "",
            "matched_rule": "", "confidence": "none",
            "message": "学号未命中公告里的任何考场规则，且没有「其余」兜底规则。"}


def _read_private_student_id(root: Path) -> str:
    try:
        payload = json.loads((root / "workspace.json").read_text(
            encoding="utf-8-sig"))
    except (OSError, ValueError):
        payload = {}
    assistant = payload.get("assistant") if isinstance(payload, dict) else None
    if isinstance(assistant, dict):
        value = str(assistant.get("student_id") or "").strip()
        if value:
            return value
    if isinstance(payload, dict):
        value = str(payload.get("student_id") or "").strip()
        if value:
            return value
    import os
    for key in STUDENT_ID_ENV_KEYS:
        value = str(os.environ.get(key) or "").strip()
        if value:
            return value
    return ""


def resolve_exam_room(workspace_or_root: Any, ddl_id: Any, *,
                      student_id: Any = None,
                      items: Iterable[dict[str, Any]] | None = None
                      ) -> dict[str, Any]:
    """按 #id 读取 DDL 公告并确定性解析考场（找不到/无学号/歧义都给出明确状态）。"""
    if isinstance(workspace_or_root, (str, Path)):
        root = Path(workspace_or_root)
    else:
        root = Path(getattr(workspace_or_root, "root", workspace_or_root))
    try:
        target_id = int(str(ddl_id).lstrip("#＃").strip())
    except (TypeError, ValueError):
        return {"ok": False, "status": "bad_id", "ddl_id": 0, "location": "",
                "matched_rule": "", "confidence": "none",
                "message": "ddl_id 必须是整数编号。"}
    if items is None:
        try:
            rows = [item.to_dict() for item in load_ddls(root / "ddls.json")]
        except Exception:  # noqa: BLE001 - 损坏的 ddls.json 按未找到处理
            rows = []
        items = rows
    item = next((row for row in items
                 if isinstance(row, dict) and int(row.get("id") or 0) == target_id),
                None)
    if item is None:
        return {"ok": False, "status": "not_found", "ddl_id": target_id,
                "location": "", "matched_rule": "", "confidence": "none",
                "message": "未找到 DDL #%d。" % target_id}
    sid = str(student_id or "").strip() or _read_private_student_id(root)
    body = "\n".join(str(item.get(key) or "") for key in (
        "note", "summary", "title", "quote"))
    result = resolve_exam_room_from_text(body, student_id=sid)
    result["ddl_id"] = target_id
    result["course"] = str(item.get("course") or "")
    result["title"] = str(item.get("title") or "")
    result["current_location"] = str(
        item.get("location") or item.get("place") or "").strip()
    return result
