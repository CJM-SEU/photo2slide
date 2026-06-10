"""Phase 5A-2 CLI: CV-based visual primitive detector.

Usage::

    python -m photo2slide.cli.detect_visual_primitives \\
        --input-image Raw_photos/3.jpeg \\
        --slide-ir outputs_batch_v2/3/debug/05_slide_ir.json \\
        --raw-regions outputs_batch_v2/3/debug/01_raw_regions.json \\
        --crop-info outputs_batch_v2/3/debug/03_crop_info.json \\
        --output outputs_batch_v2/3/debug/08_visual_primitives.json \\
        --overlay outputs_batch_v2/3/debug/08_visual_primitives_overlay.png \\
        --report outputs_batch_v2/3/debug/08_visual_detection_report.json \\
        --verbose
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from photo2slide.phase5.visual_primitive_detector import detect_visual_primitives
from photo2slide.schema.visual_primitive_ir import dump_visual_primitives

logger = logging.getLogger(__name__)


def _bool_arg(value: str) -> bool:
    return value.strip().lower() in ("true", "1", "yes", "y", "on")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Phase 5A-2: CV visual primitive detector → VisualPrimitiveIR",
    )
    p.add_argument("--input-image", required=True, type=str)
    p.add_argument("--slide-ir", required=True, type=str)
    p.add_argument("--raw-regions", default=None, type=str)
    p.add_argument("--crop-info", default=None, type=str)
    p.add_argument("--output", required=True, type=str)
    p.add_argument("--overlay", default=None, type=str)
    p.add_argument("--report", default=None, type=str)
    p.add_argument("--merge-output", default=None, type=str)
    p.add_argument("--merge-report", default=None, type=str)
    p.add_argument("--min-confidence", default=0.45, type=float)
    p.add_argument("--detect-rects", default="true", type=str)
    p.add_argument("--detect-lines", default="true", type=str)
    p.add_argument("--detect-ellipses", default="true", type=str)
    p.add_argument("--detect-filled-rects", default="true", type=str)
    p.add_argument("--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stderr)

    # Load inputs
    slide_ir_path = Path(args.slide_ir)
    if not slide_ir_path.exists():
        logger.error("SlideIR not found: %s", slide_ir_path)
        return 5

    slide_ir = json.loads(slide_ir_path.read_text(encoding="utf-8"))

    raw_regions = None
    if args.raw_regions:
        rp = Path(args.raw_regions)
        if rp.exists():
            raw_regions = json.loads(rp.read_text(encoding="utf-8"))

    crop_info = None
    if args.crop_info:
        cp = Path(args.crop_info)
        if cp.exists():
            crop_info = json.loads(cp.read_text(encoding="utf-8"))

    # Config
    config = {
        "min_confidence": args.min_confidence,
        "detect_rects": _bool_arg(args.detect_rects),
        "detect_lines": _bool_arg(args.detect_lines),
        "detect_ellipses": _bool_arg(args.detect_ellipses),
        "detect_filled_rects": _bool_arg(args.detect_filled_rects),
    }

    # Detect
    logger.info("[vp-detect] input: %s", args.input_image)
    vp_ir, report = detect_visual_primitives(
        args.input_image, slide_ir, raw_regions, crop_info, config=config,
    )
    logger.info("[vp-detect] primitives: %d kept, %d dropped",
                report.get("kept_primitive_count", 0),
                report.get("dropped_primitive_count", 0))

    # Write output
    out_path = Path(args.output)
    dump_visual_primitives(vp_ir, out_path)
    logger.info("[vp-detect] wrote: %s", out_path)

    # Write report
    report_path = Path(args.report) if args.report else out_path.parent / "08_visual_detection_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    logger.info("[vp-detect] report: %s", report_path)

    # Overlay
    if args.overlay:
        _draw_overlay(args.input_image, vp_ir, args.overlay)

    # Optional merge into SlideIR
    if args.merge_output:
        try:
            from photo2slide.phase5.visual_primitive_merge import merge_visual_primitives_into_slide_ir
            enriched, merge_rpt = merge_visual_primitives_into_slide_ir(slide_ir, vp_ir)
            from photo2slide.schema.slide_ir import dump_slide_ir
            dump_slide_ir(enriched, Path(args.merge_output))
            logger.info("[vp-detect] merge output: %s", args.merge_output)
            if args.merge_report:
                Path(args.merge_report).parent.mkdir(parents=True, exist_ok=True)
                Path(args.merge_report).write_text(json.dumps(merge_rpt, indent=2, ensure_ascii=False, default=str))
        except Exception as exc:
            logger.warning("[vp-detect] merge failed: %s", exc)

    summary = {
        "ok": report.get("ok", False),
        "kept": report.get("kept_primitive_count", 0),
        "dropped": report.get("dropped_primitive_count", 0),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if report.get("ok") else 1


def _draw_overlay(image_path: str, vp_ir: dict, output_path: str) -> None:
    """Draw detected primitives on the source image."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 9)
    except Exception:
        font = ImageFont.load_default()
    src_w, src_h = img.size

    # Build reverse mapping from slide → source px using metadata
    colors = {"rect": (0, 255, 200), "ellipse": (255, 200, 0),
              "line": (100, 200, 255), "roundRect": (200, 150, 255)}

    for p in vp_ir.get("primitives", []):
        ptype = p.get("primitive_type", "?")
        meta = p.get("metadata", {})
        color = colors.get(ptype, (200, 200, 200))

        if ptype == "line":
            ssp = meta.get("start_source_px", meta.get("start_source_px", []))
            esp = meta.get("end_source_px", [])
            if ssp and esp and len(ssp) == 2 and len(esp) == 2:
                draw.line([(int(ssp[0]), int(ssp[1])), (int(esp[0]), int(esp[1]))],
                          fill=color, width=2)
            continue

        bbx = meta.get("bbox_source_px", [])
        if bbx and len(bbx) == 4:
            x0 = max(0, int(bbx[0])); y0 = max(0, int(bbx[1]))
            x1 = min(src_w, int(bbx[2])); y1 = min(src_h, int(bbx[3]))
            if x0 < x1 and y0 < y1:
                draw.rectangle([x0, y0, x1, y1], outline=color, width=2)
                label = f"{p.get('id','?')} {ptype}/{p.get('role','')}"[:32]
                draw.text((x0, max(0, y0-12)), label, fill=color, font=font)

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path)
    logger.info("[vp-detect] overlay: %s", output_path)


if __name__ == "__main__":
    sys.exit(main())
