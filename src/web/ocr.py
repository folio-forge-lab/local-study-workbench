# -*- coding: utf-8 -*-
"""可选本地 OCR 与标准视觉转写钩子。

* OCR 依赖可选包 ``rapidocr_onnxruntime``；缺失/调用失败时抛出
  ``OcrUnavailable``，由 Web 层降级为手动文本录题。
* 视觉钩子通过 ``workspace.json`` 的 ``vision.command`` 配置：命令接收
  图片临时文件路径作为唯一参数，标准输出作为转写文本。
"""
from __future__ import annotations

import importlib.util
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from ..common.subprocess_utils import silent_subprocess_kwargs
from ..common.textio import decode_bytes, utf8_child_env

OCR_MODULE = "rapidocr_onnxruntime"


class OcrUnavailable(RuntimeError):
    pass


def ocr_available() -> bool:
    return importlib.util.find_spec(OCR_MODULE) is not None


def ocr_image(image_bytes: bytes) -> str:
    if not image_bytes:
        raise OcrUnavailable("没有收到图片数据。")
    if importlib.util.find_spec(OCR_MODULE) is None:
        raise OcrUnavailable(
            "未安装可选依赖 rapidocr_onnxruntime；请手动输入题干，"
            "或安装后再用图片录题。")
    temp_path = None
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as stream:
            stream.write(image_bytes)
            temp_path = Path(stream.name)
        result, _elapsed = RapidOCR()(str(temp_path))
    except Exception as exc:  # noqa: BLE001 - 任何 OCR 故障都降级
        raise OcrUnavailable(f"本地 OCR 失败（{type(exc).__name__}）。") from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    lines = []
    for item in result or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            text = str(item[1]).strip()
            if text:
                lines.append(text)
    text = "\n".join(lines).strip()
    if not text:
        raise OcrUnavailable("本地 OCR 未识别出文本，请手动录入。")
    return text


def _decode_output(raw: bytes) -> str:
    return decode_bytes(raw)


def resolve_vision_hook(workspace: Any) -> Callable[[bytes], str] | None:
    config = getattr(workspace, "workspace", {})
    vision = config.get("vision") if isinstance(config, dict) else None
    command = vision.get("command") if isinstance(vision, dict) else None
    if isinstance(command, str):
        command = shlex.split(command)
    if not isinstance(command, list) or not command:
        return None
    timeout = 60
    try:
        timeout = int(vision.get("timeout") or 60)
    except (TypeError, ValueError):
        pass

    def hook(image_bytes: bytes) -> str:
        if not image_bytes:
            raise ValueError("没有收到图片数据。")
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                    suffix=".png", delete=False) as stream:
                stream.write(image_bytes)
                temp_path = Path(stream.name)
            completed = subprocess.run(
                [str(item) for item in command] + [str(temp_path)],
                capture_output=True, timeout=timeout, env=utf8_child_env(),
                **silent_subprocess_kwargs())
            if completed.returncode != 0:
                raise RuntimeError(f"视觉钩子返回码 {completed.returncode}")
            return _decode_output(completed.stdout).strip()
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    return hook
