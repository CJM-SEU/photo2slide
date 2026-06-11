"""Phase 0 Preprocess CLI: origin_photos → Raw_photos via slide boundary detection.

Detects the outer boundary of a projected PPT slide in each photo using a
multimodal VLM, then applies perspective crop/warp to produce a clean
1280×720 slide image for downstream pipeline consumption.

Usage::

    python -m photo2slide.cli.preprocess_origin_photos \\
        --input-dir origin_photos \\
        --output-dir Raw_photos \\
        --debug-dir outputs_preprocess_debug \\
        --backend vlm \\
        --provider kimi \\
        --model kimi-k2.5 \\
        --output-width 1280 \\
        --output-height 720 \\
        --overwrite true \\
        --continue-on-error true \\
        --verbose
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
from typing import Any

import cv2
import numpy as np
from PIL import Image

try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)
except ImportError:
    pass

from photo2slide.utils.pipeline_logger import PipelineLogger

logger = logging.getLogger(__name__)

ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _bool_arg(value: str) -> bool:
    return value.strip().lower() in ("true", "1", "yes", "y", "on")


def _sanitize_run_id(raw: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]", "_", raw)
    s = re.sub(r"_{2,}", "_", s)
    s = s.strip("_.-")
    return s or "file"


def _is_valid_input_file(path: Path) -> tuple[bool, str | None]:
    name = path.name
    if name.startswith("._"):
        return False, "macos_appledouble_metadata"
    if name == ".DS_Store":
        return False, "macos_ds_store"
    if name.startswith("."):
        return False, "hidden_file"
    if not path.is_file():
        return False, "not_regular_file"
    if path.stat().st_size == 0:
        return False, "empty_file"
    suffix = path.suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        return False, f"unsupported_suffix_{suffix}"
    return True, None


def _draw_boundary_overlay(
    image_path: Path, corners_px: dict[str, list[float]], output_path: Path,
    image_size: tuple[int, int] | None = None,
) -> None:
    """Draw detected boundary on a copy of the input image."""
    img = Image.open(image_path).convert("RGB")
    if image_size:
        img = img.resize(image_size, Image.LANCZOS)
    import PIL.ImageDraw as _IDraw
    draw = _IDraw.Draw(img)
    keys = ("top_left", "top_right", "bottom_right", "bottom_left")
    pts = [tuple(corners_px[k]) for k in keys if k in corners_px]
    if len(pts) >= 4:
        # Draw filled polygon with low opacity
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        odraw = _IDraw.Draw(overlay)
        odraw.polygon(pts, outline=(0, 255, 200), fill=(0, 255, 200, 40))
        img = img.convert("RGBA")
        img = Image.alpha_composite(img, overlay)
        img = img.convert("RGB")
        # Redraw outline stronger
        draw = _IDraw.Draw(img)
        draw.polygon(pts, outline=(0, 255, 200))
        # Draw corner dots
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
        for pt, color, label in zip(pts, colors, keys):
            r = 8
            draw.ellipse([pt[0] - r, pt[1] - r, pt[0] + r, pt[1] + r], fill=color, outline=(255, 255, 255))
            draw.text((pt[0] + 10, pt[1] - 5), label, fill=(255, 255, 255))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path)


def _perspective_crop(
    image_path: Path,
    corners_px: dict[str, list[float]],
    output_path: Path,
    output_size: tuple[int, int] = (1280, 720),
) -> tuple[bool, tuple[int, int] | None]:
    """Apply perspective warp to extract the slide region.

    Returns (ok, actual_output_size).
    """
    img = cv2.imread(str(image_path))
    if img is None:
        return False, None
    src_h, src_w = img.shape[:2]

    keys = ("top_left", "top_right", "bottom_right", "bottom_left")
    src_pts = np.array([corners_px[k] for k in keys], dtype=np.float32)

    dst_w, dst_h = output_size
    dst_pts = np.array([[0, 0], [dst_w, 0], [dst_w, dst_h], [0, dst_h]], dtype=np.float32)

    try:
        M = cv2.getPerspectiveTransform(src_pts, dst_pts)
        warped = cv2.warpPerspective(img, M, (dst_w, dst_h), flags=cv2.INTER_LANCZOS4)
    except Exception:
        return False, None

    output_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(output_path), warped, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return True, (dst_w, dst_h)


# ---------------------------------------------------------------------------
# Per-file processing
# ---------------------------------------------------------------------------


def _process_one(
    fp: Path,
    out_dir: Path,
    debug_dir: Path,
    args: Any,
) -> dict[str, Any]:
    """Process a single input image.

    Returns a result dict suitable for the batch report.
    """
    run_id = _sanitize_run_id(fp.stem)
    debug_dir.mkdir(parents=True, exist_ok=True)

    result: dict[str, Any] = {
        "run_id": run_id,
        "ok": False,
        "status": "pending",
        "input_image": str(fp),
        "output_image": None,
        "boundary_ok": False,
        "confidence": None,
        "fallback_used": False,
        "fallback_reason": None,
        "error_type": None,
        "error_message": None,
        "source_image_size": None,
        "output_image_size": None,
        "vlm_called": False,
        "parse_ok": False,
        "crop_method": None,
        "corners_px": None,
        "debug_dir": str(debug_dir),
        "duration_ms": None,
    }

    t0 = _time.perf_counter()

    # Load source image to get size
    try:
        with Image.open(fp) as src:
            src_w, src_h = src.size
        result["source_image_size"] = [src_w, src_h]
    except Exception as exc:
        result["status"] = "failed"
        result["error_type"] = "source_image_read_error"
        result["error_message"] = str(exc)
        result["duration_ms"] = round((_time.perf_counter() - t0) * 1000, 2)
        _write_preprocess_report(result, debug_dir / "04_preprocess_report.json")
        return result

    # ---- Step 0: Save debug copy of input ---------------------------------
    _debug_copy_input(fp, debug_dir)

    # ---- Step 1: VLM boundary detection -----------------------------------
    vlm_result = _call_vlm_for_boundary(fp, args, debug_dir, result)

    if not vlm_result.get("ok"):
        result["status"] = "failed"
        result["error_type"] = vlm_result.get("error_type", "vlm_failed")
        result["error_message"] = vlm_result.get("error")
        result["duration_ms"] = round((_time.perf_counter() - t0) * 1000, 2)
        _write_preprocess_report(result, debug_dir / "04_preprocess_report.json")
        return result

    parsed = vlm_result.get("parsed")

    # ---- Step 2: Validate boundary -----------------------------------------
    from photo2slide.phase0.slide_boundary_validator import validate_slide_boundary
    actual_size = (src_w, src_h)
    validation = validate_slide_boundary(parsed, actual_size)
    result["boundary_ok"] = validation.get("boundary_ok", False)
    result["confidence"] = validation.get("confidence")
    result["corners_px"] = validation.get("corners_px")

    if not validation.get("boundary_ok"):
        result["status"] = "failed"
        result["error_type"] = "boundary_invalid"
        result["error_message"] = "; ".join(validation.get("errors", [])[:3])
        result["duration_ms"] = round((_time.perf_counter() - t0) * 1000, 2)

        # ---- Draw boundary overlay (even on failure) --------------------
        if result["corners_px"]:
            _draw_boundary_overlay(
                fp, result["corners_px"],
                debug_dir / "02_boundary_overlay.png",
            )
        _write_preprocess_report(result, debug_dir / "04_preprocess_report.json")
        return result

    # ---- Step 3: Draw boundary overlay ------------------------------------
    _draw_boundary_overlay(
        fp, result["corners_px"],
        debug_dir / "02_boundary_overlay.png",
    )

    # ---- Step 4: Perspective crop -----------------------------------------
    out_w = int(args.output_width)
    out_h = int(args.output_height)
    out_path = out_dir / f"{run_id}.jpeg"

    crop_ok, actual_out = _perspective_crop(
        fp, result["corners_px"],
        out_path,
        output_size=(out_w, out_h),
    )
    result["crop_method"] = "perspective_warp" if crop_ok else "crop_failed"
    if crop_ok and actual_out:
        result["output_image_size"] = list(actual_out)
        result["output_image"] = str(out_path)

    # ---- Save cropped image to debug --------------------------------------
    if crop_ok:
        debug_crop = debug_dir / "03_cropped_ppt.jpeg"
        _perspective_crop(fp, result["corners_px"], debug_crop, output_size=(out_w, out_h))

    if not crop_ok:
        result["status"] = "failed"
        result["error_type"] = "perspective_crop_failed"
        result["error_message"] = "cv2.warpPerspective failed"
        result["duration_ms"] = round((_time.perf_counter() - t0) * 1000, 2)
        _write_preprocess_report(result, debug_dir / "04_preprocess_report.json")
        return result

    # ---- Success ----------------------------------------------------------
    result["ok"] = True
    result["status"] = "success"
    result["duration_ms"] = round((_time.perf_counter() - t0) * 1000, 2)

    # ---- Write per-image report -------------------------------------------
    _write_preprocess_report(result, debug_dir / "04_preprocess_report.json")

    return result


def _debug_copy_input(fp: Path, debug_dir: Path) -> None:
    """Save a copy of the input image to debug dir."""
    debug_dir.mkdir(parents=True, exist_ok=True)
    dest = debug_dir / "00_input.jpg"
    if not dest.exists():
        try:
            img = Image.open(fp).convert("RGB")
            img.save(dest, format="JPEG", quality=92)
        except Exception:
            pass


def _call_vlm_for_boundary(
    fp: Path, args: Any, debug_dir: Path, result: dict[str, Any],
) -> dict[str, Any]:
    """Call VLM for boundary detection and save debug artifacts."""
    from photo2slide.phase0.slide_boundary_vlm import detect_slide_boundary_vlm

    api_key = None
    if args.backend == "vlm":
        from photo2slide.phase0.slide_boundary_vlm import _resolve_api_key
        api_key = _resolve_api_key()
        if not api_key:
            return {
                "ok": False,
                "error": "P2S_VLM_API_KEY (or MOONSHOT_API_KEY) is not set",
                "error_type": "missing_api_key",
            }

    vlm_result = detect_slide_boundary_vlm(
        fp,
        provider=args.provider,
        base_url=args.base_url,
        api_key=api_key,
        model=args.model,
        max_tokens=int(args.max_tokens),
    )

    result["vlm_called"] = True
    result["parse_ok"] = vlm_result.get("parse_ok", False)

    # Save debug artifacts
    raw_text = vlm_result.get("raw_text", "")
    if raw_text:
        (debug_dir / "01_vlm_raw_text.txt").write_text(raw_text, encoding="utf-8")

    parsed = vlm_result.get("parsed")
    if parsed:
        (debug_dir / "01_vlm_raw.json").write_text(
            json.dumps(parsed, indent=2, ensure_ascii=False, default=str))

    raw_resp = vlm_result.get("raw_response", {})
    if raw_resp:
        (debug_dir / "01_vlm_response.json").write_text(
            json.dumps(raw_resp, indent=2, ensure_ascii=False, default=str))

    return vlm_result


def _write_preprocess_report(result: dict[str, Any], report_path: Path) -> None:
    """Write per-image preprocess report JSON."""
    fields = [
        "ok", "run_id", "input_image", "output_image",
        "source_image_size", "output_image_size",
        "backend", "provider", "model",
        "vlm_called", "parse_ok", "boundary_ok",
        "corners_px", "confidence",
        "fallback_used", "fallback_reason",
        "crop_method", "status", "duration_ms",
        "error_type", "error_message",
    ]
    report = {k: result.get(k) for k in fields}
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Phase 0 Preprocess: origin_photos → Raw_photos via slide boundary detection",
    )
    p.add_argument("--input-dir", default="origin_photos", type=str)
    p.add_argument("--output-dir", default="Raw_photos", type=str)
    p.add_argument("--debug-dir", default="outputs_preprocess_debug", type=str)
    p.add_argument("--backend", default="vlm", type=str, choices=["vlm"])
    p.add_argument("--provider", default="kimi", type=str)
    p.add_argument("--model", default="kimi-k2.5", type=str)
    p.add_argument("--base-url", default="https://api.moonshot.cn/v1", type=str)
    p.add_argument("--output-width", default=1280, type=int)
    p.add_argument("--output-height", default=720, type=int)
    p.add_argument("--overwrite", default="true", type=str)
    p.add_argument("--continue-on-error", default="true", type=str)
    p.add_argument("--max-tokens", default=1024, type=int)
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

    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    debug_root = Path(args.debug_dir).resolve()
    debug_root.mkdir(parents=True, exist_ok=True)

    overwrite = _bool_arg(args.overwrite)
    continue_on_error = _bool_arg(args.continue_on_error)

    # ---- Collect & filter input files --------------------------------------
    raw_files: list[Path] = []
    for suffix in ALLOWED_SUFFIXES:
        raw_files.extend(sorted(input_dir.glob(f"*{suffix}")))
    raw_files = sorted(set(raw_files), key=lambda f: f.name)

    valid_inputs: list[Path] = []
    skipped_files: list[dict[str, str]] = []
    for fp in raw_files:
        ok, reason = _is_valid_input_file(fp)
        if ok:
            valid_inputs.append(fp)
        else:
            skipped_files.append({"path": str(fp), "reason": reason})
            logger.info("[preprocess] skipped: %s (%s)", fp.name, reason)

    total_discovered = len(raw_files)
    total_valid = len(valid_inputs)
    total_skipped = len(skipped_files)

    logger.info("[preprocess] discovered: %d → valid: %d, skipped: %d",
                total_discovered, total_valid, total_skipped)

    if not valid_inputs:
        logger.warning("[preprocess] no valid input files to process")
        return 0

    # ---- Process each file -------------------------------------------------
    plog = PipelineLogger("preprocess", debug_root / "preprocess_events.jsonl",
                          verbose=args.verbose)
    t0 = _time.perf_counter()
    plog.event("preprocess", "start", discovered=total_discovered,
               valid=total_valid, skipped=total_skipped)

    results: list[dict[str, Any]] = []
    for fp in valid_inputs:
        run_id = _sanitize_run_id(fp.stem)
        debug_dir = debug_root / run_id
        output_path = out_dir / f"{run_id}.jpeg"

        # Check skip-existing
        if not overwrite and output_path.exists():
            logger.info("[preprocess] %s: skip existing output", run_id)
            row = {
                "run_id": run_id, "ok": True, "status": "skipped_existing",
                "input_image": str(fp), "output_image": str(output_path),
                "boundary_ok": None, "confidence": None,
                "fallback_used": False, "error_type": None, "error_message": None,
            }
            # P2-2: write per-image report even on skip
            _write_preprocess_report(row, debug_dir / "04_preprocess_report.json")
            results.append(row)
            plog.event("file", "skip", run_id=run_id, reason="output_exists")
            continue

        logger.info("[preprocess] processing: %s (run_id=%s)", fp.name, run_id)
        plog.event("file", "start", run_id=run_id)

        row = _process_one(fp, out_dir, debug_dir, args)
        results.append(row)

        if row["ok"]:
            plog.event("file", "end", run_id=run_id, ok=True,
                       confidence=row.get("confidence"), duration_ms=row.get("duration_ms"))
            logger.info("[preprocess] %s: OK (%.0fms, confidence=%.2f)",
                        run_id, row.get("duration_ms", 0), row.get("confidence") or 0)
        else:
            plog.event("file", "error", run_id=run_id, ok=False,
                       error_type=row.get("error_type"), error_message=row.get("error_message"))
            logger.error("[preprocess] %s: FAILED (%s: %s)",
                         run_id, row.get("error_type"), row.get("error_message"))

            if not continue_on_error:
                break

    # ---- Batch report ------------------------------------------------------
    success_count = sum(1 for r in results if r["ok"] and r.get("status") != "skipped_existing")
    failed_count = sum(1 for r in results if not r["ok"] and r.get("status") not in ("skipped_existing",))
    skipped_count = sum(1 for r in results if r.get("status") == "skipped_existing")

    batch_report = {
        "ok": failed_count == 0,
        "input_dir": str(input_dir),
        "output_dir": str(out_dir),
        "total_discovered_files": total_discovered,
        "total_count": len(valid_inputs),
        "success_count": success_count,
        "failed_count": failed_count,
        "skipped_count": skipped_count,
        "skipped_files": skipped_files,
        "runs": results,
        "duration_ms": round((_time.perf_counter() - t0) * 1000, 2),
    }
    (debug_root / "preprocess_batch_report.json").write_text(
        json.dumps(batch_report, indent=2, ensure_ascii=False, default=str))

    # ---- CSV ---------------------------------------------------------------
    csv_keys = [
        "run_id", "ok", "status",
        "input_image", "output_image",
        "boundary_ok", "confidence",
        "fallback_used",
        "error_type", "error_message",
    ]
    csv_path = debug_root / "preprocess_batch_summary.csv"
    if results:
        with open(csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=csv_keys, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(results)

    plog.event("preprocess", "end", success=success_count, fail=failed_count,
               skip=skipped_count)
    logger.info("[preprocess] done: %d ok, %d fail, %d skipped",
                success_count, failed_count, skipped_count)

    summary = {
        "ok": batch_report["ok"], "total": len(valid_inputs),
        "success": success_count, "fail": failed_count, "skip": skipped_count,
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if batch_report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
