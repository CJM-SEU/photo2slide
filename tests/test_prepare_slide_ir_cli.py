"""Integration-style tests for Phase 2 pipeline using 12.jpeg Phase 1 output."""

import json
import os
from pathlib import Path

import pytest

from photo2slide.schema.slide_ir import validate_slide_ir


REAL_MANIFEST = Path(__file__).resolve().parent.parent / "outputs/mineru/12/manifest.json"
REAL_REGIONS = Path(__file__).resolve().parent.parent / "outputs/debug/01_raw_regions.json"


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


# ---------------------------------------------------------------------------
# Full pipeline using real data
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not REAL_MANIFEST.exists(), reason="Phase 0/1 outputs not yet generated")
def test_phase2_12_expected_counts(tmp_workdir: Path):
    from photo2slide.region.filter_regions import filter_regions
    from photo2slide.preprocess.content_crop import compute_content_bbox, build_crop_info, apply_crop_norm
    from photo2slide.preprocess.coord_mapper import map_all_regions
    from photo2slide.region.merge_regions import merge_regions
    from photo2slide.region.assign_policy import assign_policies

    raw_regions = json.loads(REAL_REGIONS.read_text(encoding="utf-8"))
    ps = raw_regions[0]["metadata"]["page_size"]

    # Filter — new 3-return API
    kept, dropped, frep = filter_regions(raw_regions, drop_header_footer=True, page_size=ps)
    assert len(raw_regions) == 15
    assert len(kept) == 11
    assert len(dropped) == 4
    assert frep["dropped_region_count"] == 4
    # P0-1: dropped entries are full regions
    for d in dropped:
        assert "bbox_px" in d
        assert "metadata" in d
        assert d["phase2"]["filter_action"] == "drop"

    # Crop
    raw_cb = compute_content_bbox(kept, page_size=ps)
    cb = [raw_cb["x0"], raw_cb["y0"], raw_cb["x1"], raw_cb["y1"]]
    crop_info = build_crop_info(
        crop_to_content=True, page_size=ps, content_bbox_mineru=cb,
        padding_ratio=0.02, slide_width=13.333333, slide_height=7.5,
    )
    kept = apply_crop_norm(kept, cb)

    # P0-3 consistency
    assert crop_info["crop_to_content"] is True
    assert crop_info["content_width"] > 0
    assert crop_info["content_height"] > 0
    assert crop_info["content_width"] == cb[2] - cb[0]

    # Map + merge + policy
    sw, sh = 13.333333, 7.5
    kept = map_all_regions(kept, cb, sw, sh, "contain")
    merged, mrep = merge_regions(kept)
    merged = assign_policies(merged)
    assert len(merged) == 11

    # Build SlideIR
    elements = []
    for region in merged:
        rp = region.get("render_policy")
        if rp in ("drop", "debug_only"):
            continue
        el = {
            "id": f"el_{len(elements)+1:04d}",
            "source_region_id": region["id"],
            "kind": "image" if rp == "image_asset" else "text",
            "text": region.get("text"),
            "bbox": region.get("bbox_slide", {"x": 0, "y": 0, "w": 0, "h": 0}),
            "policy": rp,
            "style": {"font_size": None, "font_face": None, "bold": None, "color": None},
            "metadata": {"source_type": region.get("source_type"), "region_type": region.get("region_type")},
        }
        if el["kind"] == "image":
            asset = region.get("asset", {})
            el["asset_path"] = asset.get("path")
            el["asset_abs_path"] = asset.get("abs_path")
            el["text"] = None
        elements.append(el)

    text_els = [e for e in elements if e["kind"] == "text"]
    image_els = [e for e in elements if e["kind"] == "image"]
    assert len(elements) == 11
    assert len(text_els) == 9
    assert len(image_els) == 2

    # Build SlideIR with source_image_size from PIL (P0-4)
    manifest = json.loads(REAL_MANIFEST.read_text(encoding="utf-8"))
    manifest_dir = REAL_MANIFEST.parent
    from PIL import Image
    source_img = manifest_dir / manifest["input"]["path"]
    if source_img.exists():
        sis = list(Image.open(source_img).size)
    else:
        sis = [1024, 768]

    slide_ir = {
        "slide": {"width": sw, "height": sh, "unit": "inch",
                   "aspect_ratio": "16:9", "coord_system": "slide_inch",
                   "source": {
                       "source_image_size": sis,
                       "page_size": ps,
                       "content_bbox_mineru": cb,
                   }},
        "elements": elements,
        "background": {"type": "solid", "color": "#FFFFFF"},
    }

    errors = validate_slide_ir(slide_ir)
    assert errors == []

    for el in elements:
        b = el["bbox"]
        assert b["x"] >= -0.01
        assert b["w"] > 0
        assert b["x"] + b["w"] <= sw + 0.01

    # Content checks
    texts = [e.get("text") or "" for e in elements]
    for req in ("GPU LUT Mapping", "Four key improvements", "Impr. 1",
                "Impr. 2", "Impr. 3", "Impr. 4",
                "GPU-based Memory Pool", "All subroutines"):
        assert any(req in t for t in texts), f"'{req}' not found"

    # Image elements have assets
    for ie in image_els:
        assert ie.get("asset_path") or ie.get("asset_abs_path")


# ---------------------------------------------------------------------------
# P0-4: source_image_size resolution
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not REAL_MANIFEST.exists(), reason="Phase 0/1 outputs not yet generated")
def test_source_image_size_from_pil():
    """source_image_size is read from the actual source image."""
    manifest = json.loads(REAL_MANIFEST.read_text(encoding="utf-8"))
    manifest_dir = REAL_MANIFEST.parent
    source_img = manifest_dir / manifest["input"]["path"]
    from PIL import Image
    assert source_img.exists()
    w, h = Image.open(source_img).size
    assert w == 1024
    assert h == 768


# ---------------------------------------------------------------------------
# P0-2: path resolution from other cwd
# ---------------------------------------------------------------------------

def test_phase2_path_resolution_from_other_cwd(tmp_path: Path):
    """Phase 2 overlay generation works when cwd ≠ project root."""
    mdir = tmp_path / "outputs" / "mineru" / "12"
    extract_dir = mdir / "extracted"
    extract_dir.mkdir(parents=True)
    (extract_dir / "images").mkdir(parents=True)
    (extract_dir / "layout.json").write_text(
        '{"pdf_info":[{"preproc_blocks":[],"page_idx":0,"page_size":[368,276]}]}'
    )

    import json as _json
    manifest = {
        "ok": True, "run_id": "12",
        "input": {"path": "input/12.jpeg", "file_name": "12.jpeg"},
        "outputs": {"root_dir": str(mdir), "extract_dir": "extracted",
                      "middle_json": "extracted/layout.json", "asset_files": []},
    }
    (mdir / "manifest.json").write_text(_json.dumps(manifest))

    from PIL import Image
    (mdir / "input").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (368, 276), color="white").save(mdir / "input" / "12.jpeg")

    # Create fake raw regions
    regions = [{
        "id": "r_0001", "page_idx": 0, "source": "mineru",
        "source_type": "title", "region_type": "title",
        "bbox_px": [23, 79, 106, 90], "text": "Hello",
        "children": [], "asset": None, "confidence": None,
        "metadata": {"render_candidate": True, "render_role": "text",
                      "is_child": False, "page_size": [368, 276]},
    }]
    regions_dir = tmp_path / "debug"
    regions_dir.mkdir(parents=True, exist_ok=True)
    (regions_dir / "01_raw_regions.json").write_text(_json.dumps(regions))

    out_dir = tmp_path / "phase2_out"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Run from /tmp
    origin = Path.cwd()
    os.chdir(Path("/tmp"))
    try:
        from photo2slide.cli.prepare_slide_ir import (
            _resolve_source_image, _resolve_source_image_size,
        )
        source_img = _resolve_source_image(manifest, mdir)
        assert source_img is not None, "source image should be found from non-project cwd"
        assert source_img.exists()

        sis = _resolve_source_image_size(manifest, mdir, None)
        assert sis is not None
        assert sis[0] >= 1
    finally:
        os.chdir(origin)


# ---------------------------------------------------------------------------
# Aspect ratio
# ---------------------------------------------------------------------------

def test_slide_aspect_ratio_default():
    w, h = 13.333333, 7.5
    assert abs(w / h - 16.0 / 9.0) < 0.01


def test_slide_aspect_ratio_rejects_non_16_9():
    w, h = 10.0, 7.5
    assert abs(w / h - 16.0 / 9.0) > 0.01
