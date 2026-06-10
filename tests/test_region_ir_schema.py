"""Tests for RegionIR schema: validation, dump, load."""

import json
from pathlib import Path

import pytest

from photo2slide.schema.region_ir import (
    RegionIR,
    validate_region,
    dump_regions,
    load_regions,
)


def _valid_region(**overrides) -> dict:
    base = {
        "id": "r_0001",
        "page_idx": 0,
        "source": "mineru",
        "source_type": "title",
        "region_type": "title",
        "bbox_px": [10.0, 20.0, 100.0, 50.0],
        "text": "Hello",
        "children": [],
        "asset": None,
        "confidence": None,
        "metadata": {"mineru_path": "pdf_info/0/preproc_blocks/0"},
    }
    base.update(overrides)
    return base


def test_valid_region_passes() -> None:
    assert validate_region(_valid_region()) == []


def test_missing_id_fails() -> None:
    r = _valid_region()
    del r["id"]
    errors = validate_region(r)
    assert any("id" in e for e in errors)


def test_missing_bbox_fails() -> None:
    r = _valid_region()
    del r["bbox_px"]
    errors = validate_region(r)
    assert any("bbox_px" in e for e in errors)


def test_bbox_x0_ge_x1_fails() -> None:
    r = _valid_region(bbox_px=[100.0, 20.0, 50.0, 80.0])
    errors = validate_region(r)
    assert any("x0" in e for e in errors)


def test_bbox_y0_ge_y1_fails() -> None:
    r = _valid_region(bbox_px=[10.0, 80.0, 100.0, 50.0])
    errors = validate_region(r)
    assert any("y0" in e for e in errors)


def test_bbox_wrong_length_fails() -> None:
    r = _valid_region(bbox_px=[10.0, 20.0])
    errors = validate_region(r)
    assert any("bbox_px" in e for e in errors)


def test_missing_page_idx_fails() -> None:
    r = _valid_region()
    del r["page_idx"]
    errors = validate_region(r)
    assert any("page_idx" in e for e in errors)


def test_missing_source_fails() -> None:
    r = _valid_region()
    del r["source"]
    errors = validate_region(r)
    assert any("source" in e for e in errors)


def test_metadata_not_dict_fails() -> None:
    r = _valid_region(metadata="bad")
    errors = validate_region(r)
    assert any("metadata" in e for e in errors)


def test_children_not_list_fails() -> None:
    r = _valid_region(children="bad")
    errors = validate_region(r)
    assert any("children" in e for e in errors)


def test_children_as_ids_is_valid() -> None:
    """children as list[str] is valid (Fix 7)."""
    r = _valid_region(children=["r_0002", "r_0003"])
    errors = validate_region(r)
    assert errors == []


def test_bbox_string_values_still_validate() -> None:
    r = _valid_region(bbox_px=["10", "20", "100", "50"])
    errors = validate_region(r)
    assert errors == []


def test_dump_and_load_regions(tmp_path: Path) -> None:
    regions = [_valid_region(id="r_0001"), _valid_region(id="r_0002")]
    p = tmp_path / "regions.json"
    dump_regions(regions, p)
    loaded = load_regions(p)
    assert len(loaded) == 2
    assert loaded[0]["id"] == "r_0001"


def test_load_regions_not_list_raises(tmp_path: Path) -> None:
    p = tmp_path / "bad.json"
    p.write_text('{"not": "a list"}')
    with pytest.raises(ValueError, match="Expected a JSON array"):
        load_regions(p)


def test_region_ir_dataclass_to_dict() -> None:
    r = RegionIR(
        id="r_0001",
        page_idx=0,
        source="mineru",
        source_type="title",
        region_type="title",
        bbox_px=[10.0, 20.0, 100.0, 50.0],
        text="Hello",
        metadata={"path": "pdf_info/0/preproc_blocks/0"},
    )
    d = r.to_dict()
    assert d["id"] == "r_0001"
    assert d["bbox_px"] == [10.0, 20.0, 100.0, 50.0]
