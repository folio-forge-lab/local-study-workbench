# -*- coding: utf-8 -*-
"""题库 SQLite FTS5 全文索引：构建（原子替换）与检索。"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Iterable

from ..contracts.models import QuestionItem

FTS_TABLE = "questions_fts"


def _detect_tokenizer(conn: sqlite3.Connection) -> str:
    """优先 trigram（对 CJK 子串友好），不支持时回退 unicode61。"""
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE temp._fts_probe USING fts5(x, tokenize='trigram')")
        conn.execute("DROP TABLE temp._fts_probe")
        return "trigram"
    except sqlite3.OperationalError:
        return "unicode61"


def build_index(db_path: str | Path, questions: Iterable[QuestionItem]) -> dict:
    """重建 FTS 索引：临时库构建成功后 os.replace 原子替换。"""
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + f".tmp-{os.getpid()}")
    for suffix in ("", "-journal", "-wal", "-shm"):
        Path(str(tmp) + suffix).unlink(missing_ok=True)
    rows: list[tuple[str, str, str, str, str]] = []
    conn = sqlite3.connect(str(tmp))
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        tokenizer = _detect_tokenizer(conn)
        conn.execute(
            f"CREATE VIRTUAL TABLE {FTS_TABLE} USING fts5("
            "question_id UNINDEXED, title, stem, answer, tags, "
            f"tokenize='{tokenizer}')")
        conn.execute("CREATE TABLE meta_kv (key TEXT PRIMARY KEY, value TEXT)")
        conn.executemany(
            "INSERT INTO meta_kv(key, value) VALUES(?, ?)",
            [("schema_version", "1.0"), ("tokenizer", tokenizer)])
        rows = [(item.question_id, item.title, item.stem_md, item.answer_md,
                 " ".join(item.tags)) for item in questions]
        conn.executemany(
            f"INSERT INTO {FTS_TABLE}(question_id, title, stem, answer, tags) "
            "VALUES (?, ?, ?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp, target)
    return {"db": target.name, "tokenizer": tokenizer, "indexed": len(rows)}


def search(db_path: str | Path, query: str, limit: int = 10) -> list[dict]:
    """按 FTS5 MATCH 语法检索，返回 question_id / title / snippet。"""
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"FTS 索引不存在：{path}")
    conn = sqlite3.connect(str(path))
    try:
        cursor = conn.execute(
            f"SELECT question_id, title, "
            f"snippet({FTS_TABLE}, 2, '[', ']', '…', 12) "
            f"FROM {FTS_TABLE} WHERE {FTS_TABLE} MATCH ? "
            f"ORDER BY rank LIMIT ?",
            (str(query), int(limit)))
        return [{"question_id": row[0], "title": row[1], "snippet": row[2]}
                for row in cursor.fetchall()]
    finally:
        conn.close()
