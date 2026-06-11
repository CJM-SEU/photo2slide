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
                   help="Deterministic panel_border fallback (default: false)")
    p.add_argument("--panel-snap", default="true", type=str,
                   help="Snap VLM bbox to element clusters (default: true)")
    p.add_argument("--panel-padding", default="0.12", type=float,
                   help="Padding around element clusters (default: 0.12 inch)")
    p.add_argument("--panel-alignment-audit", default="true", type=str,
                   help="Run panel alignment audit (default: true)")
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
            # v8.5: panel snap — snap VLM bbox to element clusters
            if _bool_arg(args.panel_snap):
                _run_panel_snap(rid, out_root, debug_dir, float(args.panel_padding))
            # v8.4/v8.5: panel_border fallback using element clusters
            if force_panel_border:
                _apply_force_panel_border(rid, out_root, debug_dir,
                                          float(args.panel_padding))
            _run_step("merge_shapes", rid, out_root, debug_dir, args)
            _run_step("render_pptx", rid, out_root, debug_phase5, args)
            row = _collect_row(rid, out_root, debug_dir, debug_phase5, render_back, render_back_required, args.input_dir)

            # v8.6: run alignment & overboxing audits after render
            if _bool_arg(args.panel_alignment_audit):
                _write_alignment_report(rid, out_root, debug_dir)
                _write_overboxing_report(rid, debug_dir)
                _collect_audit_fields(row, debug_dir)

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
        # v8.6: use layout_repaired IR if available
        slide_ir_for_phase5 = debug_dir / "05_layout_repaired_slide_ir.json"
        if not slide_ir_for_phase5.exists():
            slide_ir_for_phase5 = debug_dir / "05_slide_ir.json"
        cmd = base + ["photo2slide.cli.propose_visual_primitives_vlm",
            "--input-image", str(Path(args.input_dir) / f"{rid}.jpeg"),
            "--slide-ir", str(slide_ir_for_phase5),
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
        slide_ir_for_merge = debug_dir / "05_layout_repaired_slide_ir.json"
        if not slide_ir_for_merge.exists():
            slide_ir_for_merge = debug_dir / "05_slide_ir.json"
        cmd = base + ["photo2slide.cli.apply_visual_primitives",
            "--slide-ir", str(slide_ir_for_merge),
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


def _run_panel_snap(rid: str, out_root: Path, debug_dir: Path, pad: float) -> None:
    """v8.5: Snap VLM primitive bboxes to deterministic element clusters."""
    from photo2slide.phase5.panel_grouping import group_elements_into_panels
    from photo2slide.phase5.panel_ir import build_panel_ir, dump_panel_ir
    from photo2slide.phase5.panel_snap import snap_all_primitives
    from photo2slide.phase5.panel_alignment_audit import audit_panel_alignment

    visual_ir_path = debug_dir / "08_visual_primitives.json"
    slide_ir_path = debug_dir / "05_slide_ir.json"
    if not visual_ir_path.exists() or not slide_ir_path.exists():
        return

    si = json.loads(slide_ir_path.read_text(encoding="utf-8"))
    vp = json.loads(visual_ir_path.read_text(encoding="utf-8"))

    panels = group_elements_into_panels(si, pad_lr=pad, pad_tb=pad * 0.85)
    panel_ir = build_panel_ir(panels, run_id=rid)
    dump_panel_ir(panel_ir, debug_dir / "09_panel_candidates.json")

    snapped, snap_report = snap_all_primitives(vp.get("primitives", []), si, panels)
    vp["primitives"] = snapped
    visual_ir_path.write_text(json.dumps(vp, indent=2, ensure_ascii=False))

    (debug_dir / "09_panel_snap_report.json").write_text(
        json.dumps(snap_report, indent=2, ensure_ascii=False))

    logger.info("[panel-snap] %s: %d borders snapped, %d no-snap, %d bg dropped",
                rid, snap_report["panel_border_snap_count"],
                snap_report["panel_border_no_snap_count"],
                snap_report["panel_background_drop_no_snap_count"])

    # write overlay
    _draw_panel_overlay(rid, out_root, debug_dir, panels)


def _draw_panel_overlay(rid: str, out_root: Path, debug_dir: Path,
                        panels: list[dict]) -> None:
    """v8.5: Draw panel candidates + element bboxes overlay."""
    slide_ir_path = debug_dir / "05_slide_ir.json"
    if not slide_ir_path.exists():
        return
    try:
        from PIL import Image, ImageDraw, ImageFont
        si = json.loads(slide_ir_path.read_text(encoding="utf-8"))
        elements = si.get("elements", [])
        sw, sh = 1280, 720
        slide_w = float(si.get("slide", {}).get("width", 13.333333))
        slide_h = float(si.get("slide", {}).get("height", 7.5))
        sx = sw / slide_w if slide_w > 0 else 1
        sy = sh / slide_h if slide_h > 0 else 1

        img = Image.new("RGB", (sw, sh), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        try: font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 8)
        except Exception: font = ImageFont.load_default()

        # Text bboxes → blue
        for el in elements:
            if el.get("kind") != "text": continue
            b = el.get("bbox", {})
            if not b: continue
            x0 = int(float(b["x"]) * sx); y0 = int(float(b["y"]) * sy)
            x1 = int((float(b["x"]) + float(b.get("w", 0))) * sx)
            y1 = int((float(b["y"]) + float(b.get("h", 0))) * sy)
            draw.rectangle([x0, y0, x1, y1], outline=(0, 100, 255), width=1)

        # Image bboxes → purple
        for el in elements:
            if el.get("kind") != "image": continue
            b = el.get("bbox", {})
            if not b: continue
            x0 = int(float(b["x"]) * sx); y0 = int(float(b["y"]) * sy)
            x1 = int((float(b["x"]) + float(b.get("w", 0))) * sx)
            y1 = int((float(b["y"]) + float(b.get("h", 0))) * sy)
            draw.rectangle([x0, y0, x1, y1], outline=(128, 0, 255), width=1)

        # Panel bboxes → green
        for pc in panels:
            b = pc.get("bbox", {})
            if not b: continue
            x0 = int(float(b["x"]) * sx); y0 = int(float(b["y"]) * sy)
            x1 = int((float(b["x"]) + float(b.get("w", 0))) * sx)
            y1 = int((float(b["y"]) + float(b.get("h", 0))) * sy)
            draw.rectangle([x0, y0, x1, y1], outline=(0, 200, 0), width=2)
            draw.text((x0, max(0, y0 - 10)), pc.get("id", "?"),
                      fill=(0, 180, 0), font=font)

        out_path = debug_dir / "09_panel_alignment_overlay.png"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path)
        logger.info("[panel-snap] overlay: %s", out_path)
    except Exception as exc:
        logger.warning("[panel-snap] overlay failed: %s", exc)


def _apply_force_panel_border(rid: str, out_root: Path, debug_dir: Path,
                               pad_lr: float = 0.12) -> None:
    """v8.5: Panel_border fallback using deterministic element clusters."""
    from photo2slide.phase5.panel_grouping import group_elements_into_panels
    from photo2slide.phase5.panel_ir import dump_panel_ir, build_panel_ir
    from photo2slide.phase5.panel_candidate_scoring import filter_and_rank_panels

    visual_ir_path = debug_dir / "08_visual_primitives.json"
    slide_ir_path = debug_dir / "05_slide_ir.json"
    if not visual_ir_path.exists() or not slide_ir_path.exists():
        logger.warning("[force-border] missing files")
        return

    si = json.loads(slide_ir_path.read_text(encoding="utf-8"))
    vp = json.loads(visual_ir_path.read_text(encoding="utf-8"))

    # Group into panels, then filter by score + top-K (v8.6)
    panels_raw = group_elements_into_panels(si, pad_lr=pad_lr, pad_tb=pad_lr * 0.85)
    existing_prims = vp.get("primitives", [])
    panels, score_report = filter_and_rank_panels(panels_raw, existing_prims,
                                                   max_panels=6)
    logger.info("[force-border] %s: %d raw → %d filtered (topK=%s)",
                rid, len(panels_raw), len(panels), score_report.get("panel_candidate_topk_applied"))

    # Save panel candidates
    panel_ir = build_panel_ir(panels, run_id=rid)
    if not (debug_dir / "09_panel_candidates.json").exists():
        dump_panel_ir(panel_ir, debug_dir / "09_panel_candidates.json")

    existing = [p for p in vp.get("primitives", []) if p.get("role") == "panel_border"]

    generated = 0
    skipped_dup = 0
    from_text = 0
    from_image = 0
    from_mixed = 0

    for i, pc in enumerate(panels):
        pb = pc["bbox"]

        # Check IoU overlap with existing borders
        dup = False
        for ex in existing:
            eb = ex.get("bbox", {})
            if eb:
                iou = _primitive_iou(pb, eb)
                if iou > 0.65:
                    dup = True
                    break
        if dup:
            skipped_dup += 1
            continue

        prim = {
            "id": f"vp_fallback_pb_{(generated+1):04d}",
            "primitive_type": "rect", "role": "panel_border",
            "bbox": {k: round(float(v), 4) for k, v in pb.items()},
            "style": {"fill_color": None, "line_color": "#999999",
                      "line_width": 0.75, "dash": False, "opacity": 1.0},
            "z_order": 80, "confidence": 1.0,
            "source": "deterministic_panel_cluster",
            "metadata": {"vlm_id": f"vp_fallback_pb_{(generated+1):04d}",
                         "reason": "force_panel_border from panel cluster",
                         "element_ids": pc.get("element_ids", [])},
        }
        vp.setdefault("primitives", []).append(prim)
        generated += 1
        hint = pc.get("role", "text_panel")
        if hint == "text_panel": from_text += 1
        elif hint == "image_panel": from_image += 1
        else: from_mixed += 1

    visual_ir_path.write_text(json.dumps(vp, indent=2, ensure_ascii=False))

    fallback_report = {
        "force_panel_border": True,
        "fallback_panel_border_generated_count": generated,
        "fallback_panel_border_skipped_duplicate_count": skipped_dup,
        "fallback_panel_border_from_text_cluster_count": from_text,
        "fallback_panel_border_from_image_cluster_count": from_image,
        "fallback_panel_border_from_mixed_cluster_count": from_mixed,
    }
    (debug_dir / "08_force_panel_border_report.json").write_text(
        json.dumps(fallback_report, indent=2, ensure_ascii=False))
    logger.info("[force-border] %s: %d filtered panels → %d primitives (text=%d img=%d mixed=%d)",
                rid, len(panels), generated, from_text, from_image, from_mixed)

    # Save scoring report
    (debug_dir / "09_panel_scoring_report.json").write_text(
        json.dumps(score_report, indent=2, ensure_ascii=False))

    # draw overlay
    _draw_panel_overlay(rid, out_root, debug_dir, panels)


def _primitive_iou(a: dict, b: dict) -> float:
    ax, ay = float(a.get("x", 0)), float(a.get("y", 0))
    aw, ah = float(a.get("w", 0)), float(a.get("h", 0))
    bx, by = float(b.get("x", 0)), float(b.get("y", 0))
    bw, bh = float(b.get("w", 0)), float(b.get("h", 0))
    ix = max(ax, bx); iy = max(ay, by)
    ix2 = min(ax + aw, bx + bw); iy2 = min(ay + ah, by + bh)
    if ix2 <= ix or iy2 <= iy: return 0.0
    inter = (ix2 - ix) * (iy2 - iy)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


# ---------------------------------------------------------------------------
# v8.6: panel alignment report + overboxing audit
# ---------------------------------------------------------------------------


def _write_alignment_report(rid: str, out_root: Path, debug_dir: Path) -> None:
    """Write 09_panel_alignment_report.json from enhanced SlideIR."""
    from photo2slide.phase5.panel_alignment_audit import audit_panel_alignment
    from photo2slide.phase5.overboxing_audit import audit_overboxing

    enhanced_si_path = debug_dir / "08_enhanced_slide_ir.json"
    panel_cand_path = debug_dir / "09_panel_candidates.json"

    if not enhanced_si_path.exists():
        return
    esi = json.loads(enhanced_si_path.read_text(encoding="utf-8"))
    panels_raw = json.loads(panel_cand_path.read_text(encoding="utf-8")).get("panels", []) if panel_cand_path.exists() else []

    alignment = audit_panel_alignment(esi, panels_raw)
    overboxing = audit_overboxing(panels_raw)

    # Count panels rendered as shapes in ese
    shape_panels = [e for e in esi.get("elements", [])
                    if e.get("kind") == "shape" and e.get("metadata", {}).get("role") in ("panel_border", "panel_background")]
    single_text_shapes = sum(1 for sp in shape_panels if len(sp.get("metadata", {}).get("element_ids", [])) == 1)

    report = {
        "panel_alignment_audit": {
            "panel_count": alignment.get("panel_count", 0),
            "panel_border_count": len(shape_panels),
            "misaligned_panel_count": alignment.get("misaligned_panel_count", 0),
            "text_outside_panel_count": alignment.get("text_outside_panel_count", 0),
            "single_text_panel_count": single_text_shapes,
            "tiny_panel_border_count": overboxing.get("tiny_panel_border_count", 0),
            "overboxing_risk": overboxing.get("overboxing_risk", False),
            "alignment_ok": alignment.get("alignment_ok", True),
        },
        "overboxing_audit": overboxing,
        "panels": alignment.get("panels", []),
    }
    (debug_dir / "09_panel_alignment_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False))
    logger.info("[v8.6] alignment report: %s", debug_dir / "09_panel_alignment_report.json")


def _write_overboxing_report(rid: str, debug_dir: Path) -> None:
    """Write 09_overboxing_report.json."""
    from photo2slide.phase5.overboxing_audit import audit_overboxing

    panel_cand_path = debug_dir / "09_panel_candidates.json"
    panels = json.loads(panel_cand_path.read_text(encoding="utf-8")).get("panels", []) if panel_cand_path.exists() else []
    overboxing = audit_overboxing(panels)
    (debug_dir / "09_overboxing_report.json").write_text(
        json.dumps({"overboxing_audit": overboxing}, indent=2, ensure_ascii=False))
    logger.info("[v8.6] overboxing: risk=%s count=%d", overboxing["overboxing_risk"], overboxing["panel_border_count"])


def _collect_audit_fields(row: dict, debug_dir: Path) -> None:
    """Pull overboxing + alignment fields into the batch row."""
    try:
        ar = json.loads((debug_dir / "09_panel_alignment_report.json").read_text(encoding="utf-8"))
        p = ar.get("panel_alignment_audit", {})
        for k in ("panel_border_count", "single_text_panel_count", "tiny_panel_border_count",
                  "overboxing_risk", "alignment_ok"):
            row[k] = p.get(k)
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())
