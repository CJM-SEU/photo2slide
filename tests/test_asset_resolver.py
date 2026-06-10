"""Tests for asset path resolution in MinerUJsonAdapter (portable paths)."""

import os
from pathlib import Path

import pytest

from photo2slide.adapters.mineru_json_adapter import (
    MinerUJsonAdapter,
    MinerUJsonAdapterConfig,
    _resolve_manifest_path,
)


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


def _setup(workdir: Path) -> tuple[MinerUJsonAdapter, Path, dict]:
    """Build a minimal Phase-0-like directory structure."""
    mdir = Path("outputs/mineru/12")
    extract_dir = mdir / "extracted"
    (extract_dir / "images").mkdir(parents=True)

    # Write a minimal layout.json
    layout_path = extract_dir / "layout.json"
    layout_path.write_text('{"pdf_info":[{"preproc_blocks":[],"page_idx":0,"page_size":[368,276]}]}')

    manifest_path = mdir / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    import json
    manifest = {
        "ok": True,
        "run_id": "12",
        "input": {"path": "input/12.jpeg", "file_name": "12.jpeg"},
        "outputs": {
            "root_dir": str(mdir),
            "extract_dir": "extracted",
            "middle_json": "extracted/layout.json",
            "asset_files": ["extracted/images/img_001.png"],
        },
    }
    manifest_path.write_text(json.dumps(manifest))

    cfg = MinerUJsonAdapterConfig(
        manifest_path=manifest_path,
        output_path=Path("outputs/debug/01_raw_regions.json"),
        debug_dir=Path("outputs/debug"),
        draw_bboxes=False,
    )
    adapter = MinerUJsonAdapter(cfg)
    adapter._manifest_dir = mdir
    return adapter, extract_dir, manifest


def test_asset_image_in_extracted_images(tmp_workdir: Path) -> None:
    adapter, extract_dir, manifest = _setup(tmp_workdir)
    img = extract_dir / "images" / "img_001.png"
    img.write_text("fake")

    result = adapter.resolve_asset_path("img_001.png", manifest, extract_dir / "layout.json")
    assert result is not None
    assert result["exists"] is True
    assert result["kind"] == "image"
    # Portable path
    assert "images/img_001.png" in result["path"]
    # Absolute path
    assert result["abs_path"] is not None
    assert result["abs_path"].endswith("img_001.png")
    # base_dir
    assert "outputs/mineru/12" in result["base_dir"]


def test_asset_nested_path(tmp_workdir: Path) -> None:
    adapter, extract_dir, manifest = _setup(tmp_workdir)
    img = extract_dir / "images" / "img_001.png"
    img.write_text("fake")

    result = adapter.resolve_asset_path("images/img_001.png", manifest, extract_dir / "layout.json")
    assert result is not None
    assert result["exists"] is True


def test_asset_url(tmp_workdir: Path) -> None:
    adapter, extract_dir, manifest = _setup(tmp_workdir)
    result = adapter.resolve_asset_path(
        "https://example.com/img.png", manifest, extract_dir / "layout.json"
    )
    assert result is not None
    assert result["exists"] is False
    assert result["url"] == "https://example.com/img.png"
    assert result["path"] is None
    assert result["abs_path"] is None


def test_asset_not_found(tmp_workdir: Path) -> None:
    adapter, extract_dir, manifest = _setup(tmp_workdir)
    result = adapter.resolve_asset_path("missing.jpg", manifest, extract_dir / "layout.json")
    assert result is not None
    assert result["exists"] is False
    assert result["missing_reason"] == "asset_not_found"


def test_asset_basename_match(tmp_workdir: Path) -> None:
    adapter, extract_dir, manifest = _setup(tmp_workdir)
    img_path = extract_dir / "images" / "img_001.png"
    img_path.parent.mkdir(parents=True, exist_ok=True)
    img_path.write_text("fake")

    result = adapter.resolve_asset_path("img_001.png", manifest, extract_dir / "layout.json")
    assert result is not None
    assert result["exists"] is True


def test_asset_none_input(tmp_workdir: Path) -> None:
    adapter, extract_dir, manifest = _setup(tmp_workdir)
    result = adapter.resolve_asset_path(None, manifest, extract_dir / "layout.json")
    assert result is None


def test_manifest_path_resolution_from_cwd(tmp_workdir: Path) -> None:
    """_resolve_manifest_path works from any cwd (Fix 3)."""
    mdir = tmp_workdir / "outputs" / "mineru" / "12"
    mdir.mkdir(parents=True)
    (mdir / "extracted" / "layout.json").parent.mkdir(parents=True, exist_ok=True)
    (mdir / "extracted" / "layout.json").write_text("{}")

    # Switch to /tmp
    origin = Path.cwd()
    os.chdir(Path("/tmp"))
    try:
        result = _resolve_manifest_path("extracted/layout.json", mdir)
        assert result.exists()
    finally:
        os.chdir(origin)
