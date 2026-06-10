"""Unified Phase 4 pipeline report + eval report builder."""

from __future__ import annotations

import time as _time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def build_pipeline_report(
    run_id: str,
    input_path: Path,
    output_root: Path,
    debug_dir: Path,
    stop_at: str,
    started_at: str,        # ISO datetime string
    duration_ms: float,
    phase_results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Build the unified ``07_pipeline_report.json``.

    *started_at* should be a real ISO datetime string (not perf_counter).
    *duration_ms* should be computed from ``time.perf_counter()`` deltas,
    not passed as a timestamp.

    Skipped phases get ``ok = null`` (not true), with ``status = "skipped"``.
    """
    phases: dict[str, Any] = {}
    first_failed: str | None = None
    _STOP_AFTER = {"mineru": 0, "regions": 1, "slide_ir": 2, "pptx": 3, "eval": 4}

    phase_order = ["phase0", "phase1", "phase2", "phase3", "phase4_eval"]
    stop_index = _STOP_AFTER.get(stop_at, len(phase_order))

    all_ok = True
    for i, ph in enumerate(phase_order):
        result = phase_results.get(ph)
        if result is None:
            if i <= stop_index:
                phases[ph] = {"ok": False, "status": "error", "error": "missing result"}
                all_ok = False
                if first_failed is None:
                    first_failed = ph
            else:
                phases[ph] = {"ok": None, "status": "skipped",
                              "reason": f"stop_at={stop_at}"}
        else:
            phases[ph] = result
            # If the phase itself reports ok=False, mark as failed
            # If status=skipped with ok=True (legacy), reset ok to None
            if result.get("status") == "skipped" and result.get("ok") is True:
                result["ok"] = None
            if not result.get("ok"):
                if first_failed is None and result.get("status") != "skipped":
                    first_failed = ph
                    all_ok = False

    report: dict[str, Any] = {
        "ok": all_ok,
        "run_id": run_id,
        "input_path": str(input_path),
        "output_root": str(output_root),
        "stop_at": stop_at,
        "started_at": started_at,
        "ended_at": datetime.now(timezone.utc).isoformat(),
        "duration_ms": round(duration_ms, 2),
        "phases": phases,
        "summary": {
            "first_failed_phase": first_failed,
            "error_message": (phases.get(first_failed, {}).get("error") if first_failed else None),
            "pass": all_ok,
        },
        "artifacts": {},
    }

    # Populate known artifact paths (relative + abs)
    report["artifacts"] = {
        "manifest":       _rel(str(output_root / "mineru" / run_id / "manifest.json"), output_root),
        "raw_regions":    _rel(str(debug_dir / "01_raw_regions.json"), output_root),
        "slide_ir":       _rel(str(debug_dir / "05_slide_ir.json"), output_root),
        "pptx":           _rel(str(output_root / f"{run_id}_v1.pptx"), output_root),
        "rendered_png":   _rel(str(debug_dir / "06_rendered_pptx.png"), output_root),
        "side_by_side":   _rel(str(debug_dir / "07_side_by_side.png"), output_root),
        "eval_report":    _rel(str(debug_dir / "07_eval_report.json"), output_root),
    }

    return report


def _rel(abs_path_str: str, base: Path) -> dict[str, str]:
    import os
    return {"path": os.path.relpath(abs_path_str, str(base)),
            "abs_path": abs_path_str}


def build_eval_report(
    original_path: Path,
    rendered_path: Path,
    slide_ir_path: Path,
    render_report_path: Path,
    image_metrics: dict[str, Any] | None,
    structure_score: dict[str, Any],
    visual_score: dict[str, Any] | None = None,
    outputs: dict[str, str] | None = None,
    eval_mode: str = "full",
    visual_eval_status: str = "completed",
    warnings: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    rpt: dict[str, Any] = {
        "ok": structure_score["score"] >= 0.95,
        "mode": eval_mode,
        "original_path": str(original_path),
        "rendered_path": str(rendered_path),
        "rendered_png_exists": rendered_path.exists(),
        "slide_ir_path": str(slide_ir_path),
        "render_report_path": str(render_report_path),
        "image_metrics": image_metrics,
        "structure_score": structure_score,
        "visual_score": visual_score,
        "visual_eval": {"status": visual_eval_status},
        "outputs": outputs or {},
        "warnings": [],
    }
    if warnings:
        rpt["warnings"] = list(warnings)
    if image_metrics and image_metrics.get("errors"):
        rpt["warnings"].extend(image_metrics["errors"])
    return rpt
