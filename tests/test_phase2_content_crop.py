"""Tests for Phase 2 Step 2: content_crop (incl. build_crop_info)."""

from photo2slide.preprocess.content_crop import (
    compute_content_bbox, build_crop_info, apply_crop_norm,
)


def _kept_region(rid: str, bbox: list[float]) -> dict:
    return {
        "id": rid, "bbox_px": bbox,
        "phase2": {"filter_action": "keep", "filter_reason": "ok"},
        "region_type": "text", "text": "x",
    }


def test_compute_content_bbox_union():
    regions = [
        _kept_region("r_1", [10, 20, 50, 60]),
        _kept_region("r_2", [30, 10, 80, 70]),
    ]
    raw = compute_content_bbox(regions, page_size=[100, 100])
    assert raw["x0"] >= 0
    assert raw["y0"] >= 0
    assert raw["x1"] <= 100
    assert raw["y1"] <= 100
    assert raw["cropped"] is True


def test_compute_content_bbox_no_candidates():
    raw = compute_content_bbox([], page_size=[100, 100])
    assert raw["cropped"] is False


def test_apply_crop_norm():
    regions = [_kept_region("r_1", [20, 20, 40, 40])]
    result = apply_crop_norm(regions, [10.0, 10.0, 50.0, 50.0])
    norm = result[0]["bbox_crop_norm"]
    assert abs(norm["x"] - 0.25) < 0.01
    assert abs(norm["y"] - 0.25) < 0.01
    assert abs(norm["w"] - 0.5) < 0.01
    assert abs(norm["h"] - 0.5) < 0.01


def test_content_bbox_clips_to_page():
    regions = [_kept_region("r_1", [-5, -5, 120, 120])]
    raw = compute_content_bbox(regions, page_size=[100, 100])
    assert raw["x0"] >= 0
    assert raw["y0"] >= 0
    assert raw["x1"] <= 100
    assert raw["y1"] <= 100


# ---------------------------------------------------------------------------
# P0-3: build_crop_info consistency
# ---------------------------------------------------------------------------

def test_crop_info_no_crop_consistency():
    """crop_to_content=false → all fields derived from full page_size."""
    info = build_crop_info(
        crop_to_content=False,
        page_size=[368.0, 276.0],
        content_bbox_mineru=[16.7, 75.64, 344.3, 250.36],  # ignored
        padding_ratio=0.0,
        slide_width=13.333333,
        slide_height=7.5,
    )
    assert info["crop_to_content"] is False
    assert info["content_bbox_mineru"] == [0.0, 0.0, 368.0, 276.0]
    assert info["content_width"] == 368.0
    assert info["content_height"] == 276.0
    assert abs(info["content_aspect_ratio"] - 368.0 / 276.0) < 0.001


def test_crop_info_with_crop_consistency():
    """crop_to_content=true → fields derived from actual content_bbox."""
    info = build_crop_info(
        crop_to_content=True,
        page_size=[368.0, 276.0],
        content_bbox_mineru=[20.0, 80.0, 340.0, 250.0],
        padding_ratio=0.02,
        slide_width=13.333333,
        slide_height=7.5,
    )
    assert info["crop_to_content"] is True
    assert info["content_bbox_mineru"] == [20.0, 80.0, 340.0, 250.0]
    cw = 340.0 - 20.0
    ch = 250.0 - 80.0
    assert info["content_width"] == cw
    assert info["content_height"] == ch
    assert abs(info["content_aspect_ratio"] - cw / ch) < 0.001
    assert info["target_slide"]["width"] == 13.333333
    assert info["target_slide"]["height"] == 7.5
