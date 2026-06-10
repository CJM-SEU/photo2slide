"""Tests for SlideIR schema validation."""

import pytest
from photo2slide.schema.slide_ir import validate_slide_ir, SLIDE_ASPECT_RATIO


def _valid_slide_ir(**overrides) -> dict:
    base = {
        "slide": {"width": 13.333333, "height": 7.5, "unit": "inch",
                   "aspect_ratio": "16:9", "coord_system": "slide_inch"},
        "elements": [
            {"id": "el_0001", "source_region_id": "r_0001", "kind": "text",
             "text": "Hello", "bbox": {"x": 1.0, "y": 1.0, "w": 3.0, "h": 0.5},
             "policy": "editable_text", "style": {}, "metadata": {}},
        ],
    }
    base.update(overrides)
    return base


def test_valid_passes():
    assert validate_slide_ir(_valid_slide_ir()) == []


def test_non_16_9_fails():
    bad = _valid_slide_ir(slide={"width": 10.0, "height": 7.5, "unit": "inch"})
    errs = validate_slide_ir(bad)
    assert any("aspect ratio" in e for e in errs)


def test_bbox_out_of_bounds_fails():
    bad = _valid_slide_ir(elements=[{"id": "el_0001", "source_region_id": "r_0001",
        "kind": "text", "text": "X",
        "bbox": {"x": 14.0, "y": 1.0, "w": 2.0, "h": 0.5},
        "policy": "editable_text", "style": {}, "metadata": {}}])
    errs = validate_slide_ir(bad)
    assert any("out of slide" in e for e in errs)


def test_text_element_no_text_fails():
    bad = _valid_slide_ir(elements=[{"id": "el_0001", "source_region_id": "r_0001",
        "kind": "text", "text": "", "bbox": {"x": 1, "y": 1, "w": 2, "h": 0.5},
        "policy": "editable_text", "style": {}, "metadata": {}}])
    errs = validate_slide_ir(bad)
    assert any("text" in e for e in errs)


def test_image_element_no_asset_fails():
    bad = _valid_slide_ir(elements=[{"id": "el_0001", "source_region_id": "r_0001",
        "kind": "image", "bbox": {"x": 1, "y": 1, "w": 2, "h": 2},
        "policy": "image_asset", "style": {}, "metadata": {}}])
    errs = validate_slide_ir(bad)
    assert any("asset_path" in e for e in errs)


def test_duplicate_ids_fails():
    bad = _valid_slide_ir(elements=[
        {"id": "el_0001", "source_region_id": "r_0001", "kind": "text", "text": "A",
         "bbox": {"x": 1, "y": 1, "w": 2, "h": 0.5}, "policy": "editable_text", "style": {}, "metadata": {}},
        {"id": "el_0001", "source_region_id": "r_0002", "kind": "text", "text": "B",
         "bbox": {"x": 1, "y": 2, "w": 2, "h": 0.5}, "policy": "editable_text", "style": {}, "metadata": {}},
    ])
    errs = validate_slide_ir(bad)
    assert any("duplicate" in e for e in errs)


def test_aspect_ratio_constant():
    assert abs(SLIDE_ASPECT_RATIO - 16.0 / 9.0) < 1e-9
