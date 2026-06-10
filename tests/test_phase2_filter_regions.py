"""Tests for Phase 2 Step 1: filter_regions (updated return signature)."""

import pytest
from photo2slide.region.filter_regions import filter_regions


def _r(rid: str, rc: bool, rt: str, role: str, text: str | None = "hello",
       bbox=None, asset=None, is_child=False) -> dict:
    return {
        "id": rid, "page_idx": 0, "source": "mineru",
        "source_type": rt, "region_type": rt,
        "bbox_px": bbox or [10, 10, 30, 30],
        "text": text, "children": [], "asset": asset, "confidence": None,
        "metadata": {"render_candidate": rc, "render_role": role, "is_child": is_child,
                     "page_size": [100, 100]},
    }


def test_keeps_render_candidate_true():
    regions = [_r("r_0001", True, "title", "text")]
    kept, dropped, report = filter_regions(regions)
    assert len(kept) == 1
    assert len(dropped) == 0
    assert kept[0]["phase2"]["filter_action"] == "keep"
    assert report["kept_region_count"] == 1


def test_drops_render_candidate_false():
    regions = [_r("r_0001", False, "image", "container", text=None)]
    kept, dropped, report = filter_regions(regions)
    assert len(kept) == 0
    assert len(dropped) == 1
    assert dropped[0]["phase2"]["filter_action"] == "drop"
    assert report["drop_reason_counts"]["render_candidate_false"] == 1


def test_dropped_region_is_full_region():
    """P0-1: dropped entries are complete region dicts with bbox_px and metadata."""
    regions = [_r("r_0001", False, "image", "container", text=None, bbox=[1, 2, 50, 60])]
    _, dropped, _ = filter_regions(regions)
    d = dropped[0]
    assert d["id"] == "r_0001"
    assert d["bbox_px"] == [1, 2, 50, 60]
    assert "metadata" in d
    assert d["phase2"]["filter_action"] == "drop"
    assert d["phase2"]["filter_reason"] == "render_candidate_false"


def test_drops_header_footer():
    regions = [_r("r_0001", True, "header", "text")]
    _, dropped, report = filter_regions(regions, drop_header_footer=True)
    assert len(dropped) == 1
    assert "header_footer_dropped" in report["drop_reason_counts"]


def test_mixed_keep_drop():
    regions = [
        _r("r_0001", True, "title", "text"),
        _r("r_0002", False, "image", "container", text=None),
        _r("r_0003", True, "text", "text_child", is_child=True),
        _r("r_0004", True, "image", "content",
           asset={"kind": "image", "path": "x.jpg", "exists": True}),
    ]
    kept, dropped, report = filter_regions(regions)
    assert len(kept) == 3
    assert len(dropped) == 1
    assert report["dropped_region_count"] == 1
    kept_ids = {r["id"] for r in kept}
    assert "r_0002" not in kept_ids


def test_list_parent_kept_child_dropped():
    regions = [
        _r("r_0007", True, "list", "text", text="parent"),
        _r("r_0008", False, "text", "text_child", text="child", is_child=True),
        _r("r_0009", False, "text", "text_child", text="child", is_child=True),
    ]
    kept, dropped, report = filter_regions(regions)
    assert len(kept) == 1
    assert kept[0]["id"] == "r_0007"
    assert len(dropped) == 2
    # Both dropped entries are full regions
    for d in dropped:
        assert "bbox_px" in d
        assert "metadata" in d


def test_filter_report_structure():
    regions = [
        _r("r_0001", True, "title", "text"),
        _r("r_0002", False, "image", "container", text=None),
    ]
    _, _, report = filter_regions(regions)
    assert report["input_region_count"] == 2
    assert report["kept_region_count"] == 1
    assert len(report["dropped"]) == 1
    assert report["dropped"][0]["id"] == "r_0002"


# ---------------------------------------------------------------------------
# P1-1: min_area_ratio
# ---------------------------------------------------------------------------

def test_min_area_ratio_drops_tiny():
    """A 1×1 bbox on 100×100 page → area_ratio=0.0001 < 0.01 → drop."""
    regions = [_r("r_0001", True, "text", "text", bbox=[0, 0, 1, 1])]
    kept, dropped, report = filter_regions(regions, min_area_ratio=0.01, page_size=[100, 100])
    assert len(kept) == 0
    assert len(dropped) == 1
    assert dropped[0]["phase2"]["filter_reason"] == "too_small"


def test_min_area_ratio_keeps_normal():
    """A normal 20×10 bbox → area_ratio=0.02 > 0.01 → keep."""
    regions = [_r("r_0001", True, "text", "text", bbox=[10, 10, 30, 20])]
    kept, dropped, _ = filter_regions(regions, min_area_ratio=0.01, page_size=[100, 100])
    assert len(kept) == 1
    assert len(dropped) == 0


def test_min_area_ratio_without_page_size_skips():
    """When page_size is not available, area filter is skipped."""
    regions = [_r("r_0001", True, "text", "text", bbox=[0, 0, 1, 1])]
    # No page_size in metadata
    regions[0]["metadata"].pop("page_size", None)
    kept, dropped, _ = filter_regions(regions, min_area_ratio=0.01, page_size=None)
    # Falls through normal path, should keep since render_candidate=True
    assert len(kept) == 1
