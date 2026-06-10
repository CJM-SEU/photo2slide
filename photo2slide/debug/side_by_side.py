"""Side-by-side comparison images for visual evaluation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont


def _try_load_font(size: int = 14) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fp in ["/System/Library/Fonts/Helvetica.ttc"]:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Side-by-side
# ---------------------------------------------------------------------------


def create_side_by_side(
    left_path: Path,
    right_path: Path,
    output_path: Path,
    *,
    labels: tuple[str, str] = ("original", "rendered"),
    target_height: int = 720,
) -> dict[str, Any]:
    """Place *left_path* and *right_path* side by side, scaled to *target_height*."""
    if not left_path.exists():
        return {"ok": False, "path": str(output_path), "error": "left image not found"}
    if not right_path.exists():
        return {"ok": False, "path": str(output_path), "error": "right image not found"}

    left = Image.open(left_path).convert("RGB")
    right = Image.open(right_path).convert("RGB")

    # Scale both to same height
    l_ratio = target_height / left.height
    r_ratio = target_height / right.height
    left = left.resize((int(left.width * l_ratio), target_height), Image.LANCZOS)
    right = right.resize((int(right.width * r_ratio), target_height), Image.LANCZOS)

    canvas_w = left.width + right.width + 4
    canvas_h = target_height + 24
    canvas = Image.new("RGB", (canvas_w, canvas_h), color=(255, 255, 255))
    canvas.paste(left, (2, 24))
    canvas.paste(right, (left.width + 4, 24))

    draw = ImageDraw.Draw(canvas)
    font = _try_load_font()
    draw.text((2, 4), labels[0], fill=(0, 0, 0), font=font)
    draw.text((left.width + 4, 4), labels[1], fill=(0, 0, 0), font=font)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path)

    return {"ok": True, "path": str(output_path), "width": canvas_w, "height": canvas_h}


# ---------------------------------------------------------------------------
# Side-by-side with bboxes
# ---------------------------------------------------------------------------


def create_side_by_side_with_boxes(
    original_path: Path,
    rendered_path: Path,
    slide_ir_path: Path,
    output_path: Path,
    target_height: int = 720,
) -> dict[str, Any]:
    """Side-by-side with SlideIR element bboxes drawn on the rendered side."""
    if not original_path.exists():
        return {"ok": False, "path": str(output_path), "error": "original not found"}
    if not rendered_path.exists():
        return {"ok": False, "path": str(output_path), "error": "rendered not found"}

    left = Image.open(original_path).convert("RGB")
    right = Image.open(rendered_path).convert("RGB")
    slide_ir = json.loads(slide_ir_path.read_text(encoding="utf-8"))
    slide = slide_ir.get("slide", {})
    sw = float(slide.get("width", 13.333333))
    sh = float(slide.get("height", 7.5))
    elements = slide_ir.get("elements", [])

    # Scale
    l_ratio = target_height / left.height
    r_ratio = target_height / right.height
    left = left.resize((int(left.width * l_ratio), target_height), Image.LANCZOS)
    right = right.resize((int(right.width * r_ratio), target_height), Image.LANCZOS)

    # Draw bboxes on right
    right_draw = ImageDraw.Draw(right)
    font = _try_load_font(9)
    sx = right.width / sw if sw > 0 else 1
    sy = right.height / sh if sh > 0 else 1

    for el in elements:
        bbox = el.get("bbox", {})
        bx, by, bw, bh = float(bbox.get("x",0)), float(bbox.get("y",0)), float(bbox.get("w",0)), float(bbox.get("h",0))
        x0 = max(0, int(bx * sx)); y0 = max(0, int(by * sy))
        x1 = min(right.width, int((bx+bw) * sx)); y1 = min(right.height, int((by+bh) * sy))
        if x0 >= x1 or y0 >= y1: continue
        color = (255, 180, 80) if el.get("kind") == "image" else (80, 200, 80)
        right_draw.rectangle([x0, y0, x1, y1], outline=color, width=2)
        right_draw.text((x0, max(0, y0-11)), el["id"][:24], fill=color, font=font)

    canvas_w = left.width + right.width + 4
    canvas_h = target_height + 24
    canvas = Image.new("RGB", (canvas_w, canvas_h), color=(255, 255, 255))
    canvas.paste(left, (2, 24))
    canvas.paste(right, (left.width + 4, 24))
    draw = ImageDraw.Draw(canvas)
    draw.text((2, 4), "original", fill=(0,0,0), font=_try_load_font())
    draw.text((left.width+4, 4), "rendered + bboxes", fill=(0,0,0), font=_try_load_font())
    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path)
    return {"ok": True, "path": str(output_path), "width": canvas_w, "height": canvas_h}
