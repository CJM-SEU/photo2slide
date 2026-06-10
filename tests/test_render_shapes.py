"""Tests for Phase 5A-1: PPTX shape rendering (v7.1.1)."""

import json
import os
from pathlib import Path

import pytest
from pptx import Presentation

from photo2slide.render.pptx_renderer import (
    PptxRenderer, PptxRenderConfig,
    normalize_hex_color, parse_hex_to_rgb,
)

FIXTURE_SHAPES = Path(__file__).resolve().parent / "fixtures/visual_primitives/simple_shapes.json"
FIXTURE_EMPTY  = Path(__file__).resolve().parent / "fixtures/slide_ir/empty_slide.json"


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


def _enriched_si() -> dict:
    from photo2slide.schema.slide_ir import load_slide_ir
    from photo2slide.schema.visual_primitive_ir import load_visual_primitives
    from photo2slide.phase5.visual_primitive_merge import merge_visual_primitives_into_slide_ir
    si = load_slide_ir(FIXTURE_EMPTY)
    vp = load_visual_primitives(FIXTURE_SHAPES)
    enriched, _ = merge_visual_primitives_into_slide_ir(si, vp)
    return enriched


def _render(enriched: dict, tmp_path: Path, **kwargs) -> dict:
    p = tmp_path / "enriched.json"
    p.write_text(json.dumps(enriched))
    out = tmp_path / "out.pptx"
    debug = tmp_path / "debug"; debug.mkdir(parents=True, exist_ok=True)
    cfg = PptxRenderConfig(slide_ir_path=p, output_path=out, debug_dir=debug, **kwargs)
    return PptxRenderer(cfg).run()


# ---------------------------------------------------------------------------
# v7.1.1: #RGB normalization (P2)
# ---------------------------------------------------------------------------


def test_normalize_rgb_short_hex_color():
    """#RGB → #RRGGBB expansion."""
    assert normalize_hex_color("#fff") == "#FFFFFF"
    assert normalize_hex_color("#000") == "#000000"
    assert normalize_hex_color("#abc") == "#AABBCC"
    assert normalize_hex_color("#FFF") == "#FFFFFF"
    assert normalize_hex_color("#0A9") == "#00AA99"


def test_normalize_hex_color_full():
    assert normalize_hex_color("#FF00AA") == "#FF00AA"
    assert normalize_hex_color("#ff00aa") == "#FF00AA"
    assert normalize_hex_color("fff") == "#FFFFFF"


def test_normalize_hex_color_invalid():
    assert normalize_hex_color(None) is None
    assert normalize_hex_color("") is None
    assert normalize_hex_color("blah") is None
    assert normalize_hex_color("#GGG") is None


def test_parse_hex_to_rgb():
    assert parse_hex_to_rgb("#FF0000") == (255, 0, 0)
    assert parse_hex_to_rgb("#abc") == (170, 187, 204)
    assert parse_hex_to_rgb("fff") == (255, 255, 255)
    assert parse_hex_to_rgb(None) is None


def test_render_shape_accepts_short_hex_color(tmp_workdir: Path):
    """Shape with #RGB color renders without style_warning."""
    enriched = _enriched_si()
    # Replace the first rect fill with short hex
    for el in enriched["elements"]:
        if el.get("shape_type") == "rect":
            el["style"]["fill"] = "#f00"   # short red
            el["style"]["line"] = "#0f0"   # short green
            break

    report = _render(enriched, tmp_workdir)
    assert report["rendered_shape_count"] >= 1
    assert report["style_warning_count"] == 0
    assert report["failed_shape_count"] == 0


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_render_all_shapes(tmp_workdir: Path):
    enriched = _enriched_si()
    report = _render(enriched, tmp_workdir)
    assert report["ok"] is True
    assert report["shape_element_count"] == 6
    assert report["rendered_shape_count"] == 6
    assert report["failed_shape_count"] == 0
    assert report["unsupported_shape_type_count"] == 0
    hist = report["shape_type_histogram"]
    assert hist["rect"] == 2
    assert hist["roundRect"] == 1
    assert hist["ellipse"] == 1
    assert hist["line"] == 2


def test_pptx_has_shapes(tmp_workdir: Path):
    enriched = _enriched_si()
    _render(enriched, tmp_workdir)
    prs = Presentation(str(Path("out.pptx")))
    slide = prs.slides[0]
    assert len(slide.shapes) >= 6


def test_unknown_shape_type_does_not_crash(tmp_workdir: Path):
    enriched = _enriched_si()
    enriched["elements"].append({
        "id": "el_triangle", "kind": "shape", "shape_type": "triangle",
        "source_region_id": "vp_tri",
        "bbox": {"x": 1, "y": 1, "w": 2, "h": 2},
        "style": {}, "z_order": 1, "metadata": {},
    })
    report = _render(enriched, tmp_workdir)
    assert report["unsupported_shape_type_count"] == 1
    assert report["failed_shape_count"] == 1
    assert report["rendered_shape_count"] == 6


def test_render_report_has_shape_fields(tmp_workdir: Path):
    enriched = _enriched_si()
    report = _render(enriched, tmp_workdir)
    for k in ("shape_element_count", "rendered_shape_count", "failed_shape_count",
              "unsupported_shape_type_count", "style_warning_count", "shape_type_histogram"):
        assert k in report, f"Missing field {k}"


def test_pptx_elements_json_records_shapes(tmp_workdir: Path):
    enriched = _enriched_si()
    _render(enriched, tmp_workdir)
    elements = json.loads(open("debug/06_pptx_elements.json").read())
    shapes = [el for el in elements if el["kind"] == "shape"]
    assert len(shapes) >= 4
    for s in shapes:
        assert "shape_type" in s
        if s.get("shape_type") != "line":
            assert s["status"] == "rendered"


def test_existing_text_image_render_not_broken(tmp_workdir: Path):
    enriched = _enriched_si()
    enriched["elements"].insert(0, {
        "id": "el_text_1", "kind": "text", "text": "Hello World",
        "source_region_id": "r_001",
        "bbox": {"x": 1, "y": 5, "w": 3, "h": 0.5},
        "policy": "editable_text", "style": {}, "metadata": {},
        "z_order": 100,
    })
    report = _render(enriched, tmp_workdir)
    assert report["text_element_count"] == 1
    assert report["shape_element_count"] == 6
    assert report["failed_element_count"] == 0


def test_line_pptx_dump_has_start_end(tmp_workdir: Path):
    enriched = _enriched_si()
    _render(enriched, tmp_workdir)
    elements = json.loads(open("debug/06_pptx_elements.json").read())
    lines = [el for el in elements if el.get("shape_type") == "line"]
    assert len(lines) == 2
    for ln in lines:
        assert "start" in ln
        assert "end" in ln
        assert isinstance(ln["start"], dict)
        assert isinstance(ln["end"], dict)
        assert ln["status"] == "rendered"
