"""Validate settings received from the public and internal webOS services."""

import re
from typing import Any

# Existing sliders use 0..100. Additional C9 readings have no verified write
# range across models, so expose them as non-negative, read-only integers.
SLIDERS = {"backlight", "brightness", "contrast", "color"}
PICTURE_NUMBERS = SLIDERS | {"sharpness", "truMotionBlur", "truMotionJudder"}
KEYS = {
    "picture": PICTURE_NUMBERS | {
        "pictureMode", "energySaving", "hdrDynamicToneMapping", "peakBrightness",
    },
    "sound": {"soundMode", "soundOutput", "eArcSupport", "aiSound", "autoVolume"},
}


def identifier(value: Any) -> str | None:
    """Recognize a bounded webOS identifier without changing its spelling."""
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}", value):
        return value
    return None


def number(key: str, value: Any) -> int | None:
    """Read an integer JSON number or decimal string without truncating it."""
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,5}", value):
        value = int(value)
    if type(value) not in (int, float) or not 0 <= value <= (100 if key in SLIDERS else 65535):
        return None
    return int(value) if int(value) == value else None


def parse_settings(category: str, payload: Any, *, internal: bool = True) -> dict:
    """Extract validated settings for a single category, ignoring individual bad keys."""
    if not isinstance(payload, dict) or payload.get("category", category) != category:
        return {}
    if payload.get("returnValue", not internal) is not True:
        return {}
    raw = payload.get("settings")
    if not isinstance(raw, dict):
        return {}
    settings = {}
    for key in KEYS[category] & raw.keys():
        value = number(key, raw[key]) if key in PICTURE_NUMBERS else identifier(raw[key])
        if value is not None:
            settings[key] = value
    if internal and category == "picture" and isinstance(dimension := payload.get("dimension"), dict):
        for key in ("input", "dynamicRange"):
            if (value := identifier(dimension.get(key))) is not None:
                settings[key] = value
    return settings
