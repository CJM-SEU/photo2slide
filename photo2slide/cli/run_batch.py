"""Phase 4 CLI: batch runner for multiple input images.

Usage::

    python -m photo2slide.cli.run_batch \\
        --input-dir Raw_photos --output-root outputs_batch \\
        --max-files 2 --skip-mineru-existing true --render-back false --verbose
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
import time as _time
from pathlib import Path

try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)
except ImportError:
    pass

from photo2slide.cli.run_pipeline import main as run_one
from photo2slide.utils.pipeline_logger import PipelineLogger

logger = logging.getLogger(__name__)

ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png", ".pdf", ".webp", ".bmp", ".gif"}


def _bool_arg(value: str) -> bool:
    return value.strip().lower() in ("true", "1", "yes", "y", "on")


def _sanitize_run_id(raw: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]", "_", raw)
    s = re.sub(r"_{2,}", "_", s)
    s = s.strip("_.-")
    return s or "file"


def is_valid_input_file(path: Path) -> tuple[bool, str | None]:
    name = path.name
    if name.startswith("._"):         return False, "macos_appledouble_metadata"
    if name == ".DS_Store":           return False, "macos_ds_store"
    if name.startswith("."):          return False, "hidden_file"
    if not path.is_file():            return False, "not_regular_file"
    if path.stat().st_size == 0:      return False, "empty_file"
    suffix = path.suffix.lower()
    if suffix not in ALLOWED_SUFFIXES: return False, f"unsupported_suffix_{suffix}"
    return True, None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Phase 4: batch pipeline runner")
    p.add_argument("--input-dir", required=True, type=str)
    p.add_argument("--glob", default="*.jpeg,*.jpg,*.png,*.pdf", type=str)
    p.add_argument("--output-root", default="outputs_batch", type=str)
    p.add_argument("--skip-mineru-existing", default="true", type=str)
    p.add_argument("--render-back", default="false", type=str)
    p.add_argument("--coordinate-mode", default="full_slide", type=str,
                   choices=["full_slide", "content_crop"])
    p.add_argument("--image-fit-mode", default="contain", type=str,
                   choices=["contain", "stretch"])
    p.add_argument("--max-files", default=None, type=int)
    p.add_argument("--continue-on-error", default="true", type=str)
    p.add_argument("--clean-output", default="false", type=str)
    p.add_argument("--enable-phase5a", default="false", type=str)
    p.add_argument("--phase5-backend", default="mock", choices=["mock", "vlm"])
    p.add_argument("--phase5-provider", default=None, type=str)
    p.add_argument("--phase5-model", default=None, type=str)
    p.add_argument("--phase5-render-back", default="false", type=str)
    p.add_argument("--phase5-force-panel-border", default="false", type=str)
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

    input_dir = Path(args.input_dir).resolve()
    if not input_dir.is_dir():
        logger.error("Input directory not found: %s", input_dir)
        return 5

    out_root = Path(args.output_root).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    continue_on_error = _bool_arg(args.continue_on_error)

    # ---- Collect & filter input files ------------------------------------
    patterns = [p.strip() for p in args.glob.split(",")]
    raw_files: list[Path] = []
    for pat in patterns:
        raw_files.extend(sorted(input_dir.glob(pat)))
    raw_files = sorted(set(raw_files), key=lambda f: f.name)

    valid_inputs: list[Path] = []
    skipped_files: list[dict[str, str]] = []
    for fp in raw_files:
        ok, reason = is_valid_input_file(fp)
        if ok:
            valid_inputs.append(fp)
        else:
            skipped_files.append({"path": str(fp), "reason": reason})
            logger.info("[batch] skipped: %s (%s)", fp.name, reason)

    valid_inputs = sorted(valid_inputs, key=lambda f: f.name)

    total_discovered = len(raw_files)
    total_valid = len(valid_inputs)
    skipped_count = len(skipped_files)

    processing = valid_inputs[: args.max_files] if args.max_files else valid_inputs
    processing_count = len(processing)

    logger.info("[batch] discovered: %d → valid: %d (processing %d), skipped: %d",
                total_discovered, total_valid, processing_count, skipped_count)

    if not processing:
        logger.warning("[batch] no valid input files to process")
        return 0

    plog = PipelineLogger("batch", out_root / "batch_events.jsonl", verbose=args.verbose)
    t0 = _time.perf_counter()
    plog.event("batch", "start", discovered=total_discovered, valid=total_valid,
               processing=processing_count, skipped=skipped_count)

    # CSV columns (order)
    csv_keys = [
        "run_id", "input_path", "ok",
        "phase0_ok", "phase1_ok", "phase2_ok", "phase3_ok", "phase4_eval_ok",
        "phase0_status", "phase1_status", "phase2_status", "phase3_status", "phase4_eval_status",
        "eval_mode", "visual_eval_status",
        "pptx_exists", "slide_ir_elements", "textbox_count", "picture_count",
        "missing_asset_count", "failed_element_count",
        "bbox_out_of_bounds_count", "text_overflow_risk_count",
        "warning_count", "unknown_block_count", "unknown_block_types",
        "table_body_count", "table_body_kept_count", "table_body_dropped_count",
        "list_parent_replaced_count", "list_child_rendered_count",
        "quality_flags",
        "structure_score", "visual_score",
        "phase0_duration_ms", "phase1_duration_ms", "phase2_duration_ms",
        "phase3_duration_ms", "phase4_eval_duration_ms", "duration_ms",
        "slow_phase", "slow_phase_duration_ms",
        "first_failed_phase", "error_message",
        "output_dir", "pptx_path", "pipeline_report_path",
    ]

    results: list[dict] = []
    for fp in processing:
        run_id = _sanitize_run_id(fp.stem)
        per_run_root = out_root / run_id

        if _bool_arg(args.clean_output) and per_run_root.exists():
            import shutil
            shutil.rmtree(per_run_root, ignore_errors=True)

        logger.info("[batch] processing: %s (run_id=%s, out=%s)", fp.name, run_id, per_run_root)

        row: dict = {k: None for k in csv_keys}
        row["run_id"] = run_id
        row["input_path"] = str(fp)
        row["ok"] = False
        row["output_dir"] = str(per_run_root)
        row["pptx_path"] = str(per_run_root / f"{run_id}_v1.pptx")
        row["pipeline_report_path"] = str(per_run_root / "debug" / "07_pipeline_report.json")

        pt0 = _time.perf_counter()
        try:
            pipe_argv = [
                "--input", str(fp), "--run-id", run_id,
                "--output-root", str(per_run_root),
                "--skip-mineru-existing", args.skip_mineru_existing,
                "--render-back", args.render_back,
                "--stop-at", "eval",
                "--coordinate-mode", args.coordinate_mode,
                "--image-fit-mode", args.image_fit_mode,
                "--enable-layout-repair-agent", args.enable_layout_repair_agent,
                "--layout-repair-provider", args.layout_repair_provider,
                "--layout-repair-model", args.layout_repair_model,
                "--layout-repair-max-iter", str(args.layout_repair_max_iter),
                "--layout-repair-required", args.layout_repair_required,
            ]
            if args.verbose: pipe_argv.append("--verbose")
            run_one(pipe_argv)

            report_path = per_run_root / "debug" / "07_pipeline_report.json"
            if report_path.exists():
                rpt = json.loads(report_path.read_text(encoding="utf-8"))
                phases = rpt.get("phases", {})
                row["ok"] = rpt.get("ok", False)
                row["first_failed_phase"] = rpt.get("summary", {}).get("first_failed_phase")
                row["error_message"] = rpt.get("summary", {}).get("error_message")

                # Per-phase data + status
                for ph_key in ("phase0", "phase1", "phase2", "phase3", "phase4_eval"):
                    ph = phases.get(ph_key, {})
                    row[f"{ph_key}_ok"] = ph.get("ok")
                    row[f"{ph_key}_status"] = ph.get("status", "not_run")
                    row[f"{ph_key}_duration_ms"] = ph.get("duration_ms")

                # slow_phase
                dur_map = {ph: row.get(f"{ph}_duration_ms") or 0
                           for ph in ("phase0", "phase1", "phase2", "phase3", "phase4_eval")}
                if any(dur_map.values()):
                    slow = max(dur_map, key=dur_map.get)
                    row["slow_phase"] = slow
                    row["slow_phase_duration_ms"] = dur_map[slow]

                row["slide_ir_elements"] = phases.get("phase2", {}).get("slide_ir_element_count")
                row["bbox_out_of_bounds_count"] = phases.get("phase2", {}).get("bbox_out_of_bounds_count", 0)

                row["pptx_exists"] = phases.get("phase3", {}).get("pptx_exists", False)
                row["textbox_count"] = phases.get("phase3", {}).get("textbox_count")
                row["picture_count"] = phases.get("phase3", {}).get("picture_count")
                row["missing_asset_count"] = phases.get("phase3", {}).get("missing_asset_count", 0)
                row["failed_element_count"] = phases.get("phase3", {}).get("failed_element_count", 0)
                row["text_overflow_risk_count"] = phases.get("phase3", {}).get("text_overflow_risk_count", 0)

                row["structure_score"] = phases.get("phase4_eval", {}).get("structure_score")
                row["visual_score"] = phases.get("phase4_eval", {}).get("visual_score")
                row["eval_mode"] = phases.get("phase4_eval", {}).get("eval_mode")
                row["visual_eval_status"] = phases.get("phase4_eval", {}).get("visual_eval_status")

                # Phase 2 list fallback fields
                p2 = phases.get("phase2", {})
                row["list_parent_replaced_count"] = p2.get("list_parent_replaced_count")
                row["list_child_rendered_count"] = p2.get("list_child_rendered_count")

                # Phase 1 quality fields
                p1 = phases.get("phase1", {})
                row["warning_count"] = p1.get("warning_count")
                row["unknown_block_count"] = p1.get("unknown_block_count")
                row["unknown_block_types"] = json.dumps(p1.get("unknown_block_types", [])) if p1.get("unknown_block_types") else None
                row["table_body_count"] = p1.get("table_body_count")
                row["table_body_kept_count"] = p1.get("table_body_kept_count")
                row["table_body_dropped_count"] = p1.get("table_body_dropped_count")

                # quality_flags
                qf = phases.get("phase4_eval", {}).get("quality_flags", [])
                row["quality_flags"] = json.dumps(qf) if qf else None
        except Exception as exc:
            row["error_message"] = str(exc)
            row["first_failed_phase"] = "pipeline_crash"

        row["duration_ms"] = round((_time.perf_counter() - pt0) * 1000, 2)
        results.append(row)
        plog.event("file", "end", run_id=run_id, ok=row["ok"],
                   structure_score=row.get("structure_score"), duration_ms=row["duration_ms"])

        if not row["ok"] and not continue_on_error:
            break

    # Write batch report (P1-3: valid_input_count vs processing_count)
    batch_report = {
        "ok": all(r["ok"] for r in results),
        "input_dir": str(input_dir),
        "output_root": str(out_root),
        "total_discovered_files": total_discovered,
        "skipped_file_count": skipped_count,
        "valid_input_count": total_valid,
        "processing_count": processing_count,
        "success_count": sum(1 for r in results if r["ok"]),
        "failed_count": sum(1 for r in results if not r["ok"]),
        "continue_on_error": continue_on_error,
        "skipped_files": skipped_files,
        "results": results,
        "runs": results,
        "duration_ms": round((_time.perf_counter() - t0) * 1000, 2),
    }
    with open(out_root / "batch_report.json", "w", encoding="utf-8") as f:
        json.dump(batch_report, f, indent=2, ensure_ascii=False, default=str)

    # Write CSV
    csv_path = out_root / "batch_summary.csv"
    if results:
        with open(csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=csv_keys, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(results)

    plog.event("batch", "end", success=batch_report["success_count"], fail=batch_report["failed_count"])
    logger.info("[batch] done: %d ok, %d fail", batch_report["success_count"], batch_report["failed_count"])

    # v8.4: optionally run Phase5 after baseline
    phase5_summary = None
    if _bool_arg(args.enable_phase5a):
        logger.info("[batch] Phase5 enabled — launching run_phase5a_vlm_batch")
        run_ids_str = ",".join(r["run_id"] for r in results)
        phase5_cmd = [
            "--input-dir", args.input_dir,
            "--output-root", args.output_root,
            "--run-ids", run_ids_str,
            "--backend", args.phase5_backend,
            "--render-back", args.phase5_render_back,
            "--continue-on-error", args.continue_on_error,
            "--image-fit-mode", args.image_fit_mode,
            "--phase5-force-panel-border", args.phase5_force_panel_border,
        ]
        if args.phase5_provider: phase5_cmd += ["--provider", args.phase5_provider]
        if args.phase5_model: phase5_cmd += ["--model", args.phase5_model]
        if args.verbose: phase5_cmd.append("--verbose")

        from photo2slide.cli.run_phase5a_vlm_batch import main as run_phase5
        ret = run_phase5(phase5_cmd)
        # Read back Phase5 report for summary
        phase5_rpt_path = out_root / "phase5a_vlm_batch_report.json"
        if phase5_rpt_path.exists():
            phase5_rpt = json.loads(phase5_rpt_path.read_text(encoding="utf-8"))
            phase5_summary = {
                "phase5_enabled": True,
                "phase5_backend": args.phase5_backend,
                "phase5_ok": phase5_rpt.get("ok", False),
                "phase5_success_count": phase5_rpt.get("success_count", 0),
                "phase5_fail_count": phase5_rpt.get("fail_count", 0),
            }
            batch_report["phase5_summary"] = phase5_summary
            # Re-write batch report with Phase5 info
            with open(out_root / "batch_report.json", "w", encoding="utf-8") as f:
                json.dump(batch_report, f, indent=2, ensure_ascii=False, default=str)
        logger.info("[batch] Phase5 done: rc=%d", ret)

    summary = {"ok": batch_report["ok"], "total": processing_count,
               "success": batch_report["success_count"], "fail": batch_report["failed_count"]}
    if phase5_summary:
        summary["phase5_summary"] = phase5_summary
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if batch_report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
