"""Offline unit tests for MinerUApiAdapter.

These tests mock ``requests`` — no real API calls are made.
Mock response structures match the official MinerU v4 API format.
"""

from __future__ import annotations

import io
import json
import os
import re
import time
import zipfile
from pathlib import Path
from unittest import mock

import pytest

# Ensure the project root is on sys.path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from photo2slide.adapters.mineru_api_adapter import (
    MinerUApiAdapter,
    MinerUApiError,
    MinerUPollTimeout,
    MinerUAssetError,
    MinerUExtractConfig,
    resolve_token,
    sanitize_data_id,
    safe_rel_or_abs,
    sanitize_headers,
    SUPPORTED_SUFFIXES,
)
from photo2slide.utils.file_hash import sha256_hex
from photo2slide.utils.safe_extract import safe_extract_zip, UnsafeArchiveError


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _mock_time_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Globally mock time.sleep so retry backoff never actually waits."""
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    """Change to a temporary directory and change back after test."""
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


@pytest.fixture
def sample_jpeg(tmp_path: Path) -> Path:
    """Create a tiny fake JPEG file."""
    path = tmp_path / "inputs" / "12.jpeg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 100)
    return path


@pytest.fixture
def config(sample_jpeg: Path, tmp_workdir: Path) -> MinerUExtractConfig:
    """A default config pointing at *sample_jpeg*."""
    return MinerUExtractConfig(
        input_path=sample_jpeg,
        output_root=Path("outputs/mineru"),
        run_id="12",
        model_version="vlm",
        language="en",
        is_ocr=True,
        enable_table=True,
        enable_formula=True,
        timeout_sec=60,
        poll_interval_sec=1,
    )


# ---------------------------------------------------------------------------
# Reusable mock response builders (official MinerU structures)
# ---------------------------------------------------------------------------


def _make_apply_upload_response(batch_id: str = "batch-abc") -> dict:
    """Official MinerU /api/v4/file-urls/batch response."""
    return {
        "code": 0,
        "data": {
            "batch_id": batch_id,
            "file_urls": [f"https://upload.mineru.net/{batch_id}/12.jpeg"],
        },
        "msg": "ok",
    }


def _make_poll_done_response(
    batch_id: str = "batch-abc",
    data_id: str = "12",
    file_name: str = "12.jpeg",
    full_zip_url: str = "https://example.com/full.zip",
) -> dict:
    """Official MinerU /api/v4/extract-results/batch/<id> response (state=done)."""
    return {
        "code": 0,
        "data": {
            "batch_id": batch_id,
            "extract_result": [
                {
                    "file_name": file_name,
                    "data_id": data_id,
                    "state": "done",
                    "full_zip_url": full_zip_url,
                }
            ],
        },
        "msg": "ok",
    }


def _make_poll_failed_response(
    batch_id: str = "batch-abc",
    data_id: str = "12",
    file_name: str = "12.jpeg",
    err_msg: str = "parse failed",
) -> dict:
    """Official MinerU poll response (state=failed)."""
    return {
        "code": 0,
        "data": {
            "batch_id": batch_id,
            "extract_result": [
                {
                    "file_name": file_name,
                    "data_id": data_id,
                    "state": "failed",
                    "err_msg": err_msg,
                }
            ],
        },
        "msg": "ok",
    }


def _make_poll_running_response(
    batch_id: str = "batch-abc",
    data_id: str = "12",
    file_name: str = "12.jpeg",
) -> dict:
    """Official MinerU poll response (state=running, non-terminal)."""
    return {
        "code": 0,
        "data": {
            "batch_id": batch_id,
            "extract_result": [
                {
                    "file_name": file_name,
                    "data_id": data_id,
                    "state": "running",
                }
            ],
        },
        "msg": "ok",
    }


def _make_mock_resp(status_code: int = 200, json_body: dict | None = None) -> mock.MagicMock:
    """Build a requests.Response mock."""
    resp = mock.MagicMock()
    resp.status_code = status_code
    resp.text = ""
    if json_body is not None:
        resp.json.return_value = json_body
    return resp


# ---------------------------------------------------------------------------
# 1. test_missing_token
# ---------------------------------------------------------------------------


def test_missing_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """resolve_token raises MinerUApiError when neither env var is set."""
    monkeypatch.delenv("MINERU_TOKEN", raising=False)
    monkeypatch.delenv("MINERU_API_KEY", raising=False)
    with pytest.raises(MinerUApiError, match="MinerU token not found"):
        resolve_token()


# ---------------------------------------------------------------------------
# 2. test_build_run_id
# ---------------------------------------------------------------------------


def test_build_run_id(sample_jpeg: Path, tmp_workdir: Path) -> None:
    """When run_id is None, it's auto-generated from stem + sha256[:8]."""
    cfg = MinerUExtractConfig(
        input_path=sample_jpeg,
        output_root=Path("outputs/mineru"),
    )
    h = sha256_hex(sample_jpeg)
    expected = f"12_{h[:8]}"
    assert cfg.run_id == expected


def test_build_run_id_explicit(sample_jpeg: Path, tmp_workdir: Path) -> None:
    """Explicit run_id is used as-is (stringified)."""
    cfg = MinerUExtractConfig(
        input_path=sample_jpeg,
        output_root=Path("outputs/mineru"),
        run_id="custom-42",
    )
    assert cfg.run_id == "custom-42"


# ---------------------------------------------------------------------------
# 3. test_safe_extract_blocks_zip_slip
# ---------------------------------------------------------------------------


def test_safe_extract_normal_zip(tmp_path: Path) -> None:
    """Normal zip extraction works."""
    zip_path = tmp_path / "test.zip"
    extract_dir = tmp_path / "out"

    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("a/b.txt", "hello")
        zf.writestr("c.txt", "world")

    safe_extract_zip(zip_path, extract_dir)
    assert (extract_dir / "a" / "b.txt").read_text() == "hello"
    assert (extract_dir / "c.txt").read_text() == "world"


def test_safe_extract_blocks_absolute_path(tmp_path: Path) -> None:
    """Absolute paths inside zip are rejected."""
    zip_path = tmp_path / "evil.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("/etc/passwd", "bad")

    with pytest.raises(UnsafeArchiveError):
        safe_extract_zip(zip_path, tmp_path / "out")


def test_safe_extract_blocks_dot_dot(tmp_path: Path) -> None:
    """Paths with .. are rejected."""
    zip_path = tmp_path / "evil2.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("../outside.txt", "bad")

    with pytest.raises(UnsafeArchiveError):
        safe_extract_zip(zip_path, tmp_path / "out")


# ---------------------------------------------------------------------------
# 4. test_file_index_detects_json_md_images
# ---------------------------------------------------------------------------


def make_fake_extract_dir(base: Path) -> Path:
    """Create a minimal extracted directory structure."""
    extracted = base / "extracted"
    (extracted / "images").mkdir(parents=True)
    (extracted / "full.md").write_text("# Test")
    (extracted / "12_content_list.json").write_text("{}")
    (extracted / "12_middle.json").write_text("{}")
    (extracted / "12_model.json").write_text("{}")
    (extracted / "images" / "img_001.png").write_bytes(b"\x89PNG")
    (extracted / "images" / "img_002.jpg").write_bytes(b"\xff\xd8")
    (extracted / "extra.html").write_text("<html>")
    return extracted


def test_file_index_detects_all_types(tmp_workdir: Path) -> None:
    """build_file_index correctly classifies all file types."""
    cfg = MinerUExtractConfig(
        input_path=Path("inputs/12.jpeg"),
        output_root=Path("outputs/mineru"),
        run_id="12",
    )
    adapter = MinerUApiAdapter.__new__(MinerUApiAdapter)
    adapter.config = cfg
    adapter._token = None
    adapter._mineru_data_id = None
    adapter._warnings = []

    extracted = make_fake_extract_dir(cfg.extract_dir)
    index = adapter.build_file_index(extracted)

    json_files = index["json_files"]
    md_files = index["markdown_files"]
    img_files = index["image_files"]
    html_files = index["html_files"]

    assert len(json_files) == 3
    assert any("content_list" in f for f in json_files)
    assert any("middle" in f for f in json_files)
    assert any("model" in f for f in json_files)
    assert len(md_files) >= 1
    assert any("full.md" in f for f in md_files)
    assert len(img_files) == 2
    assert len(html_files) == 1
    assert len(index["all_files"]) == 7


# ---------------------------------------------------------------------------
# 5. test_manifest_contains_required_fields
# ---------------------------------------------------------------------------


REQUIRED_TOP_KEYS = {"ok", "run_id", "input", "mineru", "outputs", "debug"}
REQUIRED_INPUT_KEYS = {"path", "file_name", "sha256", "size_bytes", "suffix"}
REQUIRED_MINERU_KEYS = {
    "api_mode", "model_version", "language", "enable_formula",
    "enable_table", "is_ocr", "batch_id", "data_id", "state", "full_zip_url",
}
REQUIRED_OUTPUT_KEYS = {
    "root_dir", "zip_path", "extract_dir", "markdown_files",
    "json_files", "asset_files", "primary_json", "middle_json",
    "model_json", "full_md",
}
REQUIRED_DEBUG_KEYS = {
    "request_json", "apply_upload_response", "upload_result",
    "poll_history", "final_result", "file_index", "warnings",
}


def _make_index() -> dict:
    return {
        "all_files": [
            "extracted/12_content_list.json",
            "extracted/12_middle.json",
            "extracted/12_model.json",
            "extracted/full.md",
            "extracted/images/img_001.png",
        ],
        "json_files": [
            "extracted/12_content_list.json",
            "extracted/12_middle.json",
            "extracted/12_model.json",
        ],
        "markdown_files": ["extracted/full.md"],
        "image_files": ["extracted/images/img_001.png"],
        "html_files": [],
        "docx_files": [],
        "latex_files": [],
        "unknown_files": [],
    }


def test_manifest_contains_required_fields(tmp_workdir: Path, sample_jpeg: Path) -> None:
    """The manifest has all top-level and nested required keys (success case)."""
    cfg = MinerUExtractConfig(
        input_path=sample_jpeg,
        output_root=Path("outputs/mineru"),
        run_id="12",
    )
    adapter = MinerUApiAdapter.__new__(MinerUApiAdapter)
    adapter.config = cfg
    adapter._token = None
    adapter._mineru_data_id = None
    adapter._warnings = []

    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    cfg.zip_path.write_bytes(b"fake-zip")

    file_index = _make_index()
    manifest = adapter._build_manifest(
        ok=True,
        batch_id="batch-abc",
        state="done",
        full_zip_url="https://example.com/zip",
        file_index=file_index,
    )

    assert set(manifest.keys()) == REQUIRED_TOP_KEYS
    assert manifest["ok"] is True
    assert set(manifest["input"].keys()) == REQUIRED_INPUT_KEYS
    assert set(manifest["mineru"].keys()) == REQUIRED_MINERU_KEYS
    assert set(manifest["outputs"].keys()) == REQUIRED_OUTPUT_KEYS

    assert manifest["outputs"]["json_files"] == file_index["json_files"]
    assert manifest["outputs"]["asset_files"] == file_index["image_files"]
    assert "content_list" in manifest["outputs"]["primary_json"]
    assert "middle" in manifest["outputs"]["middle_json"]
    assert "model" in manifest["outputs"]["model_json"]
    assert "full.md" in manifest["outputs"]["full_md"]
    assert manifest["outputs"]["zip_path"] is not None

    debug_keys = set(manifest["debug"].keys())
    assert debug_keys == REQUIRED_DEBUG_KEYS

    # Error key should NOT be present on success
    assert "error" not in manifest

    # data_id should be present in mineru section
    assert "data_id" in manifest["mineru"]
    assert manifest["mineru"]["data_id"] is not None


def test_manifest_error_contains_error_key(tmp_workdir: Path, sample_jpeg: Path) -> None:
    """The manifest includes an error section when error is passed (failure case)."""
    cfg = MinerUExtractConfig(
        input_path=sample_jpeg,
        output_root=Path("outputs/mineru"),
        run_id="12",
    )
    adapter = MinerUApiAdapter.__new__(MinerUApiAdapter)
    adapter.config = cfg
    adapter._token = None
    adapter._mineru_data_id = None
    adapter._warnings = []

    error_dict = {"type": "MinerUApiError", "message": "extraction failed"}
    manifest = adapter._build_manifest(
        ok=False,
        batch_id="batch-abc",
        state="failed",
        full_zip_url=None,
        error=error_dict,
    )

    assert manifest["ok"] is False
    assert manifest["error"] == error_dict
    assert manifest["mineru"]["state"] == "failed"
    assert manifest["mineru"]["full_zip_url"] is None


def test_manifest_missing_files_sets_null(tmp_workdir: Path, sample_jpeg: Path) -> None:
    """When json/md files are missing, manifest.outputs fields are null."""
    cfg = MinerUExtractConfig(
        input_path=sample_jpeg,
        output_root=Path("outputs/mineru"),
        run_id="12",
    )
    adapter = MinerUApiAdapter.__new__(MinerUApiAdapter)
    adapter.config = cfg
    adapter._token = None
    adapter._mineru_data_id = None
    adapter._warnings = []

    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    cfg.zip_path.write_bytes(b"fake-zip")

    empty_index = {
        "all_files": [],
        "json_files": [],
        "markdown_files": [],
        "image_files": [],
        "html_files": [],
        "docx_files": [],
        "latex_files": [],
        "unknown_files": [],
    }

    manifest = adapter._build_manifest(
        ok=True,
        batch_id="batch-abc",
        state="done",
        full_zip_url="https://example.com/zip",
        file_index=empty_index,
    )

    assert manifest["outputs"]["primary_json"] is None
    assert manifest["outputs"]["middle_json"] is None
    assert manifest["outputs"]["model_json"] is None
    assert manifest["outputs"]["full_md"] is None
    assert manifest["outputs"]["asset_files"] == []
    assert len(adapter._warnings) > 0


# ---------------------------------------------------------------------------
# 6. test_poll_done  (official response structure)
# ---------------------------------------------------------------------------


def test_poll_done(config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    """poll_result returns the file result when state == done (official structure)."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    adapter = MinerUApiAdapter(config)

    done_body = _make_poll_done_response(
        batch_id="batch-abc",
        data_id="12",
        file_name="12.jpeg",
        full_zip_url="https://example.com/full.zip",
    )

    mock_resp = _make_mock_resp(200, done_body)

    with mock.patch("requests.get", return_value=mock_resp) as mock_get:
        result = adapter.poll_result("batch-abc")
        mock_get.assert_called()
        assert result["state"] == "done"
        assert result["full_zip_url"] == "https://example.com/full.zip"
        assert result["file_name"] == "12.jpeg"


def test_poll_done_with_running_then_done(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """poll_result keeps polling through running → done."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    adapter = MinerUApiAdapter(config)

    running_body = _make_poll_running_response()
    done_body = _make_poll_done_response(full_zip_url="https://example.com/full.zip")

    mock_running = _make_mock_resp(200, running_body)
    mock_done = _make_mock_resp(200, done_body)

    with mock.patch("requests.get", side_effect=[mock_running, mock_done]) as mock_get:
        result = adapter.poll_result("batch-abc")
        assert mock_get.call_count == 2
        assert result["state"] == "done"
        assert result["full_zip_url"] == "https://example.com/full.zip"


# ---------------------------------------------------------------------------
# 7. test_poll_failed  (now raises MinerUApiError)
# ---------------------------------------------------------------------------


def test_poll_failed_raises(config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    """poll_result raises MinerUApiError when state == failed."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    adapter = MinerUApiAdapter(config)

    failed_body = _make_poll_failed_response(err_msg="parse failed")

    mock_resp = _make_mock_resp(200, failed_body)

    with mock.patch("requests.get", return_value=mock_resp):
        with pytest.raises(MinerUApiError, match="parse failed"):
            adapter.poll_result("batch-abc")


# ---------------------------------------------------------------------------
# 8. test_poll_timeout
# ---------------------------------------------------------------------------


def test_poll_timeout(config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    """poll_result raises MinerUPollTimeout when never reaching a terminal state."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    config.timeout_sec = 0  # Force immediate timeout
    adapter = MinerUApiAdapter(config)

    with pytest.raises(MinerUPollTimeout, match="timed out"):
        adapter.poll_result("batch-abc")


# ---------------------------------------------------------------------------
# 9. request body structure tests
# ---------------------------------------------------------------------------


def test_request_body_is_ocr_inside_files(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """is_ocr is placed inside files[0], not at top level. language=en is sent."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    adapter = MinerUApiAdapter(config)

    apply_resp = _make_apply_upload_response()

    # Build a minimal zip for the download step
    def _fake_zip_bytes() -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("full.md", "# Hello")
            zf.writestr("12_content_list.json", "{}")
        return buf.getvalue()

    zip_bytes = _fake_zip_bytes()

    apply_mock = _make_mock_resp(200, apply_resp)
    upload_mock = _make_mock_resp(200)
    poll_mock = _make_mock_resp(200, _make_poll_done_response(
        data_id="12",
        full_zip_url="https://example.com/full.zip",
    ))
    download_mock = mock.MagicMock()
    download_mock.status_code = 200
    download_mock.iter_content.return_value = [zip_bytes]

    captured_request: dict | None = None

    def _capture_post(url: str, json: dict, headers: dict, timeout: int) -> mock.MagicMock:
        nonlocal captured_request
        captured_request = json
        return apply_mock

    with mock.patch("requests.post", side_effect=_capture_post):
        with mock.patch("requests.put", return_value=upload_mock):
            with mock.patch("requests.get", side_effect=[poll_mock, download_mock]):
                adapter.run()

    assert captured_request is not None
    # is_ocr should be inside files[0], not at top level
    assert "is_ocr" not in captured_request  # not at top level
    assert captured_request["files"][0]["is_ocr"] is True
    # language=en should be present at top level
    assert captured_request["language"] == "en"


def test_request_body_language_auto_omitted(
    tmp_workdir: Path, sample_jpeg: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When language=auto, the language field is omitted from the request body."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    cfg = MinerUExtractConfig(
        input_path=sample_jpeg,
        output_root=Path("outputs/mineru"),
        run_id="12",
        language="auto",
    )
    adapter = MinerUApiAdapter(cfg)

    apply_resp = _make_apply_upload_response()

    zip_bytes = io.BytesIO()
    with zipfile.ZipFile(zip_bytes, "w") as zf:
        zf.writestr("full.md", "# Hello")
        zf.writestr("12_content_list.json", "{}")
    zip_bytes.seek(0)
    zip_data = zip_bytes.read()
    zip_bytes.close()

    apply_mock = _make_mock_resp(200, apply_resp)
    upload_mock = _make_mock_resp(200)
    poll_mock = _make_mock_resp(200, _make_poll_done_response(
        data_id="12",
        full_zip_url="https://example.com/full.zip",
    ))
    download_mock = mock.MagicMock()
    download_mock.status_code = 200
    download_mock.iter_content.return_value = [zip_data]

    captured_request: dict | None = None

    def _capture_post(url: str, json: dict, headers: dict, timeout: int) -> mock.MagicMock:
        nonlocal captured_request
        captured_request = json
        return apply_mock

    with mock.patch("requests.post", side_effect=_capture_post):
        with mock.patch("requests.put", return_value=upload_mock):
            with mock.patch("requests.get", side_effect=[poll_mock, download_mock]):
                adapter.run()

    assert captured_request is not None
    # language should NOT be present when auto
    assert "language" not in captured_request
    # But manifest still records the configured language
    assert cfg.language == "auto"


# ---------------------------------------------------------------------------
# 10. upload failure tests
# ---------------------------------------------------------------------------


def test_upload_failure_aborts_before_poll(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When upload returns non-2xx, run() raises MinerUApiError before polling."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    adapter = MinerUApiAdapter(config)

    apply_resp = _make_apply_upload_response()
    apply_mock = _make_mock_resp(200, apply_resp)
    upload_mock = _make_mock_resp(403)  # Forbidden — upload failed
    upload_mock.text = "Forbidden"

    get_called = []

    def _track_get(*args: object, **kwargs: object) -> mock.MagicMock:
        get_called.append(True)
        return _make_mock_resp(200, _make_poll_done_response())

    with mock.patch("requests.post", return_value=apply_mock):
        with mock.patch("requests.put", return_value=upload_mock):
            with mock.patch("requests.get", side_effect=_track_get):
                with pytest.raises(MinerUApiError, match="Upload failed"):
                    adapter.run()

    # Poll was never called
    assert len(get_called) == 0


# ---------------------------------------------------------------------------
# Additional tests
# ---------------------------------------------------------------------------


def test_unsupported_suffix(tmp_path: Path, tmp_workdir: Path) -> None:
    """Unsupported suffix raises MinerUApiError."""
    bad = tmp_path / "doc.docx"
    bad.write_text("hello")
    with pytest.raises(MinerUApiError, match="Unsupported input suffix"):
        MinerUExtractConfig(input_path=bad, output_root=Path("outputs/mineru"))


def test_input_not_found() -> None:
    """Missing input file raises Exception (from pathlib resolve)."""
    with pytest.raises(Exception):
        MinerUExtractConfig(
            input_path=Path("/nonexistent/file.jpeg"),
            output_root=Path("outputs/mineru"),
        )


def test_sanitize_headers() -> None:
    """Authorization header is redacted."""
    headers = {"Authorization": "Bearer secret123", "Content-Type": "application/json"}
    safe = sanitize_headers(headers)
    assert safe["Authorization"] == "Bearer ***"
    assert safe["Content-Type"] == "application/json"


def test_apply_upload_url_error(config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    """apply_upload_url raises MinerUApiError on HTTP 500."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")
    adapter = MinerUApiAdapter(config)

    mock_resp = _make_mock_resp(500)
    mock_resp.text = "internal error"

    with mock.patch("requests.post", return_value=mock_resp):
        with pytest.raises(MinerUApiError, match="apply upload url"):
            adapter.apply_upload_url({"files": []})


def test_run_skip_existing(config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    """When skip_existing is True and manifest has ok=true, re-use it."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")
    config.skip_existing = True

    adapter = MinerUApiAdapter(config)

    config.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    existing = {"ok": True, "run_id": "12"}
    config.manifest_path.write_text(json.dumps(existing))

    result = adapter.run()
    assert result["ok"] is True
    assert result["run_id"] == "12"


# ---------------------------------------------------------------------------
# BUGFIX 1: skip-existing does NOT require token
# ---------------------------------------------------------------------------


def test_skip_existing_does_not_require_token(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With --skip-existing and an existing ok=true manifest, no token needed."""
    monkeypatch.delenv("MINERU_TOKEN", raising=False)
    monkeypatch.delenv("MINERU_API_KEY", raising=False)
    config.skip_existing = True

    adapter = MinerUApiAdapter(config)

    # Write an existing ok=true manifest
    config.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    existing = {"ok": True, "run_id": "12", "mineru": {"state": "done"}}
    config.manifest_path.write_text(json.dumps(existing))

    result = adapter.run()
    assert result["ok"] is True
    assert result["run_id"] == "12"


def test_no_skip_existing_no_token_raises(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without --skip-existing and without a token, run() should fail with
    a clear token-missing error (once it tries to make an API call)."""
    monkeypatch.delenv("MINERU_TOKEN", raising=False)
    monkeypatch.delenv("MINERU_API_KEY", raising=False)

    adapter = MinerUApiAdapter(config)

    with pytest.raises(MinerUApiError, match="MinerU token not found"):
        adapter.run()


def test_token_resolved_lazily(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Adapter construction succeeds without token (lazy resolution).
    Token is only resolved on first API call."""
    monkeypatch.delenv("MINERU_TOKEN", raising=False)
    monkeypatch.delenv("MINERU_API_KEY", raising=False)

    # Construction should succeed
    adapter = MinerUApiAdapter(config)
    assert adapter._token is None

    # Calling _ensure_token() should raise
    with pytest.raises(MinerUApiError, match="MinerU token not found"):
        adapter._ensure_token()


def test_resolve_token_prefers_mineru_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """MINERU_TOKEN takes precedence over MINERU_API_KEY."""
    monkeypatch.setenv("MINERU_TOKEN", "primary")
    monkeypatch.setenv("MINERU_API_KEY", "fallback")
    assert resolve_token() == "primary"


def test_resolve_token_falls_back_to_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """MINERU_API_KEY is used when MINERU_TOKEN is absent."""
    monkeypatch.delenv("MINERU_TOKEN", raising=False)
    monkeypatch.setenv("MINERU_API_KEY", "fallback-key")
    assert resolve_token() == "fallback-key"


# ---------------------------------------------------------------------------
# BUGFIX 2: sanitize_data_id
# ---------------------------------------------------------------------------


def test_sanitize_data_id_simple() -> None:
    """Simple ASCII IDs pass through unchanged."""
    assert sanitize_data_id("12") == "12"
    assert sanitize_data_id("slide-01") == "slide-01"
    assert sanitize_data_id("my_file.v2") == "my_file.v2"


def test_sanitize_data_id_spaces() -> None:
    """Spaces become underscores."""
    assert sanitize_data_id("GPU LUT Mapping") == "GPU_LUT_Mapping"


def test_sanitize_data_id_special_chars() -> None:
    """Special characters become underscores, duplicates collapsed."""
    result = sanitize_data_id("slide(1).jpg")
    # '(' and ')' become '_', so "slide_1_.jpg" → collapse to "slide_1.jpg"
    # Actually: "slide(1).jpg" → slide_1_.jpg → slide_1_.jpg (no consecutive _ here)
    # Let me compute: s→s, l→l, i→i, d→d, e→e, (→_, 1→1, )→_, .→., j→j, p→p, g→g
    # = "slide_1_.jpg" — consecutive "_1_" has no consecutive underscores
    assert result == "slide_1_.jpg"
    assert all(c.isalnum() or c in "_.-" for c in result)


def test_sanitize_data_id_chinese() -> None:
    """Chinese characters become underscores."""
    result = sanitize_data_id("现场照片")
    # All 4 Chinese chars → 4 underscores → collapse to 1 → strip → empty → "file"
    assert len(result) > 0
    assert all(c.isalnum() or c in "_.-" for c in result)


def test_sanitize_data_id_empty() -> None:
    """Empty string falls back to 'file'."""
    assert sanitize_data_id("") == "file"


def test_sanitize_data_id_all_special() -> None:
    """All special chars → empty → fallback 'file'."""
    assert sanitize_data_id("!!!") == "file"


def test_sanitize_data_id_truncation() -> None:
    """Long strings are truncated to max_len (default 128)."""
    result = sanitize_data_id("a" * 200)
    assert len(result) <= 128
    assert result == "a" * 128


def test_sanitize_data_id_consecutive_underscores() -> None:
    """Consecutive underscores are collapsed."""
    result = sanitize_data_id("hello   world")
    # 3 spaces → 3 underscores → collapse to 1
    assert result == "hello_world"


# ---------------------------------------------------------------------------
# BUGFIX 3: safe_rel_or_abs
# ---------------------------------------------------------------------------


def test_safe_rel_or_abs_inside_cwd(tmp_workdir: Path) -> None:
    """Path inside cwd returns relative string."""
    cwd = Path.cwd()
    inner = cwd / "outputs" / "test"
    result = safe_rel_or_abs(inner)
    assert not result.startswith("/")
    assert "outputs/test" in result


def test_safe_rel_or_abs_outside_cwd(tmp_path: Path) -> None:
    """Path outside cwd returns absolute string without crashing."""
    outside = Path("/tmp") / "some_dir"
    result = safe_rel_or_abs(outside)
    # Should be absolute
    assert result.startswith("/")
    assert "some_dir" in result


def test_safe_rel_or_abs_custom_base(tmp_path: Path) -> None:
    """Custom base path works."""
    base = tmp_path / "base"
    target = tmp_path / "base" / "child" / "file.txt"
    result = safe_rel_or_abs(target, base=base)
    assert result == "child/file.txt"


def test_safe_rel_or_abs_outside_custom_base(tmp_path: Path) -> None:
    """Path outside custom base falls back to absolute."""
    base = tmp_path / "base"
    target = Path("/tmp") / "outside.txt"
    result = safe_rel_or_abs(target, base=base)
    assert result.startswith("/")


# ---------------------------------------------------------------------------
# .env loading test
# ---------------------------------------------------------------------------


def test_dotenv_loading_does_not_override_env(
    tmp_workdir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """System environment takes precedence over .env values.

    Writes a temporary .env file and verifies that an explicit env var wins.
    """
    monkeypatch.setenv("MINERU_TOKEN", "system_token")
    monkeypatch.delenv("MINERU_API_KEY", raising=False)

    # Write a .env file with a different token
    (tmp_workdir / ".env").write_text("MINERU_TOKEN=dotenv_token\n")

    # Simulate dotenv loading (system env wins, override=False)
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)

    # System env should still be the value
    assert resolve_token() == "system_token"


def test_dotenv_loading_fallback(
    tmp_workdir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When no system env, .env is used as fallback."""
    monkeypatch.delenv("MINERU_TOKEN", raising=False)
    monkeypatch.delenv("MINERU_API_KEY", raising=False)

    # Write a .env file
    (tmp_workdir / ".env").write_text("MINERU_TOKEN=dotenv_fallback\n")

    # Load dotenv
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)

    # Should pick up from .env
    assert resolve_token() == "dotenv_fallback"


# ---------------------------------------------------------------------------
# 11. apply upload response — official structure
# ---------------------------------------------------------------------------


def test_apply_upload_parses_official_structure(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """apply_upload_url correctly unwraps data.batch_id and data.file_urls."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")
    adapter = MinerUApiAdapter(config)

    resp_body = _make_apply_upload_response(batch_id="batch-xyz")
    mock_resp = _make_mock_resp(200, resp_body)

    with mock.patch("requests.post", return_value=mock_resp):
        result = adapter.apply_upload_url({"files": [{"name": "12.jpeg", "data_id": "12"}]})

    # The full response is returned (including data wrapper)
    assert result["code"] == 0
    assert result["data"]["batch_id"] == "batch-xyz"
    assert len(result["data"]["file_urls"]) == 1


# ---------------------------------------------------------------------------
# 12. test poll matches by file_name fallback
# ---------------------------------------------------------------------------


def test_poll_matches_by_file_name_fallback(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """poll_result falls back to file_name matching when data_id is different."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    adapter = MinerUApiAdapter(config)

    # data_id differs from run_id, but file_name matches
    done_body = {
        "code": 0,
        "data": {
            "batch_id": "batch-abc",
            "extract_result": [
                {
                    "file_name": "12.jpeg",
                    "data_id": "unexpected_id",
                    "state": "done",
                    "full_zip_url": "https://example.com/full.zip",
                }
            ],
        },
        "msg": "ok",
    }

    mock_resp = _make_mock_resp(200, done_body)

    with mock.patch("requests.get", return_value=mock_resp):
        result = adapter.poll_result("batch-abc")
        assert result["state"] == "done"
        assert result["full_zip_url"] == "https://example.com/full.zip"


def test_poll_single_result_fallback(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """poll_result falls back to the first (and only) extract_result when ids don't match."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    adapter = MinerUApiAdapter(config)

    done_body = {
        "code": 0,
        "data": {
            "batch_id": "batch-abc",
            "extract_result": [
                {
                    "file_name": "other.jpeg",
                    "data_id": "other_id",
                    "state": "done",
                    "full_zip_url": "https://example.com/other.zip",
                }
            ],
        },
        "msg": "ok",
    }

    mock_resp = _make_mock_resp(200, done_body)

    with mock.patch("requests.get", return_value=mock_resp):
        result = adapter.poll_result("batch-abc")
        # Falls back to single element
        assert result["state"] == "done"
        assert result["full_zip_url"] == "https://example.com/other.zip"


def test_poll_done_missing_full_zip_url_raises(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """poll_result raises MinerUApiError when done but full_zip_url is missing."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    adapter = MinerUApiAdapter(config)

    done_body = {
        "code": 0,
        "data": {
            "batch_id": "batch-abc",
            "extract_result": [
                {
                    "file_name": "12.jpeg",
                    "data_id": "12",
                    "state": "done",
                    # no full_zip_url!
                }
            ],
        },
        "msg": "ok",
    }

    mock_resp = _make_mock_resp(200, done_body)

    with mock.patch("requests.get", return_value=mock_resp):
        with pytest.raises(MinerUApiError, match="full_zip_url is missing"):
            adapter.poll_result("batch-abc")


def test_apply_upload_missing_batch_id_raises(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the API response contains no batch_id, raise."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")
    adapter = MinerUApiAdapter(config)

    # data has file_urls but no batch_id
    resp = _make_mock_resp(200, {
        "code": 0,
        "data": {"file_urls": ["https://example.com/upload"]},
        "msg": "ok",
    })

    with mock.patch("requests.post", return_value=resp):
        with pytest.raises(MinerUApiError, match="No batch_id"):
            adapter.apply_upload_url({"files": [{"name": "12.jpeg"}]})


def test_apply_upload_missing_file_urls_raises(
    config: MinerUExtractConfig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the API response contains no file_urls, raise."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")
    adapter = MinerUApiAdapter(config)

    resp = _make_mock_resp(200, {
        "code": 0,
        "data": {"batch_id": "batch-xyz"},
        "msg": "ok",
    })

    with mock.patch("requests.post", return_value=resp):
        with pytest.raises(MinerUApiError, match="No file_urls"):
            adapter.apply_upload_url({"files": [{"name": "12.jpeg"}]})


# ---------------------------------------------------------------------------
# 13. manifest path safety with safe_rel_or_abs
# ---------------------------------------------------------------------------


def test_manifest_paths_survive_outside_cwd(
    tmp_workdir: Path, sample_jpeg: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Manifest generation doesn't crash when output-root is outside cwd."""
    monkeypatch.setenv("MINERU_TOKEN", "test-token")

    # Use an output root outside the current working directory
    outside_root = Path("/tmp") / "p2s_test_outputs" / "mineru"
    cfg = MinerUExtractConfig(
        input_path=sample_jpeg,
        output_root=outside_root,
        run_id="12",
    )
    adapter = MinerUApiAdapter.__new__(MinerUApiAdapter)
    adapter.config = cfg
    adapter._token = None
    adapter._mineru_data_id = sanitize_data_id(cfg.run_id)
    adapter._warnings = []

    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    cfg.zip_path.write_bytes(b"fake-zip")

    file_index = _make_index()
    # Map the file paths so they are relative to the outside run_dir
    run_dir = cfg.run_dir
    adapted_index = {
        "all_files": [str(run_dir / f) for f in file_index["all_files"]],
        "json_files": [str(run_dir / f) for f in file_index["json_files"]],
        "markdown_files": [str(run_dir / f) for f in file_index["markdown_files"]],
        "image_files": [str(run_dir / f) for f in file_index["image_files"]],
        "html_files": [],
        "docx_files": [],
        "latex_files": [],
        "unknown_files": [],
    }

    manifest = adapter._build_manifest(
        ok=True,
        batch_id="batch-abc",
        state="done",
        full_zip_url="https://example.com/zip",
        file_index=adapted_index,
    )

    assert manifest["ok"] is True
    # root_dir should be an absolute path (outside cwd)
    assert manifest["outputs"]["root_dir"].startswith("/")
    # The manifest should not have crashed
    assert manifest["mineru"]["state"] == "done"
