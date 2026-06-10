"""Tests for MinerUJsonAdapter — minimal fixture + real Phase-0 output."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest

from photo2slide.adapters.mineru_json_adapter import (
    MinerUJsonAdapter,
    MinerUJsonAdapterConfig,
    MINERU_TYPE_TO_REGION_TYPE,
    _resolve_manifest_path,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


def _make_minimal_layout() -> dict:
    return {
        "pdf_info": [{
            "page_idx": 0, "page_size": [368, 276],
            "preproc_blocks": [
                {"bbox": [23, 79, 106, 90], "type": "title", "angle": 0,
                 "lines": [{"bbox": [23, 79, 106, 90], "spans": [
                     {"bbox": [23, 79, 106, 90], "type": "text", "content": "GPU LUT Mapping"}
                 ]}], "index": 0, "level": 1},
                {"bbox": [39, 118, 142, 128], "type": "text", "angle": 0,
                 "lines": [{"bbox": [39, 118, 142, 128], "spans": [
                     {"bbox": [39, 118, 142, 128], "type": "text", "content": "• Four key improvements"}
                 ]}], "index": 1},
                {"type": "image", "bbox": [39, 143, 185, 200], "blocks": [
                    {"bbox": [40, 133, 152, 142], "type": "image_caption",
                     "lines": [{"bbox": [40, 133, 152, 142], "spans": [
                         {"bbox": [40, 133, 152, 142], "type": "text", "content": "Impr. 1: Fine-grained Parallelism"}
                     ]}], "index": 2},
                    {"bbox": [39, 143, 185, 200], "type": "image_body",
                     "lines": [{"bbox": [39, 143, 185, 200], "spans": [
                         {"bbox": [39, 143, 185, 200], "type": "image",
                          "content": "```mermaid\ngraph TD\n  A --> B\n```",
                          "image_path": "a711.jpg"}
                     ]}], "index": 3},
                ], "index": 3, "sub_type": "flowchart"},
                {"bbox": [41, 220, 172, 247], "type": "list", "blocks": [
                    {"bbox": [41, 220, 172, 227], "type": "text",
                     "lines": [{"bbox": [41, 220, 172, 227], "spans": [
                         {"bbox": [41, 220, 172, 227], "type": "text", "content": "■ Data race in computation"}
                     ]}], "index": 6},
                    {"bbox": [41, 229, 165, 247], "type": "text",
                     "lines": [{"bbox": [41, 229, 165, 247], "spans": [
                         {"bbox": [41, 229, 165, 247], "type": "text", "content": "- Data-race-free and effective new metric"}
                     ]}], "index": 7},
                ], "sub_type": "text", "index": 5},
            ],
            "discarded_blocks": [], "para_blocks": [],
        }],
        "_backend": "hybrid",
    }


def _setup_adapter(
    tmp_workdir: Path,
    layout: dict | None = None,
    draw_bboxes: bool = False,
) -> tuple[MinerUJsonAdapter, Path, dict]:
    mdir = Path("outputs/mineru/12")
    extract_dir = mdir / "extracted"
    (extract_dir / "images").mkdir(parents=True)

    if layout is None:
        layout = _make_minimal_layout()
    (extract_dir / "layout.json").write_text(json.dumps(layout))

    (extract_dir / "images" / "a711.jpg").write_text("fake-image-data")

    manifest = {
        "ok": True, "run_id": "12",
        "input": {"path": "input/12.jpeg", "file_name": "12.jpeg",
                  "sha256": "abc", "size_bytes": 1000, "suffix": ".jpeg"},
        "outputs": {
            "root_dir": str(mdir), "extract_dir": "extracted",
            "middle_json": "extracted/layout.json",
            "json_files": ["extracted/layout.json"],
            "asset_files": ["extracted/images/a711.jpg"],
        },
    }
    (mdir / "manifest.json").parent.mkdir(parents=True, exist_ok=True)
    (mdir / "manifest.json").write_text(json.dumps(manifest))

    input_dir = mdir / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    from PIL import Image
    Image.new("RGB", (368, 276), color="white").save(input_dir / "12.jpeg")

    cfg = MinerUJsonAdapterConfig(
        manifest_path=mdir / "manifest.json",
        output_path=Path("outputs/debug/01_raw_regions.json"),
        debug_dir=Path("outputs/debug"),
        draw_bboxes=draw_bboxes,
    )
    adapter = MinerUJsonAdapter(cfg)
    return adapter, extract_dir, manifest


# ---------------------------------------------------------------------------
# Basic tests
# ---------------------------------------------------------------------------

def test_load_manifest(tmp_workdir: Path) -> None:
    adapter, _, _ = _setup_adapter(tmp_workdir)
    assert adapter.load_manifest()["ok"] is True


def test_run_produces_all_artifacts(tmp_workdir: Path) -> None:
    adapter, _, _ = _setup_adapter(tmp_workdir, draw_bboxes=True)
    result = adapter.run()
    assert result["ok"] is True
    assert Path(result["regions_path"]).exists()
    assert Path(result["stats_path"]).exists()
    assert Path(result["warnings_path"]).exists()
    assert Path("outputs/debug/08_bboxes_raw.png").exists()


# ---------------------------------------------------------------------------
# Fix 1: warning flush order + source_image_not_found
# ---------------------------------------------------------------------------

def test_warning_flush_after_draw_bboxes(tmp_workdir: Path) -> None:
    """source_image_not_found appears in stats and warnings.jsonl even if
    draw_bboxes happens after stats were previously built."""
    mdir = Path("outputs/mineru/12")
    extract_dir = mdir / "extracted"
    extract_dir.mkdir(parents=True)
    (extract_dir / "layout.json").write_text(
        '{"pdf_info":[{"preproc_blocks":[],"page_idx":0,"page_size":[368,276]}]}'
    )

    manifest = {
        "ok": True, "run_id": "12",
        "input": {"path": "NONEXISTENT.jpeg", "file_name": "NONEXISTENT.jpeg"},
        "outputs": {
            "root_dir": str(mdir), "extract_dir": "extracted",
            "middle_json": "extracted/layout.json", "asset_files": [],
        },
    }
    (mdir / "manifest.json").write_text(json.dumps(manifest))

    cfg = MinerUJsonAdapterConfig(
        manifest_path=mdir / "manifest.json",
        output_path=Path("out.json"),
        debug_dir=Path("debug"),
        draw_bboxes=True,
    )
    adapter = MinerUJsonAdapter(cfg)
    result = adapter.run()

    assert result["ok"] is True
    # source_image_not_found must be in stats
    assert result["warning_count"] >= 1
    assert result["warning_type_counts"].get("source_image_not_found", 0) >= 1

    # warnings.jsonl must contain it
    warnings_path = Path(result["warnings_path"])
    lines = warnings_path.read_text().strip().split("\n") if warnings_path.read_text().strip() else []
    found = False
    for line in lines:
        if "source_image_not_found" in line:
            found = True
    assert found, f"source_image_not_found not in {lines}"


# ---------------------------------------------------------------------------
# Fix 2: missing/invalid bbox counts from warnings
# ---------------------------------------------------------------------------

def test_missing_invalid_bbox_count_from_warnings(tmp_workdir: Path) -> None:
    """Blocks dropped due to missing/invalid bbox still increment the stats counters."""
    mdir = Path("outputs/mineru/12")
    extract_dir = mdir / "extracted"
    extract_dir.mkdir(parents=True)
    (extract_dir / "layout.json").write_text(json.dumps({
        "pdf_info": [{
            "page_idx": 0, "page_size": [100, 100],
            "preproc_blocks": [
                {"type": "text", "lines": []},                              # missing bbox
                {"type": "text", "bbox": [10, 10, 5, 20], "lines": []},     # invalid bbox (x0>=x1)
                {"type": "text", "bbox": [1, 1, 20, 20], "lines": [         # valid
                    {"spans": [{"type": "text", "content": "ok"}]}
                ]},
            ],
        }],
    }))

    manifest = {
        "ok": True, "run_id": "12",
        "input": {"path": "input/12.jpeg", "file_name": "12.jpeg"},
        "outputs": {
            "root_dir": str(mdir), "extract_dir": "extracted",
            "middle_json": "extracted/layout.json", "asset_files": [],
        },
    }
    (mdir / "manifest.json").write_text(json.dumps(manifest))

    from PIL import Image
    (mdir / "input").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (100, 100)).save(mdir / "input" / "12.jpeg")

    cfg = MinerUJsonAdapterConfig(
        manifest_path=mdir / "manifest.json",
        output_path=Path("out.json"),
        debug_dir=Path("debug"),
        draw_bboxes=False,
    )
    adapter = MinerUJsonAdapter(cfg)
    result = adapter.run()

    assert result["missing_bbox_count"] == 1
    assert result["invalid_bbox_count"] == 1
    assert result["warning_type_counts"]["missing_bbox"] == 1
    assert result["warning_type_counts"]["invalid_bbox"] == 1

    # Only the valid block survived
    assert result["total_regions"] == 1


# ---------------------------------------------------------------------------
# Fix 3: asset_not_found warning
# ---------------------------------------------------------------------------

def test_asset_not_found_warning(tmp_workdir: Path) -> None:
    """When an image_path can't be resolved, asset_not_found is emitted."""
    mdir = Path("outputs/mineru/12")
    extract_dir = mdir / "extracted"
    (extract_dir / "images").mkdir(parents=True)
    (extract_dir / "layout.json").write_text(json.dumps({
        "pdf_info": [{
            "page_idx": 0, "page_size": [100, 100],
            "preproc_blocks": [
                {"type": "image_body", "bbox": [0, 0, 10, 10], "lines": [
                    {"spans": [{"type": "image", "image_path": "missing.jpg", "content": "..."}]}
                ]},
            ],
        }],
    }))

    manifest = {
        "ok": True, "run_id": "12",
        "input": {"path": "input/12.jpeg", "file_name": "12.jpeg"},
        "outputs": {
            "root_dir": str(mdir), "extract_dir": "extracted",
            "middle_json": "extracted/layout.json", "asset_files": [],
        },
    }
    (mdir / "manifest.json").write_text(json.dumps(manifest))

    from PIL import Image
    (mdir / "input").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (100, 100)).save(mdir / "input" / "12.jpeg")

    cfg = MinerUJsonAdapterConfig(
        manifest_path=mdir / "manifest.json",
        output_path=Path("out.json"),
        debug_dir=Path("debug"),
        draw_bboxes=False,
    )
    adapter = MinerUJsonAdapter(cfg)
    result = adapter.run()

    # Check asset
    regions = json.loads(Path("out.json").read_text())
    ib = [r for r in regions if r["source_type"] == "image_body"][0]
    assert ib["asset"] is not None
    assert ib["asset"]["exists"] is False
    assert ib["asset"]["missing_reason"] == "asset_not_found"

    # Stats
    assert result["missing_asset_count"] >= 1
    assert result["warning_type_counts"].get("asset_not_found", 0) >= 1

    # Warnings file
    warnings_path = Path(result["warnings_path"])
    lines = [line for line in warnings_path.read_text().strip().split("\n") if line.strip()]
    body = "\n".join(lines)
    assert "asset_not_found" in body
    assert "missing.jpg" in body
    assert "searched_paths" in body


# ---------------------------------------------------------------------------
# Fix 4: fallback blocks mineru_path
# ---------------------------------------------------------------------------

def test_fallback_blocks_mineru_path(tmp_workdir: Path) -> None:
    """When falling back from preproc_blocks to para_blocks,
    mineru_path uses the actual block key."""
    mdir = Path("outputs/mineru/12")
    extract_dir = mdir / "extracted"
    extract_dir.mkdir(parents=True)
    (extract_dir / "layout.json").write_text(json.dumps({
        "pdf_info": [{
            "page_idx": 0, "page_size": [100, 100],
            # No preproc_blocks — only para_blocks
            "para_blocks": [
                {"type": "text", "bbox": [1, 2, 30, 40], "lines": [
                    {"spans": [{"type": "text", "content": "hello"}]}
                ]},
            ],
        }],
    }))

    manifest = {
        "ok": True, "run_id": "12",
        "input": {"path": "input/12.jpeg", "file_name": "12.jpeg"},
        "outputs": {
            "root_dir": str(mdir), "extract_dir": "extracted",
            "middle_json": "extracted/layout.json", "asset_files": [],
        },
    }
    (mdir / "manifest.json").write_text(json.dumps(manifest))
    (mdir / "input").mkdir(parents=True, exist_ok=True)

    from PIL import Image
    Image.new("RGB", (100, 100)).save(mdir / "input" / "12.jpeg")

    # prefer_blocks = preproc_blocks, but only para_blocks exist → fallback
    cfg = MinerUJsonAdapterConfig(
        manifest_path=mdir / "manifest.json",
        output_path=Path("out.json"),
        debug_dir=Path("debug"),
        draw_bboxes=False,
        prefer_blocks="preproc_blocks",
    )
    adapter = MinerUJsonAdapter(cfg)
    result = adapter.run()

    regions = json.loads(Path("out.json").read_text())
    assert len(regions) == 1

    # mineru_path must use the ACTUAL block key, not the preferred one
    mp = regions[0]["metadata"]["mineru_path"]
    assert "para_blocks" in mp, f"Expected para_blocks in {mp}"
    assert "preproc_blocks" not in mp

    # fallback warning emitted
    assert result["warning_type_counts"].get("fallback_blocks", 0) >= 1


# ---------------------------------------------------------------------------
# no_blocks_found warning
# ---------------------------------------------------------------------------

def test_no_blocks_found_warning(tmp_workdir: Path) -> None:
    """Pages with no blocks at all produce a warning and empty regions."""
    mdir = Path("outputs/mineru/12")
    extract_dir = mdir / "extracted"
    extract_dir.mkdir(parents=True)
    (extract_dir / "layout.json").write_text(json.dumps({
        "pdf_info": [{
            "page_idx": 0, "page_size": [100, 100],
            # Neither preproc_blocks nor para_blocks
        }],
    }))

    manifest = {
        "ok": True, "run_id": "12",
        "input": {"path": "input/12.jpeg", "file_name": "12.jpeg"},
        "outputs": {
            "root_dir": str(mdir), "extract_dir": "extracted",
            "middle_json": "extracted/layout.json", "asset_files": [],
        },
    }
    (mdir / "manifest.json").write_text(json.dumps(manifest))

    cfg = MinerUJsonAdapterConfig(
        manifest_path=mdir / "manifest.json",
        output_path=Path("out.json"),
        debug_dir=Path("debug"),
        draw_bboxes=False,
    )
    adapter = MinerUJsonAdapter(cfg)
    result = adapter.run()

    assert result["total_regions"] == 0
    assert result["warning_type_counts"].get("no_blocks_found", 0) >= 1


# ---------------------------------------------------------------------------
# Phase 1 without token
# ---------------------------------------------------------------------------

def test_phase1_runs_without_mineru_token(
    tmp_workdir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MINERU_TOKEN", raising=False)
    monkeypatch.delenv("MINERU_API_KEY", raising=False)
    adapter, _, _ = _setup_adapter(tmp_workdir)
    result = adapter.run()
    assert result["ok"] is True


# ---------------------------------------------------------------------------
# Existing semantics tests (v3 baseline)
# ---------------------------------------------------------------------------

def test_list_parent_render_candidate_true(tmp_workdir: Path) -> None:
    adapter, _, manifest = _setup_adapter(tmp_workdir)
    layout = json.loads(
        (Path(manifest["outputs"]["root_dir"]) / "extracted/layout.json").read_text()
    )
    regions = adapter.convert_layout_to_regions(layout, manifest)
    lp = [r for r in regions if r["region_type"] == "list"][0]
    assert lp["metadata"]["render_candidate"] is True
    assert lp["metadata"]["render_role"] == "text"


def test_list_child_render_candidate_false(tmp_workdir: Path) -> None:
    adapter, _, manifest = _setup_adapter(tmp_workdir)
    layout = json.loads(
        (Path(manifest["outputs"]["root_dir"]) / "extracted/layout.json").read_text()
    )
    regions = adapter.convert_layout_to_regions(layout, manifest)
    for lc in [r for r in regions if r["metadata"].get("render_role") == "text_child"]:
        assert lc["metadata"]["render_candidate"] is False


def test_image_container_semantics(tmp_workdir: Path) -> None:
    adapter, _, manifest = _setup_adapter(tmp_workdir)
    layout = json.loads(
        (Path(manifest["outputs"]["root_dir"]) / "extracted/layout.json").read_text()
    )
    regions = adapter.convert_layout_to_regions(layout, manifest)
    for c in [r for r in regions if r["metadata"].get("render_role") == "container"]:
        assert c["metadata"]["render_candidate"] is False
        assert c["text"] is None
        assert c["asset"] is None


def test_image_body_semantics(tmp_workdir: Path) -> None:
    adapter, _, manifest = _setup_adapter(tmp_workdir)
    layout = json.loads(
        (Path(manifest["outputs"]["root_dir"]) / "extracted/layout.json").read_text()
    )
    regions = adapter.convert_layout_to_regions(layout, manifest)
    for ib in [r for r in regions if r["source_type"] == "image_body"]:
        assert ib["metadata"]["render_candidate"] is True
        assert ib["metadata"]["render_role"] == "content"
        assert ib["asset"] is not None
        assert ib["asset"]["exists"] is True


def test_render_candidate_rules(tmp_workdir: Path) -> None:
    adapter, _, manifest = _setup_adapter(tmp_workdir)
    layout = json.loads(
        (Path(manifest["outputs"]["root_dir"]) / "extracted/layout.json").read_text()
    )
    regions = adapter.convert_layout_to_regions(layout, manifest)
    for r in regions:
        meta = r["metadata"]
        assert "render_role" in meta
        assert "render_candidate" in meta
        assert "is_child" in meta


def test_stats_final_counts(tmp_workdir: Path) -> None:
    adapter, extract_dir, manifest = _setup_adapter(tmp_workdir)
    layout = json.loads(
        (Path(manifest["outputs"]["root_dir"]) / "extracted/layout.json").read_text()
    )
    regions = adapter.convert_layout_to_regions(layout, manifest)
    stats = adapter.build_stats(regions, manifest,
                                extract_dir / "layout.json",
                                page_size=(368.0, 276.0))
    assert stats["editable_text_region_count"] >= 3
    assert stats["image_asset_region_count"] >= 1
    assert stats["list_parent_count"] >= 1
    assert stats["list_child_count"] >= 1
    assert stats["image_container_count"] >= 1
    assert stats["image_content_count"] >= 1
    assert stats["caption_count"] >= 1
    assert stats["missing_bbox_count"] == 0
    assert stats["invalid_bbox_count"] == 0
    # warning_type_counts must exist
    assert "warning_type_counts" in stats


# ---------------------------------------------------------------------------
# Real fixture tests
# ---------------------------------------------------------------------------

REAL_MANIFEST = Path(__file__).resolve().parent.parent / "outputs/mineru/12/manifest.json"


@pytest.mark.skipif(not REAL_MANIFEST.exists(), reason="Phase 0 output not yet generated")
class TestWithRealOutput:
    def _regions(self):
        cfg = MinerUJsonAdapterConfig(
            manifest_path=REAL_MANIFEST,
            output_path=Path("outputs/debug/01_raw_regions.json"),
            debug_dir=Path("outputs/debug"),
            draw_bboxes=False,
        )
        adapter = MinerUJsonAdapter(cfg)
        manifest = adapter.load_manifest()
        layout = adapter.load_layout_json(adapter.resolve_layout_json_path(manifest))
        return adapter.convert_layout_to_regions(layout, manifest)

    def test_gpu_lut_mapping(self):
        texts = [r.get("text") or "" for r in self._regions()]
        assert any("GPU LUT Mapping" in t for t in texts)

    def test_four_key_improvements(self):
        texts = [r.get("text") or "" for r in self._regions()]
        assert any("Four key improvements" in t for t in texts)

    def test_impr_labels(self):
        texts = [r.get("text") or "" for r in self._regions()]
        for impr in ("Impr. 1", "Impr. 2", "Impr. 3", "Impr. 4"):
            assert any(impr in t for t in texts)

    def test_image_container_no_asset(self):
        for c in [r for r in self._regions() if r["metadata"].get("render_role") == "container"]:
            assert c["asset"] is None

    def test_image_body_has_asset(self):
        for ib in [r for r in self._regions() if r["source_type"] == "image_body"]:
            assert ib["asset"] is not None
            assert ib["asset"]["exists"] is True

    def test_list_children_not_render_candidates(self):
        for lc in [r for r in self._regions() if r["metadata"].get("render_role") == "text_child"]:
            assert lc["metadata"]["render_candidate"] is False

    def test_final_stats_counts(self):
        cfg = MinerUJsonAdapterConfig(
            manifest_path=REAL_MANIFEST,
            output_path=Path("outputs/debug/01_raw_regions.json"),
            debug_dir=Path("outputs/debug"),
            draw_bboxes=False,
        )
        adapter = MinerUJsonAdapter(cfg)
        adapter.run()
        wc = adapter._warning_type_counts()
        assert wc.get("missing_bbox", 0) == 0
        assert wc.get("invalid_bbox", 0) == 0
        assert wc.get("asset_not_found", 0) == 0


# ---------------------------------------------------------------------------
# P0-1: table_body → table mapping
# ---------------------------------------------------------------------------

def test_table_body_mapped_to_table(tmp_workdir: Path):
    """table_body is mapped to region_type='table' with image_asset policy."""
    from photo2slide.adapters.mineru_json_adapter import MINERU_TYPE_TO_REGION_TYPE, MinerUJsonAdapter, MinerUJsonAdapterConfig

    assert MINERU_TYPE_TO_REGION_TYPE.get("table_body") == "table", \
        "table_body must map to 'table' in MINERU_TYPE_TO_REGION_TYPE"

    # Build a minimal pipeline to exercise table_body conversion
    mdir = Path("outputs/mineru/test_tb")
    extract_dir = mdir / "extracted"
    (extract_dir / "images").mkdir(parents=True)
    # Create a small fake asset image
    from PIL import Image
    img_path = extract_dir / "images" / "table_snap.jpg"
    Image.new("RGB", (100, 50), color=(200, 200, 200)).save(img_path)

    layout = {
        "pdf_info": [{"page_idx": 0, "page_size": [368, 276],
                       "preproc_blocks": [
                           {"type": "table_body", "bbox": [10, 20, 200, 80],
                            "html": "<table><tr><td>cell</td></tr></table>",
                            "lines": [{"bbox": [10, 20, 200, 80], "spans": [
                                {"bbox": [10, 20, 200, 80], "type": "image",
                                 "image_path": "table_snap.jpg",
                                 "content": "<table>...</table>"}
                            ]}], "index": 0},
                       ]}],
        "_backend": "hybrid",
    }
    (extract_dir / "layout.json").write_text(json.dumps(layout))

    manifest = {
        "ok": True, "run_id": "test_tb",
        "input": {"path": "input/test.jpg", "file_name": "test.jpg"},
        "outputs": {
            "root_dir": str(mdir), "extract_dir": "extracted",
            "middle_json": "extracted/layout.json",
            "json_files": ["extracted/layout.json"],
            "asset_files": ["extracted/images/table_snap.jpg"],
        },
    }
    manifest_path = mdir / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest))
    (mdir / "input").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (100, 100)).save(mdir / "input" / "test.jpg")

    cfg = MinerUJsonAdapterConfig(
        manifest_path=manifest_path,
        output_path=Path("out.json"),
        debug_dir=Path("debug"),
        draw_bboxes=False,
    )
    adapter = MinerUJsonAdapter(cfg)
    result = adapter.run()

    regions = json.loads(open("out.json").read())
    table = [r for r in regions if r["source_type"] == "table_body"]
    assert len(table) >= 1, f"Expected table_body region, got {len(table)}"

    tb = table[0]
    assert tb["region_type"] == "table", f"Expected region_type='table', got {tb['region_type']}"
    assert tb["metadata"]["render_candidate"] is True, "table_body must be render_candidate"
    assert tb["metadata"]["policy_hint"] == "image_asset"
    assert tb["asset"] is not None
    assert tb["asset"]["exists"] is True
    assert tb["metadata"]["has_table_html"] is True
    assert tb["metadata"]["has_asset_image"] is True
    assert tb["metadata"]["asset_source"] == "mineru_table_body_image"

    # Stats should reflect table_body
    stats = json.loads(open("debug/01_adapter_stats.json").read())
    assert stats["table_body_count"] >= 1
    assert stats["table_body_kept_count"] >= 1
    assert stats["table_body_dropped_count"] == 0

