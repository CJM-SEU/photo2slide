"""Phase 5A-2V CLI: Prepare normalized 1280×720 slide image for VLM input.

Usage::

    python -m photo2slide.cli.prepare_vlm_visual_input \\
        --input-image Raw_photos/3.jpeg \\
        --slide-ir outputs_batch_v2/3/debug/05_slide_ir.json \\
        --crop-info outputs_batch_v2/3/debug/03_crop_info.json \\
        --output outputs_batch_v2/3/debug/08_vlm_input_slide.png \\
        --overlay-output outputs_batch_v2/3/debug/08_vlm_input_slide_with_boxes.png \\
        --report outputs_batch_v2/3/debug/08_vlm_input_report.json \\
        --verbose
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from photo2slide.phase5.vlm_visual_input import (
    prepare_vlm_input_image, draw_vlm_input_overlay,
)

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Phase 5A-2V: Prepare VLM input image")
    p.add_argument("--input-image", required=True, type=str)
    p.add_argument("--slide-ir", required=True, type=str)
    p.add_argument("--crop-info", default=None, type=str)
    p.add_argument("--output", required=True, type=str)
    p.add_argument("--overlay-output", default=None, type=str)
    p.add_argument("--report", default=None, type=str)
    p.add_argument("--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stderr)

    si_path = Path(args.slide_ir)
    if not si_path.exists():
        logger.error("SlideIR not found: %s", si_path)
        return 5

    slide_ir = json.loads(si_path.read_text(encoding="utf-8"))

    crop_info = None
    if args.crop_info:
        cp = Path(args.crop_info)
        if cp.exists():
            crop_info = json.loads(cp.read_text(encoding="utf-8"))

    # Generate normalized image
    img, report = prepare_vlm_input_image(args.input_image, slide_ir, crop_info)

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    logger.info("[vlm-input] wrote: %s (%dx%d)", out_path, img.width, img.height)
    report["output_image"] = str(out_path)
    report["output_size"] = [img.width, img.height]

    # Overlay with bboxes
    if args.overlay_output:
        overlay = draw_vlm_input_overlay(img, slide_ir)
        overlay_path = Path(args.overlay_output)
        overlay_path.parent.mkdir(parents=True, exist_ok=True)
        overlay.save(overlay_path)
        logger.info("[vlm-input] overlay: %s", overlay_path)
        report["overlay_image"] = str(overlay_path)
        report["bbox_overlay_count"] = len(slide_ir.get("elements", []))

    # Report
    report_path = Path(args.report) if args.report else out_path.parent / "08_vlm_input_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    logger.info("[vlm-input] report: %s", report_path)

    summary = {"ok": report.get("ok", False), "size": report.get("output_size")}
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
