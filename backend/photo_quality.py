"""拍摄质量门控：太糊、太暗、太小就先提示重拍，不浪费一次云端识别。

阈值不是「绝对正确」，只拦明显不可用的照片：
- 清晰度用「灰度图与其高斯模糊版的平均绝对差」（高频能量），按长边缩到 480 再算；
  评测集 104 张的 1% 分位约 1.7，重度失焦（GaussianBlur r=12）约 0.7；
- 亮度/对比度用灰度均值与标准差；
- 解码失败时不做判断（ok=True），交给识别链路自己处理。
"""
from __future__ import annotations

import io
import logging

logger = logging.getLogger(__name__)

MIN_LONG_SIDE = 480
MIN_SHARPNESS = 1.5      # 高频能量；明显失焦会低于该值
MIN_BRIGHTNESS = 42.0    # 灰度均值 0~255
MAX_BRIGHTNESS = 232.0
MIN_CONTRAST = 9.0
SAMPLE_SIDE = 480

_ADVICE = {
    "small": "离得太远，靠近到病斑占画面三分之一左右再拍。",
    "blur": "把手机靠近病斑，轻点屏幕对焦，手稳住再按快门。",
    "dark": "光线不足，移到明亮处或打开补光，避免逆光。",
    "bright": "画面过曝，避开阳光直射，可用身体挡住强光。",
    "flat": "画面太单调，让叶片/果实占满画面，避开杂乱背景。",
}

_LABELS = {
    "small": "分辨率过低",
    "blur": "画面模糊",
    "dark": "画面过暗",
    "bright": "画面过曝",
    "flat": "对比度过低",
}


def _unchecked(reason: str = "") -> dict:
    return {
        "checked": False, "ok": True, "score": None,
        "issues": [], "labels": [], "advice": "", "metrics": {},
        "reason": reason,
    }


def assess(image_bytes: bytes) -> dict:
    """评估一张上传图片是否值得送模型；返回可直接塞进识别结果的字典。"""
    try:
        from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

        with Image.open(io.BytesIO(image_bytes)) as raw:
            img = ImageOps.exif_transpose(raw).convert("L")
    except Exception as exc:  # 损坏/不支持的格式交给识别链路兜底
        logger.warning("图片质量检测失败，跳过门控：%s", exc)
        return _unchecked(type(exc).__name__)

    width, height = img.size
    sample = img.copy()
    sample.thumbnail((SAMPLE_SIDE, SAMPLE_SIDE))
    # 与模糊版的差异越大 = 边缘/纹理越丰富；整图失焦时差异接近 0
    diff = ImageChops.difference(sample, sample.filter(ImageFilter.GaussianBlur(2)))
    sharpness = float(ImageStat.Stat(diff).mean[0])
    stat = ImageStat.Stat(sample)
    brightness = float(stat.mean[0])
    contrast = float(stat.stddev[0])

    issues: list[str] = []
    if max(width, height) < MIN_LONG_SIDE:
        issues.append("small")
    if sharpness < MIN_SHARPNESS:
        issues.append("blur")
    if brightness < MIN_BRIGHTNESS:
        issues.append("dark")
    elif brightness > MAX_BRIGHTNESS:
        issues.append("bright")
    if contrast < MIN_CONTRAST:
        issues.append("flat")

    # 0~100 只用于展示，不参与拦截判断
    score = round(min(
        100.0,
        60 * min(sharpness / 5.0, 1.0)
        + 20 * min(brightness / 140.0, 1.0)
        + 20 * min(contrast / 50.0, 1.0),
    ))
    advice = "".join(_ADVICE[i] for i in issues[:2])
    return {
        "checked": True,
        "ok": not issues,
        "score": score,
        "issues": issues,
        "labels": [_LABELS[i] for i in issues],
        "advice": advice,
        "metrics": {
            "width": width, "height": height,
            "sharpness": round(sharpness, 1),
            "brightness": round(brightness, 1),
            "contrast": round(contrast, 1),
        },
    }
