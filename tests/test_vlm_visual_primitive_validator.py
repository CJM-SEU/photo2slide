"""Tests for Phase 5A-2V: VLM raw proposal validator."""

from photo2slide.phase5.vlm_visual_primitive_validator import (
    validate_and_convert_vlm_proposal_to_visual_ir,
    VISUAL_PRIMITIVE_SCHEMA,
    _px_to_inch_bbox, _px_to_inch_point,
)


def _base_raw(overrides=None) -> dict:
    d = {
        "schema_version": "vlm_visual_primitive_proposal_v1",
        "image_size": {"width": 1280, "height": 720},
        "primitives": [
            {"id": "vp_m1", "primitive_type": "ellipse", "role": "number_marker",
             "bbox_px": [70, 150, 105, 185],
             "style": {"fill_color": "#F2C94C", "line_color": "#F2C94C",
                        "line_width": 1.0, "dash": False, "opacity": 1.0},
             "z_order": 10, "confidence": 0.9, "reason": "marker"},
        ],
    }
    if overrides:
        d["primitives"] = overrides
    return d


# ---------------------------------------------------------------------------
# Coordinate conversion
# ---------------------------------------------------------------------------


def test_px_to_inch_bbox():
    b = _px_to_inch_bbox([0, 0, 128, 72], img_w=1280, img_h=720, slide_w=13.333333, slide_h=7.5)
    assert abs(b["x"]) < 0.01
    assert abs(b["y"]) < 0.01
    assert abs(b["w"] - 1.3333) < 0.1
    assert abs(b["h"] - 0.75) < 0.1


def test_px_to_inch_point():
    p = _px_to_inch_point(640, 360, img_w=1280, img_h=720, slide_w=13.333333, slide_h=7.5)
    assert abs(p["x"] - 6.6667) < 0.1
    assert abs(p["y"] - 3.75) < 0.1


def test_px_to_inch_bbox_dynamic_image_size():
    """Works with non-1280x720 image_size."""
    b = _px_to_inch_bbox([0, 0, 102.4, 57.6], img_w=1024, img_h=576, slide_w=13.333333, slide_h=7.5)
    assert abs(b["w"] - 1.3333) < 0.1
    assert abs(b["h"] - 0.75) < 0.1


# ---------------------------------------------------------------------------
# Basic validation
# ---------------------------------------------------------------------------


def test_accepts_valid_proposal():
    vp_ir, report = validate_and_convert_vlm_proposal_to_visual_ir(_base_raw())
    assert report["ok"] is True
    assert report["kept_primitive_count"] == 1
    assert len(vp_ir["primitives"]) == 1
    assert vp_ir["primitives"][0]["role"] == "number_marker"
    assert vp_ir["schema_version"] == VISUAL_PRIMITIVE_SCHEMA


# ---------------------------------------------------------------------------
# Drop conditions
# ---------------------------------------------------------------------------


def test_drops_oob_bbox():
    """bbox_px outside 1280×720 → drop."""
    raw = _base_raw([{"id": "bad", "primitive_type": "rect", "role": "panel_border",
                       "bbox_px": [-10, 0, 100, 100]},
                      {"id": "good", "primitive_type": "ellipse", "role": "number_marker",
                       "bbox_px": [70, 150, 105, 185],
                       "style": {}, "confidence": 0.9}])
    vp_ir, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["bbox_out_of_bounds_count"] == 1
    assert report["dropped_primitive_count"] == 1
    assert report["kept_primitive_count"] == 1
    assert vp_ir["primitives"][0]["id"].startswith("vp_")


def test_drops_unknown_shape():
    raw = _base_raw([{"id": "bad", "primitive_type": "triangle", "role": "panel_border",
                       "bbox_px": [10, 10, 100, 100],
                       "style": {}, "confidence": 0.9}])
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["unsupported_primitive_count"] == 1
    assert report["dropped_primitive_count"] == 1
    assert report["kept_primitive_count"] == 0


def test_drops_low_confidence():
    raw = _base_raw([{"id": "low", "primitive_type": "rect", "role": "panel_border",
                       "bbox_px": [10, 10, 100, 100],
                       "style": {}, "confidence": 0.3}])
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw, min_confidence=0.5)
    assert report["low_confidence_drop_count"] == 1
    assert report["kept_primitive_count"] == 0


def test_normalizes_unknown_role():
    raw = _base_raw([{"id": "r1", "primitive_type": "rect", "role": "fancy_shape",
                       "bbox_px": [10, 10, 100, 100],
                       "style": {}, "confidence": 0.8}])
    vp_ir, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["role_normalized_count"] == 1
    assert vp_ir["primitives"][0]["role"] == "decorative_block"


def test_normalizes_short_hex_color():
    raw = _base_raw([{"id": "c1", "primitive_type": "rect", "role": "panel_border",
                       "bbox_px": [10, 10, 100, 100],
                       "style": {"fill_color": "#fff", "line_color": "#000"},
                       "confidence": 0.8}])
    vp_ir, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["style_warning_count"] == 0
    s = vp_ir["primitives"][0]["style"]
    assert s["fill_color"] == "#FFFFFF"
    assert s["line_color"] == "#000000"


# ---------------------------------------------------------------------------
# Line handling
# ---------------------------------------------------------------------------


def test_validates_line_start_end():
    raw = _base_raw([{"id": "l1", "primitive_type": "line", "role": "divider",
                       "start_px": [100, 200], "end_px": [500, 200],
                       "style": {}, "confidence": 0.8}])
    vp_ir, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["kept_primitive_count"] == 1
    assert vp_ir["primitives"][0]["start"]["x"] > 0
    assert vp_ir["primitives"][0]["end"]["x"] > 0


def test_drops_line_oob():
    raw = _base_raw([{"id": "l1", "primitive_type": "line", "role": "divider",
                       "start_px": [-10, 200], "end_px": [500, 200],
                       "style": {}, "confidence": 0.8}])
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["dropped_primitive_count"] == 1
    assert report["bbox_out_of_bounds_count"] == 1


# ---------------------------------------------------------------------------
# Full mock scenario
# ---------------------------------------------------------------------------


def test_mock_proposal_validates_all():
    """7 mock primitives → all should pass validation."""
    raw = {
        "schema_version": "vlm_visual_primitive_proposal_v1",
        "image_size": {"width": 1280, "height": 720},
        "primitives": [
            {"id": "vp_m1", "primitive_type": "ellipse", "role": "number_marker",
             "bbox_px": [70, 150, 105, 185],
             "style": {"fill_color": "#F2C94C"}, "z_order": 10, "confidence": 0.9, "reason": ""},
            {"id": "vp_m2", "primitive_type": "ellipse", "role": "number_marker",
             "bbox_px": [70, 195, 105, 230],
             "style": {"fill_color": "#F2C94C"}, "z_order": 10, "confidence": 0.88, "reason": ""},
            {"id": "vp_m3", "primitive_type": "ellipse", "role": "number_marker",
             "bbox_px": [70, 240, 105, 275],
             "style": {"fill_color": "#F2C94C"}, "z_order": 10, "confidence": 0.85, "reason": ""},
            {"id": "vp_m4", "primitive_type": "ellipse", "role": "number_marker",
             "bbox_px": [70, 285, 105, 320],
             "style": {"fill_color": "#F2C94C"}, "z_order": 10, "confidence": 0.82, "reason": ""},
            {"id": "vp_vl", "primitive_type": "line", "role": "vertical_rule",
             "start_px": [90, 145], "end_px": [90, 390],
             "style": {"line_color": "#D9A300", "line_width": 2.0}, "z_order": 5, "confidence": 0.88, "reason": ""},
            {"id": "vp_pb", "primitive_type": "rect", "role": "panel_border",
             "bbox_px": [60, 110, 600, 430],
             "style": {"fill_color": None, "line_color": "#D9A300"}, "z_order": 1, "confidence": 0.78, "reason": ""},
            {"id": "vp_bg", "primitive_type": "rect", "role": "background_block",
             "bbox_px": [62, 112, 598, 428],
             "style": {"fill_color": "#FFF8E1"}, "z_order": 0, "confidence": 0.72, "reason": ""},
        ],
    }
    vp_ir, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["ok"] is True
    assert report["kept_primitive_count"] == 7
    assert report["shape_type_histogram"].get("ellipse") == 4
    assert report["shape_type_histogram"].get("line") == 1
    assert report["shape_type_histogram"].get("rect") == 2
    assert report["role_histogram"].get("number_marker") == 4
    assert report["dropped_primitive_count"] == 0

    # Verify schema
    assert vp_ir["schema_version"] == VISUAL_PRIMITIVE_SCHEMA
    for p in vp_ir["primitives"]:
        assert p["id"].startswith("vp_")
        assert "style" in p


# ---------------------------------------------------------------------------
# Semantic redraw gate
# ---------------------------------------------------------------------------


def test_blocks_semantic_redraw_role_table_grid():
    raw = _base_raw([{"id": "tg1", "primitive_type": "rect", "role": "table_grid_candidate",
                       "bbox_px": [100, 200, 500, 400],
                       "style": {}, "confidence": 0.8}])
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["semantic_redraw_blocked_count"] == 1
    assert report["kept_primitive_count"] == 0


def test_blocks_semantic_redraw_role_unknown_visual():
    raw = _base_raw([{"id": "uv1", "primitive_type": "rect", "role": "unknown_visual",
                       "bbox_px": [10, 10, 500, 300],
                       "style": {}, "confidence": 0.8}])
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["semantic_redraw_blocked_count"] == 1


def test_blocks_semantic_redraw_role_chart_bar():
    raw = _base_raw([{"id": "cb1", "primitive_type": "rect", "role": "chart_bar",
                       "bbox_px": [100, 100, 200, 500],
                       "style": {}, "confidence": 0.9}])
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["semantic_redraw_blocked_count"] == 1


def test_blocks_semantic_redraw_role_diagram_arrow():
    raw = _base_raw([{"id": "da1", "primitive_type": "line", "role": "diagram_arrow",
                       "start_px": [100, 100], "end_px": [500, 500],
                       "style": {}, "confidence": 0.8}])
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["semantic_redraw_blocked_count"] == 1


# ---------------------------------------------------------------------------
# Allowed roles still pass
# ---------------------------------------------------------------------------


def test_allowed_roles_pass():
    for role in ("page_header_bg", "section_header_bg", "panel_background",
                 "panel_border", "divider", "vertical_rule",
                 "number_marker", "bullet_marker", "decorative_block"):
        prims = [{"id": f"r_{role}", "primitive_type": "rect", "role": role,
                  "bbox_px": [50, 50, 500, 200],
                  "style": {}, "confidence": 0.75}]
        if role in ("vertical_rule", "divider"):
            prims[0]["primitive_type"] = "line"
            del prims[0]["bbox_px"]
            prims[0]["start_px"] = [50, 50]; prims[0]["end_px"] = [50, 200]
        raw = _base_raw(prims)
        _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
        assert report["kept_primitive_count"] == 1, f"role {role!r} should be allowed"
        assert report["semantic_redraw_blocked_count"] == 0
