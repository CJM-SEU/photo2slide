"""CLI entry point for Phase 1: MinerU layout.json → RawRegionIR.

Usage::

    python -m photo2slide.cli.mineru_to_regions \\
        --manifest outputs/mineru/12/manifest.json \\
        --output outputs/debug/01_raw_regions.json \\
        --debug-dir outputs/debug \\
        --prefer-blocks preproc_blocks \\
        --draw-bboxes true \\
        --verbose
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

# Load .env (optional, for any future API dependencies)
try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)
except ImportError:
    pass

from photo2slide.adapters.mineru_json_adapter import (
    MinerUJsonAdapter,
    MinerUJsonAdapterConfig,
)


def _bool_arg(value: str) -> bool:
    return value.strip().lower() in ("true", "1", "yes", "y", "on")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="MinerU layout.json → RawRegionIR converter (Phase 1)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--manifest", required=True, type=str,
        help="Path to manifest.json from Phase 0 MinerU extraction.",
    )
    parser.add_argument(
        "--output", default="outputs/debug/01_raw_regions.json", type=str,
        help="Output path for raw regions JSON (default: outputs/debug/01_raw_regions.json).",
    )
    parser.add_argument(
        "--debug-dir", default=None, type=str,
        help="Directory for debug artifacts. Defaults to the parent of --output.",
    )
    parser.add_argument(
        "--prefer-blocks", default="preproc_blocks", type=str,
        choices=["preproc_blocks", "para_blocks"],
        help="Preferred block source (default: preproc_blocks).",
    )
    parser.add_argument(
        "--draw-bboxes", default="true", type=str,
        help="Draw bbox overlay debug image (default: true).",
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Print detailed progress.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stderr)

    # Silence third-party debug noise (PIL, requests, etc.)
    for noisy in ("PIL", "PIL.Image", "PIL.JpegImagePlugin", "PIL.PngImagePlugin",
                  "urllib3", "requests"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    output_path = Path(args.output)
    debug_dir = Path(args.debug_dir) if args.debug_dir else output_path.parent

    config = MinerUJsonAdapterConfig(
        manifest_path=Path(args.manifest),
        output_path=output_path,
        debug_dir=debug_dir,
        draw_bboxes=_bool_arg(args.draw_bboxes),
        prefer_blocks=args.prefer_blocks,
    )

    adapter = MinerUJsonAdapter(config)

    try:
        result = adapter.run()
    except FileNotFoundError as exc:
        logging.error("File not found: %s", exc)
        return 5
    except Exception as exc:
        logging.error("Error: %s", exc, exc_info=args.verbose)
        return 99

    if args.verbose:
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str), file=sys.stderr)

    # Print one-line summary to stdout
    summary = {
        "ok": result.get("ok", False),
        "total_regions": result.get("total_regions", 0),
        "type_histogram": result.get("type_histogram", {}),
        "regions": result.get("regions_path"),
    }
    print(json.dumps(summary, ensure_ascii=False, default=str))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
