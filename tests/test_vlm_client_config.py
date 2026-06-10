"""Tests for Phase 5A-2V: VLM client configuration and error handling.

No real API calls are made — uses mock.patch on requests.post.
"""

import json
from pathlib import Path
from unittest import mock

import pytest

from photo2slide.phase5.vlm_client import (
    propose_via_backend, call_kimi_vision, _encode_image_to_data_url,
)


# ---------------------------------------------------------------------------
# Image encoding
# ---------------------------------------------------------------------------


def test_encode_image_to_data_url(tmp_path: Path):
    from PIL import Image
    img = tmp_path / "test.png"
    Image.new("RGB", (10, 10)).save(img)
    url = _encode_image_to_data_url(img)
    assert url.startswith("data:image/png;base64,")
    assert len(url) > 30


# ---------------------------------------------------------------------------
# Missing API key
# ---------------------------------------------------------------------------


def test_call_kimi_vision_missing_api_key():
    with mock.patch.dict("os.environ", {}, clear=True):
        result = call_kimi_vision("/nonexistent/img.png", "prompt")
    assert result["ok"] is False
    assert result["error_type"] == "missing_api_key"


def test_propose_via_backend_vlm_missing_key():
    """backend=vlm without P2S_VLM_API_KEY → error wrapper proposal."""
    with mock.patch.dict("os.environ", {}, clear=True):
        # Force empty env
        raw = propose_via_backend("/nonexistent/img.png", backend="vlm")
        assert raw.get("_vlm_error") is True
        err = raw.get("_vlm_error_result", {})
        assert err.get("error_type") == "missing_api_key"


# ---------------------------------------------------------------------------
# HTTP error handling
# ---------------------------------------------------------------------------


def test_call_kimi_vision_http_error():
    """API returns non-200 → ok=False with error details."""
    mock_resp = mock.MagicMock()
    mock_resp.status_code = 500
    mock_resp.text = "Internal Server Error"
    mock_resp.headers = {}

    with mock.patch("requests.post", return_value=mock_resp), \
         mock.patch("photo2slide.phase5.vlm_client._encode_image_to_data_url",
                    return_value="data:image/png;base64,ZmFrZQ=="):
        with mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
            result = call_kimi_vision("/nonexistent/img.png", "prompt")
            assert result["ok"] is False
            assert result["error_type"] == "http_500"


def test_call_kimi_vision_success():
    """Successful API response → raw_text is extracted."""
    mock_resp = mock.MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {}
    mock_resp.json.return_value = {
        "choices": [{"message": {"content": '{"primitives":[]}'}}],
        "usage": {"total_tokens": 100},
        "model": "kimi-k2.5",
        "id": "resp-1",
    }

    with mock.patch("requests.post", return_value=mock_resp), \
         mock.patch("photo2slide.phase5.vlm_client._encode_image_to_data_url",
                    return_value="data:image/png;base64,ZmFrZQ=="):
        with mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
            result = call_kimi_vision("/nonexistent/img.png", "prompt")
            assert result["ok"] is True
            assert result["raw_text"] == '{"primitives":[]}'
            assert result["raw_response"]["model"] == "kimi-k2.5"
            # No API key in response
            assert "api_key" not in json.dumps(result["raw_response"]).lower()


# ---------------------------------------------------------------------------
# Propose via backend mock still works
# ---------------------------------------------------------------------------


def test_mock_backend_still_works():
    raw = propose_via_backend("img.png", backend="mock")
    assert raw["schema_version"] == "vlm_visual_primitive_proposal_v1"
    assert len(raw["primitives"]) >= 7


def test_mock_backend_does_not_call_api():
    """Mock backend never touches requests."""
    with mock.patch("requests.post") as mock_post:
        raw = propose_via_backend("img.png", backend="mock")
        mock_post.assert_not_called()
    assert len(raw["primitives"]) >= 7


# ---------------------------------------------------------------------------
# propose_and_validate with real VLM path
# ---------------------------------------------------------------------------


def test_propose_and_validate_vlm_api_error_propagates():
    """When VLM API fails, the combined report reflects api_call_ok=false."""
    from photo2slide.phase5.vlm_visual_primitive_proposer import propose_and_validate

    with mock.patch.dict("os.environ", {}, clear=True):
        raw, vp_ir, report = propose_and_validate(
            "img.png", backend="vlm",
        )

    assert report["api_call_ok"] is False
    assert report["ok"] is False
    assert len(vp_ir["primitives"]) == 0


def test_propose_and_validate_mock_ok():
    from photo2slide.phase5.vlm_visual_primitive_proposer import propose_and_validate
    _, vp_ir, report = propose_and_validate("img.png", backend="mock")
    assert report["ok"] is True
    assert report["kept_primitive_count"] >= 7
    assert len(vp_ir["primitives"]) >= 7
