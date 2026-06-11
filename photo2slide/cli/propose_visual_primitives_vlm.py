"""Phase 5A-2V CLI: VLM-assisted visual primitive proposal.

Usage (mock)::

    python -m photo2slide.cli.propose_visual_primitives_vlm \\
        --input-image outputs_batch_v2/3/debug/08_vlm_input_slide.png \\
        --slide-ir outputs_batch_v2/3/debug/05_slide_ir.json \\
        --output outputs_batch_v2/3/debug/08_visual_primitives.json \\
        --backend mock --verbose

Usage (real Kimi)::

    export P2S_VLM_API_KEY=sk-...
    python -m photo2slide.cli.propose_visual_primitives_vlm \\
        --input-image outputs_batch_v2/3/debug/08_vlm_input_slide.png \\
        --slide-ir outputs_batch_v2/3/debug/05_slide_ir.json \\
        --output outputs_batch_v2/3/debug/08_visual_primitives.json \\
        --raw-output outputs_batch_v2/3/debug/08_visual_primitives_vlm_raw.json \\
        --raw-text-output outputs_batch_v2/3/debug/08_visual_primitives_vlm_raw_text.txt \\
        --response-output outputs_batch_v2/3/debug/08_visual_primitives_vlm_response.json \\
        --backend vlm --provider kimi --model kimi-k2.5 --verbose
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)
except ImportError:
    pass

from photo2slide.phase5.vlm_visual_primitive_proposer import propose_and_validate
from photo2slide.schema.visual_primitive_ir import dump_visual_primitives

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Phase 5A-2V: VLM visual primitive proposal → VisualPrimitiveIR",
    )
    # I/O
    p.add_argument("--input-image", required=True, type=str)
    p.add_argument("--slide-ir", required=True, type=str)
    p.add_argument("--output", required=True, type=str)
    p.add_argument("--raw-output", default=None, type=str)
    p.add_argument("--raw-text-output", default=None, type=str)
    p.add_argument("--response-output", default=None, type=str)
    p.add_argument("--overlay", default=None, type=str)
    p.add_argument("--report", default=None, type=str)
    p.add_argument("--merge-output", default=None, type=str)
    p.add_argument("--merge-report", default=None, type=str)
    # Backend
    p.add_argument("--backend", default="mock", choices=["mock", "vlm"])
    p.add_argument("--provider", default=None, type=str)
    p.add_argument("--base-url", default=None, type=str)
    p.add_argument("--model", default=None, type=str)
    p.add_argument("--timeout", default=120.0, type=float)
    p.add_argument("--max-retries", default=1, type=int)
    p.add_argument("--temperature", default=None, type=float)
    # Misc
    p.add_argument("--run-id", default=None, type=str)
    p.add_argument("--min-confidence", default=0.5, type=float)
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

    # Resolve run_id
    run_id = args.run_id or slide_ir.get("run_id") or slide_ir.get("metadata", {}).get("run_id") or "vlm"

    # Build config — use unified key resolver (Fix 2: MOONSHOT_API_KEY)
    from photo2slide.phase5.vlm_client import _resolve_api_key
    api_key = _resolve_api_key()
    config: dict = {
        "provider": args.provider or os.getenv("P2S_VLM_PROVIDER", "kimi"),
        "base_url": args.base_url or os.getenv("P2S_VLM_BASE_URL"),
        "api_key": api_key,
        "model": args.model or os.getenv("P2S_VLM_MODEL"),
        "timeout": args.timeout,
        "max_retries": args.max_retries,
        "temperature": args.temperature,
    }

    # Check VLM config (Fix 2: mention both env var names)
    if args.backend == "vlm" and not api_key:
        logger.error("Missing Kimi API key. Set P2S_VLM_API_KEY or MOONSHOT_API_KEY.")
        return 10

    # P1-4: build prompt with SlideIR summary / forbidden regions
    from photo2slide.phase5.slide_ir_summarizer import summarise_slide_ir_for_vlm
    summary = summarise_slide_ir_for_vlm(slide_ir)
    prompt = _build_propose_prompt(summary)

    # Propose + validate
    try:
        raw, vp_ir, report = propose_and_validate(
            args.input_image, slide_ir=slide_ir,
            backend=args.backend, min_confidence=args.min_confidence,
            config=config, prompt=prompt,
        )
    except NotImplementedError as exc:
        logger.error("VLM backend not available: %s", exc)
        return 10
    except Exception as exc:
        logger.error("Proposal failed: %s", exc)
        return 99

    logger.info("[vlm-propose] backend=%s raw=%d kept=%d dropped=%d api_ok=%s parse_ok=%s",
                args.backend, report["raw_primitive_count"],
                report["kept_primitive_count"], report["dropped_primitive_count"],
                report.get("api_call_ok"), report.get("parse_ok"))

    out_dir = Path(args.output).parent
    out_dir.mkdir(parents=True, exist_ok=True)

    # Save raw proposal
    if args.raw_output:
        Path(args.raw_output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.raw_output).write_text(json.dumps(raw, indent=2, ensure_ascii=False, default=str))
        logger.info("[vlm-propose] raw: %s", args.raw_output)

    # Save raw text (model output text)
    raw_text = raw.get("_vlm_raw_text", "")
    if args.raw_text_output and raw_text:
        Path(args.raw_text_output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.raw_text_output).write_text(raw_text, encoding="utf-8")
        logger.info("[vlm-propose] raw text: %s", args.raw_text_output)

    # Save API response (sanitized)
    vlm_resp = raw.get("_vlm_response", {})
    if args.response_output and vlm_resp and args.backend == "vlm":
        Path(args.response_output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.response_output).write_text(json.dumps(vlm_resp, indent=2, ensure_ascii=False, default=str))
        logger.info("[vlm-propose] response: %s", args.response_output)

    # Write VisualPrimitiveIR (always override run_id from CLI or slide_ir)
    out_path = Path(args.output)
    vp_ir["run_id"] = run_id
    dump_visual_primitives(vp_ir, out_path)
    logger.info("[vlm-propose] wrote: %s", out_path)

    # Report
    report["run_id"] = run_id
    report["provider"] = config["provider"]
    report["model"] = config["model"] or os.getenv("P2S_VLM_MODEL", "kimi-k2.5")
    report_path = Path(args.report) if args.report else out_dir / "08_vlm_visual_proposal_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))

    # Overlay
    if args.overlay:
        _draw_vlm_overlay(args.input_image, vp_ir, args.overlay)

    # Optional merge
    merge_ok = True
    if args.merge_output:
        try:
            from photo2slide.phase5.visual_primitive_merge import merge_visual_primitives_into_slide_ir
            enriched, merge_rpt = merge_visual_primitives_into_slide_ir(slide_ir, vp_ir)
            from photo2slide.schema.slide_ir import dump_slide_ir
            dump_slide_ir(enriched, Path(args.merge_output))
            logger.info("[vlm-propose] merge output: %s", args.merge_output)
            if args.merge_report:
                Path(args.merge_report).parent.mkdir(parents=True, exist_ok=True)
                Path(args.merge_report).write_text(json.dumps(merge_rpt, indent=2, ensure_ascii=False, default=str))
            merge_ok = merge_rpt.get("ok", True)
        except Exception as exc:
            logger.warning("[vlm-propose] merge failed: %s", exc)
            merge_ok = False

    # Summary (Fix 4: return-code policy)
    visual_primitive_count = report["kept_primitive_count"]
    api_ok = report.get("api_call_ok", True)
    parse_ok = report.get("parse_ok", True)
    validator_ok = report.get("validator_ok", True)
    has_raw_text = bool(raw.get("_vlm_raw_text", ""))

    # System-level failures → non-zero exit
    system_error = False
    if args.backend == "vlm":
        if not api_ok:
            system_error = True
        elif not parse_ok:
            system_error = True
        elif not has_raw_text:
            system_error = True
            report["error_type"] = "raw_text_empty"

    summary = {
        "ok": report.get("ok", True) and merge_ok and api_ok and parse_ok and not system_error,
        "backend": args.backend,
        "provider": config["provider"],
        "model": config["model"] or os.getenv("P2S_VLM_MODEL", "?"),
        "run_id": run_id,
        "api_call_ok": api_ok,
        "parse_ok": parse_ok,
        "validator_ok": validator_ok,
        "system_error": system_error,
        "raw_primitive_count": report["raw_primitive_count"],
        "kept_primitive_count": report["kept_primitive_count"],
        "dropped_primitive_count": report["dropped_primitive_count"],
        "unsupported_primitive_count": report.get("unsupported_primitive_count", 0),
        "bbox_out_of_bounds_count": report.get("bbox_out_of_bounds_count", 0),
        "low_confidence_drop_count": report.get("low_confidence_drop_count", 0),
        "visual_primitive_count": visual_primitive_count,
        "output": str(out_path),
        "raw_output": args.raw_output,
        "raw_text_output": args.raw_text_output,
        "response_output": args.response_output,
        "overlay": args.overlay,
        "report": str(report_path),
        "merge_requested": args.merge_output is not None,
        "merge_ok": merge_ok,
        "merge_output": args.merge_output,
        "merge_report": args.merge_report,
    }
    print(json.dumps(summary, ensure_ascii=False, default=str))
    if system_error:
        return 20
    return 0  # tolerant: output generated → exit 0


def _build_propose_prompt(summary: list[dict]) -> str:
    """Build the VLM prompt with SlideIR summary / forbidden regions injected."""
    from pathlib import Path as _Path
    base_prompt_path = _Path(__file__).resolve().parent.parent / "prompts" / "kimi_visual_primitives.md"
    if base_prompt_path.exists():
        base = base_prompt_path.read_text(encoding="utf-8")
    else:
        base = "Propose visual primitives from this slide image. Return JSON only."

    if not summary:
        return base

    # Build forbidden-region context
    forbidden = [e for e in summary if e.get("is_forbidden_region")]
    other = [e for e in summary if not e.get("is_forbidden_region")]

    context = "\n\nExisting slide elements (context only — do NOT redraw internals):\n"
    for el in other[:20]:  # limit context size
        parts = [f"- {el.get('element_id', '?')}: {el.get('kind', '?')}"]
        if el.get("text"):
            parts.append(f"\"{el['text'][:80]}\"")
        if el.get("bbox_px"):
            b = el["bbox_px"]
            parts.append(f"bbox_px=[{b['x']:.0f},{b['y']:.0f},{b['x']+b['w']:.0f},{b['y']+b['h']:.0f}]")
        context += " ".join(parts) + "\n"

    if forbidden:
        context += "\nForbidden regions (do NOT propose primitives inside these):\n"
        for el in forbidden:
            parts = [f"- {el.get('element_id', '?')}: {el.get('kind', '?')} {el.get('asset_type', '')}"]
            if el.get("bbox_px"):
                b = el["bbox_px"]
                parts.append(f"bbox_px=[{b['x']:.0f},{b['y']:.0f},{b['x']+b['w']:.0f},{b['y']+b['h']:.0f}]")
            context += " ".join(parts) + "\n"

    return base + context


def _draw_vlm_overlay(image_path: str, vp_ir: dict, output_path: str) -> None:
    from PIL import Image, ImageDraw, ImageFont
    img = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 9)
    except Exception:
        font = ImageFont.load_default()
    ow, oh = 1280, 720
    sw, sh = 13.333333, 7.5
    sx, sy = ow / sw if sw > 0 else 1, oh / sh if sh > 0 else 1
    colors = {"rect": (0, 255, 200), "ellipse": (255, 200, 0),
              "line": (100, 200, 255), "roundRect": (200, 150, 255)}
    for p in vp_ir.get("primitives", []):
        ptype = p.get("primitive_type", "?")
        color = colors.get(ptype, (200, 200, 200))
        if ptype == "line":
            start = p.get("start", {}); end = p.get("end", {})
            sx0, sy0 = int(start.get("x", 0) * sx), int(start.get("y", 0) * sy)
            ex0, ey0 = int(end.get("x", 0) * sx), int(end.get("y", 0) * sy)
            draw.line([(sx0, sy0), (ex0, ey0)], fill=color, width=2)
        else:
            bbox = p.get("bbox", {})
            x0 = max(0, int(bbox.get("x", 0) * sx)); y0 = max(0, int(bbox.get("y", 0) * sy))
            x1 = min(ow, int((bbox.get("x", 0) + bbox.get("w", 1)) * sx))
            y1 = min(oh, int((bbox.get("y", 0) + bbox.get("h", 1)) * sy))
            if x0 >= x1 or y0 >= y1: continue
            draw.rectangle([x0, y0, x1, y1], outline=color, width=2)
            label = f"{p.get('id','?')} {p.get('role','')}"[:28]
            draw.text((x0, max(0, y0 - 11)), label, fill=color, font=font)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path)
    logger.info("[vlm-propose] overlay: %s", output_path)


if __name__ == "__main__":
    sys.exit(main())
