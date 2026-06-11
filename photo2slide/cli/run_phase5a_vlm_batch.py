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
    p.add_argument("--temperature", default=None, type=float)
    p.add_argument("--render-back", default="false", type=str)
    p.add_argument("--render-back-required", default="false", type=str,
                   help="Fail run if render-back fails (default: false)")
    p.add_argument("--image-fit-mode", default="contain", type=str,
                   choices=["contain", "stretch"])
    p.add_argument("--continue-on-error", default="true", type=str)
    p.add_argument("--clean-phase5a-artifacts", action="store_true",
                   help="Remove stale Phase 5A artifacts before each run")
    p.add_argument("--phase5-force-panel-border", default="false", type=str,
                   help="Deterministic panel_border fallback when VLM doesn't propose (default: false)")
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
    render_back_required = _bool_arg(args.render_back_required)
    force_panel_border = _bool_arg(args.phase5_force_panel_border)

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
            _run_step("propose_vlm", rid, out_root, debug_dir, args)
            # v8.4: optional deterministic panel_border fallback
            if force_panel_border:
                _apply_force_panel_border(rid, out_root, debug_dir)
            _run_step("merge_shapes", rid, out_root, debug_dir, args)
            _run_step("render_pptx", rid, out_root, debug_phase5, args)
            row = _collect_row(rid, out_root, debug_dir, debug_phase5, render_back, render_back_required, args.input_dir)

            # P0-2: check missing_asset regression vs baseline
            _check_asset_regression(row, out_root, rid)

            # v8.4: no_box_reason diagnostics
            _compute_no_box_reason(row, out_root, rid)

            # Fix 5: row.ok requires api_call_ok + parse_ok + render_ok + no asset regression
            api_ok = row.get("api_call_ok")
            parse_ok = row.get("parse_ok")
            render_ok = row.get("render_ok")
            system_err = row.get("system_error", False)
            missing_asset_regression = row.get("missing_asset_regression", False)
            # P1-1: render_back_required → fail if render_back failed
            rb_failed_required = render_back_required and row.get("render_back_ok") is False

            row["ok"] = (
                (api_ok is True or api_ok is None)
                and (parse_ok is True or parse_ok is None)
                and not system_err
                and render_ok is True
                and not missing_asset_regression
                and not rb_failed_required
            )

            # v8.4: write selected_pptx
            _finalize_selected_pptx(row, out_root, rid)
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
        "08_visual_primitives_vlm_response.json",
        "08_visual_primitives_vlm_raw_text.txt", "08_visual_primitives_vlm_raw.json",
        "08_visual_primitives.json", "08_visual_primitives_vlm_overlay.png",
        "08_vlm_visual_proposal_report.json", "08_enhanced_slide_ir.json",
        "08_apply_visual_primitives_report.json", "08_visual_enriched_slide_ir.json",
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

    if step == "propose_vlm":
        cmd = base + ["photo2slide.cli.propose_visual_primitives_vlm",
            "--input-image", str(Path(args.input_dir) / f"{rid}.jpeg"),
            "--slide-ir", str(debug_dir / "05_slide_ir.json"),
            "--output", str(debug_dir / "08_visual_primitives.json"),
            "--raw-output", str(debug_dir / "08_visual_primitives_vlm_raw.json"),
            "--raw-text-output", str(debug_dir / "08_visual_primitives_vlm_raw_text.txt"),
            "--response-output", str(debug_dir / "08_visual_primitives_vlm_response.json"),
            "--overlay", str(debug_dir / "08_visual_primitives_vlm_overlay.png"),
            "--report", str(debug_dir / "08_vlm_visual_proposal_report.json"),
            "--backend", args.backend, "--run-id", rid,
        ]
        if args.provider: cmd += ["--provider", args.provider]
        if args.model: cmd += ["--model", args.model]
        if args.temperature is not None:
            cmd += ["--temperature", str(args.temperature)]

    elif step == "merge_shapes":
        cmd = base + ["photo2slide.cli.apply_visual_primitives",
            "--slide-ir", str(debug_dir / "05_slide_ir.json"),
            "--visual-primitives", str(debug_dir / "08_visual_primitives.json"),
            "--output", str(debug_dir / "08_enhanced_slide_ir.json"),
            "--report", str(debug_dir / "08_apply_visual_primitives_report.json"),
        ]
    elif step == "render_pptx":
        enriched_si = out_root / rid / "debug" / "08_enhanced_slide_ir.json"
        # P0-1: resolve manifest so image assets survive across environments
        manifest_path = out_root / rid / "mineru" / rid / "manifest.json"
        manifest_arg = []
        if manifest_path.exists():
            manifest_arg = ["--manifest", str(manifest_path)]

        cmd = base + ["photo2slide.cli.render_pptx",
            "--slide-ir", str(enriched_si),
            "--output", str(out_root / rid / f"{rid}_phase5a_vlm.pptx"),
            "--debug-dir", str(out_root / rid / "debug_phase5a_vlm"),
            "--render-back", str(args.render_back),
            "--image-fit-mode", args.image_fit_mode,
        ] + manifest_arg
    else:
        return

    if args.verbose:
        cmd.append("--verbose")

    result = _sp.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise RuntimeError(f"{step} failed (rc={result.returncode}): {result.stderr[-500:]}")


def _collect_row(rid: str, out_root: Path, debug_dir: Path,
                 debug_phase5: Path, render_back: bool,
                 render_back_required: bool = False,
                 input_dir: str = "Raw_photos") -> dict:
    row: dict = {
        "run_id": rid,
        "render_back_status": "skipped" if not render_back else "not_requested",
        "visual_qa_ok": None,
        "render_back_ok": None,
        "render_back_required": render_back_required,
    }
    # Pre-conditions
    row["input_image_exists"] = (Path(input_dir) / f"{rid}.jpeg").exists()
    row["slide_ir_exists"] = (debug_dir / "05_slide_ir.json").exists()

    # P0-1: manifest tracking
    manifest_path = out_root / rid / "mineru" / rid / "manifest.json"
    row["manifest_path"] = str(manifest_path)
    row["manifest_exists"] = manifest_path.exists()
    row["manifest_passed_to_renderer"] = manifest_path.exists()

    paths = {
        "response_json": debug_dir / "08_visual_primitives_vlm_response.json",
        "raw_text": debug_dir / "08_visual_primitives_vlm_raw_text.txt",
        "raw_json": debug_dir / "08_visual_primitives_vlm_raw.json",
        "visual_ir": debug_dir / "08_visual_primitives.json",
        "overlay": debug_dir / "08_visual_primitives_vlm_overlay.png",
        "enhanced_slide_ir": debug_dir / "08_enhanced_slide_ir.json",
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
                  "semantic_redraw_blocked_count", "forbidden_region_drop_count",
                  "background_area_drop_count", "background_opacity_clamped_count",
                  "background_z_order_clamped_count",
                  "gate_drop_count", "validator_drop_count",
                  "z_order_adjust_count", "fill_removed_count",
                  "vlm_duration_ms", "vlm_error", "vlm_error_type", "parse_error",
                  "system_error"):
            row[k] = rpt.get(k)

    # Render data
    if paths["render_report"].exists():
        rr = json.loads(paths["render_report"].read_text(encoding="utf-8"))
        for k in ("shape_element_count", "rendered_shape_count", "failed_shape_count",
                  "missing_asset_count", "failed_element_count",
                  "unsupported_shape_type_count"):
            row[k] = rr.get(k)
        row["render_ok"] = rr.get("ok", False)
        rb_result = rr.get("render_back", {})
        if render_back:
            if rb_result.get("ok"):
                row["render_back_status"] = "ok"
                row["render_back_ok"] = True
                row["visual_qa_ok"] = True
            else:
                row["render_back_status"] = "failed"
                row["render_back_ok"] = False
                row["visual_qa_ok"] = False
        else:
            row["render_back_status"] = "skipped"
            row["render_back_ok"] = None
            row["visual_qa_ok"] = None
        row["output_pptx"] = rr.get("output_pptx", "")

    return row


def _check_asset_regression(row: dict, out_root: Path, rid: str) -> None:
    """P0-2: compare Phase5 missing_asset_count against baseline."""
    row.setdefault("missing_asset_regression", False)
    row.setdefault("baseline_missing_asset_count", None)

    baseline_rpt = out_root / rid / "debug" / "06_render_report.json"
    if baseline_rpt.exists():
        br = json.loads(baseline_rpt.read_text(encoding="utf-8"))
        row["baseline_missing_asset_count"] = br.get("missing_asset_count", 0)

    phase5_missing = row.get("missing_asset_count", 0)
    baseline_missing = row.get("baseline_missing_asset_count")
    if baseline_missing is not None and phase5_missing > baseline_missing:
        row["missing_asset_regression"] = True
        row["error_message"] = (row.get("error_message") or "").strip()
        if row["error_message"]:
            row["error_message"] += "; "
        row["error_message"] += f"missing_asset_regression: baseline={baseline_missing} phase5={phase5_missing}"


# ---------------------------------------------------------------------------
# v8.4: selected_pptx
# ---------------------------------------------------------------------------


def _finalize_selected_pptx(row: dict, out_root: Path, rid: str) -> None:
    """Copy the best PPTX to <run_id>_selected.pptx."""
    import shutil
    phase5_pptx = out_root / rid / f"{rid}_phase5a_vlm.pptx"
    baseline_pptx = out_root / rid / f"{rid}_v1.pptx"
    selected_pptx = out_root / rid / f"{rid}_selected.pptx"

    row["baseline_pptx"] = str(baseline_pptx)
    row["phase5_pptx"] = str(phase5_pptx)
    row["selected_pptx"] = str(selected_pptx)

    if row["ok"] and phase5_pptx.exists():
        shutil.copy2(phase5_pptx, selected_pptx)
        row["selected_source"] = "phase5"
        row["selected_reason"] = "phase5_render_ok"
    elif baseline_pptx.exists():
        shutil.copy2(baseline_pptx, selected_pptx)
        row["selected_source"] = "baseline_fallback"
        row["selected_reason"] = "phase5_failed_or_render_not_ok"
    else:
        row["selected_pptx"] = None
        row["selected_source"] = "none"
        row["selected_reason"] = "no_pptx_available"


# ---------------------------------------------------------------------------
# v8.4: no_box_reason diagnostics
# ---------------------------------------------------------------------------


def _compute_no_box_reason(row: dict, out_root: Path, rid: str) -> None:
    """Determine why there is no panel_border in the final output."""
    debug_dir = out_root / rid / "debug"
    debug_phase5 = out_root / rid / "debug_phase5a_vlm"

    def _load_json(path) -> dict:
        try: return json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception: return {}

    # Raw counts
    panel_border_raw = 0
    raw_json_path = debug_dir / "08_visual_primitives_vlm_raw.json"
    if raw_json_path.exists():
        raw = _load_json(raw_json_path)
        panel_border_raw = sum(1 for p in raw.get("primitives", [])
                               if (p.get("role") or "") in ("panel_border",))

    # Kept counts (after validator)
    panel_border_kept = 0
    visual_ir_path = debug_dir / "08_visual_primitives.json"
    if visual_ir_path.exists():
        vp = _load_json(visual_ir_path)
        panel_border_kept = sum(1 for p in vp.get("primitives", [])
                                if p.get("role") in ("panel_border",))

    # Applied counts (in enhanced SlideIR)
    panel_border_applied = 0
    enhanced_si_path = debug_dir / "08_enhanced_slide_ir.json"
    if enhanced_si_path.exists():
        esi = _load_json(enhanced_si_path)
        panel_border_applied = sum(1 for e in esi.get("elements", [])
                                   if e.get("kind") == "shape" and e.get("metadata", {}).get("role") == "panel_border")

    # Rendered counts
    panel_border_rendered = 0
    render_rpt_path = debug_phase5 / "06_render_report.json"
    if render_rpt_path.exists():
        rr = _load_json(render_rpt_path)
        failed_shapes = rr.get("failed_shape_count", 0)
        rendered_shapes = rr.get("rendered_shape_count", 0)
        if panel_border_applied > 0 and failed_shapes == 0 and rendered_shapes > 0:
            panel_border_rendered = panel_border_applied

    row["panel_border_raw_count"] = panel_border_raw
    row["panel_border_kept_count"] = panel_border_kept
    row["panel_border_applied_count"] = panel_border_applied
    row["panel_border_rendered_count"] = panel_border_rendered

    row["has_panel_border_raw"] = panel_border_raw > 0
    row["has_panel_border_kept"] = panel_border_kept > 0
    row["has_panel_border_applied"] = panel_border_applied > 0
    row["has_panel_border_rendered"] = panel_border_rendered > 0

    # Determine no_box_reason
    if panel_border_rendered > 0:
        row["no_box_reason"] = None
    elif not row.get("render_ok"):
        row["no_box_reason"] = "renderer_failed"
    elif panel_border_applied == 0 and panel_border_kept > 0:
        row["no_box_reason"] = "apply_did_not_create_shape"
    elif panel_border_kept == 0 and panel_border_raw > 0:
        row["no_box_reason"] = "validator_dropped"
    elif panel_border_raw == 0:
        row["no_box_reason"] = "vlm_did_not_propose"
    elif not row.get("api_call_ok"):
        row["no_box_reason"] = "phase5_not_run"
    else:
        row["no_box_reason"] = "unknown"


# ---------------------------------------------------------------------------
# v8.4: deterministic panel_border fallback
# ---------------------------------------------------------------------------


def _apply_force_panel_border(rid: str, out_root: Path, debug_dir: Path) -> None:
    """Deterministic panel_border generation when VLM doesn't propose them."""
    visual_ir_path = debug_dir / "08_visual_primitives.json"
    slide_ir_path = debug_dir / "05_slide_ir.json"

    if not visual_ir_path.exists() or not slide_ir_path.exists():
        logger.warning("[force-border] missing input files, skip")
        return

    vp = json.loads(visual_ir_path.read_text(encoding="utf-8"))
    si = json.loads(slide_ir_path.read_text(encoding="utf-8"))

    # Check if panel_border already exists
    existing = [p for p in vp.get("primitives", []) if p.get("role") in ("panel_border",)]
    if existing:
        logger.info("[force-border] %s: panel_border already present (%d), skip", rid, len(existing))
        return

    # Generate panel_border for each image/table element in SlideIR
    generated = []
    for i, el in enumerate(si.get("elements", [])):
        if el.get("kind") not in ("image",):
            continue
        bbox = el.get("bbox", {})
        if not bbox or float(bbox.get("w", 0)) <= 0:
            continue

        # Expand by 2px equivalent → ~0.02 inch padding
        pad = 0.02
        gid = f"vp_fallback_pb_{i+1:04d}"
        prim = {
            "id": gid,
            "primitive_type": "rect",
            "role": "panel_border",
            "bbox": {
                "x": round(max(0, float(bbox.get("x", 0)) - pad), 4),
                "y": round(max(0, float(bbox.get("y", 0)) - pad), 4),
                "w": round(float(bbox.get("w", 0)) + 2 * pad, 4),
                "h": round(float(bbox.get("h", 0)) + 2 * pad, 4),
            },
            "style": {"fill_color": None, "line_color": "#999999",
                      "line_width": 0.75, "dash": False, "opacity": 1.0},
            "z_order": 80,
            "confidence": 1.0,
            "source": "deterministic_fallback",
            "metadata": {"vlm_id": gid, "reason": "force_panel_border fallback"},
        }
        generated.append(prim)

    if generated:
        vp["primitives"] = list(vp.get("primitives", [])) + generated
        visual_ir_path.write_text(json.dumps(vp, indent=2, ensure_ascii=False))
        logger.info("[force-border] %s: generated %d panel_border primitives", rid, len(generated))

    # Track in a sidecar report
    fallback_report = {
        "force_panel_border": True,
        "fallback_panel_border_generated_count": len(generated),
    }
    (debug_dir / "08_force_panel_border_report.json").write_text(
        json.dumps(fallback_report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
