"""Phase 6: IR Repair Agent — multimodal critic + iterative patch loop."""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MAX_ITER = 3


def run_repair_agent(
    target_image_path: str | Path,
    enhanced_slide_ir_path: str | Path,
    output_root: str | Path,
    *,
    provider: str = "kimi",
    model: str = "kimi-k2.5",
    max_iter: int = MAX_ITER,
    backend: str = "mock",
    run_id: str = "repair",
    debug_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run the IR repair loop.

    Returns a summary dict with final selected_pptx, repair_score, etc.
    """
    from photo2slide.phase6.ir_patch_schema import validate_patch
    from photo2slide.phase6.apply_ir_patch import apply_patch
    from photo2slide.phase6.repair_scoring import compute_repair_score
    from photo2slide.phase6.vlm_layout_critic import call_critic

    target_path = Path(target_image_path)
    si_path = Path(enhanced_slide_ir_path)
    out_root = Path(output_root)
    debug_dir = Path(debug_dir) if debug_dir else out_root / "debug"
    debug_dir.mkdir(parents=True, exist_ok=True)

    si_current = json.loads(si_path.read_text(encoding="utf-8"))
    best_si = copy.deepcopy(si_current)
    best_score = 0.0
    best_iter = 0

    # Load context reports
    context = _load_context(out_root)

    iterations: list[dict] = []

    for iter_num in range(1, max_iter + 1):
        iter_dir = debug_dir / f"10_agent_iter_{iter_num:02d}"
        iter_dir.mkdir(parents=True, exist_ok=True)

        # 1. Call critic
        patch = call_critic(
            target_path, str(debug_dir / "10_agent_iter_01_rendered.png"),
            context, backend=backend, provider=provider, model=model,
        )

        if patch.get("_error"):
            iterations.append({"iter": iter_num, "status": "critic_error", "error": patch["_error"]})
            break

        (iter_dir / "10_agent_iter_{:02d}_patch.json".format(iter_num)).write_text(
            json.dumps(patch, indent=2, ensure_ascii=False))

        # 2. Validate
        valid, err = validate_patch(patch)
        if not valid:
            iterations.append({"iter": iter_num, "status": "invalid_patch", "error": err})
            break

        # 3. Apply
        si_after, apply_rpt = apply_patch(si_current, patch)

        # 4. Score
        scoring = compute_repair_score(si_current, si_after)
        score = scoring["repair_score"]

        # 5. Decide
        if score > best_score:
            best_si = copy.deepcopy(si_after)
            best_score = score
            best_iter = iter_num
            si_current = si_after
            iterations.append({"iter": iter_num, "status": "improved", "score": score})
        else:
            iterations.append({"iter": iter_num, "status": "no_improvement", "score": score})

        # 6. Stop if accept
        if patch.get("diagnosis", {}).get("reason", "").lower().startswith("no overboxing"):
            break

    # Write repaired slide_ir
    repaired_path = out_root / f"{run_id}_repaired_slide_ir.json"
    repaired_path.write_text(json.dumps(best_si, indent=2, ensure_ascii=False))

    summary = {
        "agent_ran": True,
        "iterations": len(iterations),
        "best_iter": best_iter,
        "best_score": best_score,
        "improved": best_score > 0.6,
        "repaired_slide_ir": str(repaired_path),
        "iteration_details": iterations,
    }
    (debug_dir / "10_agent_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))

    return summary


def _load_context(out_root: Path) -> dict[str, Any]:
    ctx: dict[str, Any] = {}
    for key, filename in [
        ("overboxing_report", "09_overboxing_report.json"),
        ("panel_candidates", "09_panel_candidates.json"),
        ("alignment_report", "09_panel_alignment_report.json"),
    ]:
        p = out_root / "debug" / filename
        if p.exists():
            try:
                ctx[key] = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return ctx
