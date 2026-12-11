# -*- coding: utf-8 -*-
"""五标签页 Web 控制台（离线 KaTeX、隔离问答、可触发动作）。"""
from .data import (  # noqa: F401
    WebError,
    affairs_view,
    board_view,
    chat,
    cheatsheet_text,
    exam_view,
    ingest_wrong_image,
    lecture_view,
    load_chat,
    overview,
    recall_view,
    run_action,
    sprint_view,
    workshop_view,
)
from .ocr import OcrUnavailable, ocr_available, ocr_image, resolve_vision_hook  # noqa: F401
from .server import (  # noqa: F401
    WebServer,
    create_web_server,
    ensure_token,
    serve,
    token_path,
)

__all__ = [
    "OcrUnavailable",
    "WebError",
    "WebServer",
    "affairs_view",
    "board_view",
    "chat",
    "cheatsheet_text",
    "create_web_server",
    "ensure_token",
    "exam_view",
    "ingest_wrong_image",
    "lecture_view",
    "load_chat",
    "ocr_available",
    "ocr_image",
    "overview",
    "recall_view",
    "resolve_vision_hook",
    "run_action",
    "serve",
    "sprint_view",
    "token_path",
    "workshop_view",
]
