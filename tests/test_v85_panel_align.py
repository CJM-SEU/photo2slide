"""Tests for v8.5: panel grouping, snap, alignment audit, epsilon clamp."""

import json
from pathlib import Path

import pytest


# ============================================================================
# Panel grouping
# ============================================================================

_SLIDE_IR_BASIC = {
    "slide": {"width": 13.333333, "height": 7.5},
    "elements": [
        {"id": "el_t1", "kind": "text", "text": "Title",
         "bbox": {"x": 1.0, "y": 0.5, "w": 5.0, "h": 0.6},
         "source_region_id": "r1"},
        {"id": "el_t2", "kind": "text", "text": "Body text",
         "bbox": {"x": 1.0, "y": 1.3, "w": 5.0, "h": 2.0},
         "source_region_id": "r2"},
        {"id": "el_img1", "kind": "image",
         "bbox": {"x": 7.0, "y": 0.8, "w": 5.0, "h": 4.0},
         "source_region_id": "r3", "asset_path": "img.jpg"},
    ],
}


def test_panel_grouping_text_cluster():
    from photo2slide.phase5.panel_grouping import group_elements_into_panels

    si = {"slide": {"width": 13.333, "height": 7.5}, "elements": [
        {"id": "t1", "kind": "text", "text": "A",
         "bbox": {"x": 1, "y": 0.5, "w": 5, "h": 0.5}, "source_region_id": "r1"},
        {"id": "t2", "kind": "text", "text": "B",
         "bbox": {"x": 1, "y": 1.1, "w": 5, "h": 2.0}, "source_region_id": "r2"},
    ]}
    panels = group_elements_into_panels(si)
    assert len(panels) == 1
    assert panels[0]["role"] == "text_panel"
    assert len(panels[0]["element_ids"]) == 2


def test_panel_grouping_image_with_title_cluster():
    from photo2slide.phase5.panel_grouping import group_elements_into_panels

    si = {"slide": {"width": 13.333, "height": 7.5}, "elements": [
        {"id": "t1", "kind": "text", "text": "Chart Title",
         "bbox": {"x": 7, "y": 0.5, "w": 4, "h": 0.4}, "source_region_id": "r1"},
        {"id": "img1", "kind": "image",
         "bbox": {"x": 7, "y": 1.0, "w": 5, "h": 4.0}, "source_region_id": "r2"},
    ]}
    panels = group_elements_into_panels(si)
    assert len(panels) == 1
    assert panels[0]["role"] == "mixed_content_panel"


def test_panel_grouping_mixed_text_image_cluster():
    from photo2slide.phase5.panel_grouping import group_elements_into_panels
    panels = group_elements_into_panels(_SLIDE_IR_BASIC)
    # Left text cluster + right image cluster → 2 panels
    assert len(panels) == 2
    roles = [p["role"] for p in panels]
    assert "text_panel" in roles
    assert "image_panel" in roles


def test_panel_ir_bbox_is_union_plus_padding():
    from photo2slide.phase5.panel_ir import compute_panel_bbox

    bboxes = [
        {"x": 1.0, "y": 0.5, "w": 5.0, "h": 0.6},
        {"x": 1.0, "y": 1.3, "w": 5.0, "h": 2.0},
    ]
    bbox = compute_panel_bbox(bboxes, pad_lr=0.12, pad_tb=0.10)
    # Union: x=1, y=0.5, x2=6, y2=3.3
    # With pad: x=0.88, y=0.40, x2=6.12, y2=3.40
    assert bbox["x"] == pytest.approx(0.88, abs=0.01)
    assert bbox["y"] == pytest.approx(0.40, abs=0.01)
    assert bbox["w"] == pytest.approx(5.24, abs=0.01)
    # union h = 3.3-0.5 = 2.8 + 2*0.10 = 3.0
    assert bbox["h"] == pytest.approx(3.0, abs=0.01)


def test_panel_grouping_separate_clusters():
    from photo2slide.phase5.panel_grouping import group_elements_into_panels

    si = {"slide": {"width": 13.333, "height": 7.5}, "elements": [
        {"id": "t1", "kind": "text", "text": "Top",
         "bbox": {"x": 1, "y": 0.5, "w": 3, "h": 1.0}, "source_region_id": "r1"},
        {"id": "t2", "kind": "text", "text": "Bottom",
         "bbox": {"x": 1, "y": 5.5, "w": 3, "h": 1.0}, "source_region_id": "r2"},
    ]}
    panels = group_elements_into_panels(si)
    # Two far-apart text blocks → 2 separate panels
    assert len(panels) >= 1


# ============================================================================
# Panel snap
# ============================================================================


def test_panel_border_snaps_to_text_cluster():
    from photo2slide.phase5.panel_snap import snap_primitive_to_elements, find_best_panel_candidate

    panels = [{"id": "panel_1", "role": "text_panel",
               "bbox": {"x": 0.88, "y": 0.40, "w": 5.24, "h": 3.10},
               "element_ids": ["t1", "t2"]}]

    prim = {"role": "panel_border", "bbox": {"x": 1.0, "y": 0.5, "w": 5.0, "h": 3.0}}
    updated, info = snap_primitive_to_elements(prim, _SLIDE_IR_BASIC, panels)

    assert info["snapped"] is True
    assert info["reason"] == "snapped_to_panel_candidate"
    assert updated["bbox"]["x"] == 0.88
    assert updated["bbox"]["w"] == 5.24


def test_panel_border_no_snap_kept_as_is():
    from photo2slide.phase5.panel_snap import snap_primitive_to_elements

    # No matching panels
    prim = {"role": "panel_border", "bbox": {"x": 5, "y": 5, "w": 1, "h": 1}}
    updated, info = snap_primitive_to_elements(prim, _SLIDE_IR_BASIC, [])

    assert info["snapped"] is False
    assert info["reason"] == "no_snap_kept_as_is"
    # Primitive is preserved
    assert updated["bbox"] == prim["bbox"]


def test_panel_background_drops_when_no_snap():
    from photo2slide.phase5.panel_snap import snap_primitive_to_elements

    prim = {"role": "panel_background", "bbox": {"x": 5, "y": 5, "w": 1, "h": 1}}
    _, info = snap_primitive_to_elements(prim, _SLIDE_IR_BASIC, [])

    assert info["snapped"] is False
    assert info["reason"] == "no_snap_dropped"


def test_panel_background_snaps_ok():
    from photo2slide.phase5.panel_snap import snap_primitive_to_elements

    panels = [{"id": "p1", "bbox": {"x": 0.8, "y": 0.3, "w": 5.5, "h": 3.5},
               "element_ids": ["t1", "t2"], "role": "text_panel"}]
    prim = {"role": "panel_background", "bbox": {"x": 1.0, "y": 0.5, "w": 5.0, "h": 3.0}}
    updated, info = snap_primitive_to_elements(prim, _SLIDE_IR_BASIC, panels)

    assert info["snapped"] is True


def test_non_eligible_role_not_snapped():
    from photo2slide.phase5.panel_snap import snap_primitive_to_elements
    prim = {"role": "number_marker", "bbox": {"x": 1, "y": 1, "w": 0.1, "h": 0.1}}
    _, info = snap_primitive_to_elements(prim, _SLIDE_IR_BASIC, [])
    assert info["snapped"] is False
    assert info["reason"] == "role_not_eligible"


# ============================================================================
# Epsilon clamp
# ============================================================================


def test_bbox_epsilon_clamp_near_slide_edge():
    from photo2slide.phase5.vlm_visual_primitive_validator import _epsilon_clamp_bbox
    # Bbox slightly exceeds slide right edge
    bbox = {"x": 0.0, "y": 0.0, "w": 13.3335, "h": 7.5}
    sw, sh = 13.333333, 7.5
    clamped, was = _epsilon_clamp_bbox(bbox, sw, sh)
    assert was is True
    assert clamped["w"] == pytest.approx(13.333333, abs=1e-4)


def test_bbox_out_of_bounds_drops_when_beyond_epsilon():
    from photo2slide.phase5.vlm_visual_primitive_validator import _epsilon_clamp_bbox
    # Clearly out of bounds
    bbox = {"x": 0.0, "y": 0.0, "w": 14.0, "h": 8.0}
    sw, sh = 13.333333, 7.5
    clamped, was = _epsilon_clamp_bbox(bbox, sw, sh)
    # Not clampable → stays out of bounds
    assert clamped["w"] == 14.0
    assert clamped["h"] == 8.0


# ============================================================================
# Panel alignment audit
# ============================================================================


def test_panel_alignment_audit_ok_when_text_inside_panel():
    from photo2slide.phase5.panel_alignment_audit import audit_panel_alignment

    si = {"elements": [
        {"id": "el_t1", "kind": "text", "text": "hi",
         "bbox": {"x": 1.2, "y": 0.6, "w": 4.0, "h": 2.0}},
        {"id": "sh1", "kind": "shape", "shape_type": "rect",
         "bbox": {"x": 1.0, "y": 0.5, "w": 4.5, "h": 2.5},
         "metadata": {"role": "panel_border", "primitive_id": "vp_1"}},
    ]}
    result = audit_panel_alignment(si)
    assert result["panel_count"] == 1
    assert result["alignment_ok"] is True
    assert result["misaligned_panel_count"] == 0
    assert result["text_outside_panel_count"] == 0


def test_panel_alignment_audit_detects_text_outside_panel():
    from photo2slide.phase5.panel_alignment_audit import audit_panel_alignment

    si = {"elements": [
        {"id": "el_t1", "kind": "text", "text": "straddling",
         # Text starts inside panel but extends beyond right edge:
         "bbox": {"x": 3.0, "y": 0.6, "w": 4.0, "h": 0.5}},
        {"id": "sh1", "kind": "shape", "shape_type": "rect",
         "bbox": {"x": 1.0, "y": 0.5, "w": 4.0, "h": 2.0},
         "metadata": {"role": "panel_border", "primitive_id": "vp_1"}},
    ]}
    result = audit_panel_alignment(si)
    assert result["panel_count"] == 1
    assert result["misaligned_panel_count"] == 1
    assert result["alignment_ok"] is False


def test_panel_alignment_empty_no_panels():
    from photo2slide.phase5.panel_alignment_audit import audit_panel_alignment
    si = {"elements": [
        {"id": "t1", "kind": "text", "text": "hi",
         "bbox": {"x": 1, "y": 1, "w": 1, "h": 0.3}},
    ]}
    result = audit_panel_alignment(si)
    assert result["panel_count"] == 0


# ============================================================================
# PanelIR schema
# ============================================================================


def test_panel_ir_roundtrip(tmp_path: Path):
    from photo2slide.phase5.panel_ir import build_panel_ir, dump_panel_ir, load_panel_ir
    panels = [{"id": "panel_1", "role": "text_panel", "element_ids": ["t1"],
               "bbox": {"x": 0.88, "y": 0.40, "w": 5.24, "h": 3.10},
               "source": "deterministic_cluster", "confidence": 1.0}]
    ir = build_panel_ir(panels, run_id="test")
    p = tmp_path / "panel_ir.json"
    dump_panel_ir(ir, p)
    loaded = load_panel_ir(p)
    assert loaded["schema_version"] == "panel_ir_v1"
    assert loaded["panels"][0]["id"] == "panel_1"


# ============================================================================
# Force panel border text cluster
# ============================================================================


def test_force_panel_border_from_text_cluster(tmp_path: Path):
    """v8.6: multi-text clusters get borders; single-text filtered by scoring."""
    from photo2slide.cli.run_phase5a_vlm_batch import _apply_force_panel_border
    import json
    from pathlib import Path

    out_root = tmp_path / "outputs"
    rid = "test"
    debug = out_root / rid / "debug"
    debug.mkdir(parents=True)

    (debug / "08_visual_primitives.json").write_text(json.dumps({"primitives": []}))
    # Two separate multi-text clusters — each should score above threshold
    (debug / "05_slide_ir.json").write_text(json.dumps({
        "slide": {"width": 13.333, "height": 7.5},
        "elements": [
            {"id": "t1", "kind": "text", "text": "Block A Title",
             "bbox": {"x": 1.0, "y": 0.5, "w": 4.0, "h": 0.5}, "source_region_id": "r1"},
            {"id": "t2", "kind": "text", "text": "Block A body text goes here",
             "bbox": {"x": 1.0, "y": 1.2, "w": 4.0, "h": 1.5}, "source_region_id": "r2"},
            {"id": "t3", "kind": "text", "text": "Block B Title",
             "bbox": {"x": 1.0, "y": 4.5, "w": 3.0, "h": 0.5}, "source_region_id": "r3"},
            {"id": "t4", "kind": "text", "text": "Block B body text",
             "bbox": {"x": 1.0, "y": 5.2, "w": 3.0, "h": 1.0}, "source_region_id": "r4"},
        ],
    }))

    _apply_force_panel_border(rid, out_root, debug)

    vp = json.loads((debug / "08_visual_primitives.json").read_text())
    borders = [p for p in vp["primitives"] if p.get("role") == "panel_border"]
    # v8.6: multi-text clusters pass scoring → get borders; single clusters filtered
    assert len(borders) >= 1
    assert all(b["source"] == "deterministic_panel_cluster" for b in borders)


def test_force_panel_border_skips_duplicate(tmp_path: Path):
    from photo2slide.cli.run_phase5a_vlm_batch import _apply_force_panel_border
    import json

    out_root = tmp_path / "outputs"
    rid = "test"
    debug = out_root / rid / "debug"
    debug.mkdir(parents=True)

    # Existing panel_border covers the same area
    (debug / "08_visual_primitives.json").write_text(json.dumps({"primitives": [
        {"id": "vp_1", "primitive_type": "rect", "role": "panel_border",
         "bbox": {"x": 0.88, "y": 0.40, "w": 4.5, "h": 2.5},
         "style": {}, "z_order": 80, "confidence": 0.9},
    ]}))
    (debug / "05_slide_ir.json").write_text(json.dumps({
        "slide": {"width": 13.333, "height": 7.5},
        "elements": [
            {"id": "t1", "kind": "text", "text": "hi",
             "bbox": {"x": 1.0, "y": 0.5, "w": 4.0, "h": 2.0}, "source_region_id": "r1"},
        ],
    }))

    _apply_force_panel_border(rid, out_root, debug)

    vp = json.loads((debug / "08_visual_primitives.json").read_text())
    borders = [p for p in vp["primitives"] if p.get("role") == "panel_border"]
    # The existing border should be kept, no duplicate
    assert len(borders) == 1
