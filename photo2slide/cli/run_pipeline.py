"""Phase 4 CLI: end-to-end pipeline runner.

Run all phases sequentially for a single input image::

    python -m photo2slide.cli.run_pipeline \\
        --input Raw_photos/12.jpeg --run-id 12 --output-root outputs \\
        --skip-mineru-existing true --stop-at eval --render-back true --verbose
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time as _time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)
except ImportError:
    pass

from photo2slide.utils.pipeline_logger import PipelineLogger
from photo2slide.utils.artifact_index import write_artifact_index

logger = logging.getLogger(__name__)

# Map user-facing stop_at values to phase keys
STOP_AT_MAP = {
    "mineru":        "phase0",
    "regions":       "phase1",
    "slide_ir":      "phase2",
    "layout_repair": "phase2_5",
    "pptx":          "phase3",
    "eval":          "phase4_eval",
}

PHASE_ORDER = ["phase0", "phase1", "phase2", "phase2_5", "phase3", "phase4_eval"]

# Map user-facing stop_at values to phase keys
STOP_AT_MAP = {
    "mineru":        "phase0",
    "regions":       "phase1",
    "slide_ir":      "phase2",
    "layout_repair": "phase2_5",
    "pptx":          "phase3",
    "eval":          "phase4_eval",
}


def _bool_arg(value: str) -> bool:
    return value.strip().lower() in ("true", "1", "yes", "y", "on")


# ---------------------------------------------------------------------------
# Phase executors — call existing Python functions directly
# ---------------------------------------------------------------------------


def _run_phase0(args: Any, run_id: str, out_root: Path, debug_dir: Path) -> dict[str, Any]:
    """Run MinerU extraction (Phase 0) or skip if manifest exists."""
    manifest_path = out_root / "mineru" / run_id / "manifest.json"

    if _bool_arg(args.skip_mineru_existing) and manifest_path.exists():
        try:
            m = json.loads(manifest_path.read_text(encoding="utf-8"))
            if m.get("ok"):
                logger.info("[pipeline] phase0: skip (existing manifest)")
                return {"ok": True, "manifest_path": str(manifest_path),
                        "status": "skipped_existing", "mineru_state": m.get("mineru", {}).get("state", "done")}
        except Exception:
            pass

    from photo2slide.cli.mineru_extract import main as p0_main
    exit_code = p0_main([
        "--input", str(args.input), "--output-root", str(out_root / "mineru"),
        "--run-id", run_id, "--model-version", "vlm", "--language", "en",
        "--is-ocr", "true", "--enable-table", "true", "--enable-formula", "true",
    ] + (["--verbose"] if args.verbose else []))
    ok = exit_code == 0 and manifest_path.exists()
    return {"ok": ok, "manifest_path": str(manifest_path), "status": "ran" if ok else "failed",
            "exit_code": exit_code}


def _run_phase1(args: Any, run_id: str, out_root: Path, debug_dir: Path) -> dict[str, Any]:
    manifest_path = out_root / "mineru" / run_id / "manifest.json"
    regions_path = debug_dir / "01_raw_regions.json"
    debug_dir.mkdir(parents=True, exist_ok=True)

    from photo2slide.cli.mineru_to_regions import main as p1_main
    exit_code = p1_main([
        "--manifest", str(manifest_path), "--output", str(regions_path),
        "--debug-dir", str(debug_dir), "--draw-bboxes", "true",
    ] + (["--verbose"] if args.verbose else []))
    ok = exit_code == 0 and regions_path.exists()
    result: dict[str, Any] = {"ok": ok, "raw_regions_path": str(regions_path),
                               "status": "ran" if ok else "failed", "exit_code": exit_code}
    if ok:
        try:
            regions = json.loads(regions_path.read_text(encoding="utf-8"))
            result["total_regions"] = len(regions)
            result["render_candidate_count"] = sum(1 for r in regions if r.get("metadata", {}).get("render_candidate"))
        except Exception:
            pass
        try:
            stats = json.loads((debug_dir / "01_adapter_stats.json").read_text(encoding="utf-8"))
            for k in ("missing_bbox_count", "invalid_bbox_count", "missing_asset_count",
                       "unknown_block_count", "warning_count",
                       "table_body_count", "table_body_kept_count",
                       "table_body_dropped_count", "unknown_block_types",
                       "visual_structure_risk"):
                result[k] = stats.get(k)
        except Exception:
            pass
    return result


def _run_phase2(args: Any, run_id: str, out_root: Path, debug_dir: Path) -> dict[str, Any]:
    manifest_path = out_root / "mineru" / run_id / "manifest.json"
    regions_path = debug_dir / "01_raw_regions.json"
    slide_ir_path = debug_dir / "05_slide_ir.json"
    debug_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        "--manifest", str(manifest_path), "--regions", str(regions_path),
        "--output-dir", str(debug_dir),
        "--slide-width", str(args.slide_width), "--slide-height", str(args.slide_height),
        "--fit-mode", args.fit_mode,
        "--drop-header-footer", "true",
        "--coordinate-mode", args.coordinate_mode,
    ]
    if args.verbose: cmd.append("--verbose")

    from photo2slide.cli.prepare_slide_ir import main as p2_main
    exit_code = p2_main(cmd)
    ok = exit_code == 0 and slide_ir_path.exists()
    result: dict[str, Any] = {"ok": ok, "slide_ir_path": str(slide_ir_path),
                               "status": "ran" if ok else "failed", "exit_code": exit_code}
    if ok:
        try:
            si = json.loads(slide_ir_path.read_text(encoding="utf-8"))
            elements = si.get("elements", [])
            result["slide_ir_element_count"] = len(elements)
            result["text_element_count"] = sum(1 for e in elements if e.get("kind") == "text")
            result["image_element_count"] = sum(1 for e in elements if e.get("kind") == "image")
        except Exception:
            pass
        try:
            p2r = json.loads((debug_dir / "05_phase2_report.json").read_text(encoding="utf-8"))
            p2 = p2r.get("phase2", p2r)
            for k in ("bbox_out_of_bounds_count", "missing_asset_count"):
                result[k] = p2.get(k, 0)
        except Exception:
            pass
        # List fallback stats come from the filter report
        try:
            fr = json.loads((debug_dir / "02_filter_report.json").read_text(encoding="utf-8"))
            for k in ("list_parent_replaced_count", "list_child_rendered_count"):
                result[k] = fr.get(k, 0)
        except Exception:
            pass
    return result


def _run_phase2_5(args: Any, run_id: str, out_root: Path, debug_dir: Path) -> dict[str, Any]:
    """Run LayoutIR Repair Agent (Phase 2.5) if enabled."""
    if not _bool_arg(args.enable_layout_repair_agent):
        return {"ok": True, "status": "skipped_disabled"}

    input_path = Path(args.input)
    slide_ir_path = debug_dir / "05_slide_ir.json"
    if not slide_ir_path.exists():
        return {"ok": False, "status": "error", "error": "05_slide_ir.json not found"}

    from photo2slide.phase25.layout_repair_agent import run_layout_repair
    out_layout = debug_dir / "debug_layout_repair"

    summary = run_layout_repair(
        target_image=input_path,
        slide_ir_path=slide_ir_path,
        output_dir=out_layout,
        provider=args.layout_repair_provider,
        model=args.layout_repair_model,
        max_iter=int(args.layout_repair_max_iter),
        backend=args.layout_repair_provider if args.layout_repair_provider == "mock" else "vlm",
        image_fit_mode=args.image_fit_mode,
        run_id=run_id,
    )

    repaired = summary.get("layout_repair_ok", False)
    if _bool_arg(args.layout_repair_required) and not repaired:
        return {"ok": False, "status": "failed_required", "layout_repair_summary": summary}

    return {"ok": True, "status": "ran", "layout_repair_summary": summary,
            "layout_repaired": repaired}


def _run_phase3(args: Any, run_id: str, out_root: Path, debug_dir: Path) -> dict[str, Any]:
    slide_ir_path = debug_dir / "05_slide_ir.json"
    manifest_path = out_root / "mineru" / run_id / "manifest.json"
    pptx_path = out_root / f"{run_id}_v1.pptx"
    debug_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        "--slide-ir", str(slide_ir_path),
        "--manifest", str(manifest_path) if manifest_path.exists() else None,
        "--output", str(pptx_path),
        "--debug-dir", str(debug_dir),
        "--render-back", str(args.render_back),
        "--render-back-required", str(args.render_back_required),
        "--image-fit-mode", args.image_fit_mode,
    ]
    cmd = [c for c in cmd if c is not None]
    if args.verbose: cmd.append("--verbose")

    from photo2slide.cli.render_pptx import main as p3_main
    exit_code = p3_main(cmd)
    ok = exit_code == 0 and pptx_path.exists()
    result: dict[str, Any] = {"ok": ok, "pptx_path": str(pptx_path),
                               "status": "ran" if ok else "failed", "exit_code": exit_code}
    if ok:
        try:
            rr = json.loads((debug_dir / "06_render_report.json").read_text(encoding="utf-8"))
            for k in ("rendered_element_count", "text_element_count", "image_element_count",
                       "missing_asset_count", "failed_element_count",
                        "text_overflow_risk_count", "large_font_count",
                        "max_font_size_pt", "font_size_stats"):
                result[k] = rr.get(k)
            result["pptx_exists"] = pptx_path.exists()
            result["render_back_ok"] = rr.get("render_back", {}).get("ok", False)
        except Exception:
            pass
        # Count PPTX shapes
        try:
            from pptx import Presentation
            prs = Presentation(str(pptx_path))
            shapes = prs.slides[0].shapes if prs.slides else []
            result["textbox_count"] = sum(1 for s in shapes if s.has_text_frame)
            result["picture_count"] = sum(1 for s in shapes if hasattr(s, "image"))
        except Exception:
            pass
        # Check for rendered PNG
        render_png = debug_dir / "06_rendered_pptx.png"
        result["rendered_png_exists"] = render_png.exists()
    return result


def _run_phase4_eval(args: Any, run_id: str, out_root: Path, debug_dir: Path) -> dict[str, Any]:
    """Compute image metrics, scores, and debug images.

    If the rendered PNG is missing (render-back disabled or failed),
    eval runs in ``structure_only`` mode — image metrics and visual
    score are skipped, and no artificial score is emitted.
    """
    input_path = Path(args.input)
    original = out_root / "mineru" / run_id / "input" / input_path.name
    if not original.exists():
        original = input_path
    rendered = debug_dir / "06_rendered_pptx.png"
    slide_ir_path = debug_dir / "05_slide_ir.json"
    render_report_path = debug_dir / "06_render_report.json"

    outputs: dict[str, str] = {}
    has_rendered = rendered.exists()
    warnings: list[dict[str, str]] = []

    # ---- Side-by-side ----------------------------------------------------
    if has_rendered:
        from photo2slide.debug.side_by_side import create_side_by_side, create_side_by_side_with_boxes
        sbs_path = debug_dir / "07_side_by_side.png"
        sbs = create_side_by_side(original, rendered, sbs_path)
        if sbs.get("ok"):
            outputs["side_by_side"] = str(sbs_path)

        if slide_ir_path.exists():
            sbsb_path = debug_dir / "07_side_by_side_with_boxes.png"
            sbsb = create_side_by_side_with_boxes(original, rendered, slide_ir_path, sbsb_path)
            if sbsb.get("ok"):
                outputs["side_by_side_with_boxes"] = str(sbsb_path)

        from photo2slide.eval.visual_diff import create_visual_diff
        diff_path = debug_dir / "07_visual_diff.png"
        diff = create_visual_diff(original, rendered, diff_path)
        if diff.get("ok"):
            outputs["visual_diff"] = str(diff_path)

    # ---- Image metrics ---------------------------------------------------
    from photo2slide.eval.image_metrics import compute_all_metrics
    if has_rendered:
        metrics = compute_all_metrics(original, rendered)
    else:
        metrics = {"ok": False, "errors": ["rendered PNG not available — render_back disabled or failed"]}

    # ---- Structure score -------------------------------------------------
    from photo2slide.eval.structure_score import compute_structure_score, compute_visual_score
    ss: dict[str, Any] = {"score": 0.0, "deductions": []}
    vs: dict[str, Any] | None = None
    eval_mode = "structure_only" if not has_rendered else "full"
    visual_eval_status = "skipped" if not has_rendered else "completed"

    try:
        if slide_ir_path.exists() and render_report_path.exists():
            si = json.loads(slide_ir_path.read_text(encoding="utf-8"))
            rr = json.loads(render_report_path.read_text(encoding="utf-8"))
            pptx_els_path = debug_dir / "06_pptx_elements.json"
            pptx_els = json.loads(pptx_els_path.read_text(encoding="utf-8")) if pptx_els_path.exists() else []
            ss = compute_structure_score(slide_ir=si, render_report=rr, pptx_elements=pptx_els)
            if has_rendered:
                vs = compute_visual_score(metrics)
            else:
                warnings.append({"type": "visual_eval_skipped",
                                 "reason": "rendered_png_missing",
                                 "detail": "render-back disabled or failed; visual score not computed"})
    except Exception as exc:
        warnings.append({"type": "eval_exception", "detail": str(exc)})

    # ---- Quality flags --------------------------------------------------
    quality_flags: list[str] = []
    try:
        p1_stats_path = debug_dir / "01_adapter_stats.json"
        if p1_stats_path.exists():
            p1s = json.loads(p1_stats_path.read_text(encoding="utf-8"))
            if p1s.get("unknown_block_count", 0) > 0:
                quality_flags.append("unknown_block_type")
            if p1s.get("table_body_dropped_count", 0) > 0:
                quality_flags.append("table_body_dropped")
            if (p1s.get("table_body_count", 0) > 0
                    and p1s.get("table_body_dropped_count", 0) > 0):
                quality_flags.append("visual_structure_risk")
            if p1s.get("warning_count", 0) > 0:
                quality_flags.append("phase1_warnings")
        if render_report_path.exists():
            rr = json.loads(render_report_path.read_text(encoding="utf-8"))
            if rr.get("text_overflow_risk_count", 0) > 0:
                quality_flags.append("text_overflow_risk")
            if rr.get("missing_asset_count", 0) > 0:
                quality_flags.append("missing_asset")
            if rr.get("failed_element_count", 0) > 0:
                quality_flags.append("failed_element")
    except Exception:
        pass

    # ---- Eval report -----------------------------------------------------
    from photo2slide.eval.pipeline_report import build_eval_report
    eval_rpt = build_eval_report(
        original, rendered, slide_ir_path, render_report_path,
        image_metrics=metrics if has_rendered else None,
        structure_score=ss,
        visual_score=vs,
        outputs=outputs,
        eval_mode=eval_mode,
        visual_eval_status=visual_eval_status,
        warnings=warnings,
    )
    (debug_dir / "07_eval_report.json").write_text(json.dumps(eval_rpt, indent=2, ensure_ascii=False, default=str))

    # Quality gate: hard-fail conditions
    eval_ok = ss["score"] >= 0.95
    if p1_stats_path.exists():
        p1s_hard = json.loads(p1_stats_path.read_text(encoding="utf-8"))
        if p1s_hard.get("table_body_dropped_count", 0) > 0:
            eval_ok = False
        if p1s_hard.get("missing_asset_count", 0) > 0:
            eval_ok = False
    if render_report_path.exists():
        rr_hard = json.loads(render_report_path.read_text(encoding="utf-8"))
        if rr_hard.get("missing_asset_count", 0) > 0:
            eval_ok = False
        if rr_hard.get("failed_element_count", 0) > 0:
            eval_ok = False
    if quality_flags:  # still record but don't hard-fail on warnings like text_overflow_risk
        pass

    return {
        "ok": eval_ok,
        "eval_report_path": str(debug_dir / "07_eval_report.json"),
        "structure_score": ss["score"],
        "visual_score": vs.get("score") if vs else None,
        "eval_mode": eval_mode,
        "visual_eval_status": visual_eval_status,
        "side_by_side_path": outputs.get("side_by_side"),
        "visual_diff_path": outputs.get("visual_diff"),
        "quality_flags": quality_flags,
        "status": "ran",
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Phase 4: end-to-end pipeline runner")
    p.add_argument("--input", required=True, type=str)
    p.add_argument("--run-id", default=None, type=str)
    p.add_argument("--output-root", default="outputs", type=str)
    p.add_argument("--skip-mineru-existing", default="true", type=str)
    p.add_argument("--stop-at", default="eval", type=str,
                   choices=["mineru", "regions", "slide_ir", "pptx", "eval"])
    p.add_argument("--render-back", default="true", type=str)
    p.add_argument("--render-back-required", default="false", type=str)
    p.add_argument("--slide-width", default=13.333333, type=float)
    p.add_argument("--slide-height", default=7.5, type=float)
    p.add_argument("--coordinate-mode", default="full_slide", type=str,
                   choices=["full_slide", "content_crop"])
    p.add_argument("--crop-to-content", default="false", type=str)
    p.add_argument("--image-fit-mode", default="contain", type=str,
                   choices=["contain", "stretch"])
    p.add_argument("--fit-mode", default="contain", type=str)
    p.add_argument("--enable-layout-repair-agent", default="false", type=str)
    p.add_argument("--layout-repair-provider", default="mock", type=str)
    p.add_argument("--layout-repair-model", default="kimi-k2.5", type=str)
    p.add_argument("--layout-repair-max-iter", default=3, type=int)
    p.add_argument("--layout-repair-required", default="false", type=str)
    p.add_argument("--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stderr)
    for noisy in ("PIL", "PIL.Image", "urllib3", "requests"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    input_path = Path(args.input).resolve()
    out_root = Path(args.output_root).resolve()
    run_id = args.run_id or input_path.stem
    debug_dir = out_root / "debug"
    debug_dir.mkdir(parents=True, exist_ok=True)

    # Pipeline logger
    plog = PipelineLogger("pipeline", debug_dir / "07_pipeline_events.jsonl", run_id=run_id, verbose=args.verbose)
    started_at_str = datetime.now(timezone.utc).isoformat()
    t0_perf = _time.perf_counter()
    plog.event("pipeline", "start", input=str(input_path), run_id=run_id, stop_at=args.stop_at)

    stop_at = args.stop_at
    stop_phase = STOP_AT_MAP.get(stop_at, "phase4_eval")
    stop_index = PHASE_ORDER.index(stop_phase) if stop_phase in PHASE_ORDER else len(PHASE_ORDER)
    phase_results: dict[str, dict[str, Any]] = {}
    phase_runners = {
        "phase0": _run_phase0, "phase1": _run_phase1, "phase2": _run_phase2,
        "phase2_5": _run_phase2_5, "phase3": _run_phase3,
        "phase4_eval": _run_phase4_eval,
    }

    for i, ph in enumerate(PHASE_ORDER):
        if i > stop_index:
            plog.event(ph, "skip", reason=f"stop_at={stop_at}")
            if ph not in phase_results:
                phase_results[ph] = {"ok": None, "status": "skipped", "reason": f"stop_at={stop_at}"}
            continue

        logger.info("[pipeline] %s: starting...", ph)
        ph_t0 = _time.perf_counter()
        plog.event(ph, "start")

        try:
            result = phase_runners[ph](args, run_id, out_root, debug_dir)
        except Exception as exc:
            result = {"ok": False, "status": "error", "error": str(exc)}
            plog.error(ph, str(exc), exc=exc)

        result["duration_ms"] = round((_time.perf_counter() - ph_t0) * 1000, 2)
        # Ensure ok is boolean for non-skipped phases
        if result.get("status") != "skipped":
            if result.get("ok") is None:
                result["ok"] = False
        plog.event(ph, "end" if result.get("ok") else "error",
                   ok=result.get("ok"), duration_ms=result["duration_ms"],
                   message=result.get("error"))
        phase_results[ph] = result

        logger.info("[pipeline] %s: %s (%.1fms)", ph,
                    "OK" if result.get("ok") else ("SKIP" if result.get("status") == "skipped" else "FAIL"),
                    result["duration_ms"])

        if not result.get("ok") and result.get("status") not in ("skipped",) and ph != "phase4_eval":
            logger.error("[pipeline] stopping at failed phase: %s", ph)
            for later in PHASE_ORDER[i+1:]:
                phase_results[later] = {"ok": None, "status": "skipped", "reason": f"previous phase {ph} failed"}
                plog.event(later, "skip", reason=f"previous phase {ph} failed")
            break

    # Build and write unified pipeline report
    from photo2slide.eval.pipeline_report import build_pipeline_report
    duration_ms = (_time.perf_counter() - t0_perf) * 1000.0
    report = build_pipeline_report(run_id, input_path, out_root, debug_dir, stop_at,
                                   started_at=started_at_str, duration_ms=duration_ms,
                                   phase_results=phase_results)
    (debug_dir / "07_pipeline_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))

    # Artifact index
    write_artifact_index(run_id, out_root, debug_dir)

    # Final
    plog.event("pipeline", "end", duration_ms=round(duration_ms, 2), ok=report["ok"])

    summary = {
        "ok": report["ok"],
        "run_id": run_id,
        "first_failed_phase": report["summary"]["first_failed_phase"],
        "structure_score": phase_results.get("phase4_eval", {}).get("structure_score"),
        "visual_score": phase_results.get("phase4_eval", {}).get("visual_score"),
    }
    print(json.dumps(summary, ensure_ascii=False, default=str))
    return 0 if report["ok"] else (1 if stop_at == "eval" else 0)


if __name__ == "__main__":
    sys.exit(main())
