"""MinerU Precise API adapter for local file upload → extract → download → unzip.

This module handles the full MinerU API lifecycle:
    1. Request an upload URL
    2. PUT the local file
    3. Poll for extraction completion
    4. Download full_zip
    5. Unzip safely
    6. Build a stable manifest.json for downstream pipeline consumers
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from photo2slide.utils.file_hash import file_size, sha256_hex
from photo2slide.utils.http_retry import retry_request
from photo2slide.utils.safe_extract import safe_extract_zip

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MINERU_BASE_URL = "https://mineru.net/api/v4"
APPLY_UPLOAD_URL = f"{MINERU_BASE_URL}/file-urls/batch"
EXTRACT_RESULT_URL = f"{MINERU_BASE_URL}/extract-results/batch"

SUPPORTED_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

POLL_STATES_TERMINAL = {"done", "failed"}

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".tif", ".svg"}
JSON_EXTENSIONS = {".json"}
MARKDOWN_EXTENSIONS = {".md"}
HTML_EXTENSIONS = {".html", ".htm"}
DOCX_EXTENSIONS = {".docx"}
LATEX_EXTENSIONS = {".tex", ".latex"}

# ---------------------------------------------------------------------------
# Custom exceptions
# ---------------------------------------------------------------------------


class MinerUApiError(RuntimeError):
    """General MinerU API error."""


class MinerUPollTimeout(TimeoutError):
    """Polling timed out before reaching a terminal state."""


class MinerUAssetError(RuntimeError):
    """Error with assets (missing files, extraction issues, etc.)."""


# ---------------------------------------------------------------------------
# Utility functions
# ---------------------------------------------------------------------------


def sanitize_data_id(raw: str, max_len: int = 128) -> str:
    """Sanitize a string for use as a MinerU ``data_id``.

    Allowed characters: ``A-Z a-z 0-9 _ - .``
    Others are replaced with ``_``, consecutive underscores are collapsed,
    and leading/trailing underscores are stripped.

    Returns ``"file"`` if the result would be empty.
    Truncates to *max_len* characters.
    """
    # Replace disallowed characters with underscore
    sanitized = re.sub(r"[^A-Za-z0-9_.-]", "_", raw)
    # Collapse consecutive underscores
    sanitized = re.sub(r"_{2,}", "_", sanitized)
    # Strip leading/trailing underscores
    sanitized = sanitized.strip("_")
    # Truncate
    sanitized = sanitized[:max_len]
    # Fallback
    if not sanitized:
        sanitized = "file"
    return sanitized


def safe_rel_or_abs(path: Path, base: Path | None = None) -> str:
    """Return *path* relative to *base* (default: cwd) if possible.

    Falls back to the absolute resolved path when *path* lives outside *base*.
    """
    base = (base or Path.cwd()).resolve()
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(base))
    except ValueError:
        return str(resolved)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class MinerUExtractConfig:
    """Configuration for a single MinerU extraction run."""

    input_path: Path
    output_root: Path = field(default_factory=lambda: Path("outputs/mineru"))
    run_id: str | None = None
    model_version: str = "vlm"
    language: str = "auto"
    is_ocr: bool = True
    enable_table: bool = True
    enable_formula: bool = True
    timeout_sec: int = 600
    poll_interval_sec: int = 3
    skip_existing: bool = False
    keep_zip: bool = True

    def __post_init__(self) -> None:
        self.input_path = Path(self.input_path).resolve()
        self.output_root = Path(self.output_root).resolve()

        if self.run_id is None:
            stem = self.input_path.stem
            h = sha256_hex(self.input_path)
            self.run_id = f"{stem}_{h[:8]}"
        else:
            self.run_id = str(self.run_id)

        # Validate input suffix
        suffix = self.input_path.suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            raise MinerUApiError(
                f"Unsupported input suffix {suffix!r}. "
                f"Supported: {sorted(SUPPORTED_SUFFIXES)}"
            )

    # -- Derived paths -------------------------------------------------------

    @property
    def run_dir(self) -> Path:
        return self.output_root / self.run_id

    @property
    def input_dir(self) -> Path:
        return self.run_dir / "input"

    @property
    def raw_dir(self) -> Path:
        return self.run_dir / "raw"

    @property
    def extract_dir(self) -> Path:
        return self.run_dir / "extracted"

    @property
    def debug_dir(self) -> Path:
        return self.run_dir / "debug"

    @property
    def manifest_path(self) -> Path:
        return self.run_dir / "manifest.json"

    @property
    def input_copy_path(self) -> Path:
        return self.input_dir / self.input_path.name

    @property
    def zip_path(self) -> Path:
        return self.raw_dir / "full.zip"


# ---------------------------------------------------------------------------
# Token resolution
# ---------------------------------------------------------------------------


def resolve_token() -> str:
    """Read MinerU token from environment variables.

    Checks ``MINERU_TOKEN`` first, then ``MINERU_API_KEY``.
    """
    token = os.getenv("MINERU_TOKEN") or os.getenv("MINERU_API_KEY")
    if not token:
        raise MinerUApiError(
            "MinerU token not found. Please set MINERU_TOKEN in your environment "
            "or create a local .env file. Do not commit .env."
        )
    return token


def sanitize_headers(headers: dict[str, str]) -> dict[str, str]:
    """Return a copy of *headers* with Authorization value redacted."""
    safe = dict(headers)
    if "Authorization" in safe:
        safe["Authorization"] = "Bearer ***"
    return safe


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


class MinerUApiAdapter:
    """Adapter for the MinerU Precise API (local file upload workflow)."""

    def __init__(self, config: MinerUExtractConfig) -> None:
        self.config = config
        # Lazy token — only resolved when an API call is actually made.
        # This allows --skip-existing to work without a token.
        self._token: str | None = None
        self._mineru_data_id: str | None = None
        self._warnings: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Token helpers
    # ------------------------------------------------------------------

    def _ensure_token(self) -> str:
        """Resolve the API token on first use.  Avoids requiring a token
        when ``--skip-existing`` finds a valid cached manifest."""
        if self._token is None:
            self._token = resolve_token()
        return self._token

    @property
    def _auth_headers(self) -> dict[str, str]:
        """Authorization headers built lazily from ``_ensure_token()``."""
        return {"Authorization": f"Bearer {self._ensure_token()}"}

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        """Execute the full MinerU pipeline and return the manifest dict.

        Raises *MinerUApiError* or subclasses on fatal failure.
        On ``state == "failed"`` the manifest is still written with
        ``ok = false`` before the exception is re-raised.
        """
        cfg = self.config

        # --- skip-existing --------------------------------------------------
        if cfg.skip_existing and cfg.manifest_path.exists():
            try:
                existing = json.loads(cfg.manifest_path.read_text(encoding="utf-8"))
                if existing.get("ok") is True:
                    logger.info("[mineru] skipping — manifest already exists with ok=true")
                    return existing
            except Exception:
                pass  # corrupt manifest → re-run

        # --- prepare directories -------------------------------------------
        for d in (cfg.run_dir, cfg.input_dir, cfg.raw_dir, cfg.extract_dir, cfg.debug_dir):
            d.mkdir(parents=True, exist_ok=True)

        # --- copy input ----------------------------------------------------
        shutil.copy2(cfg.input_path, cfg.input_copy_path)
        logger.info("[mineru] input copied: %s", cfg.input_copy_path)

        # --- build sanitized data_id ---------------------------------------
        self._mineru_data_id = sanitize_data_id(cfg.run_id)

        # --- 00: build & save request JSON ----------------------------------
        file_entry: dict[str, Any] = {
            "name": cfg.input_path.name,
            "data_id": self._mineru_data_id,
            "is_ocr": cfg.is_ocr,
        }

        request_body: dict[str, Any] = {
            "files": [file_entry],
            "model_version": cfg.model_version,
            "enable_formula": cfg.enable_formula,
            "enable_table": cfg.enable_table,
        }

        # language=auto means "let MinerU detect" — omit the field entirely
        if cfg.language and cfg.language != "auto":
            request_body["language"] = cfg.language

        self._write_debug("00_request.json", {
            "url": APPLY_UPLOAD_URL,
            "method": "POST",
            "headers": sanitize_headers(dict(self._auth_headers)),
            "body": request_body,
        })

        # --- 01: apply upload URL ------------------------------------------
        logger.info("[mineru] apply upload url...")
        apply_resp = self.apply_upload_url(request_body)
        self._write_debug("01_apply_upload_response.json", apply_resp)

        # Official response wraps batch_id / file_urls inside "data"
        apply_data = apply_resp.get("data", apply_resp)

        batch_id = apply_data.get("batch_id")
        if not batch_id:
            raise MinerUApiError(f"No batch_id in apply upload response: {apply_resp}")

        file_url = None
        file_urls = apply_data.get("file_urls") or []
        if not file_urls:
            raise MinerUApiError(f"No file_urls in apply upload response: {apply_resp}")
        first = file_urls[0]
        file_url = first if isinstance(first, str) else first.get("url")
        if not file_url:
            raise MinerUApiError(f"No file_url in apply upload response: {apply_resp}")

        logger.info("[mineru] batch_id: %s", batch_id)

        # --- 02: upload file -----------------------------------------------
        logger.info("[mineru] uploading file...")
        upload_result = self.upload_file(file_url)
        self._write_debug("02_upload_result.json", upload_result)

        if not upload_result.get("ok"):
            raise MinerUApiError(
                f"Upload failed: HTTP {upload_result.get('status_code')}, "
                f"body={str(upload_result.get('text', ''))[:500]}"
            )

        # --- 03: poll ------------------------------------------------------
        logger.info("[mineru] polling...")
        try:
            poll_result_data = self.poll_result(batch_id)
        except (MinerUApiError, MinerUPollTimeout) as exc:
            # Write what we can before re-raising
            err_type = type(exc).__name__
            self._write_debug("04_final_result.json", {
                "batch_id": batch_id,
                "error_type": err_type,
                "error": str(exc),
            })
            error_manifest = self._build_manifest(
                ok=False,
                batch_id=batch_id,
                state="failed" if isinstance(exc, MinerUApiError) else "timeout",
                full_zip_url=None,
                error={"type": err_type, "message": str(exc)},
            )
            self._write_json(cfg.manifest_path, error_manifest)
            self._flush_warnings()
            logger.info("[mineru] error manifest written: %s", cfg.manifest_path)
            raise

        # --- 04: save final result -----------------------------------------
        state = poll_result_data.get("state", "done")
        self._write_debug("04_final_result.json", poll_result_data)

        # --- 05: download zip ----------------------------------------------
        full_zip_url = poll_result_data.get("full_zip_url")
        if not full_zip_url:
            raise MinerUApiError("No full_zip_url in final result — cannot download.")

        logger.info("[mineru] done: full_zip_url=%s", full_zip_url)

        zip_path = self.download_zip(full_zip_url)
        logger.info("[mineru] downloaded zip: %s", zip_path)

        # --- 06: extract zip -----------------------------------------------
        extracted = self.extract_zip(zip_path)
        logger.info("[mineru] extracted: %s", extracted)

        # --- 07: build file index ------------------------------------------
        file_index = self.build_file_index(extracted)
        self._write_debug("05_file_index.json", file_index)

        # --- 08: build manifest --------------------------------------------
        manifest = self._build_manifest(
            ok=True,
            batch_id=batch_id,
            state=state,
            full_zip_url=full_zip_url,
            file_index=file_index,
        )
        self._write_json(cfg.manifest_path, manifest)
        logger.info("[mineru] manifest written: %s", cfg.manifest_path)

        self._flush_warnings()
        return manifest

    # ------------------------------------------------------------------
    # API steps
    # ------------------------------------------------------------------

    def apply_upload_url(self, request_body: dict[str, Any]) -> dict[str, Any]:
        """POST to the batch file-urls endpoint and return the parsed JSON.

        Validates that the response contains ``batch_id`` and ``file_urls``
        (unwrapping from the official ``data`` wrapper when present).
        """
        headers = {**self._auth_headers, "Content-Type": "application/json"}

        def _req() -> requests.Response:
            return requests.post(
                APPLY_UPLOAD_URL,
                json=request_body,
                headers=headers,
                timeout=30,
            )

        resp = retry_request(_req, description="apply_upload_url")
        body = self._parse_response(resp, "apply upload url")

        # Unwrap from official ``data`` wrapper; also works with flat mock structures
        data = body.get("data", body)

        if not data.get("batch_id"):
            raise MinerUApiError(f"No batch_id in apply upload response: {body}")

        if not data.get("file_urls"):
            raise MinerUApiError(f"No file_urls in apply upload response: {body}")

        return body

    def upload_file(self, file_url: str) -> dict[str, Any]:
        """PUT the local input file to *file_url*."""
        file_bytes = self.config.input_path.read_bytes()

        def _req() -> requests.Response:
            return requests.put(
                file_url,
                data=file_bytes,
                timeout=120,
            )

        resp = retry_request(_req, description="upload_file")
        return {
            "status_code": resp.status_code,
            "ok": 200 <= resp.status_code < 300,
            "headers": dict(resp.headers),
            "text": resp.text[:500] if hasattr(resp, "text") else "",
            "url_used": file_url,
        }

    def poll_result(self, batch_id: str) -> dict[str, Any]:
        """Poll the batch extract-result endpoint until a terminal state.

        Official MinerU response structure::

            {
              "code": 0,
              "data": {
                "batch_id": "...",
                "extract_result": [
                  {"file_name": "...", "data_id": "...", "state": "done", ...}
                ]
              }
            }

        Older / mock structures are also supported for backward compatibility.
        """
        cfg = self.config
        url = f"{EXTRACT_RESULT_URL}/{batch_id}"
        deadline = time.monotonic() + cfg.timeout_sec
        poll_entries: list[dict[str, Any]] = []
        mineru_did = self._mineru_data_id  # sanitized data_id we sent to MinerU

        while time.monotonic() < deadline:
            headers = {**self._auth_headers, "Accept": "*/*"}

            def _req() -> requests.Response:
                return requests.get(
                    url,
                    headers=headers,
                    timeout=30,
                )

            resp = retry_request(_req, description="poll_result")
            body = self._parse_response(resp, "poll result")

            # Record poll entry
            entry = {
                "timestamp": time.time(),
                "status_code": resp.status_code,
                "body": body,
            }
            poll_entries.append(entry)

            data = body.get("data", body)

            # --- Resolve the single file result from the batch response -------
            file_result: dict[str, Any] | None = None

            if isinstance(data, dict) and isinstance(data.get("extract_result"), list):
                # Official structure: data.extract_result is a list
                extract_results = data["extract_result"]

                # 1) Match by sanitized data_id (exact)
                if mineru_did:
                    for item in extract_results:
                        if isinstance(item, dict) and item.get("data_id") == mineru_did:
                            file_result = item
                            break

                # 2) Match by original run_id
                if file_result is None:
                    for item in extract_results:
                        if isinstance(item, dict) and (
                            item.get("data_id") == cfg.run_id
                            or item.get("data_id") == self.config.run_id
                        ):
                            file_result = item
                            break

                # 3) Match by file_name
                if file_result is None:
                    for item in extract_results:
                        if isinstance(item, dict) and (
                            item.get("file_name") == cfg.input_path.name
                            or item.get("file_name") == self.config.input_path.name
                        ):
                            file_result = item
                            break

                # 4) Single-element fallback
                if file_result is None and len(extract_results) == 1:
                    file_result = extract_results[0] if isinstance(extract_results[0], dict) else None

            elif isinstance(data, list):
                # Backward compat: data is a flat list
                if mineru_did:
                    for item in data:
                        if isinstance(item, dict) and item.get("data_id") == mineru_did:
                            file_result = item
                            break
                if file_result is None:
                    for item in data:
                        if isinstance(item, dict) and (
                            item.get("data_id") == cfg.run_id
                            or item.get("data_id") == self.config.run_id
                        ):
                            file_result = item
                            break
                if file_result is None and data:
                    file_result = data[0] if isinstance(data[0], dict) else None

            elif isinstance(data, dict):
                # Backward compat: data is a single result dict
                file_result = data

            # --- Determine state ---------------------------------------------
            state = (file_result or body).get("state", "unknown")
            logger.info("[mineru] polling: state=%s", state)

            if state not in POLL_STATES_TERMINAL:
                # Non-terminal states (waiting-file, pending, running, converting, unknown)
                if state == "unknown":
                    self._add_warning(f"Poll returned unknown state: {body}")
                time.sleep(cfg.poll_interval_sec)
                continue

            # --- Terminal state ----------------------------------------------
            self._write_jsonl("03_poll_history.jsonl", poll_entries)

            if state == "failed":
                err_msg = (
                    (file_result or {}).get("err_msg")
                    or (file_result or {}).get("error_msg")
                    or (file_result or {}).get("msg")
                    or "MinerU extraction failed"
                )
                raise MinerUApiError(
                    f"MinerU extraction failed for batch {batch_id}: {err_msg}"
                )

            # state == done
            if file_result is None:
                raise MinerUApiError(
                    f"MinerU state is done but could not resolve file result "
                    f"for batch {batch_id}"
                )

            full_zip_url = file_result.get("full_zip_url")
            if not full_zip_url:
                raise MinerUApiError(
                    "MinerU result is done but full_zip_url is missing"
                )

            return file_result

        # Timeout
        self._write_jsonl("03_poll_history.jsonl", poll_entries)
        raise MinerUPollTimeout(
            f"Poll timed out after {cfg.timeout_sec}s for batch {batch_id}. "
            f"Poll history saved to {self.config.debug_dir}/03_poll_history.jsonl"
        )

    def download_zip(self, full_zip_url: str) -> Path:
        """Download the zip from *full_zip_url* to ``raw/full.zip``."""

        def _req() -> requests.Response:
            return requests.get(
                full_zip_url,
                timeout=300,
                stream=True,
            )

        resp = retry_request(_req, description="download_zip")
        if resp.status_code != 200:
            raise MinerUApiError(
                f"Zip download failed: HTTP {resp.status_code}"
            )

        zip_path = self.config.zip_path
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with open(zip_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)

        return zip_path

    def extract_zip(self, zip_path: Path) -> Path:
        """Safely extract *zip_path* into ``extracted/``."""
        if not zip_path.exists():
            raise MinerUAssetError(f"Zip file not found: {zip_path}")

        try:
            return safe_extract_zip(zip_path, self.config.extract_dir)
        except Exception as exc:
            raise MinerUAssetError(f"Zip extraction failed: {exc}") from exc

    # ------------------------------------------------------------------
    # File index
    # ------------------------------------------------------------------

    def build_file_index(self, extract_dir: Path) -> dict[str, Any]:
        """Recursively scan *extract_dir* and classify all files."""
        index: dict[str, list[str]] = {
            "all_files": [],
            "json_files": [],
            "markdown_files": [],
            "image_files": [],
            "html_files": [],
            "docx_files": [],
            "latex_files": [],
            "unknown_files": [],
        }

        for fpath in sorted(extract_dir.rglob("*")):
            if not fpath.is_file():
                continue
            rel = safe_rel_or_abs(fpath, self.config.run_dir)
            index["all_files"].append(rel)

            suffix = fpath.suffix.lower()
            if suffix in JSON_EXTENSIONS:
                index["json_files"].append(rel)
            elif suffix in MARKDOWN_EXTENSIONS:
                index["markdown_files"].append(rel)
            elif suffix in IMAGE_EXTENSIONS:
                index["image_files"].append(rel)
            elif suffix in HTML_EXTENSIONS:
                index["html_files"].append(rel)
            elif suffix in DOCX_EXTENSIONS:
                index["docx_files"].append(rel)
            elif suffix in LATEX_EXTENSIONS:
                index["latex_files"].append(rel)
            else:
                index["unknown_files"].append(rel)

        return index

    # ------------------------------------------------------------------
    # Manifest
    # ------------------------------------------------------------------

    def _build_manifest(
        self,
        ok: bool,
        batch_id: str,
        state: str,
        full_zip_url: str | None,
        error: dict[str, Any] | None = None,
        file_index: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Assemble the final manifest dict.

        When *error* is provided (failure case), the manifest includes an
        ``error`` section and minimal ``outputs`` / ``debug`` stubs.
        """
        cfg = self.config

        # Determine primary / middle / model / md from file index
        primary_json: str | None = None
        middle_json: str | None = None
        model_json: str | None = None
        full_md: str | None = None
        json_files: list[str] = []
        md_files: list[str] = []
        asset_files: list[str] = []

        if file_index is not None:
            json_files = file_index.get("json_files", [])
            md_files = file_index.get("markdown_files", [])
            asset_files = file_index.get("image_files", [])

            # Heuristics for primary json (content_list)
            for jf in json_files:
                fname = Path(jf).name.lower()
                if "content_list" in fname and fname.endswith(".json"):
                    primary_json = jf
                    break
            if primary_json is None and json_files:
                self._add_warning("No content_list JSON found; using first json file as primary")
                primary_json = json_files[0]

            # Heuristics for middle json
            for jf in json_files:
                fname = Path(jf).name.lower()
                if ("middle" in fname or "layout" in fname) and fname.endswith(".json"):
                    middle_json = jf
                    break
            if middle_json is None:
                self._add_warning("No middle/layout JSON found")

            # Heuristics for model json
            for jf in json_files:
                fname = Path(jf).name.lower()
                if "model" in fname and fname.endswith(".json"):
                    model_json = jf
                    break
            if model_json is None:
                self._add_warning("No model JSON found")

            # Heuristics for full.md
            for mf in md_files:
                if Path(mf).name == "full.md":
                    full_md = mf
                    break
            if full_md is None and md_files:
                self._add_warning("full.md not found; using first .md file")
                full_md = md_files[0]
            if full_md is None:
                self._add_warning("No markdown files found")

        if not json_files:
            self._add_warning("No JSON files found in extraction output")

        input_suffix = cfg.input_path.suffix.lower()

        # Use safe_rel_or_abs for all paths to avoid crashes when
        # --output-root points outside the current working directory.
        manifest: dict[str, Any] = {
            "ok": ok,
            "run_id": cfg.run_id,
            "input": {
                "path": safe_rel_or_abs(cfg.input_copy_path, cfg.run_dir),
                "file_name": cfg.input_path.name,
                "sha256": sha256_hex(cfg.input_path),
                "size_bytes": file_size(cfg.input_path),
                "suffix": input_suffix,
            },
            "mineru": {
                "api_mode": "precise_file_upload",
                "model_version": cfg.model_version,
                "language": cfg.language,
                "enable_formula": cfg.enable_formula,
                "enable_table": cfg.enable_table,
                "is_ocr": cfg.is_ocr,
                "batch_id": batch_id,
                "data_id": self._mineru_data_id or sanitize_data_id(cfg.run_id),
                "state": state,
                "full_zip_url": full_zip_url,
            },
            "outputs": {
                "root_dir": safe_rel_or_abs(cfg.run_dir),
                "zip_path": safe_rel_or_abs(cfg.zip_path) if cfg.zip_path.exists() else None,
                "extract_dir": safe_rel_or_abs(cfg.extract_dir),
                "markdown_files": md_files,
                "json_files": json_files,
                "asset_files": asset_files,
                "primary_json": primary_json,
                "middle_json": middle_json,
                "model_json": model_json,
                "full_md": full_md,
            },
            "debug": {
                "request_json": safe_rel_or_abs(cfg.debug_dir / "00_request.json"),
                "apply_upload_response": safe_rel_or_abs(cfg.debug_dir / "01_apply_upload_response.json"),
                "upload_result": safe_rel_or_abs(cfg.debug_dir / "02_upload_result.json"),
                "poll_history": safe_rel_or_abs(cfg.debug_dir / "03_poll_history.jsonl"),
                "final_result": safe_rel_or_abs(cfg.debug_dir / "04_final_result.json"),
                "file_index": safe_rel_or_abs(cfg.debug_dir / "05_file_index.json"),
                "warnings": safe_rel_or_abs(cfg.debug_dir / "warnings.jsonl"),
            },
        }

        if error is not None:
            manifest["error"] = error

        return manifest

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _parse_response(self, resp: requests.Response, label: str) -> dict[str, Any]:
        """Validate HTTP status and JSON body, return parsed dict."""
        if resp.status_code not in (200, 201, 204):
            text = resp.text[:500] if hasattr(resp, "text") else ""
            raise MinerUApiError(
                f"{label}: unexpected HTTP {resp.status_code}: {text}"
            )

        try:
            body = resp.json()
        except ValueError as exc:
            raise MinerUApiError(f"{label}: response is not valid JSON") from exc

        code = body.get("code")
        if code is not None and code != 0:
            msg = body.get("msg", body.get("message", "unknown error"))
            raise MinerUApiError(f"{label}: MinerU error code={code}, msg={msg}")

        return body

    def _write_debug(self, filename: str, data: Any) -> None:
        """Write a debug artifact as JSON."""
        path = self.config.debug_dir / filename
        self._write_json(path, data)

    def _write_json(self, path: Path, data: Any) -> None:
        """Write JSON to *path*."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, default=str, ensure_ascii=False), encoding="utf-8")

    def _write_jsonl(self, filename: str, entries: list[dict[str, Any]]) -> None:
        """Append list of dicts as JSONL to *filename* in debug dir."""
        path = self.config.debug_dir / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for entry in entries:
                f.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")

    def _add_warning(self, message: str) -> None:
        entry = {"timestamp": time.time(), "message": message}
        self._warnings.append(entry)
        logger.warning("[mineru] %s", message)

    def _flush_warnings(self) -> None:
        if not self._warnings:
            return
        self._write_jsonl("warnings.jsonl", self._warnings)
