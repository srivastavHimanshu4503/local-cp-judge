"""Centralized outbound HTTP helper with offline short-circuiting and bounded retries."""
from __future__ import annotations

import time
import urllib.error
import urllib.request
from typing import Optional

_RETRYABLE_STATUS_CODES = frozenset({502, 503, 504})


class OfflineModeError(RuntimeError):
    """Raised when an outbound request is attempted while offline_mode is enabled."""


def fetch_url_bytes(
    url: str,
    *,
    headers: Optional[dict[str, str]] = None,
    timeout_sec: float = 12.0,
    retries: int = 1,
    backoff_sec: float = 0.5,
    offline_mode: bool = False,
) -> bytes:
    """
    Fetches bytes from url with bounded timeout and retry/backoff on transient 502/503/504 errors.
    Immediately raises OfflineModeError when offline_mode=True.
    """
    if offline_mode:
        raise OfflineModeError("Outbound network requests are disabled in offline_mode.")

    req = urllib.request.Request(url, headers=dict(headers or {}), method="GET")
    attempts = max(1, int(retries) + 1)
    last_exc: Optional[Exception] = None

    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code not in _RETRYABLE_STATUS_CODES or attempt + 1 >= attempts:
                raise
            time.sleep(backoff_sec * (2 ** attempt))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt + 1 >= attempts:
                raise
            time.sleep(backoff_sec * (2 ** attempt))

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Failed to fetch {url}")
