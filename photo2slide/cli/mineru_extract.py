"""CLI entry point for MinerU extraction.

Usage::

    python -m photo2slide.cli.mineru_extract \\
        --input inputs/12.jpeg \\
        --output-root outputs/mineru \\
        --run-id 12 \\
        --model-version vlm \\
        --language en \\
        --is-ocr true \\
        --enable-table true \\
        --enable-formula true \\
        --verbose

Integration test::

    MINERU_TOKEN=xxx python -m photo2slide.cli.mineru_extract \\
        --input Raw_photos/12.jpeg \\
        --output-root outputs/mineru \\
        --run-id 12 \\
        --verbose
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

# Load .env before anything else so environment variables are available
# to ``resolve_token()`` when the adapter is constructed.
try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)
except ImportError:
    # python-dotenv is optional — users can set env vars manually.
    pass

from photo2slide.adapters.mineru_api_adapter import (
    MinerUApiAdapter,
    MinerUExtractConfig,
    MinerUApiError,
    MinerUPollTimeout,
    MinerUAssetError,
)


def _bool_arg(value: str) -> bool:
    """Parse a CLI boolean argument."""
    return value.strip().lower() in ("true", "1", "yes", "y", "on")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="MinerU Precision Parse — local file upload adapter",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--input", required=True, type=str,
        help="Path to the local image or PDF file.",
    )
    parser.add_argument(
        "--output-root", default="outputs/mineru", type=str,
        help="Root output directory (default: outputs/mineru).",
    )
    parser.add_argument(
        "--run-id", default=None, type=str,
        help="Run identifier. Defaults to <input-stem>_<sha256[:8]>.",
    )
    parser.add_argument(
        "--model-version", default="vlm", type=str,
        choices=["vlm", "pipeline"],
        help="MinerU model version (default: vlm).",
    )
    parser.add_argument(
        "--language", default="auto", type=str,
        choices=["auto", "ch", "en"],
        help="Document language (default: auto).",
    )
    parser.add_argument(
        "--is-ocr", default="true", type=str,
        help="Enable OCR mode (default: true).",
    )
    parser.add_argument(
        "--enable-table", default="true", type=str,
        help="Enable table recognition (default: true).",
    )
    parser.add_argument(
        "--enable-formula", default="true", type=str,
        help="Enable formula recognition (default: true).",
    )
    parser.add_argument(
        "--timeout-sec", default=600, type=int,
        help="Polling timeout in seconds (default: 600).",
    )
    parser.add_argument(
        "--poll-interval-sec", default=3, type=int,
        help="Polling interval in seconds (default: 3).",
    )
    parser.add_argument(
        "--skip-existing", action="store_true",
        help="Skip API call if manifest.json already exists with ok=true.",
    )
    parser.add_argument(
        "--keep-zip", default="true", type=str,
        help="Keep the downloaded zip (default: true).",
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Print detailed progress to stderr.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # Setup logging
    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        stream=sys.stderr,
    )

    config = MinerUExtractConfig(
        input_path=Path(args.input),
        output_root=Path(args.output_root),
        run_id=args.run_id,
        model_version=args.model_version,
        language=args.language,
        is_ocr=_bool_arg(args.is_ocr),
        enable_table=_bool_arg(args.enable_table),
        enable_formula=_bool_arg(args.enable_formula),
        timeout_sec=args.timeout_sec,
        poll_interval_sec=args.poll_interval_sec,
        skip_existing=args.skip_existing,
        keep_zip=_bool_arg(args.keep_zip),
    )

    adapter = MinerUApiAdapter(config)

    try:
        manifest = adapter.run()
    except MinerUPollTimeout as exc:
        logging.error("Poll timeout: %s", exc)
        return 2
    except MinerUAssetError as exc:
        logging.error("Asset error: %s", exc)
        return 3
    except MinerUApiError as exc:
        logging.error("MinerU API error: %s", exc)
        return 4
    except FileNotFoundError as exc:
        logging.error("File not found: %s", exc)
        return 5
    except Exception as exc:
        logging.error("Unexpected error: %s", exc, exc_info=args.verbose)
        return 99

    if args.verbose:
        print(json.dumps(manifest, indent=2, ensure_ascii=False), file=sys.stderr)

    print(json.dumps({"ok": manifest.get("ok"), "run_id": manifest.get("run_id"), "manifest": str(config.manifest_path)}))
    return 0 if manifest.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
