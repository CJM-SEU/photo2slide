"""Freeze-stage tests: mock render-back, granular logs, Phase 1 logging, overlay base."""

import json
import os
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

from photo2slide.render.render_to_png import _pdf_to_png
from photo2slide.render.pptx_units import looks_like_list, estimate_font_size_pt
from photo2slide.debug.draw_region_stages import draw_slide_ir_overlay_on_image
from photo2slide.cli.render_pptx import main as render_main
from photo2slide.cli.mineru_to_regions import main as phase1_main
from photo2slide.cli.prepare_slide_ir import main as phase2_main

REAL_SLIDE_IR = Path(__file__).resolve().parent.parent / "outputs/debug/05_slide_ir.json"
REAL_MANIFEST = Path(__file__).resolve().parent.parent / "outputs/mineru/12/manifest.json"
REAL_REGIONS = Path(__file__).resolve().parent.parent / "outputs/debug/01_raw_regions.json"


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


# ---------------------------------------------------------------------------
# P0-1: pdftoppm
# ---------------------------------------------------------------------------

def test_pdftoppm_singlefile_direct_output(tmp_path: Path):
    pdf = tmp_path / "test.pdf"; pdf.write_text("fake pdf")
    out_png = tmp_path / "rendered.png"; out_png.write_text("fake png")
    with mock.patch("subprocess.run", return_value=mock.MagicMock(returncode=0)):
        with mock.patch("shutil.which", return_value="/usr/bin/pdftoppm"):
            assert _pdf_to_png(pdf, out_png) is True


def test_pdftoppm_dash1_output(tmp_path: Path):
    pdf = tmp_path / "test.pdf"; pdf.write_text("fake pdf")
    out_png = tmp_path / "rendered.png"
    alt = tmp_path / "rendered-1.png"

    def _fake(*a, **kw):
        alt.write_text("fake png")
        return mock.MagicMock(returncode=0)

    with mock.patch("subprocess.run", side_effect=_fake):
        with mock.patch("shutil.which", return_value="/usr/bin/pdftoppm"):
            assert _pdf_to_png(pdf, out_png) is True
            assert out_png.exists()


# ---------------------------------------------------------------------------
# P0-2: overlay base
# ---------------------------------------------------------------------------

def test_draw_render_overlay_uses_rendered_png_base(tmp_path: Path):
    bg = tmp_path / "rendered.png"
    Image.new("RGB", (1280, 720), color="red").save(bg)
    si = {
        "slide": {"width": 13.333333, "height": 7.5},
        "elements": [{"id": "el_1", "source_region_id": "r_1", "kind": "text", "text": "H",
                       "bbox": {"x": 1, "y": 1, "w": 2, "h": 0.5},
                       "policy": "editable_text", "style": {}, "metadata": {}}],
    }
    si_path = tmp_path / "si.json"; si_path.write_text(json.dumps(si))
    out = tmp_path / "overlay.png"
    result = draw_slide_ir_overlay_on_image(si_path, bg, out)
    assert result.exists() and result.stat().st_size > 0


def test_draw_render_overlay_fallback_blank_canvas(tmp_path: Path):
    bg = tmp_path / "missing.png"
    si = {
        "slide": {"width": 13.333333, "height": 7.5},
        "elements": [{"id": "el_1", "source_region_id": "r_1", "kind": "text", "text": "X",
                       "bbox": {"x": 1, "y": 1, "w": 1, "h": 0.3},
                       "policy": "editable_text", "style": {}, "metadata": {}}],
    }
    si_path = tmp_path / "si.json"; si_path.write_text(json.dumps(si))
    out = tmp_path / "overlay.png"
    result = draw_slide_ir_overlay_on_image(si_path, bg, out)
    assert result.exists() and result.stat().st_size > 0


# ---------------------------------------------------------------------------
# P1-1: list bullets
# ---------------------------------------------------------------------------

def test_looks_like_list_bullet_variants():
    for prefix in ("•", "-", "–", "—", "*", "·", "●", "○", "■"):
        assert looks_like_list(f"{prefix} item") is True
    assert looks_like_list("normal sentence") is False
    assert looks_like_list("GPU LUT Mapping") is False
    assert looks_like_list("■ Data race\n- Second item") is True


def test_estimate_font_size_list_bullet_detection():
    from photo2slide.render.pptx_units import LIST_MAX_PT
    el = {"id": "el_x", "kind": "text", "text": "• Four key improvements",
          "bbox": {"x": 1, "y": 1, "w": 4, "h": 0.4},
          "metadata": {"source_type": "text", "region_type": "text"}, "style": {}}
    size, dbg = estimate_font_size_pt(el)
    assert dbg["is_list"] is True
    assert size <= LIST_MAX_PT


# ---------------------------------------------------------------------------
# P1-2: source_image_size null
# ---------------------------------------------------------------------------

def test_source_image_size_unknown_null():
    from photo2slide.cli.prepare_slide_ir import _resolve_source_image_size
    assert _resolve_source_image_size({"input": {"path": "nope.jpeg"}}, Path("/tmp"), None) is None


# ---------------------------------------------------------------------------
# P0 fix: mock render-back failure (not environment-dependent)
# ---------------------------------------------------------------------------

def _make_minimal_si(tmp_path: Path) -> Path:
    si = {
        "slide": {"width": 13.333333, "height": 7.5, "unit": "inch",
                   "aspect_ratio": "16:9", "coord_system": "slide_inch"},
        "elements": [{"id": "el_1", "source_region_id": "r_1", "kind": "text", "text": "Hello",
                       "bbox": {"x": 1, "y": 1, "w": 2, "h": 0.5},
                       "policy": "editable_text", "style": {}, "metadata": {}}],
        "background": {"type": "solid", "color": "#FFFFFF"},
    }
    p = tmp_path / "test_si.json"
    p.write_text(json.dumps(si))
    return p


def test_render_back_failure_non_required(tmp_path: Path):
    """With mock render-back failure and render_back_required=false, PPTX is ok."""
    si_path = _make_minimal_si(tmp_path)
    out_pptx = tmp_path / "test.pptx"
    debug = tmp_path / "debug"; debug.mkdir(parents=True, exist_ok=True)

    def fake_rb(*a, **kw):
        return {"ok": False, "png_path": str(debug/"rendered.png"),
                "error": "mock failure", "tool": "mock"}

    with mock.patch("photo2slide.render.render_to_png.render_pptx_to_png", side_effect=fake_rb):
        exit_code = render_main([
            "--slide-ir", str(si_path), "--output", str(out_pptx),
            "--debug-dir", str(debug), "--render-back", "true",
        ])
    assert exit_code == 0
    assert out_pptx.exists()
    report = json.loads((debug / "06_render_report.json").read_text())
    assert report["ok"] is True
    assert report.get("render_back", {}).get("ok") is False


def test_render_back_failure_required(tmp_path: Path):
    """With mock render-back failure and render_back_required=true, report.ok=false."""
    si_path = _make_minimal_si(tmp_path)
    out_pptx = tmp_path / "test.pptx"
    debug = tmp_path / "debug"; debug.mkdir(parents=True, exist_ok=True)

    def fake_rb(*a, **kw):
        return {"ok": False, "png_path": str(debug/"rendered.png"),
                "error": "mock failure", "tool": "mock"}

    with mock.patch("photo2slide.render.render_to_png.render_pptx_to_png", side_effect=fake_rb):
        exit_code = render_main([
            "--slide-ir", str(si_path), "--output", str(out_pptx),
            "--debug-dir", str(debug), "--render-back", "true",
            "--render-back-required", "true",
        ])
    assert out_pptx.exists()
    report = json.loads((debug / "06_render_report.json").read_text())
    assert report["ok"] is False
    assert report.get("render_back", {}).get("ok") is False


# ---------------------------------------------------------------------------
# Granular Phase 3 logs
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not REAL_SLIDE_IR.exists(), reason="Phase 2 output not generated")
def test_phase3_log_has_granular_steps(tmp_path: Path):
    """phase3_pipeline.jsonl contains per-step and per-element events."""
    out_pptx = tmp_path / "test.pptx"
    debug = tmp_path / "debug"; debug.mkdir(parents=True, exist_ok=True)

    def fake_rb(*a, **kw):
        p = debug / "rendered.png"; Image.new("RGB", (1280, 720)).save(p)
        return {"ok": True, "png_path": str(p), "tool": "mock"}

    with mock.patch("photo2slide.render.render_to_png.render_pptx_to_png", side_effect=fake_rb):
        render_main(["--slide-ir", str(REAL_SLIDE_IR),
                      "--manifest", str(REAL_MANIFEST),
                      "--output", str(out_pptx), "--debug-dir", str(debug),
                      "--render-back", "true"])

    log_path = debug / "phase3_pipeline.jsonl"
    assert log_path.exists()
    entries = [json.loads(l) for l in log_path.read_text().strip().split("\n") if l.strip()]
    steps = {(e["step"], e["event"]) for e in entries}

    # Key structural steps
    for s in ["load_slide_ir", "load_manifest", "validate_slide_ir",
              "create_presentation", "render_background", "render_elements",
              "save_pptx", "write_render_report"]:
        assert (s, "start") in steps, f"Missing {s}.start"
        assert (s, "end") in steps, f"Missing {s}.end"

    # Per-element events
    text_ends = [e for e in entries if e["step"] == "render_text_element" and e["event"] == "end"]
    img_ends = [e for e in entries if e["step"] == "render_image_element" and e["event"] == "end"]
    assert len(text_ends) == 9, f"Expected 9 text ends, got {len(text_ends)}"
    assert len(img_ends) == 2, f"Expected 2 image ends, got {len(img_ends)}"

    # Element debug info
    te = text_ends[0]
    for k in ("element_id", "font_size_pt", "text_length", "line_count",
              "overflow_risk", "large_font"):
        assert k in te, f"text end missing {k}"

    ie = img_ends[0]
    for k in ("element_id", "asset_exists", "status"):
        assert k in ie, f"image end missing {k}"


@pytest.mark.skipif(not REAL_SLIDE_IR.exists(), reason="Phase 2 output not generated")
def test_phase3_log_no_duplicate_end_events(tmp_path: Path):
    """No step should have consecutive duplicate 'end' events."""
    out_pptx = tmp_path / "test.pptx"
    debug = tmp_path / "debug"; debug.mkdir(parents=True, exist_ok=True)

    def fake_rb(*a, **kw):
        return {"ok": False, "png_path": None, "error": "mock", "tool": "mock"}

    with mock.patch("photo2slide.render.render_to_png.render_pptx_to_png", side_effect=fake_rb):
        render_main(["--slide-ir", str(REAL_SLIDE_IR),
                      "--manifest", str(REAL_MANIFEST),
                      "--output", str(out_pptx), "--debug-dir", str(debug),
                      "--render-back", "true"])

    entries = [json.loads(l) for l in (debug/"phase3_pipeline.jsonl").read_text().strip().split("\n") if l.strip()]
    prev = None
    for e in entries:
        key = (e["step"], e["event"])
        if prev and prev == key and e["event"] == "end":
            pytest.fail(f"Duplicate end: step={e['step']}")
        prev = key


# ---------------------------------------------------------------------------
# Phase 1 log
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not REAL_MANIFEST.exists(), reason="Phase 0 output not generated")
def test_phase1_log_file_created(tmp_path: Path):
    """Phase 1 creates phase1_pipeline.jsonl with expected steps."""
    out = tmp_path / "out.json"
    debug = tmp_path / "debug"; debug.mkdir(parents=True, exist_ok=True)
    debug2 = debug  # phase1 uses debug_dir from CLI

    exit_code = phase1_main([
        "--manifest", str(REAL_MANIFEST),
        "--output", str(out),
        "--debug-dir", str(debug),
        "--draw-bboxes", "false",
    ])
    assert exit_code == 0

    log_path = debug / "phase1_pipeline.jsonl"
    assert log_path.exists()

    entries = [json.loads(l) for l in log_path.read_text().strip().split("\n") if l.strip()]
    assert len(entries) >= 4

    steps = {(e["step"], e["event"]) for e in entries}
    for s in ("load_manifest", "resolve_layout_json", "load_layout_json",
              "convert_regions", "write_regions", "write_stats", "write_warnings"):
        assert (s, "start") in steps or (s, "end") in steps, f"Missing {s}"

    assert ("phase1", "end") in steps


# ---------------------------------------------------------------------------
# Phase 2 log
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not REAL_MANIFEST.exists(), reason="Phase 0 output not generated")
def test_phase2_log_file_created(tmp_path: Path):
    out_dir = tmp_path / "p2out"; out_dir.mkdir(parents=True, exist_ok=True)
    exit_code = phase2_main([
        "--manifest", str(REAL_MANIFEST),
        "--regions", str(REAL_REGIONS),
        "--output-dir", str(out_dir),
    ])
    assert exit_code == 0
    log_path = out_dir / "phase2_pipeline.jsonl"
    assert log_path.exists()
    entries = [json.loads(l) for l in log_path.read_text().strip().split("\n") if l.strip()]
    assert len(entries) >= 3
