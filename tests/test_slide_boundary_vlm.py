"""Tests for Phase 0 slide boundary VLM detection.

No real API calls — uses mock.patch on requests.post and PIL.
"""

import json
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

from photo2slide.phase0.slide_boundary_vlm import (
    detect_slide_boundary_vlm,
    _resolve_api_key,
    _compress_image,
    _encode_jpeg_bytes_to_data_url,
    _load_prompt,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_VALID_BOUNDARY_RESPONSE = {
    "schema_version": "slide_boundary_proposal_v1",
    "image_size": {"width": 640, "height": 480},
    "corners_px": {
        "top_left": [80, 40],
        "top_right": [550, 45],
        "bottom_right": [560, 420],
        "bottom_left": [70, 415],
    },
    "confidence": 0.92,
    "reason": "Outer slide boundary detected.",
}


def _make_mock_response(content_text: str) -> mock.MagicMock:
    mr = mock.MagicMock()
    mr.status_code = 200
    mr.headers = {}
    mr.json.return_value = {
        "choices": [{"message": {"content": content_text}}],
        "usage": {"total_tokens": 100},
        "model": "kimi-k2.5",
        "id": "resp-test",
    }
    return mr


def _create_test_image(path: Path, size: tuple[int, int] = (640, 480)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color=(128, 128, 128)).save(path, format="JPEG")


# ---------------------------------------------------------------------------
# Image compression
# ---------------------------------------------------------------------------


def test_compress_image_downscales_large_image(tmp_path: Path):
    img_path = tmp_path / "large.jpg"
    Image.new("RGB", (2000, 1500), color=(255, 255, 255)).save(img_path)
    jpeg_bytes, w, h = _compress_image(img_path)
    assert max(w, h) <= 1280
    assert len(jpeg_bytes) > 100


def test_compress_image_preserves_small_image(tmp_path: Path):
    img_path = tmp_path / "small.jpg"
    Image.new("RGB", (320, 240), color=(255, 0, 0)).save(img_path)
    jpeg_bytes, w, h = _compress_image(img_path)
    assert w == 320
    assert h == 240


def test_encode_jpeg_bytes_to_data_url():
    b64_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF"
    url = _encode_jpeg_bytes_to_data_url(b64_bytes)
    assert url.startswith("data:image/jpeg;base64,")
    assert "JFIF" not in url  # base64-encoded


# ---------------------------------------------------------------------------
# Prompt loading
# ---------------------------------------------------------------------------


def test_load_prompt_returns_string():
    prompt = _load_prompt()
    assert isinstance(prompt, str)
    assert len(prompt) > 50
    assert "slide" in prompt.lower() or "boundary" in prompt.lower()


# ---------------------------------------------------------------------------
# API key resolution
# ---------------------------------------------------------------------------


def test_resolve_api_key_prefers_p2s_vlm():
    with mock.patch.dict("os.environ", {
        "P2S_VLM_API_KEY": "p2s-key", "MOONSHOT_API_KEY": "moonshot-key",
    }):
        assert _resolve_api_key() == "p2s-key"


def test_resolve_api_key_falls_back_to_moonshot():
    with mock.patch.dict("os.environ", {"MOONSHOT_API_KEY": "moonshot-key"}, clear=True):
        assert _resolve_api_key() == "moonshot-key"


def test_resolve_api_key_none():
    with mock.patch.dict("os.environ", {}, clear=True):
        assert _resolve_api_key() is None


# ---------------------------------------------------------------------------
# Missing API key
# ---------------------------------------------------------------------------


def test_detect_boundary_missing_api_key(tmp_path: Path):
    img = tmp_path / "test.jpg"
    _create_test_image(img)
    with mock.patch.dict("os.environ", {}, clear=True):
        result = detect_slide_boundary_vlm(img)
    assert result["ok"] is False
    assert result["error_type"] == "missing_api_key"


# ---------------------------------------------------------------------------
# HTTP error
# ---------------------------------------------------------------------------


def test_detect_boundary_http_error(tmp_path: Path):
    img = tmp_path / "test.jpg"
    _create_test_image(img)
    mock_resp = mock.MagicMock()
    mock_resp.status_code = 500
    mock_resp.text = "Server Error"
    mock_resp.headers = {}

    with mock.patch("requests.post", return_value=mock_resp):
        with mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
            result = detect_slide_boundary_vlm(img)

    assert result["ok"] is False
    assert result["error_type"] == "http_500"


# ---------------------------------------------------------------------------
# Successful API call
# ---------------------------------------------------------------------------


def test_detect_boundary_success(tmp_path: Path):
    img = tmp_path / "test.jpg"
    _create_test_image(img, (640, 480))
    content = json.dumps(_VALID_BOUNDARY_RESPONSE)
    mock_resp = _make_mock_response(content)

    with mock.patch("requests.post", return_value=mock_resp):
        with mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
            result = detect_slide_boundary_vlm(img)

    assert result["ok"] is True
    assert result["parse_ok"] is True
    assert result["parsed"]["schema_version"] == "slide_boundary_proposal_v1"
    assert result["parsed"]["corners_px"]["top_left"] == [80, 40]
    assert result["parsed"]["confidence"] == 0.92
    assert result["compressed_size"] == [640, 480]


# ---------------------------------------------------------------------------
# No choices in response
# ---------------------------------------------------------------------------


def test_detect_boundary_no_choices(tmp_path: Path):
    img = tmp_path / "test.jpg"
    _create_test_image(img)
    mock_resp = mock.MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {}
    mock_resp.json.return_value = {"choices": [], "usage": {}}

    with mock.patch("requests.post", return_value=mock_resp):
        with mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
            result = detect_slide_boundary_vlm(img)

    assert result["ok"] is False
    assert result["error_type"] == "empty_choices"


# ---------------------------------------------------------------------------
# max_tokens hard cap at 2048
# ---------------------------------------------------------------------------


def test_detect_boundary_max_tokens_capped(tmp_path: Path):
    img = tmp_path / "test.jpg"
    _create_test_image(img)
    mock_resp = _make_mock_response(json.dumps(_VALID_BOUNDARY_RESPONSE))

    with mock.patch("requests.post", return_value=mock_resp) as mock_post:
        with mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
            result = detect_slide_boundary_vlm(img, max_tokens=5000)
            assert result["ok"] is True
            call_body = mock_post.call_args[1]["json"]
            assert call_body["max_tokens"] == 2048  # hard cap


# ---------------------------------------------------------------------------
# API response sanitisation — no key in response
# ---------------------------------------------------------------------------


def test_detect_boundary_response_has_no_key(tmp_path: Path):
    img = tmp_path / "test.jpg"
    _create_test_image(img)
    content = json.dumps(_VALID_BOUNDARY_RESPONSE)
    mock_resp = _make_mock_response(content)

    with mock.patch("requests.post", return_value=mock_resp):
        with mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
            result = detect_slide_boundary_vlm(img)

    resp_str = json.dumps(result["raw_response"])
    assert "test-key" not in resp_str


# ---------------------------------------------------------------------------
# Parse failure (unparseable JSON)
# ---------------------------------------------------------------------------


def test_detect_boundary_unparseable_json(tmp_path: Path):
    img = tmp_path / "test.jpg"
    _create_test_image(img)
    mock_resp = _make_mock_response("not json at all, just random text")

    with mock.patch("requests.post", return_value=mock_resp):
        with mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
            result = detect_slide_boundary_vlm(img)

    # API call succeeded but JSON parse failed
    assert result["ok"] is True  # API returned 200
    assert result["parse_ok"] is False
    assert result["parsed"] is None
