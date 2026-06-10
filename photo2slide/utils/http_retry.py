"""HTTP retry logic for robust API calls."""

import time
import logging
from collections.abc import Callable
from typing import Any

import requests

logger = logging.getLogger(__name__)

RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
DEFAULT_MAX_RETRIES = 5
DEFAULT_BACKOFF_BASE = 2.0


def retry_request(
    fn: Callable[[], requests.Response],
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_base: float = DEFAULT_BACKOFF_BASE,
    description: str = "HTTP request",
) -> requests.Response:
    """Call *fn* with exponential backoff on retryable HTTP errors.

    *fn* should be a zero-argument callable that returns a ``requests.Response``.
    """
    last_exception: Exception | None = None

    for attempt in range(max_retries + 1):
        try:
            response = fn()
        except requests.RequestException as exc:
            last_exception = exc
            if attempt < max_retries:
                wait = backoff_base ** attempt
                logger.warning(
                    "%s: request error (attempt %d/%d), retrying in %.1fs: %s",
                    description, attempt + 1, max_retries + 1, wait, exc,
                )
                time.sleep(wait)
            continue

        if response.status_code in RETRYABLE_STATUSES and attempt < max_retries:
            wait = backoff_base ** attempt
            logger.warning(
                "%s: HTTP %d (attempt %d/%d), retrying in %.1fs",
                description, response.status_code, attempt + 1, max_retries + 1, wait,
            )
            time.sleep(wait)
            continue

        return response

    raise RuntimeError(
        f"{description}: failed after {max_retries + 1} attempts. "
        f"Last error: {last_exception}"
    ) from last_exception
