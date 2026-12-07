"""上传图片校验：大小、magic bytes、格式、边长与总像素。

不能只信文件名后缀和 Content-Type；在进入识别/落盘前先真正解一次图片头。
"""
from __future__ import annotations

import io

from PIL import Image, UnidentifiedImageError

from . import config

ALLOWED_FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


class ImageValidationError(ValueError):
    pass


def _magic_format(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def validate_image(data: bytes) -> dict:
    if not data:
        raise ImageValidationError("图片为空")
    limit = config.MAX_UPLOAD_MB * 1024 * 1024
    if len(data) > limit:
        raise ImageValidationError(f"单张图片不能超过 {config.MAX_UPLOAD_MB}MB")

    magic = _magic_format(data)
    if not magic:
        raise ImageValidationError("文件内容不是 JPG / PNG / WEBP 图片")

    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = str(img.format or "").upper()
            width, height = img.size
            if fmt not in ALLOWED_FORMATS:
                raise ImageValidationError(f"不支持的图片格式：{fmt or '未知'}")
            if fmt != magic:
                raise ImageValidationError("文件后缀/内容与实际图片格式不一致")
            if width <= 0 or height <= 0:
                raise ImageValidationError("图片尺寸不合法")
            if width > config.MAX_IMAGE_SIDE or height > config.MAX_IMAGE_SIDE:
                raise ImageValidationError(
                    f"图片边长不能超过 {config.MAX_IMAGE_SIDE}px")
            if width * height > config.MAX_IMAGE_PIXELS:
                raise ImageValidationError(
                    f"图片总像素不能超过 {config.MAX_IMAGE_PIXELS // 1_000_000}MP")
            img.verify()
    except ImageValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageValidationError(f"图片解码失败：{type(exc).__name__}")
    except Image.DecompressionBombError:
        raise ImageValidationError("图片像素过大，已拒绝解码")

    return {
        "format": magic,
        "suffix": ALLOWED_FORMATS[magic],
        "width": width,
        "height": height,
        "bytes": len(data),
    }
