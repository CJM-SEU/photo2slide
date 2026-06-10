"""Tests for Phase 2 Step 3: coord_mapper."""

from photo2slide.preprocess.coord_mapper import map_bbox_to_slide, map_all_regions


def test_map_square_content_to_16_9_contain():
    """Square content in 16:9 slide → letterboxed, centred."""
    content_bbox = [0, 0, 100, 100]
    bbox = [0, 0, 100, 100]
    slide_w, slide_h = 13.333333, 7.5

    result = map_bbox_to_slide(bbox, content_bbox, slide_w, slide_h, "contain")
    # scale = min(13.33/100, 7.5/100) = 0.075
    # mapped_w = 7.5, mapped_h = 7.5
    # offset_x = (13.333333 - 7.5) / 2 = 2.9166665
    assert abs(result["w"] - 7.5) < 0.01
    assert abs(result["h"] - 7.5) < 0.01
    assert abs(result["x"] - 2.9166665) < 0.01
    assert abs(result["y"] - 0.0) < 0.01


def test_map_small_bbox():
    content_bbox = [0, 0, 368, 276]
    bbox = [23, 79, 106, 90]
    slide_w, slide_h = 13.333333, 7.5

    result = map_bbox_to_slide(bbox, content_bbox, slide_w, slide_h, "contain")
    assert result["w"] > 0
    assert result["h"] > 0
    assert result["x"] >= 0
    assert result["y"] >= 0
    assert result["x"] + result["w"] <= slide_w + 0.01
    assert result["y"] + result["h"] <= slide_h + 0.01


def test_map_all_regions_adds_bbox_slide():
    regions = [{"id": "r_1", "bbox_px": [10, 20, 50, 60], "text": "x"}]
    result = map_all_regions(regions, [0, 0, 100, 100], 13.333333, 7.5)
    assert "bbox_slide" in result[0]
    bs = result[0]["bbox_slide"]
    assert bs["w"] > 0
    assert bs["h"] > 0
