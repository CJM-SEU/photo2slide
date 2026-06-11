"""Phase 2.5: LayoutIR Repair Agent — iterative multimodal critic loop.

Compares initial SlideIR render vs Raw_photos target, applies geometry-only
patches, and quality-gates the result before downstream phases.
"""

from __future__ import annotations

import copy
import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MAX_ITER = 3
MIN_SCORE_IMPROVEMENT = 0.02
QUALITY_THRESHOLD = 0.78


def run_layout_repair(
    target_image: str | Path,
    slide_ir_path: str | Path,
    output_dir: str | Path,
    *,
    provider: str = "kimi",
    model: str = "kimi-k2.5",
    max_iter: int = MAX_ITER,
    backend: str = "mock",
    image_fit_mode: str = "contain",
    render_back: bool = True,
    run_id: str = "layout_repair",
) -> dict[str, Any]:
    """Run the LayoutIR repair loop. Returns a summary dict."""
    target = Path(target_image)
    si_path = Path(slide_ir_path)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    current_si = json.loads(si_path.read_text(encoding="utf-8"))
    best_si = copy.deepcopy(current_si)
    best_score = 0.0
    best_iter = 0
    iterations: list[dict] = []
    accepted = False

    # Pre-audit
    from photo2slide.phase25.layout_audit import audit_layout
    from photo2slide.phase25.layout_patch_schema import validate_patch
    from photo2slide.phase25.apply_layout_patch import apply_patch
    from photo2slide.phase25.layout_repair_scoring import compute_repair_score
    from photo2slide.phase25.layout_vlm_critic import call_critic

    for it in range(1, max_iter + 1):
        prefix = f"{it:02d}"
        iter_dir = out

        # 1. Render current
        rendered = out / f"{prefix}_repaired_rendered.png" if it > 1 else out / "00_initial_rendered.png"
        if it == 1:
            _render_slide_ir(si_path, rendered, image_fit_mode, render_back)
        elif it == 2:
            _render_slide_ir(si_path, out / "00_initial_rendered.png", image_fit_mode, render_back)

        # 2. Audit
        audit_result = audit_layout(current_si)

        # 3. Build summary
        summary = _build_element_summary(current_si)

        # 4. Call critic
        cur_img = rendered if rendered.exists() else target
        patch = call_critic(target, cur_img, summary, backend=backend, provider=provider, model=model)

        (out / f"{prefix}_agent_prompt.txt").write_text("Layout repair critic prompt")
        (out / f"{prefix}_patch.json").write_text(json.dumps(patch, indent=2, ensure_ascii=False))

        if patch.get("_error"):
            iterations.append({"iter": it, "status": "critic_error", "error": patch["_error"]})
            break

        # 5. Validate
        valid, err = validate_patch(patch)
        (out / f"{prefix}_patch_validation_report.json").write_text(
            json.dumps({"valid": valid, "error": err}, indent=2))
        if not valid:
            iterations.append({"iter": it, "status": "invalid_patch", "error": err})
            break

        # Accept empty patch?
        if (not patch.get("operations") and
                patch.get("diagnosis", {}).get("accept_current_layout", False)):
            accepted = True
            iterations.append({"iter": it, "status": "accepted", "score": best_score or 0.8})
            break

        # 6. Apply
        candidate_si, apply_rpt = apply_patch(current_si, patch)

        # 7. Render
        repaired_si_path = out / f"{prefix}_repaired_slide_ir.json"
        repaired_si_path.write_text(json.dumps(candidate_si, indent=2, ensure_ascii=False))
        repaired_png = out / f"{prefix}_repaired_rendered.png"
        _render_slide_ir(repaired_si_path, repaired_png, image_fit_mode, render_back)

        # 8. Score
        scoring = compute_repair_score(candidate_si)
        score = scoring["layout_repair_score"]
        (out / f"{prefix}_repair_score.json").write_text(json.dumps(scoring, indent=2, ensure_ascii=False))

        improved = score > best_score + MIN_SCORE_IMPROVEMENT
        if improved:
            best_si = copy.deepcopy(candidate_si)
            best_score = score
            best_iter = it
            current_si = candidate_si
            iterations.append({"iter": it, "status": "improved", "score": score})
        else:
            iterations.append({"iter": it, "status": "no_improvement", "score": score})

        # Quality gate
        if scoring.get("quality_gate_passed"):
            accepted = True
            iterations[-1]["status"] = "quality_gate_passed"
            break

    # Write final report
    best_ir_path = out.parent / "05_layout_repaired_slide_ir.json"
    if accepted and best_iter > 0:
        best_ir_path.write_text(json.dumps(best_si, indent=2, ensure_ascii=False))

    final = {
        "layout_repair_ok": accepted,
        "layout_repair_score": best_score,
        "layout_repair_iter_count": len(iterations),
        "layout_repair_best_iter": best_iter,
        "layout_repair_ir": str(best_ir_path) if accepted else None,
        "iterations": iterations,
    }
    (out / "layout_repair_final_report.json").write_text(json.dumps(final, indent=2, ensure_ascii=False))
    return final


def _build_element_summary(si: dict) -> list[dict]:
    summary = []
    for el in si.get("elements", []):
        e = {
            "id": el.get("id", "?"),
            "kind": el.get("kind", "?"),
        }
        bbox = el.get("bbox", {})
        if bbox:
            e["bbox"] = {k: round(float(v), 4) for k, v in bbox.items()}
        text = el.get("text", "")
        if isinstance(text, str) and text.strip():
            e["text_snippet"] = text.strip()[:80]
        asset = el.get("asset_type")
        if asset:
            e["asset_type"] = asset
        summary.append(e)
    return summary


def _render_slide_ir(si_path: Path, out_png: Path, fit_mode: str, render_back: bool) -> None:
    if out_png.exists():
        out_png.unlink()
    # Render to PPTX first, then to PNG
    pptx = out_png.with_suffix(".pptx")
    try:
        cmd = [
            sys.executable, "-m", "photo2slide.cli.render_pptx",
            "--slide-ir", str(si_path),
            "--output", str(pptx),
            "--debug-dir", str(out_png.parent),
            "--image-fit-mode", fit_mode,
            "--render-back", "true" if render_back else "false",
        ]
        subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except Exception:
        pass
