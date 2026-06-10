"""Tests for pptx_units — unit conversion + font-size estimation."""

from photo2slide.render.pptx_units import (
    inch_to_emu, bbox_to_emu, estimate_font_size_pt,
    TITLE_MAX_PT, CAPTION_MAX_PT, LIST_MAX_PT, LONG_TEXT_MAX_PT, NORMAL_MAX_PT,
    GLOBAL_MAX_FONT_PT, GLOBAL_MIN_FONT_PT,
)


def _el(text: str, bbox: dict | None = None, source_type: str = "text",
        region_type: str = "text", font_size_style: float | None = None) -> dict:
    el = {
        "id": "el_test", "kind": "text", "text": text,
        "bbox": bbox or {"x": 1, "y": 1, "w": 4, "h": 0.4},
        "metadata": {"source_type": source_type, "region_type": region_type},
        "style": {},
    }
    if font_size_style is not None:
        el["style"]["font_size"] = font_size_style
    return el


def test_inch_to_emu():
    emu = inch_to_emu(1.0)
    assert abs(emu - 914400) < 100


def test_bbox_to_emu():
    left, top, width, height = bbox_to_emu({"x": 1.0, "y": 2.0, "w": 3.0, "h": 4.0})
    assert left > 0
    assert top > 0
    assert abs(width / 914400 - 3.0) < 0.01


# ---------------------------------------------------------------------------
# P0-1: conservative font-size estimation
# ---------------------------------------------------------------------------


def test_estimate_font_size_title_cap():
    """Title elements cap at TITLE_MAX_PT."""
    el = _el("GPU LUT Mapping", source_type="title", region_type="title")
    size, dbg = estimate_font_size_pt(el)
    assert dbg["is_title"] is True
    assert size <= TITLE_MAX_PT
    assert size >= GLOBAL_MIN_FONT_PT


def test_estimate_font_size_list_cap():
    """List elements cap at LIST_MAX_PT."""
    el = _el("• item one\n• item two", region_type="list", source_type="list",
             bbox={"x": 1, "y": 1, "w": 4, "h": 1.0})
    size, dbg = estimate_font_size_pt(el)
    assert dbg["is_list"] is True
    assert size <= LIST_MAX_PT
    assert size >= GLOBAL_MIN_FONT_PT


def test_estimate_font_size_long_text_cap():
    """Long text elements cap at LONG_TEXT_MAX_PT."""
    long_text = "This is a very long sentence that should definitely be treated as long text element " * 2
    el = _el(long_text, bbox={"x": 1, "y": 1, "w": 4, "h": 0.8})
    size, dbg = estimate_font_size_pt(el)
    assert dbg["is_long_text"] is True
    assert size <= LONG_TEXT_MAX_PT
    assert size >= GLOBAL_MIN_FONT_PT


def test_estimate_font_size_caption_cap():
    """Caption elements cap at CAPTION_MAX_PT."""
    el = _el("A caption text", source_type="image_caption", region_type="caption")
    size, dbg = estimate_font_size_pt(el)
    assert dbg["is_caption"] is True
    assert size <= CAPTION_MAX_PT


def test_estimate_font_size_normal_bbox():
    """Normal text respects both height and width constraints."""
    el = _el("Short text", bbox={"x": 1, "y": 1, "w": 2, "h": 0.3})
    size, dbg = estimate_font_size_pt(el)
    assert GLOBAL_MIN_FONT_PT <= size <= NORMAL_MAX_PT
    assert dbg["by_height"] > 0
    assert dbg["by_width"] > 0


def test_estimate_font_size_explicit_style():
    """Explicit style.font_size is respected but clamped."""
    el = _el("Text", font_size_style=12.0)
    size, dbg = estimate_font_size_pt(el)
    assert size == 12.0
    assert dbg["source"] == "explicit_style"


def test_estimate_font_size_explicit_style_clamped():
    """Explicit style.font_size above global max is clamped."""
    el = _el("Text", font_size_style=48.0)
    size, _ = estimate_font_size_pt(el)
    assert size <= GLOBAL_MAX_FONT_PT


def test_estimate_font_size_narrow_box():
    """A very narrow bbox limits font size by width."""
    el = _el("A somewhat longish text that needs space",
             bbox={"x": 1, "y": 1, "w": 1.0, "h": 1.0})
    size, dbg = estimate_font_size_pt(el)
    assert size <= NORMAL_MAX_PT
    assert dbg["by_width"] < dbg["by_height"]  # width is the constraint


def test_estimate_font_size_never_below_min():
    """Even a tiny bbox never goes below GLOBAL_MIN_FONT_PT."""
    el = _el("x", bbox={"x": 1, "y": 1, "w": 0.1, "h": 0.01})
    size, _ = estimate_font_size_pt(el)
    assert size >= GLOBAL_MIN_FONT_PT


def test_estimate_font_size_global_constants():
    """Ensure caps are reasonable."""
    assert TITLE_MAX_PT <= GLOBAL_MAX_FONT_PT
    assert CAPTION_MAX_PT <= GLOBAL_MAX_FONT_PT
    assert LIST_MAX_PT <= GLOBAL_MAX_FONT_PT
    assert LONG_TEXT_MAX_PT <= GLOBAL_MAX_FONT_PT
    assert NORMAL_MAX_PT <= GLOBAL_MAX_FONT_PT
    assert GLOBAL_MIN_FONT_PT >= 5.0  # should be readable
