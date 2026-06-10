"""Phase 5A VLM batch runner — end-to-end visual enhancement pipeline.

For each run_id, executes: prepare → propose → merge → render → collect.

Usage::

    python -m photo2slide.cli.run_phase5a_vlm_batch \\
        --input-dir Raw_photos --output-root outputs_batch_v2 \\
        --run-ids 3,12,13 --backend vlm --provider kimi --model kimi-k2.5 \\
        --temperature 0.0 --render-back true --verbose
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
import time as _time
from pathlib import Path

try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)
except ImportError:
    pass

logger = logging.getLogger(__name__)


def _bool_arg(value: str) -> bool:
    return value.strip().lower() in ("true", "1", "yes", "y", "on")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Phase 5A VLM batch: visual primitives → merge → render")
    p.add_argument("--input-dir", required=True, type=str)
    p.add_argument("--output-root", default="outputs_batch_v2", type=str)
    p.add_argument("--run-ids", default=None, type=str, help="Comma-separated e.g. '3,12,13'")
    p.add_argument("--backend", default="mock", choices=["mock", "vlm"])
    p.add_argument("--provider", default=None, type=str)
    p.add_argument("--model", default=None, type=str)
    p.add_argument("--temperature", default=0.0, type=float)
    p.add_argument("--render-back", default="false", type=str)
    p.add_argument("--continue-on-error", default="true", type=str)
    p.add_argument("--clean-phase5a-artifacts", action="store_true",
                   help="Remove stale Phase 5A artifacts before each run")
    p.add_argument("--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stderr)
    for noisy in ("PIL", "PIL.Image", "urllib3", "requests"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    out_root = Path(args.output_root).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    continue_on_error = _bool_arg(args.continue_on_error)
    render_back = _bool_arg(args.render_back)

    # Resolve run_ids
    if args.run_ids:
        run_ids = [r.strip() for r in args.run_ids.split(",")]
    else:
        run_ids = sorted(d.name for d in out_root.iterdir()
                         if d.is_dir() and (d / "debug").is_dir())

    logger.info("[vlm-batch] run_ids: %s", run_ids)
    t0 = _time.perf_counter()
    results: list[dict] = []

    for rid in run_ids:
        debug_dir = out_root / rid / "debug"
        debug_phase5 = out_root / rid / "debug_phase5a_vlm"
        debug_phase5.mkdir(parents=True, exist_ok=True)

        row = {"run_id": rid, "ok": False, "render_back_status": "not_requested",
               "system_error": False}
        pt0 = _time.perf_counter()

        # Fix 8: clean stale Phase 5A artifacts before re-run
        if args.clean_phase5a_artifacts:
            _clean_artifacts(debug_dir, out_root, rid)

        try:
            _run_step("prepare_vlm_input", rid, out_root, debug_dir, args)
            _run_step("propose_vlm", rid, out_root, debug_dir, args)
            _run_step("merge_shapes", rid, out_root, debug_dir, args)
            _run_step("render_pptx", rid, out_root, debug_phase5, args)
            row = _collect_row(rid, out_root, debug_dir, debug_phase5, render_back)

            # Fix 5: row.ok requires api_call_ok + parse_ok + render_ok
            api_ok = row.get("api_call_ok")
            parse_ok = row.get("parse_ok")
            render_ok = row.get("render_ok")
            system_err = row.get("system_error", False)

            row["ok"] = (
                (api_ok is True or api_ok is None)  # None = mock/skipped
                and (parse_ok is True or parse_ok is None)
                and not system_err
                and render_ok is True
            )
        except Exception as exc:
            row["error_message"] = str(exc); row["ok"] = False
            if not continue_on_error:
                results.append(row); break

        row["duration_ms"] = round((_time.perf_counter() - pt0) * 1000, 2)
        results.append(row)
        logger.info("[vlm-batch] %s: %s (%.0fms)", rid, "OK" if row["ok"] else "FAIL", row["duration_ms"])

    batch_report = {
        "ok": all(r["ok"] for r in results),
        "backend": args.backend,
        "run_ids": run_ids,
        "total_count": len(run_ids),
        "success_count": sum(1 for r in results if r["ok"]),
        "fail_count": sum(1 for r in results if not r["ok"]),
        "duration_ms": round((_time.perf_counter() - t0) * 1000, 2),
        "results": results,
        "runs": results,
    }
    with open(out_root / "phase5a_vlm_batch_report.json", "w", encoding="utf-8") as f:
        json.dump(batch_report, f, indent=2, ensure_ascii=False, default=str)

    if results:
        csv_keys = list(results[0].keys())
        with open(out_root / "phase5a_vlm_batch_summary.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=csv_keys, extrasaction="ignore")
            w.writeheader()
            w.writerows(results)

    summary = {"ok": batch_report["ok"], "success": batch_report["success_count"],
               "fail": batch_report["fail_count"]}
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if batch_report["ok"] else 1


def _clean_artifacts(debug_dir: Path, out_root: Path, rid: str) -> None:
    """Remove stale Phase 5A artifacts for *rid*."""
    import shutil
    patterns = [
        "08_vlm_input_slide.png", "08_vlm_input_slide_with_boxes.png",
        "08_vlm_input_report.json", "08_visual_primitives_vlm_response.json",
        "08_visual_primitives_vlm_raw_text.txt", "08_visual_primitives_vlm_raw.json",
        "08_visual_primitives.json", "08_visual_primitives_vlm_overlay.png",
        "08_vlm_visual_proposal_report.json", "08_visual_enriched_slide_ir.json",
        "08_visual_enrichment_report.json",
    ]
    for pat in patterns:
        p = debug_dir / pat
        if p.exists():
            p.unlink()
    render_dir = out_root / rid / "debug_phase5a_vlm"
    if render_dir.exists():
        shutil.rmtree(render_dir, ignore_errors=True)
    pptx = out_root / rid / f"{rid}_phase5a_vlm.pptx"
    if pptx.exists():
        pptx.unlink()


def _run_step(step: str, rid: str, out_root: Path, debug_dir: Path, args) -> None:
    import subprocess as _sp
    base = [sys.executable, "-m"]

    if step == "prepare_vlm_input":
        cmd = base + ["photo2slide.cli.prepare_vlm_visual_input",
            "--input-image", str(Path(args.input_dir) / f"{rid}.jpeg"),
            "--slide-ir", str(debug_dir / "05_slide_ir.json"),
            "--crop-info", str(debug_dir / "03_crop_info.json"),
            "--output", str(debug_dir / "08_vlm_input_slide.png"),
            "--overlay-output", str(debug_dir / "08_vlm_input_slide_with_boxes.png"),
            "--report", str(debug_dir / "08_vlm_input_report.json"),
        ]
    elif step == "propose_vlm":
        cmd = base + ["photo2slide.cli.propose_visual_primitives_vlm",
            "--input-image", str(debug_dir / "08_vlm_input_slide.png"),
            "--slide-ir", str(debug_dir / "05_slide_ir.json"),
            "--output", str(debug_dir / "08_visual_primitives.json"),
            "--raw-output", str(debug_dir / "08_visual_primitives_vlm_raw.json"),
            "--raw-text-output", str(debug_dir / "08_visual_primitives_vlm_raw_text.txt"),
            "--response-output", str(debug_dir / "08_visual_primitives_vlm_response.json"),
            "--overlay", str(debug_dir / "08_visual_primitives_vlm_overlay.png"),
            "--report", str(debug_dir / "08_vlm_visual_proposal_report.json"),
            "--backend", args.backend, "--run-id", rid,
            "--temperature", str(args.temperature),
        ]
        if args.provider: cmd += ["--provider", args.provider]
        if args.model: cmd += ["--model", args.model]

    elif step == "merge_shapes":
        cmd = base + ["photo2slide.cli.apply_visual_primitives",
            "--slide-ir", str(debug_dir / "05_slide_ir.json"),
            "--visual-primitives", str(debug_dir / "08_visual_primitives.json"),
            "--output", str(debug_dir / "08_visual_enriched_slide_ir.json"),
            "--report", str(debug_dir / "08_visual_enrichment_report.json"),
        ]
    elif step == "render_pptx":
        enriched_si = out_root / rid / "debug" / "08_visual_enriched_slide_ir.json"
        cmd = base + ["photo2slide.cli.render_pptx",
            "--slide-ir", str(enriched_si),
            "--output", str(out_root / rid / f"{rid}_phase5a_vlm.pptx"),
            "--debug-dir", str(out_root / rid / "debug_phase5a_vlm"),
            "--render-back", str(args.render_back),
        ]
    else:
        return

    if args.verbose:
        cmd.append("--verbose")

    result = _sp.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise RuntimeError(f"{step} failed (rc={result.returncode}): {result.stderr[-500:]}")


def _collect_row(rid: str, out_root: Path, debug_dir: Path,
                 debug_phase5: Path, render_back: bool) -> dict:
    row: dict = {"run_id": rid, "render_back_status": "skipped" if not render_back else "not_requested"}
    paths = {
        "response_json": debug_dir / "08_visual_primitives_vlm_response.json",
        "raw_text": debug_dir / "08_visual_primitives_vlm_raw_text.txt",
        "raw_json": debug_dir / "08_visual_primitives_vlm_raw.json",
        "visual_ir": debug_dir / "08_visual_primitives.json",
        "overlay": debug_dir / "08_visual_primitives_vlm_overlay.png",
        "render_report": debug_phase5 / "06_render_report.json",
    }
    for k, p in paths.items():
        row[f"{k}_exists"] = p.exists()

    # Proposal data
    rpt_path = debug_dir / "08_vlm_visual_proposal_report.json"
    if rpt_path.exists():
        rpt = json.loads(rpt_path.read_text(encoding="utf-8"))
        for k in ("api_call_ok", "parse_ok", "validator_ok",
                  "raw_primitive_count", "kept_primitive_count", "dropped_primitive_count",
                  "unsupported_primitive_count", "bbox_out_of_bounds_count",
                  "low_confidence_drop_count", "asset_overlap_drop_count",
                  "gate_drop_count", "validator_drop_count",
                  "z_order_adjust_count", "fill_removed_count",
                  "vlm_duration_ms", "vlm_error", "vlm_error_type", "parse_error",
                  "system_error"):
            row[k] = rpt.get(k)

    # Render data
    if paths["render_report"].exists():
        rr = json.loads(paths["render_report"].read_text(encoding="utf-8"))
        for k in ("shape_element_count", "rendered_shape_count", "failed_shape_count",
                  "missing_asset_count", "failed_element_count"):
            row[k] = rr.get(k)
        row["render_ok"] = rr.get("ok", False)
        rb_result = rr.get("render_back", {})
        if render_back:
            if rb_result.get("ok"):
                row["render_back_status"] = "ok"
                row["render_back_ok"] = True
            else:
                row["render_back_status"] = "failed"
                row["render_back_ok"] = False
        else:
            row["render_back_status"] = "skipped"
            row["render_back_ok"] = None
        row["output_pptx"] = rr.get("output_pptx", "")

    return row


if __name__ == "__main__":
    sys.exit(main())
