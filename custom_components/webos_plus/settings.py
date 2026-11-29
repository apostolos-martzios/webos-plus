"""Validate settings received from the public and internal webOS services."""

import re
from typing import Any

from .const import PICTURE_MODES

# Existing sliders use 0..100. Additional C9 readings have no verified write
# range across models, so expose them as non-negative, read-only integers.
SLIDERS = {"backlight", "brightness", "contrast", "color"}
PICTURE_NUMBERS = SLIDERS | {"sharpness", "truMotionBlur", "truMotionJudder"}
KEYS = {
    "picture": PICTURE_NUMBERS
    | {
        "pictureMode",
        "energySaving",
        "hdrDynamicToneMapping",
        "peakBrightness",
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
    if category not in KEYS or not isinstance(payload, dict) or payload.get("category", category) != category:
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
    if (
        internal
        and category == "picture"
        and isinstance(dimension := payload.get("dimension"), dict)
    ):
        for key in ("input", "dynamicRange"):
            if (value := identifier(dimension.get(key))) is not None:
                settings[key] = value
    return settings


# Membership is only a filter on the TV's description. These identifiers were
# found in the C9 database or in the project's UP75 list, not all exercised.
SDR_MODES = frozenset(PICTURE_MODES) | {"technicolor", "hdrEffect"}
HDR_MODES = frozenset(
    {
        "hdrCinema",
        "hdrCinemaBright",
        "hdrStandard",
        "hdrVivid",
        "hdrGame",
        "hdrTechnicolor",
        "hdrExternal",
    }
)
DOLBY_MODES = frozenset(
    {
        "dolbyHdrCinema",
        "dolbyHdrCinemaBright",
        "dolbyHdrGame",
        "dolbyHdrStandard",
        "dolbyHdrVivid",
        "dolbyHdrDarkAmazon",
    }
)


def described_modes(reply: dict) -> list[str]:
    """Read the OSE settings-service descriptor. Ignore ambiguous or disabled rows."""
    if reply.get("returnValue") is not True or reply.get("category", "picture") != "picture":
        return []
    rows = reply.get("results", reply.get("descriptions"))
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(row := rows[0], dict):
        return []
    if row.get("key") != "pictureMode" or row.get("category", "picture") != "picture":
        return []
    ui, values = row.get("ui", {}), row.get("values")
    if not isinstance(ui, dict) or not isinstance(values, dict):
        return []
    if any(ui.get(key, True) is not True for key in ("active", "visible")):
        return []
    if row.get("vtype") == "ArrayExt":
        items = values.get("arrayExt")
        if not isinstance(items, list) or len(items) > 128:
            return []
        items = [
            i.get("value")
            for i in items
            if isinstance(i, dict) and i.get("visible") is True and i.get("active") is True
        ]
    elif row.get("vtype") == "Array":
        items = values.get("array")
        if not isinstance(items, list) or len(items) > 128:
            return []
    else:
        return []
    return list(dict.fromkeys(item for item in items if identifier(item)))


def picture_choices(sample: dict, candidates: list[str]) -> list[str]:
    """Only offer discovered alternatives corroborated by the active mode family."""
    mode, raw = sample.get("pictureMode"), sample.get("dynamicRange")
    if not mode:
        return []
    if mode not in candidates:
        return [mode]
    if raw == "sdr" and mode in SDR_MODES:
        family = SDR_MODES
    elif raw in ("hdr", "hdrALLM") and mode in HDR_MODES:
        family = HDR_MODES
    elif raw == "dolbyHdr" and mode in DOLBY_MODES:
        family = DOLBY_MODES
    else:
        return [mode]
    return [item for item in candidates if item in family]


def hdr_type(sample: dict) -> str | None:
    """C9 captures verify sdr/hdrALLM. Require mode agreement for other-model evidence."""
    raw, mode = sample.get("dynamicRange"), sample.get("pictureMode")
    if raw == "sdr":
        return "sdr"
    if raw == "hdrALLM" or (raw == "hdr" and mode in HDR_MODES):
        return "hdr"
    if raw == "dolbyHdr" and mode in DOLBY_MODES:
        return "dolby_vision"
    return None
