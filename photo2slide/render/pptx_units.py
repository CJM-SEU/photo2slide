"""Unit conversion helpers for python-pptx — inch → EMU."""

from __future__ import annotations

from typing import Any

from pptx.util import Inches


def inch_to_emu(value: float) -> int:
    """Convert inches to EMU (English Metric Units)."""
    return int(round(Inches(value)))


def bbox_to_emu(bbox: dict[str, float]) -> tuple[int, int, int, int]:
    """Convert a SlideIR bbox dict ``{x, y, w, h}`` (in inches) to
    EMU ``(left, top, width, height)``."""
    return (
        inch_to_emu(bbox.get("x", 0)),
        inch_to_emu(bbox.get("y", 0)),
        inch_to_emu(bbox.get("w", 0)),
        inch_to_emu(bbox.get("h", 0)),
    )


# ---------------------------------------------------------------------------
# Conservative font-size estimation (P0-1 fix)
# ---------------------------------------------------------------------------

GLOBAL_MAX_FONT_PT = 24.0
GLOBAL_MIN_FONT_PT = 6.0

TITLE_MAX_PT = 24.0
CAPTION_MAX_PT = 16.0
LIST_MAX_PT = 15.0
NORMAL_MAX_PT = 16.0
LONG_TEXT_MAX_PT = 14.0

# Bullet prefixes that indicate a list-like block (P1-1)
BULLET_PREFIXES = ("•", "-", "–", "—", "*", "·", "●", "○", "■")


def looks_like_list(text: str) -> bool:
    """Return True if *text* looks like a bulleted list."""
    stripped = [line.strip() for line in text.splitlines() if line.strip()]
    if not stripped:
        return False
    if any(line.startswith(BULLET_PREFIXES) for line in stripped):
        return True
    if len(stripped) >= 2 and "\n" in text:
        return True
    return False


def estimate_font_size_pt(element: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """Estimate a safe font size (pt) for a SlideIR text element.

    Considers bbox height, bbox width, text length, line count, and
    semantic type (title / caption / list / long-text).  Returns a
    conservative size that avoids overflow in both horizontal and
    vertical directions.

    Returns
    -------
    (font_size_pt, debug_info)
    """
    text = element.get("text") or ""
    bbox = element.get("bbox") or {}
    metadata = element.get("metadata") or {}
    style = element.get("style") or {}

    # If the element already specifies an explicit font_size, respect it
    # but clamp to safe bounds.
    explicit_size = style.get("font_size")
    if explicit_size is not None:
        size = float(explicit_size)
        size = min(size, GLOBAL_MAX_FONT_PT)
        return size, {"source": "explicit_style", "raw": explicit_size, "clamped": size}

    w = float(bbox.get("w", 0.0))
    h = float(bbox.get("h", 0.0))

    lines = text.splitlines() if text else [""]
    explicit_line_count = max(1, len(lines))
    max_line_len = max((len(line) for line in lines), default=len(text))
    total_len = len(text)

    source_type = metadata.get("source_type")
    region_type = metadata.get("region_type")

    is_title = source_type == "title" or region_type == "title"
    is_caption = source_type == "image_caption" or region_type == "caption"
    is_list = (
        region_type == "list" or source_type == "list"
        or looks_like_list(text)
    )
    is_long_text = total_len >= 45

    # Height-based: 1 inch ≈ 72 pt.  1.35 is a conservative line-height factor.
    line_height_factor = 1.35
    by_height = (h * 72.0) / max(1.0, explicit_line_count * line_height_factor)

    # Width-based: average character width ≈ 0.55 em (conservative).
    char_width_em = 0.55
    if max_line_len > 0 and w > 0:
        by_width = (w * 72.0) / (max_line_len * char_width_em)
    else:
        by_width = by_height

    size = min(by_height, by_width)

    # Semantic caps
    if is_title:
        max_size = TITLE_MAX_PT
    elif is_caption:
        max_size = CAPTION_MAX_PT
    elif is_list:
        max_size = LIST_MAX_PT
    elif is_long_text:
        max_size = LONG_TEXT_MAX_PT
    else:
        max_size = NORMAL_MAX_PT

    size = max(GLOBAL_MIN_FONT_PT, min(max_size, size))

    debug = {
        "by_height": round(by_height, 2),
        "by_width": round(by_width, 2),
        "explicit_line_count": explicit_line_count,
        "max_line_len": max_line_len,
        "total_len": total_len,
        "is_title": is_title,
        "is_caption": is_caption,
        "is_list": is_list,
        "is_long_text": is_long_text,
        "max_size": max_size,
        "font_size_pt": round(size, 1),
    }

    return size, debug
