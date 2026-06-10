"""Integration tests for Phase 3: render 12.jpeg SlideIR → PPTX (post-fix)."""

import json
from pathlib import Path

import pytest
from pptx import Presentation

from photo2slide.render.pptx_renderer import PptxRenderer, PptxRenderConfig
from photo2slide.render.pptx_units import (
    TITLE_MAX_PT, CAPTION_MAX_PT, LIST_MAX_PT, LONG_TEXT_MAX_PT,
    GLOBAL_MAX_FONT_PT,
)

REAL_SLIDE_IR = Path(__file__).resolve().parent.parent / "outputs/debug/05_slide_ir.json"
REAL_MANIFEST = Path(__file__).resolve().parent.parent / "outputs/mineru/12/manifest.json"


def _render_real(tmp_path: Path) -> dict:
    output = tmp_path / "12_v1.pptx"
    debug_dir = tmp_path / "debug"
    debug_dir.mkdir(parents=True, exist_ok=True)
    config = PptxRenderConfig(
        slide_ir_path=REAL_SLIDE_IR,
        manifest_path=REAL_MANIFEST,
        output_path=output,
        debug_dir=debug_dir,
    )
    return PptxRenderer(config).run()


@pytest.mark.skipif(not REAL_SLIDE_IR.exists(), reason="Phase 2 output not yet generated")
def test_render_12_structure(tmp_path: Path):
    """Full render: structure unchanged (11 elements, 9 text, 2 image)."""
    report = _render_real(tmp_path)
    assert report["ok"] is True
    assert report["input_element_count"] == 11
    assert report["rendered_element_count"] == 11
    assert report["text_element_count"] == 9
    assert report["image_element_count"] == 2
    assert report["missing_asset_count"] == 0
    assert report["failed_element_count"] == 0

    # PPTX file exists
    pptx = tmp_path / "12_v1.pptx"
    assert pptx.exists()
    assert pptx.stat().st_size > 0

    # 16:9
    prs = Presentation(str(pptx))
    ratio = prs.slide_width / prs.slide_height
    assert abs(ratio - 16.0 / 9.0) < 0.01


@pytest.mark.skipif(not REAL_SLIDE_IR.exists(), reason="Phase 2 output not yet generated")
def test_render_12_font_bounds(tmp_path: Path):
    """All text elements respect semantic caps (P0-1)."""
    report = _render_real(tmp_path)
    assert report["large_font_count"] == 0
    assert report["max_font_size_pt"] is not None
    assert report["max_font_size_pt"] <= GLOBAL_MAX_FONT_PT

    elements = json.loads((tmp_path / "debug" / "06_pptx_elements.json").read_text())
    for el in elements:
        if el["kind"] != "text":
            continue
        fs = el["font_size_pt"]
        meta = el.get("font_debug", {})

        if meta.get("is_title"):
            assert fs <= TITLE_MAX_PT, f"title {el['element_id']} font={fs}"
        if meta.get("is_caption"):
            assert fs <= CAPTION_MAX_PT, f"caption {el['element_id']} font={fs}"
        if meta.get("is_list"):
            assert fs <= LIST_MAX_PT, f"list {el['element_id']} font={fs}"
        if meta.get("is_long_text"):
            assert fs <= LONG_TEXT_MAX_PT, f"long_text {el['element_id']} font={fs}"

        # General upper bound
        assert fs <= GLOBAL_MAX_FONT_PT, f"{el['element_id']} font={fs}"


@pytest.mark.skipif(not REAL_SLIDE_IR.exists(), reason="Phase 2 output not yet generated")
def test_render_12_report_font_stats(tmp_path: Path):
    """Report contains font stats fields (P1-1)."""
    report = _render_real(tmp_path)
    assert "max_font_size_pt" in report
    assert "font_size_stats" in report
    assert "text_overflow_risk_count" in report
    assert "large_font_count" in report
    assert "validation_error_count" in report

    fs = report["font_size_stats"]
    assert fs is not None
    assert fs["min"] >= 6.0
    assert fs["max"] <= GLOBAL_MAX_FONT_PT
    assert fs["avg"] > 0

    # Impr.2 list should not trigger large_font
    assert report["large_font_count"] == 0


@pytest.mark.skipif(not REAL_SLIDE_IR.exists(), reason="Phase 2 output not yet generated")
def test_render_12_elements_have_debug_fields(tmp_path: Path):
    """Every text element has font_debug / overflow_risk / large_font (P1-3)."""
    _render_real(tmp_path)
    elements = json.loads((tmp_path / "debug" / "06_pptx_elements.json").read_text())
    for el in elements:
        if el["kind"] == "text":
            assert "font_debug" in el, f"{el['element_id']} missing font_debug"
            assert "overflow_risk" in el
            assert "large_font" in el
            assert "font_size_pt" in el
            assert "text_length" in el
            assert "line_count" in el


@pytest.mark.skipif(not REAL_SLIDE_IR.exists(), reason="Phase 2 output not yet generated")
def test_render_12_pptx_elements_content(tmp_path: Path):
    """Verify PPTX element content matches SlideIR."""
    slide_ir = json.loads(REAL_SLIDE_IR.read_text(encoding="utf-8"))
    _render_real(tmp_path)

    elements = json.loads((tmp_path / "debug" / "06_pptx_elements.json").read_text())
    sir_els = slide_ir["elements"]
    assert len(elements) == len(sir_els)

    sir_ids = {el["source_region_id"] for el in elements}
    assert all(sid.startswith("r_") for sid in sir_ids)

    # Image elements have asset_path in output
    for el in elements:
        if el["kind"] == "image":
            assert el["status"] == "rendered"
            assert "asset_path" in el
