"""Phase 2 CLI: RawRegionIR → filtered → cropped → merged → SlideIR.

Usage::

    python -m photo2slide.cli.prepare_slide_ir \\
        --manifest outputs/mineru/12/manifest.json \\
        --regions outputs/debug/01_raw_regions.json \\
        --phase1-stats outputs/debug/01_adapter_stats.json \\
        --output-dir outputs/debug \\
        --slide-width 13.333333 \\
        --slide-height 7.5 \\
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


def _bool_arg(value: str) -> bool:
    return value.strip().lower() in ("true", "1", "yes", "y", "on")


from photo2slide.region.filter_regions import filter_regions
from photo2slide.preprocess.content_crop import (
    compute_content_bbox, build_crop_info, apply_crop_norm,
)
from photo2slide.preprocess.coord_mapper import map_all_regions
from photo2slide.region.merge_regions import merge_regions
from photo2slide.region.assign_policy import assign_policies
from photo2slide.schema.slide_ir import validate_slide_ir, dump_slide_ir
from photo2slide.utils.pipeline_logger import PipelineLogger

logger = logging.getLogger(__name__)

SLIDE_ASPECT = 16.0 / 9.0
ASPECT_TOLERANCE = 1e-3


def _check_aspect(w: float, h: float) -> bool:
    return abs(w / h - SLIDE_ASPECT) <= ASPECT_TOLERANCE


# ---------------------------------------------------------------------------
# Robust path resolution (Fix P0-2)
# ---------------------------------------------------------------------------


def _resolve_manifest_path(path_value: str, manifest_dir: Path) -> Path:
    """Resolve a path stored in manifest.json relative to *manifest_dir*."""
    p = Path(path_value)
    if p.is_absolute() and p.exists():
        return p
    cwd_candidate = Path.cwd() / path_value
    if cwd_candidate.exists():
        return cwd_candidate
    rel_candidate = manifest_dir / path_value
    if rel_candidate.exists():
        return rel_candidate
    return rel_candidate


def _resolve_source_image(manifest: dict, manifest_dir: Path) -> Path | None:
    """Find the source image robustly, using *manifest_dir* as the anchor."""
    inputs = manifest.get("input", {})
    outputs = manifest.get("outputs", {})

    input_rel = inputs.get("path")
    if input_rel:
        for cand in [
            _resolve_manifest_path(input_rel, manifest_dir),
            manifest_dir / input_rel,
            Path.cwd() / input_rel,
        ]:
            if cand.exists():
                return cand

    file_name = inputs.get("file_name")
    if file_name:
        for cand in [
            manifest_dir / "input" / file_name,
            manifest_dir / file_name,
            Path.cwd() / "Raw_photos" / file_name,
            Path.cwd() / file_name,
        ]:
            if cand.exists():
                return cand

    return None


def _resolve_source_image_size(
    manifest: dict,
    manifest_dir: Path,
    phase1_stats: dict | None,
) -> list[int] | None:
    """Resolve source image size from phase1_stats or by reading the image."""
    # 1) From phase1_stats
    if phase1_stats:
        sis = phase1_stats.get("source_image_size")
        if sis and len(sis) == 2:
            return [int(sis[0]), int(sis[1])]

    # 2) From actual image file via PIL
    source_img = _resolve_source_image(manifest, manifest_dir)
    if source_img and source_img.exists():
        try:
            from PIL import Image
            img = Image.open(source_img)
            return list(img.size)
        except Exception:
            pass

    return None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Phase 2: Prepare 16:9 SlideIR from Phase 1 RawRegionIR",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--manifest", required=True, type=str)
    p.add_argument("--regions", default="outputs/debug/01_raw_regions.json", type=str)
    p.add_argument("--phase1-stats", default=None, type=str)
    p.add_argument("--output-dir", default="outputs/debug", type=str)
    p.add_argument("--slide-width", default=13.333333, type=float)
    p.add_argument("--slide-height", default=7.5, type=float)
    p.add_argument("--allow-non-16-9", default="false", type=str)
    p.add_argument("--drop-header-footer", default="true", type=str)
    p.add_argument("--crop-to-content", default="false", type=str)
    p.add_argument("--coordinate-mode", default="full_slide", type=str,
                   choices=["full_slide", "content_crop"])
    p.add_argument("--fit-mode", default="contain", type=str,
                   choices=["contain", "fill"])
    p.add_argument("--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stderr)
    for noisy in ("PIL", "PIL.Image", "urllib3", "requests"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    # Validate slide dimensions
    sw = args.slide_width
    sh = args.slide_height
    if not _check_aspect(sw, sh) and not _bool_arg(args.allow_non_16_9):
        logger.error("Slide %.6f x %.6f not 16:9. Use --allow-non-16-9.", sw, sh)
        return 2

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Pipeline logger
    from photo2slide.utils.pipeline_logger import PipelineLogger
    plog = PipelineLogger("phase2", out_dir / "phase2_pipeline.jsonl", verbose=args.verbose)
    t0 = _time.perf_counter()
    plog.event("phase2", "start", manifest=str(args.manifest), output_dir=str(out_dir))

    # -- Load inputs ----------------------------------------------------------
    manifest_path = Path(args.manifest)
    manifest_dir = manifest_path.parent
    regions_path = Path(args.regions)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_regions = json.loads(regions_path.read_text(encoding="utf-8"))

    logger.info("[phase2] input regions: %d", len(raw_regions))

    # -- Resolve page_size ----------------------------------------------------
    page_size: list[float] = [368.0, 276.0]
    p1s: dict | None = None
    if args.phase1_stats:
        try:
            p1s = json.loads(Path(args.phase1_stats).read_text(encoding="utf-8"))
            if "page_size" in p1s:
                page_size = p1s["page_size"]
        except Exception:
            pass

    # Try from first region's metadata
    if raw_regions:
        meta_ps = raw_regions[0].get("metadata", {}).get("page_size")
        if meta_ps:
            page_size = meta_ps

    # -- Resolve source image size (Fix P0-4) ---------------------------------
    source_img_size = _resolve_source_image_size(manifest, manifest_dir, p1s)
    if source_img_size is None:
        logger.warning("[phase2] could not determine source image size")
        # P1-2: use None, not [0,0]

    drop_hf = _bool_arg(args.drop_header_footer)

    # v8.3: coordinate_mode takes precedence; --crop-to-content is a backward-compat alias
    coordinate_mode = args.coordinate_mode
    crop_explicit = _bool_arg(args.crop_to_content)
    if crop_explicit and coordinate_mode == "full_slide":
        logger.warning("[phase2] --crop-to-content=true ignored: --coordinate-mode=full_slide takes precedence")
        crop_enabled = False
    elif not crop_explicit and coordinate_mode == "content_crop":
        crop_enabled = True
    elif coordinate_mode == "full_slide":
        crop_enabled = False
    else:
        crop_enabled = True

    aspect_label = "16:9" if _check_aspect(sw, sh) else f"{sw/sh:.4f}"

    # -- Step 1: Filter ------------------------------------------------------
    with plog.timer("filter_regions"):
        kept, dropped, filter_report = filter_regions(
            raw_regions, drop_header_footer=drop_hf, page_size=page_size,
        )
    plog.event("filter_regions", "summary", kept=len(kept), dropped=len(dropped))
    logger.info("[phase2] kept regions: %d", len(kept))

    # P0-1: full region dicts for both kept and dropped
    all_filtered = kept + dropped

    with open(out_dir / "02_filtered_regions.json", "w", encoding="utf-8") as f:
        json.dump(all_filtered, f, indent=2, ensure_ascii=False, default=str)
    with open(out_dir / "02_filter_report.json", "w", encoding="utf-8") as f:
        json.dump(filter_report, f, indent=2, ensure_ascii=False)

    # -- Step 2: Content crop / full_slide coordinate base ------------------
    plog.event("content_crop", "start")
    if crop_enabled:
        raw_cb = compute_content_bbox(kept, page_size=page_size)
        content_bbox_mineru = [raw_cb["x0"], raw_cb["y0"], raw_cb["x1"], raw_cb["y1"]]
        crop_info = build_crop_info(
            crop_to_content=True,
            page_size=page_size,
            content_bbox_mineru=content_bbox_mineru,
            padding_ratio=0.02,
            slide_width=sw, slide_height=sh,
            aspect_ratio_label=aspect_label,
        )
        crop_info["coordinate_mode"] = "content_crop"
    else:
        # v8.3: full_slide mode — use entire page as coordinate base
        content_bbox_mineru = [0.0, 0.0, float(page_size[0]), float(page_size[1])]
        crop_info = build_crop_info(
            crop_to_content=False,
            page_size=page_size,
            content_bbox_mineru=content_bbox_mineru,
            padding_ratio=0.0,
            slide_width=sw, slide_height=sh,
            aspect_ratio_label=aspect_label,
        )
        crop_info["coordinate_mode"] = "full_slide"
        crop_info["mineru_page_bbox"] = [0.0, 0.0, float(page_size[0]), float(page_size[1])]
        crop_info["mineru_page_size"] = [float(page_size[0]), float(page_size[1])]
        crop_info["source_image_size"] = source_img_size or [int(page_size[0]), int(page_size[1])]
        crop_info["crop_bbox_source"] = "full_slide_mineru_page_bbox"
        crop_info["note"] = "full_slide mode uses the full MinerU page coordinate system, which may differ from source image pixel size."
        crop_info["reason"] = "Raw_photos is already a full PPT page after preprocessing"

    kept = apply_crop_norm(kept, content_bbox_mineru)
    plog.event("content_crop", "end", content_bbox=content_bbox_mineru,
               crop_to_content=crop_info.get("crop_to_content"))
    logger.info("[phase2] content bbox: %s", content_bbox_mineru)

    with open(out_dir / "03_cropped_regions.json", "w", encoding="utf-8") as f:
        json.dump(kept, f, indent=2, ensure_ascii=False, default=str)
    with open(out_dir / "03_crop_info.json", "w", encoding="utf-8") as f:
        json.dump(crop_info, f, indent=2, ensure_ascii=False)

    # -- Step 3: Coordinate mapping ------------------------------------------
    kept = map_all_regions(kept, content_bbox_mineru, sw, sh, args.fit_mode)

    # -- Step 4: Merge -------------------------------------------------------
    merged, merge_report = merge_regions(kept)
    merged = assign_policies(merged)

    with open(out_dir / "04_merged_regions.json", "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2, ensure_ascii=False, default=str)
    with open(out_dir / "04_merge_report.json", "w", encoding="utf-8") as f:
        json.dump(merge_report, f, indent=2, ensure_ascii=False)

    # -- Step 5: Build SlideIR -----------------------------------------------
    elements: list[dict[str, Any]] = []
    el_counter = 0
    bbox_oob = 0
    missing_asset = 0
    slide_warnings: list[dict[str, Any]] = []

    for region in merged:
        rp = region.get("render_policy", "debug_only")
        if rp in ("drop", "debug_only"):
            continue

        el_counter += 1
        eid = f"el_{el_counter:04d}"
        kind = "image" if rp == "image_asset" else "text"

        bbox_slide = region.get("bbox_slide", {"x": 0, "y": 0, "w": 0, "h": 0})
        bx, by, bw, bh = bbox_slide["x"], bbox_slide["y"], bbox_slide["w"], bbox_slide["h"]

        if bx < -0.001 or by < -0.001 or bx + bw > sw + 0.001 or by + bh > sh + 0.001:
            bbox_oob += 1
            slide_warnings.append({
                "type": "bbox_out_of_bounds",
                "element_id": eid, "source_region_id": region["id"],
                "bbox_slide": bbox_slide, "slide_size": [sw, sh],
            })

        el: dict[str, Any] = {
            "id": eid,
            "source_region_id": region["id"],
            "kind": kind,
            "text": region.get("text") if kind == "text" else None,
            "bbox": bbox_slide,
            "policy": rp,
            "style": {"font_size": None, "font_face": None, "bold": None, "color": None},
            "metadata": {
                "source_type": region.get("source_type"),
                "region_type": region.get("region_type"),
            },
        }

        if kind == "image":
            asset = region.get("asset", {})
            el["text"] = None
            el["asset_path"] = asset.get("path")
            el["asset_abs_path"] = asset.get("abs_path")
            if not (el["asset_path"] or el["asset_abs_path"]):
                missing_asset += 1
                slide_warnings.append({
                    "type": "missing_asset",
                    "element_id": eid, "source_region_id": region["id"],
                })

        elements.append(el)

    logger.info("[phase2] slide: %s x %s", sw, sh)
    logger.info("[phase2] elements: %d", len(elements))

    # If source_image_size unresolved, warn (P1-2 fix)
    if source_img_size is None:
        slide_warnings.append({
            "type": "source_image_size_unknown",
            "reason": "could not read from phase1_stats nor source image file",
        })
        plog.warning("build_slide_ir", "source_image_size unknown")

    # Build SlideIR
    slide_ir: dict[str, Any] = {
        "slide": {
            "width": sw,
            "height": sh,
            "unit": "inch",
            "aspect_ratio": aspect_label,
            "coord_system": "slide_inch",
            "source": {
                "manifest_path": str(manifest_path),
                "regions_path": str(regions_path),
                "page_size": [float(page_size[0]), float(page_size[1])],
                "source_image_size": source_img_size,
                "content_bbox_mineru": content_bbox_mineru,
            },
            "background": {"type": "solid", "color": "#FFFFFF"},
        },
        "elements": elements,
        "background": {"type": "solid", "color": "#FFFFFF"},
        "metadata": {
            "coordinate_mode": coordinate_mode,
            "crop_to_content": crop_enabled,
            "source_image_size": source_img_size,
            "slide_size": [sw, sh],
            "bbox_mapping": {
                "mode": coordinate_mode,
                "source_bbox_mineru": [float(content_bbox_mineru[0]), float(content_bbox_mineru[1]),
                                       float(content_bbox_mineru[2]), float(content_bbox_mineru[3])],
                "slide_size_in": [sw, sh],
            },
        },
    }

    errors = validate_slide_ir(slide_ir)
    if errors:
        for e in errors:
            logger.warning("[phase2] slide_ir validation: %s", e)

    plog.event("build_slide_ir", "end", elements=len(elements))
    dump_slide_ir(slide_ir, out_dir / "05_slide_ir.json")
    logger.info("[phase2] wrote: %s", out_dir / "05_slide_ir.json")

    # -- Phase 2 report  (P1-2 / P1-3: overlays first, then write report) ---
    text_els = [e for e in elements if e["kind"] == "text"]
    image_els = [e for e in elements if e["kind"] == "image"]

    ps_tuple = (float(page_size[0]), float(page_size[1])) if page_size else None
    source_img = _resolve_source_image(manifest, manifest_dir)

    overlay_status: dict[str, dict[str, Any]] = {
        "filtered":  {"path": str(out_dir / "02_bboxes_filtered.png"), "ok": False, "error": None},
        "cropped":   {"path": str(out_dir / "03_bboxes_cropped.png"), "ok": False, "error": None},
        "merged":    {"path": str(out_dir / "04_bboxes_merged.png"), "ok": False, "error": None},
        "slide_ir":  {"path": str(out_dir / "05_slide_ir_overlay.png"), "ok": False, "error": None},
    }

    # Draw stage overlays (P0-2: uses _resolve_source_image with manifest_dir)
    if source_img and source_img.exists():
        from photo2slide.debug.draw_region_stages import draw_stage_overlay
        for key, regions_list in [
            ("filtered", all_filtered),
            ("cropped", kept),
            ("merged", merged),
        ]:
            try:
                out_path = Path(overlay_status[key]["path"])
                draw_stage_overlay(source_img, regions_list, out_path, page_size=ps_tuple)
                overlay_status[key]["ok"] = True
            except Exception as exc:
                overlay_status[key]["error"] = str(exc)
                logger.warning("[phase2] overlay %s failed: %s", key, exc)
    else:
        for key in ("filtered", "cropped", "merged"):
            overlay_status[key]["error"] = "source_image_not_found"
        logger.warning("[phase2] source image not found; stage overlays skipped")

    # SlideIR overlay (always tries, blank canvas)
    try:
        from photo2slide.debug.draw_region_stages import draw_slide_ir_overlay
        draw_slide_ir_overlay(out_dir / "05_slide_ir.json", out_dir / "05_slide_ir_overlay.png")
        overlay_status["slide_ir"]["ok"] = True
    except Exception as exc:
        overlay_status["slide_ir"]["error"] = str(exc)
        logger.warning("[phase2] slide_ir overlay failed: %s", exc)

    # -- Write final report (after overlays, P1-2 / P1-3) --------------------
    report_outputs = {
        "filtered_regions":   str(out_dir / "02_filtered_regions.json"),
        "filter_report":      str(out_dir / "02_filter_report.json"),
        "filtered_overlay":   overlay_status["filtered"]["path"],
        "cropped_regions":    str(out_dir / "03_cropped_regions.json"),
        "crop_info":          str(out_dir / "03_crop_info.json"),
        "cropped_overlay":    overlay_status["cropped"]["path"],
        "merged_regions":     str(out_dir / "04_merged_regions.json"),
        "merge_report":       str(out_dir / "04_merge_report.json"),
        "merged_overlay":     overlay_status["merged"]["path"],
        "slide_ir":           str(out_dir / "05_slide_ir.json"),
        "slide_ir_overlay":   overlay_status["slide_ir"]["path"],
        "phase2_report":      str(out_dir / "05_phase2_report.json"),
    }

    # P1-4: ok not hardcoded
    phase2_ok = len(errors) == 0 and bbox_oob == 0 and missing_asset == 0

    # P1: include list fallback stats from filter report
    list_parent_replaced_count = filter_report.get("list_parent_replaced_count", 0)
    list_child_rendered_count = filter_report.get("list_child_rendered_count", 0)

    report = {
        "phase2": {
            "ok": phase2_ok,
            "input_region_count": len(raw_regions),
            "filtered_kept_count": len(kept),
            "slide_ir_element_count": len(elements),
            "text_element_count": len(text_els),
            "image_element_count": len(image_els),
            "slide_aspect_ratio": aspect_label,
            "slide_width": sw,
            "slide_height": sh,
            "bbox_out_of_bounds_count": bbox_oob,
            "missing_asset_count": missing_asset,
            "validation_errors": errors,
            "warning_count": len(slide_warnings),
            "warnings": slide_warnings,
            "list_parent_replaced_count": list_parent_replaced_count,
            "list_child_rendered_count": list_child_rendered_count,
            "outputs": report_outputs,
            "overlays": overlay_status,
        }
    }
    with open(out_dir / "05_phase2_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False, default=str)

    # -- Summary --------------------------------------------------------------
    duration_ms = (_time.perf_counter() - t0) * 1000.0
    plog.event("phase2", "end", duration_ms=round(duration_ms, 2),
               ok=phase2_ok, elements=len(elements),
               kept=len(kept), dropped=len(dropped))

    summary = {
        "ok": phase2_ok,
        "input_regions": len(raw_regions),
        "kept_regions": len(kept),
        "slide_elements": len(elements),
        "text_elements": len(text_els),
        "image_elements": len(image_els),
        "output_dir": str(out_dir),
    }
    print(json.dumps(summary, ensure_ascii=False, default=str))
    return 0 if phase2_ok else 1


if __name__ == "__main__":
    sys.exit(main())
