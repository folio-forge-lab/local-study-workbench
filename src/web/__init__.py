# -*- coding: utf-8 -*-
"""Web 控制台（离线 KaTeX、空间 / 事务视图、插件中心与隔离问答）。"""
from .data import (  # noqa: F401
    WebError,
    affairs_view,
    calendar_text,
    chat,
    lecture_view,
    load_chat,
    materials_view,
    overview,
    resolve_material,
    run_action,
    set_material_status,
    spaces_view,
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
    "calendar_text",
    "chat",
    "create_web_server",
    "ensure_token",
    "lecture_view",
    "load_chat",
    "materials_view",
    "ocr_available",
    "ocr_image",
    "overview",
    "resolve_material",
    "resolve_vision_hook",
    "run_action",
    "serve",
    "set_material_status",
    "spaces_view",
    "token_path",
]
