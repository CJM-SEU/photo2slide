"""Integration tests for Phase 4 run_pipeline and run_batch CLIs."""

import json
import os
from pathlib import Path
from unittest import mock

import pytest

from photo2slide.cli.run_pipeline import main as run_pipeline
from photo2slide.cli.run_batch import main as run_batch
from photo2slide.utils.artifact_index import build_artifact_index
from photo2slide.utils.subprocess_runner import run_command


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


# ---------------------------------------------------------------------------
# Minimal fixture builder — no real API calls
# ---------------------------------------------------------------------------

def _build_hermetic_fixture(base: Path, run_id: str = "12") -> Path:
    """Create a complete Phase-0 fixture in *base* so run_pipeline can
    proceed through all 4 phases without calling the real MinerU API."""
    mdir = base / "outputs" / "mineru" / run_id
    (mdir / "input").mkdir(parents=True)
    (mdir / "extracted" / "images").mkdir(parents=True)

    # Small placeholder image
    from PIL import Image
    img = Image.new("RGB", (100, 100), color="white")
    img.save(mdir / "input" / f"{run_id}.jpeg")

    # Minimal layout.json with one block so Phase 1/2/3 produce outputs
    layout = {
        "pdf_info": [{
            "page_idx": 0, "page_size": [368, 276],
            "preproc_blocks": [
                {"bbox": [23, 79, 106, 90], "type": "title", "angle": 0,
                 "lines": [{"bbox": [23, 79, 106, 90], "spans": [
                     {"bbox": [23, 79, 106, 90], "type": "text", "content": "Hello World"}
                 ]}], "index": 0, "level": 1},
                {"bbox": [39, 118, 142, 128], "type": "text", "angle": 0,
                 "lines": [{"bbox": [39, 118, 142, 128], "spans": [
                     {"bbox": [39, 118, 142, 128], "type": "text", "content": "Sample text"}
                 ]}], "index": 1},
            ],
            "discarded_blocks": [], "para_blocks": [],
        }],
        "_backend": "hybrid",
    }
    (mdir / "extracted" / "layout.json").write_text(json.dumps(layout))

    manifest = {
        "ok": True, "run_id": run_id,
        "input": {"path": f"input/{run_id}.jpeg", "file_name": f"{run_id}.jpeg",
                   "sha256": "abc123", "size_bytes": 100, "suffix": ".jpeg"},
        "outputs": {
            "root_dir": str(mdir), "extract_dir": "extracted",
            "middle_json": "extracted/layout.json",
            "json_files": ["extracted/layout.json"],
            "asset_files": [], "markdown_files": [],
        },
    }
    (mdir / "manifest.json").write_text(json.dumps(manifest))

    # Raw_photos symlink / copy
    raw_dir = base / "Raw_photos"
    raw_dir.mkdir(parents=True, exist_ok=True)
    img.save(raw_dir / f"{run_id}.jpeg")

    # Create debug dir for Phase 1 output
    (base / "outputs" / "debug").mkdir(parents=True, exist_ok=True)

    return mdir


# ---------------------------------------------------------------------------
# run_pipeline
# ---------------------------------------------------------------------------


def test_run_pipeline_stop_at_slide_ir(tmp_workdir: Path):
    """Stop at slide_ir skips Phase 3 and eval."""
    _build_hermetic_fixture(Path("."), "test_pipe")

    exit_code = run_pipeline([
        "--input", "Raw_photos/test_pipe.jpeg",
        "--run-id", "test_pipe", "--output-root", "outputs",
        "--skip-mineru-existing", "true", "--stop-at", "slide_ir",
        "--render-back", "false",
    ])
    report_path = Path("outputs/debug/07_pipeline_report.json")
    if report_path.exists():
        rpt = json.loads(report_path.read_text())
        phases = rpt.get("phases", {})
        assert phases.get("phase3", {}).get("status") in ("skipped", None)
        assert phases.get("phase4_eval", {}).get("status") in ("skipped", None)


def test_run_pipeline_uses_existing_outputs(tmp_workdir: Path):
    """Hermetic: with --skip-mineru-existing and fixture, pipeline reaches eval
    WITHOUT calling the real MinerU API."""
    _build_hermetic_fixture(Path("."), "12")

    # Monkeypatch: if the MinerU API is accidentally invoked, fail the test
    import photo2slide.adapters.mineru_api_adapter as mua
    original_post = mua.requests.post
    original_put = mua.requests.put

    def _fail_post(*args, **kwargs):
        raise AssertionError("MinerU API (POST) must not be called in this test")

    def _fail_put(*args, **kwargs):
        raise AssertionError("MinerU API (PUT) must not be called in this test")

    with mock.patch("requests.post", side_effect=_fail_post), \
         mock.patch("requests.put", side_effect=_fail_put):
        exit_code = run_pipeline([
            "--input", "Raw_photos/12.jpeg",
            "--run-id", "12", "--output-root", "outputs",
            "--skip-mineru-existing", "true", "--stop-at", "eval",
            "--render-back", "false",
        ])

    report_path = Path("outputs/debug/07_pipeline_report.json")
    assert report_path.exists(), "Pipeline report not created"
    rpt = json.loads(report_path.read_text())
    phases = rpt.get("phases", {})

    # Phase 0: skipped_existing
    p0 = phases.get("phase0", {})
    assert p0.get("ok") is True
    assert p0.get("status") == "skipped_existing"

    # Phase 1: ran
    p1 = phases.get("phase1", {})
    assert p1.get("ok") is True
    assert p1.get("total_regions") >= 1

    # Phase 2: ran
    p2 = phases.get("phase2", {})
    assert p2.get("ok") is True

    # Phase 3: ran
    p3 = phases.get("phase3", {})
    assert p3.get("ok") is True

    # Phase 4 eval: ran
    p4 = phases.get("phase4_eval", {})
    assert p4.get("ok") is True

    # Pipeline overall
    assert rpt["ok"] is True
    assert rpt["summary"]["first_failed_phase"] is None


def test_skip_existing_manifest_is_success(tmp_workdir: Path):
    """skipped_existing means ok=true, not a failure."""
    _build_hermetic_fixture(Path("."), "skip_test")

    with mock.patch("requests.post", side_effect=AssertionError("API must not be called")), \
         mock.patch("requests.put", side_effect=AssertionError("API must not be called")):
        exit_code = run_pipeline([
            "--input", "Raw_photos/skip_test.jpeg",
            "--run-id", "skip_test", "--output-root", "outputs",
            "--skip-mineru-existing", "true", "--stop-at", "pptx",
            "--render-back", "false",
        ])

    rpt = json.loads(open("outputs/debug/07_pipeline_report.json").read())
    p0 = rpt["phases"]["phase0"]
    assert p0["ok"] is True
    assert p0["status"] == "skipped_existing"
    assert rpt["ok"] is True
    assert rpt["summary"]["first_failed_phase"] is None


# ---------------------------------------------------------------------------
# artifact_index
# ---------------------------------------------------------------------------


def test_artifact_index_builds(tmp_path: Path):
    mdir = tmp_path / "mineru/12"
    mdir.mkdir(parents=True)
    (mdir / "manifest.json").write_text('{"ok":true}')
    debug = tmp_path / "debug"
    debug.mkdir(parents=True)
    (debug / "01_raw_regions.json").write_text("[]")

    artifacts = build_artifact_index("12", tmp_path, debug)
    names = {a["name"] for a in artifacts}
    for key in ("manifest", "raw_regions", "slide_ir", "pptx", "render_report",
                "pipeline_report", "eval_report", "side_by_side", "visual_diff"):
        assert key in names, f"Missing {key}"
    manifest = [a for a in artifacts if a["name"] == "manifest"][0]
    assert manifest["exists"] is True
    assert manifest["size_bytes"] is not None


# ---------------------------------------------------------------------------
# subprocess_runner
# ---------------------------------------------------------------------------


def test_subprocess_runner_echo(tmp_path: Path):
    result = run_command(["echo", "hello"])
    assert result.ok is True
    assert "hello" in result.stdout


def test_subprocess_runner_failure():
    result = run_command(["python", "-c", "exit(1)"])
    assert result.ok is False


# ---------------------------------------------------------------------------
# run_batch
# ---------------------------------------------------------------------------


def test_run_batch_summary(tmp_workdir: Path):
    input_dir = Path("batch_inputs")
    input_dir.mkdir(parents=True)
    from PIL import Image
    Image.new("RGB", (100, 100)).save(input_dir / "test.jpg")

    mdir = Path("outputs_batch/test")
    (mdir / "mineru/test").mkdir(parents=True)
    (mdir / "mineru/test/manifest.json").write_text(
        '{"ok":true,"run_id":"test","mineru":{"state":"done"},"input":{"path":"input/test.jpg","file_name":"test.jpg","sha256":"a","size_bytes":100,"suffix":".jpg"},"outputs":{"root_dir":"' + str(mdir / "mineru/test") + '","extract_dir":"extracted","middle_json":"extracted/layout.json","json_files":["extracted/layout.json"],"asset_files":[],"markdown_files":[]}}')
    (mdir / "mineru/test/extracted").mkdir(parents=True)
    (mdir / "mineru/test/extracted/layout.json").write_text(
        '{"pdf_info":[{"preproc_blocks":[{"bbox":[1,2,10,20],"type":"text","lines":[{"spans":[{"type":"text","content":"hello"}]}],"index":0}],"page_idx":0,"page_size":[100,100]}],"_backend":"hybrid"}')
    (mdir / "mineru/test/input").mkdir(parents=True)
    Image.new("RGB", (100, 100)).save(mdir / "mineru/test/input/test.jpg")

    exit_code = run_batch([
        "--input-dir", str(input_dir), "--output-root", "outputs_batch",
        "--max-files", "1", "--skip-mineru-existing", "true", "--render-back", "false",
    ])
    assert exit_code in (0, 1)
    br = Path("outputs_batch/batch_report.json")
    if br.exists():
        rpt = json.loads(br.read_text())
        assert "valid_input_count" in rpt
        assert "results" in rpt
        assert "runs" in rpt  # P2: alias


def test_batch_filters_macos_metadata_files(tmp_workdir: Path):
    input_dir = Path("batch_filter_test")
    input_dir.mkdir(parents=True)
    from PIL import Image
    Image.new("RGB", (100, 100)).save(input_dir / "12.jpeg")
    (input_dir / "._12.jpeg").write_text("metadata")
    (input_dir / ".DS_Store").write_text("ds_store")
    (input_dir / ".hidden.jpeg").write_text("hidden")

    from photo2slide.cli.run_batch import is_valid_input_file
    valid, reason = is_valid_input_file(input_dir / "12.jpeg")
    assert valid is True and reason is None
    for bad_name, expected in [("._12.jpeg", "macos_appledouble_metadata"),
                                (".DS_Store", "macos_ds_store"),
                                (".hidden.jpeg", "hidden_file")]:
        v, r = is_valid_input_file(input_dir / bad_name)
        assert v is False


def test_batch_output_isolation(tmp_workdir: Path):
    input_dir = Path("batch_iso_inputs")
    input_dir.mkdir(parents=True)
    from PIL import Image
    for rid in ("a", "b"):
        Image.new("RGB", (100, 100)).save(input_dir / f"{rid}.jpeg")
        mdir = Path("outputs_batch") / rid
        (mdir / "mineru" / rid).mkdir(parents=True)
        (mdir / "mineru" / rid / "manifest.json").write_text(
            '{"ok":true,"run_id":"' + rid + '","mineru":{"state":"done"},"input":{"path":"input/' + rid + '.jpeg","file_name":"' + rid + '.jpeg","sha256":"a","size_bytes":100,"suffix":".jpeg"},"outputs":{"root_dir":"' + str(mdir / "mineru" / rid) + '","extract_dir":"extracted","middle_json":"extracted/layout.json","json_files":["extracted/layout.json"],"asset_files":[],"markdown_files":[]}}')
        (mdir / "mineru" / rid / "extracted").mkdir(parents=True)
        (mdir / "mineru" / rid / "extracted/layout.json").write_text(
            '{"pdf_info":[{"preproc_blocks":[{"bbox":[1,2,10,20],"type":"text","lines":[{"spans":[{"type":"text","content":"hello"}]}],"index":0}],"page_idx":0,"page_size":[100,100]}],"_backend":"hybrid"}')
        (mdir / "mineru" / rid / "input").mkdir(parents=True)
        Image.new("RGB", (100, 100)).save(mdir / "mineru" / rid / "input" / f"{rid}.jpeg")

    from photo2slide.cli.run_batch import main as run_batch
    run_batch([
        "--input-dir", str(input_dir), "--output-root", "outputs_batch",
        "--max-files", "2", "--skip-mineru-existing", "true", "--render-back", "false",
    ])
    assert Path("outputs_batch/a/debug/07_pipeline_report.json").exists()
    assert Path("outputs_batch/b/debug/07_pipeline_report.json").exists()


# ---------------------------------------------------------------------------
# P1-2: structure_only eval mode
# ---------------------------------------------------------------------------


def test_eval_structure_only_when_render_back_false(tmp_workdir: Path):
    from photo2slide.eval.pipeline_report import build_eval_report
    from pathlib import Path as P
    eval_rpt = build_eval_report(
        original_path=P("/tmp/orig.jpg"), rendered_path=P("/tmp/rendered.png"),
        slide_ir_path=P("/tmp/si.json"), render_report_path=P("/tmp/rr.json"),
        image_metrics=None,
        structure_score={"score": 1.0, "deductions": []},
        visual_score=None, outputs={},
        eval_mode="structure_only", visual_eval_status="skipped",
        warnings=[{"type": "visual_eval_skipped", "reason": "rendered_png_missing"}],
    )
    assert eval_rpt["ok"] is True
    assert eval_rpt["mode"] == "structure_only"
    assert eval_rpt["visual_eval"]["status"] == "skipped"
    assert eval_rpt["visual_score"] is None
    assert eval_rpt["image_metrics"] is None


def test_batch_csv_has_eval_mode_column(tmp_workdir: Path):
    from photo2slide.cli.run_batch import main as run_batch
    input_dir = Path("bce_inputs")
    input_dir.mkdir(parents=True)
    from PIL import Image
    Image.new("RGB", (100, 100)).save(input_dir / "test.jpg")
    rid = "test"; mdir = Path("outputs_batch") / rid
    (mdir / "mineru" / rid).mkdir(parents=True)
    (mdir / "mineru" / rid / "manifest.json").write_text(
        '{"ok":true,"run_id":"test","mineru":{"state":"done"},"input":{"path":"input/test.jpg","file_name":"test.jpg","sha256":"a","size_bytes":100,"suffix":".jpg"},"outputs":{"root_dir":"' + str(mdir / "mineru" / rid) + '","extract_dir":"extracted","middle_json":"extracted/layout.json","json_files":["extracted/layout.json"],"asset_files":[],"markdown_files":[]}}')
    (mdir / "mineru" / rid / "extracted").mkdir(parents=True)
    (mdir / "mineru" / rid / "extracted/layout.json").write_text(
        '{"pdf_info":[{"preproc_blocks":[{"bbox":[1,2,10,20],"type":"text","lines":[{"spans":[{"type":"text","content":"hello"}]}],"index":0}],"page_idx":0,"page_size":[100,100]}],"_backend":"hybrid"}')
    (mdir / "mineru" / rid / "input").mkdir(parents=True)
    Image.new("RGB", (100, 100)).save(mdir / "mineru" / rid / "input" / "test.jpg")

    run_batch([
        "--input-dir", str(input_dir), "--output-root", "outputs_batch",
        "--max-files", "1", "--skip-mineru-existing", "true", "--render-back", "false",
    ])
    csv_path = Path("outputs_batch/batch_summary.csv")
    assert csv_path.exists()
    header = csv_path.read_text().split("\n")[0]
    assert "eval_mode" in header
    assert "visual_eval_status" in header


# ---------------------------------------------------------------------------
# P2: batch_report runs/results alias
# ---------------------------------------------------------------------------


def test_batch_report_has_runs_and_results_alias(tmp_workdir: Path):
    """batch_report.json has both 'results' and 'runs' with identical content."""
    input_dir = Path("br_test")
    input_dir.mkdir(parents=True)
    from PIL import Image
    Image.new("RGB", (100, 100)).save(input_dir / "test.jpg")

    rid = "test"; mdir = Path("outputs_batch") / rid
    (mdir / "mineru" / rid).mkdir(parents=True)
    (mdir / "mineru" / rid / "manifest.json").write_text(
        '{"ok":true,"run_id":"test","mineru":{"state":"done"},"input":{"path":"input/test.jpg","file_name":"test.jpg","sha256":"a","size_bytes":100,"suffix":".jpg"},"outputs":{"root_dir":"' + str(mdir / "mineru" / rid) + '","extract_dir":"extracted","middle_json":"extracted/layout.json","json_files":["extracted/layout.json"],"asset_files":[],"markdown_files":[]}}')
    (mdir / "mineru" / rid / "extracted").mkdir(parents=True)
    (mdir / "mineru" / rid / "extracted/layout.json").write_text(
        '{"pdf_info":[{"preproc_blocks":[{"bbox":[1,2,10,20],"type":"text","lines":[{"spans":[{"type":"text","content":"hello"}]}],"index":0}],"page_idx":0,"page_size":[100,100]}],"_backend":"hybrid"}')
    (mdir / "mineru" / rid / "input").mkdir(parents=True)
    Image.new("RGB", (100, 100)).save(mdir / "mineru" / rid / "input" / "test.jpg")

    from photo2slide.cli.run_batch import main as run_batch
    run_batch([
        "--input-dir", str(input_dir), "--output-root", "outputs_batch",
        "--max-files", "1", "--skip-mineru-existing", "true", "--render-back", "false",
    ])

    br_path = Path("outputs_batch/batch_report.json")
    assert br_path.exists()
    br = json.loads(br_path.read_text())
    assert "results" in br
    assert "runs" in br
    assert br["results"] == br["runs"]
    assert len(br["results"]) == 1


# ---------------------------------------------------------------------------
# P1: phase2_report includes list fallback counts
# ---------------------------------------------------------------------------


def test_phase2_report_includes_list_fallback_counts(tmp_workdir: Path):
    """05_phase2_report.json records list_parent_replaced_count and list_child_rendered_count."""
    from photo2slide.region.filter_regions import filter_regions

    regions = [
        {"id": "r_0007", "region_type": "list", "source_type": "list",
         "bbox_px": [10, 20, 100, 200], "text": "parent",
         "children": ["r_0008", "r_0009"],
         "metadata": {"render_candidate": True, "render_role": "text", "is_child": False},
         "asset": None, "confidence": None},
        {"id": "r_0008", "region_type": "text", "source_type": "text",
         "bbox_px": [10, 20, 80, 40], "text": "child 1",
         "children": [],
         "metadata": {"render_candidate": False, "render_role": "text_child", "is_child": True},
         "asset": None, "confidence": None},
        {"id": "r_0009", "region_type": "text", "source_type": "text",
         "bbox_px": [10, 50, 80, 70], "text": "child 2",
         "children": [],
         "metadata": {"render_candidate": False, "render_role": "text_child", "is_child": True},
         "asset": None, "confidence": None},
    ]

    _, _, report = filter_regions(regions)
    assert report["list_parent_replaced_count"] == 1
    assert report["list_child_rendered_count"] == 2
