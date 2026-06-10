"""Tests for Phase 5A: SlideIR summariser."""

import json
from pathlib import Path

from photo2slide.phase5.slide_ir_summarizer import (
    summarise_slide_ir_for_vlm,
    _is_forbidden_region,
)


def test_summarise_extracts_key_fields():
    slide_ir = {
        "slide": {"width": 13.333333, "height": 7.5},
        "elements": [
            {"id": "el_text_1", "kind": "text", "text": "Hello World",
             "bbox": {"x": 1.0, "y": 0.5, "w": 5.0, "h": 0.8}, "z_order": 10},
            {"id": "el_image_1", "kind": "image",
             "bbox": {"x": 6.0, "y": 1.0, "w": 6.0, "h": 5.0}, "z_order": 5},
        ],
    }
    summary = summarise_slide_ir_for_vlm(slide_ir)
    assert len(summary) == 2
    assert summary[0]["element_id"] == "el_text_1"
    assert summary[0]["kind"] == "text"
    assert summary[0]["text"] == "Hello World"
    assert "bbox_px" in summary[0]

    assert summary[1]["element_id"] == "el_image_1"
    assert summary[1]["is_forbidden_region"] is True


def test_summarise_truncates_long_text():
    slide_ir = {
        "elements": [{"id": "x", "kind": "text",
                      "text": "A" * 200, "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}}],
    }
    summary = summarise_slide_ir_for_vlm(slide_ir, max_text_len=50)
    assert len(summary[0]["text"]) == 50


def test_summarise_empty_slide():
    summary = summarise_slide_ir_for_vlm({"elements": []})
    assert summary == []


def test_is_forbidden_region_image():
    assert _is_forbidden_region({"kind": "image"}) is True


def test_is_forbidden_region_table_metadata():
    assert _is_forbidden_region(
        {"kind": "text", "metadata": {"region_type": "table"}}) is True


def test_is_forbidden_region_asset_type():
    assert _is_forbidden_region(
        {"kind": "text", "asset_type": "image_asset"}) is True


def test_is_forbidden_region_text_not_forbidden():
    assert _is_forbidden_region({"kind": "text"}) is False


def test_summarise_preserves_best_id():
    slide_ir = {
        "elements": [
            {"element_id": "from_element_id", "kind": "text",
             "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}},
        ],
    }
    summary = summarise_slide_ir_for_vlm(slide_ir)
    assert summary[0]["element_id"] == "from_element_id"


def test_summarise_falls_back_to_id():
    slide_ir = {
        "elements": [
            {"id": "from_id", "kind": "text",
             "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}},
        ],
    }
    summary = summarise_slide_ir_for_vlm(slide_ir)
    assert summary[0]["element_id"] == "from_id"
