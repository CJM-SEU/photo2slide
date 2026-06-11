"""Phase 3 CLI: SlideIR → editable 16:9 PPTX Renderer.

Usage::

    python -m photo2slide.cli.render_pptx \\
        --slide-ir outputs/debug/05_slide_ir.json \\
        --manifest outputs/mineru/12/manifest.json \\
        --output outputs/12_v1.pptx \\
        --debug-dir outputs/debug \\
        --render-back true \\
        --verbose
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time as _time
from pathlib import Path

try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)
except ImportError:
    pass

from photo2slide.render.pptx_renderer import PptxRenderer, PptxRenderConfig
from photo2slide.utils.pipeline_logger import PipelineLogger


def _bool_arg(value: str) -> bool:
    return value.strip().lower() in ("true", "1", "yes", "y", "on")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Phase 3: SlideIR → editable 16:9 PPTX",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--slide-ir", required=True, type=str)
    p.add_argument("--manifest", default=None, type=str)
    p.add_argument("--output", default="outputs/reconstructed.pptx", type=str)
    p.add_argument("--debug-dir", default="outputs/debug", type=str)
    p.add_argument("--allow-non-16-9", default="false", type=str)
    p.add_argument("--default-font-face", default="Arial", type=str)
    p.add_argument("--render-back", default="true", type=str)
    p.add_argument("--render-back-required", default="false", type=str,
                   help="Fail the pipeline if render-back fails (default: false)")
    p.add_argument("--image-fit-mode", default="contain", type=str,
                   choices=["contain", "stretch"])
    p.add_argument("--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stderr)
    for noisy in ("PIL", "PIL.Image", "urllib3", "requests"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    slide_ir_path = Path(args.slide_ir)
    manifest_path = Path(args.manifest) if args.manifest else None
    output_path = Path(args.output)
    debug_dir = Path(args.debug_dir)

    # Pipeline logger
    plog = PipelineLogger("phase3", debug_dir / "phase3_pipeline.jsonl", verbose=args.verbose)
    t0 = _time.perf_counter()

    config = PptxRenderConfig(
        slide_ir_path=slide_ir_path,
        manifest_path=manifest_path,
        output_path=output_path,
        debug_dir=debug_dir,
        allow_non_16_9=_bool_arg(args.allow_non_16_9),
        default_font_face=args.default_font_face,
        image_fit_mode=args.image_fit_mode,
    )

    renderer = PptxRenderer(config)
    renderer.plog = plog  # wire granular logging
    render_back_required = _bool_arg(args.render_back_required)

    try:
        plog.event("phase3", "start", slide_ir=str(slide_ir_path), output=str(output_path))
        report = renderer.run()
        pptx_saved = output_path.exists()
    except (FileNotFoundError, ValueError) as exc:
        plog.error("phase3", str(exc), exc=exc)
        logging.error("Error: %s", exc)
        return 5
    except Exception as exc:
        plog.error("phase3", str(exc), exc=exc)
        logging.error("Unexpected error: %s", exc, exc_info=args.verbose)
        return 99

    # Log summary
    logger = logging.getLogger(__name__)
    logger.info("[render] output pptx: %s", report["output_pptx"])
    logger.info("[render] text: %d", report.get("text_element_count", 0))
    logger.info("[render] images: %d", report.get("image_element_count", 0))
    logger.info("[render] missing assets: %d", report.get("missing_asset_count", 0))

    # -- Render-back  (P1-3: non-required by default) -----------------------
    render_back_ok = False
    if _bool_arg(args.render_back):
        with plog.timer("render_back"):
            from photo2slide.render.render_to_png import render_pptx_to_png
            render_png = debug_dir / "06_rendered_pptx.png"
            rb_result = render_pptx_to_png(output_path, render_png, work_dir=debug_dir)

        render_back_ok = rb_result["ok"]
        report["outputs"]["rendered_png"] = str(render_png)
        report["render_back"] = rb_result

        if rb_result["ok"]:
            plog.event("render_back", "summary", ok=True, png=str(render_png))
            logger.info("[render] render-back: %s", render_png)

            # P0-2: overlay on rendered PNG base
            with plog.timer("draw_render_overlay"):
                try:
                    from photo2slide.debug.draw_region_stages import draw_slide_ir_overlay_on_image
                    overlay_png = debug_dir / "06_render_overlay.png"
                    draw_slide_ir_overlay_on_image(slide_ir_path, render_png, overlay_png)
                    report["outputs"]["render_overlay"] = str(overlay_png)
                    report["render_overlay"] = {"ok": True, "path": str(overlay_png), "base": "rendered_png"}
                    logger.info("[render] overlay: %s", overlay_png)
                except Exception as exc:
                    plog.warning("draw_render_overlay", str(exc))
                    report["outputs"]["render_overlay"] = None
                    report["render_overlay"] = {"ok": False, "path": None, "base": "rendered_png", "error": str(exc)}
            plog.event("draw_render_overlay", "summary",
                       base=report["render_overlay"].get("base", "?"),
                       ok=report["render_overlay"].get("ok", False))
        else:
            plog.warning("render_back", rb_result.get("error", "unknown error"))
            report["outputs"]["rendered_png"] = None

            # Fallback: overlay on blank canvas
            with plog.timer("draw_render_overlay_fallback"):
                try:
                    from photo2slide.debug.draw_region_stages import draw_slide_ir_overlay
                    overlay_png = debug_dir / "06_render_overlay.png"
                    draw_slide_ir_overlay(slide_ir_path, overlay_png)
                    report["outputs"]["render_overlay"] = str(overlay_png)
                    report["render_overlay"] = {"ok": True, "path": str(overlay_png),
                                                 "base": "blank_canvas",
                                                 "warning": "rendered png not available"}
                except Exception as exc:
                    plog.warning("draw_render_overlay", str(exc))
                    report["outputs"]["render_overlay"] = None
                    report["render_overlay"] = {"ok": False, "path": None, "base": "blank_canvas", "error": str(exc)}
            plog.event("draw_render_overlay_fallback", "summary",
                       base=report["render_overlay"].get("base", "blank_canvas"),
                       ok=report["render_overlay"].get("ok", False))

    # P1-3 / P1-4: ok logic respects render-back-required
    pptx_ok = report.get("ok", True)
    if render_back_required and not render_back_ok:
        report["ok"] = False
        plog.warning("phase3", "render_back_required=true but render-back failed")
    else:
        # pptx_ok already derived from failed_element_count + validation_errors
        report["ok"] = pptx_ok

    # Rewrite report with render-back info
    with open(debug_dir / "06_render_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False, default=str)

    # Final pipeline log
    duration_ms = (_time.perf_counter() - t0) * 1000.0
    plog.event("phase3", "end", duration_ms=round(duration_ms, 2),
               ok=report["ok"], elements=report.get("rendered_element_count", 0))

    summary = {
        "ok": report.get("ok"),
        "pptx": report["output_pptx"],
        "elements": report.get("rendered_element_count"),
        "text": report.get("text_element_count"),
        "images": report.get("image_element_count"),
        "missing_assets": report.get("missing_asset_count"),
    }
    print(json.dumps(summary, ensure_ascii=False, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
