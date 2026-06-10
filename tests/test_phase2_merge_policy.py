"""Tests for Phase 2 Steps 4-5: merge_regions and assign_policy."""

from photo2slide.region.merge_regions import merge_regions
from photo2slide.region.assign_policy import assign_render_policy, assign_policies


def _r(rid: str, rt: str, role: str, text="hello", asset=None) -> dict:
    return {
        "id": rid, "region_type": rt, "source_type": rt,
        "bbox_px": [10, 10, 30, 30], "text": text,
        "children": [], "asset": asset, "confidence": None,
        "metadata": {"render_role": role, "render_candidate": True, "is_child": False},
    }


def test_merge_keeps_all():
    regions = [_r("r_1", "title", "text"), _r("r_2", "text", "text")]
    merged, report = merge_regions(regions)
    assert len(merged) == 2
    assert report["input_region_count"] == 2
    assert report["output_region_count"] == 2


def test_merge_report_policy():
    _, report = merge_regions([_r("r_1", "title", "text")])
    assert report["kept_policy"]["list_parent"] == "keep"
    assert report["kept_policy"]["list_child"] == "drop_before_merge"
    assert report["kept_policy"]["image_body"] == "keep"
    assert report["kept_policy"]["image_container"] == "drop_before_merge"


def test_assign_editable_text():
    for rt in ("title", "text", "list", "caption"):
        r = _r("r_x", rt, "text")
        assert assign_render_policy(r) == "editable_text"


def test_assign_image_asset():
    r = _r("r_x", "image", "content",
           asset={"kind": "image", "path": "x.jpg", "exists": True})
    assert assign_render_policy(r) == "image_asset"


def test_assign_image_no_asset_debug_only():
    r = _r("r_x", "image", "content",
           asset={"kind": "image", "path": None, "exists": False})
    assert assign_render_policy(r) == "debug_only"


def test_assign_unknown_debug_only():
    r = _r("r_x", "unknown", "unknown")
    assert assign_render_policy(r) == "debug_only"


def test_assign_policies_adds_field():
    regions = [_r("r_1", "title", "text"), _r("r_2", "image", "content",
              asset={"kind": "image", "path": "x.jpg", "exists": True})]
    result = assign_policies(regions)
    assert result[0]["render_policy"] == "editable_text"
    assert result[1]["render_policy"] == "image_asset"
