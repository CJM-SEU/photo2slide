"""Phase 5A-1 CLI: merge visual primitives into SlideIR.

Usage::

    python -m photo2slide.cli.apply_visual_primitives \\
        --slide-ir tests/fixtures/slide_ir/empty_slide.json \\
        --visual-primitives tests/fixtures/visual_primitives/simple_shapes.json \\
        --output /tmp/08_visual_enriched_slide_ir.json \\
        --report /tmp/08_visual_enrichment_report.json \\
        --verbose

Return-code policy (P1 fix):

    non-strict (default):
        - File-level errors (missing input, invalid JSON, SlideIR validation
          failure) → non-zero
        - Primitive-level issues (unsupported / OOB / invalid) are dropped,
          output + report are still generated, and exit code is 0.

    --strict:
        - Same as non-strict, BUT exit code is non-zero when any primitive
          is dropped or report.ok is false.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from photo2slide.phase5.visual_primitive_merge import merge_visual_primitives_into_slide_ir
from photo2slide.schema.slide_ir import validate_slide_ir, dump_slide_ir

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Phase 5A-1: Merge visual primitives → SlideIR shape elements",
    )
    p.add_argument("--slide-ir", required=True, type=str)
    p.add_argument("--visual-primitives", required=True, type=str)
    p.add_argument("--output", required=True, type=str)
    p.add_argument("--report", default=None, type=str,
                   help="Report path (default: <output-dir>/08_visual_enrichment_report.json)")
    p.add_argument("--strict", action="store_true",
                   help="Return non-zero if any primitive is dropped or report.ok is false")
    p.add_argument("--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stderr)

    si_path = Path(args.slide_ir)
    vp_path = Path(args.visual_primitives)
    out_path = Path(args.output)
    report_path = (
        Path(args.report)
        if args.report
        else out_path.parent / "08_visual_enrichment_report.json"
    )

    # ---- Load SlideIR ----------------------------------------------------
    try:
        slide_ir = json.loads(si_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        logger.error("Failed to load SlideIR: %s — %s", si_path, exc)
        return 5

    # ---- Load visual primitives ------------------------------------------
    try:
        visual_prims = json.loads(vp_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        logger.error("Failed to load visual primitives: %s — %s", vp_path, exc)
        return 5

    # ---- Merge (drops unsupported / OOB / invalid internally) ------------
    enriched, report = merge_visual_primitives_into_slide_ir(slide_ir, visual_prims)

    # ---- Validate enriched SlideIR (file-level error) --------------------
    si_errors = validate_slide_ir(enriched)
    if si_errors:
        logger.warning("Enriched SlideIR validation: %s", "; ".join(si_errors))
        report["validation_errors"] = si_errors
        # A SlideIR failing structural validation is a hard error regardless
        # of strict/non-strict — the output would be unusable.
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))
        logger.error("Enriched SlideIR is structurally invalid — aborting")
        return 2

    # ---- Write output ----------------------------------------------------
    dump_slide_ir(enriched, out_path)
    logger.info("[vp-merge] wrote: %s (%d elements)", out_path, report["output_element_count"])

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    logger.info("[vp-merge] report: %s", report_path)

    summary = {
        "ok": report["ok"],
        "shape_count": report["shape_element_count"],
        "dropped": report["dropped_primitive_count"],
        "output_elements": report["output_element_count"],
    }
    print(json.dumps(summary, ensure_ascii=False))

    # ---- Return-code policy (P1) -----------------------------------------
    if args.strict:
        # strict: report.ok reflects whether any primitive was dropped
        return 0 if report.get("ok") else 1
    else:
        # non-strict: output was generated successfully → exit 0
        return 0


if __name__ == "__main__":
    sys.exit(main())
