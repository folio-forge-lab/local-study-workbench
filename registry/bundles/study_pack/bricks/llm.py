# -*- coding: utf-8 -*-
"""可选 LLM 增强钩子：标准回调接口 + 本地规则降级。

没有配置 LLM 时，费曼自测批改与语义补全全部走本地确定性规则，
绝不阻断主流程；配置后也只有在调用失败时才回退。

workspace.json 的配置约定（可选）::

    "llm": {
      "enabled": true,
      "command": ["my-llm-cli", "--model", "demo"],
      "timeout": 60
    }

``command`` 为标准输入 -> 标准输出的任意可执行命令；本仓库不内置任何
供应商 SDK，也不会自动联网。
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
import unicodedata
from pathlib import Path
from typing import Any, Protocol

from src.common.textio import decode_bytes, utf8_child_env
from .mastery import normalize_rating

SYSTEM_PROMPT = (
    "你是本地复习工作台的费曼自测助教。"
    "请只输出 JSON：{\"rating\":\"again|hard|good\",\"feedback\":\"中文反馈\","
    "\"missing\":[\"遗漏要点\"]}，不要输出其他文字。")


class LLMClient(Protocol):
    def complete(self, prompt: str, *, system: str = "") -> str: ...


class CommandLLM:
    """标准回调接口的命令行实现：stdin -> stdout。"""

    def __init__(self, command: list[str], timeout: float = 60.0) -> None:
        if not command:
            raise ValueError("LLM command 不能为空。")
        self.command = [str(item) for item in command]
        self.timeout = max(1.0, float(timeout))

    def complete(self, prompt: str, *, system: str = "") -> str:
        payload = (system + "\n\n" + prompt) if system else prompt
        completed = subprocess.run(
            self.command, input=payload.encode("utf-8"),
            capture_output=True, timeout=self.timeout,
            env=utf8_child_env())
        if completed.returncode != 0:
            raise RuntimeError(
                f"LLM 命令返回码 {completed.returncode}："
                f"{decode_bytes(completed.stderr).strip()[:200]}")
        return decode_bytes(completed.stdout)


def resolve_llm(workspace: Any) -> LLMClient | None:
    """按 workspace.json 的 llm 配置解析回调；未启用返回 None。"""
    config = getattr(workspace, "workspace", None)
    llm_cfg = config.get("llm") if isinstance(config, dict) else None
    if not isinstance(llm_cfg, dict) or not llm_cfg.get("enabled"):
        return None
    command = llm_cfg.get("command")
    if isinstance(command, str):
        command = shlex.split(command)
    if not isinstance(command, list) or not command:
        return None
    try:
        return CommandLLM(command, timeout=llm_cfg.get("timeout") or 60)
    except (TypeError, ValueError):
        return None


def _norm(text: Any) -> str:
    value = unicodedata.normalize("NFKC", str(text or "")).lower()
    value = re.sub(r"\\[a-zA-Z]+\*?", "", value)
    return re.sub(r"[\W_]+", "", value, flags=re.UNICODE)


def _cjk_bigrams(text: str) -> list[str]:
    chars = re.findall(r"[\u3400-\u9fff]", text)
    return ["".join(chars[index:index + 2])
            for index in range(len(chars) - 1)]


def _brick_terms(brick: dict[str, Any]) -> list[str]:
    terms: list[str] = []

    def add(value: Any) -> None:
        raw = str(value or "").strip()
        if not raw or _norm(raw) in {_norm(item) for item in terms}:
            return
        if len(_norm(raw)) >= 2 or raw.isdigit():
            terms.append(raw)

    for hint in brick.get("kp_hints") or []:
        for part in re.split(r"[/、,，;；()（）·\s]+", str(hint)):
            add(part)
    body = str(brick.get("body_md") or "")
    for bold in re.findall(r"\*\*([^*\n]+)\*\*", body):
        add(bold)
    title = str(brick.get("title") or "")
    for token in re.findall(r"[A-Za-z]{2,}", title + " " + body):
        add(token)
    for snippet in re.findall(r"\$([^$]+)\$", body):
        for token in re.findall(r"[A-Za-z]{2,}|\d+(?:\.\d+)?", snippet):
            add(token)
    for token in re.findall(r"(?<!\w)-?\d+(?:\.\d+)?", body):
        add(token)
    return terms[:10]


def _title_tokens(brick: dict[str, Any]) -> list[str]:
    title = str(brick.get("title") or "")
    tokens = [token for token in re.split(r"[/、,，;；()（）·\s:：]+", title)
              if len(_norm(token)) >= 2]
    tokens.extend(_cjk_bigrams(title))
    seen: set[str] = set()
    ordered: list[str] = []
    for token in tokens:
        key = _norm(token)
        if key and key not in seen:
            seen.add(key)
            ordered.append(token)
    return ordered[:8]


def _local_feynman(brick: dict[str, Any], explanation: str) -> dict[str, Any]:
    norm_exp = _norm(explanation)
    terms = _brick_terms(brick)
    title_tokens = _title_tokens(brick)
    matched = [term for term in terms if _norm(term) and _norm(term) in norm_exp]
    missing = [term for term in terms if term not in matched]
    score = round(len(matched) / len(terms), 3) if terms else (
        1.0 if len(norm_exp) >= 40 else 0.5)
    title_hit = (not title_tokens) or any(
        _norm(token) in norm_exp for token in title_tokens)
    if len(norm_exp) < 12:
        rating = "again"
        feedback = "解释过短，先完整说出结论（建议至少一句话）再自证。"
    elif terms and score >= 0.6 and title_hit:
        rating = "good"
        feedback = "核心结论与关键前提基本覆盖，可以进入下一砖块。"
    elif terms and score >= 0.3:
        rating = "hard"
        feedback = "已覆盖部分要点，仍有遗漏：" + "、".join(missing[:5]) + "。"
    elif not terms and len(norm_exp) >= 40:
        rating = "good"
        feedback = "该砖块没有可提取的关键词，解释长度达标。"
    else:
        rating = "again"
        expected = "、".join(terms[:5]) or "核心结论"
        feedback = f"未命中核心结论或前提（应涉及：{expected}）。"
    return {
        "ok": True,
        "brick_id": str(brick.get("brick_id") or ""),
        "title": str(brick.get("title") or ""),
        "source": "local",
        "rating": rating,
        "score": score,
        "title_hit": title_hit,
        "matched_terms": matched,
        "missing_terms": missing,
        "feedback": feedback,
    }


def _parse_llm_json(raw: str) -> dict[str, Any]:
    text = str(raw or "").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LLM 输出不是 JSON 对象")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("LLM 输出 JSON 不是对象")
    return data


def feynman_check(brick: dict[str, Any], explanation: str,
                  llm: LLMClient | None = None) -> dict[str, Any]:
    """费曼自测批改：有 LLM 用 LLM，失败/未配置时本地规则兜底。"""
    local = _local_feynman(brick, explanation)
    if llm is None:
        return local
    prompt = (
        f"砖块标题：{brick.get('title', '')}\n"
        f"砖块正文：\n{str(brick.get('body_md') or '')[:3000]}\n\n"
        f"学生解释：\n{explanation}\n\n"
        "请按 JSON 给出评级与遗漏要点。")
    try:
        data = _parse_llm_json(llm.complete(prompt, system=SYSTEM_PROMPT))
        rating = normalize_rating(data.get("rating"))
        if rating is None:
            raise ValueError(f"无法识别的评级：{data.get('rating')!r}")
        feedback = str(data.get("feedback") or "").strip()
        missing = [str(item).strip() for item in data.get("missing") or []
                   if str(item).strip()]
        result = dict(local)
        result.update({
            "source": "llm",
            "rating": rating,
            "feedback": feedback or local["feedback"],
            "missing_terms": missing or local["missing_terms"],
            "local_rating": local["rating"],
        })
        return result
    except Exception as exc:  # noqa: BLE001 - 任何 LLM 故障都降级
        local["llm_error"] = type(exc).__name__
        local["note"] = "LLM 不可用，已降级为本地规则自检。"
        return local


def _local_semantic(query: str, bricks: list[dict[str, Any]],
                    limit: int) -> list[dict[str, Any]]:
    terms = [term for term in re.split(r"[\s,，、;；]+", str(query or "").strip())
             if len(term) >= 2]
    if not terms:
        return []
    scored: list[dict[str, Any]] = []
    for brick in bricks:
        title = str(brick.get("title") or "")
        kp_text = " ".join(str(item) for item in brick.get("kp_hints") or [])
        body = str(brick.get("body_md") or "")
        score = 0.0
        for term in terms:
            if term in title:
                score += 2.0
            if term in kp_text:
                score += 1.0
            if term in body:
                score += 0.5
        if score > 0:
            scored.append({
                "brick_id": str(brick.get("brick_id") or ""),
                "title": title,
                "score": round(score, 2),
                "reason": "本地关键词语义匹配",
                "source": "local",
            })
    scored.sort(key=lambda item: (-item["score"], item["brick_id"]))
    return scored[:max(1, int(limit))]


def semantic_complete(query: str, bricks: list[dict[str, Any]],
                      llm: LLMClient | None = None,
                      limit: int = 3) -> list[dict[str, Any]]:
    """语义补全钩子：本地关键词召回 + 可选 LLM 重排/扩展。"""
    local = _local_semantic(query, bricks, limit)
    if llm is None:
        return local
    catalog = "\n".join(
        f"- {brick.get('brick_id')}: {brick.get('title')}"
        for brick in bricks[:120])
    prompt = (
        f"检索意图：{query}\n\n本地砖块目录：\n{catalog}\n\n"
        "请选择最相关的至多 %d 条，只输出 JSON：{\"brick_ids\":[...]}" % limit)
    try:
        data = _parse_llm_json(llm.complete(prompt, system=SYSTEM_PROMPT))
        wanted = [str(item).strip() for item in data.get("brick_ids") or []] \
            if isinstance(data.get("brick_ids"), list) else []
        index = {str(brick.get("brick_id")): brick for brick in bricks}
        results: list[dict[str, Any]] = []
        for brick_id in wanted[:limit]:
            brick = index.get(brick_id)
            if brick is None:
                continue
            results.append({
                "brick_id": brick_id,
                "title": str(brick.get("title") or ""),
                "score": 0.0,
                "reason": "LLM 语义补全",
                "source": "llm",
            })
        if results:
            return results
        raise ValueError("LLM 未返回有效 brick_ids")
    except Exception as exc:  # noqa: BLE001
        for item in local:
            item["llm_error"] = type(exc).__name__
        return local
