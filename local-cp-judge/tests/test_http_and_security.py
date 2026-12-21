from __future__ import annotations

import io
import urllib.error
from unittest.mock import patch

import pytest

from app.core.http_client import OfflineModeError, fetch_url_bytes
from app.sanitizer import sanitize_statement_html
from app.security_log import _sanitize_extra, sanitize_log_text


class _FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_fetch_url_bytes_success_and_retry() -> None:
    with patch("urllib.request.urlopen", return_value=_FakeResponse(b"hello")) as mock_open:
        assert fetch_url_bytes("https://example.com/ok", retries=1) == b"hello"
        assert mock_open.call_count == 1

    err_503 = urllib.error.HTTPError("https://example.com/r", 503, "Service Unavailable", {}, io.BytesIO(b""))
    with patch("urllib.request.urlopen", side_effect=[err_503, _FakeResponse(b"recovered")]) as mock_open:
        with patch("time.sleep"):
            assert fetch_url_bytes("https://example.com/r", retries=1, backoff_sec=0.01) == b"recovered"
            assert mock_open.call_count == 2


def test_fetch_url_bytes_no_retry_on_404_and_offline() -> None:
    err_404 = urllib.error.HTTPError("https://example.com/miss", 404, "Not Found", {}, io.BytesIO(b""))
    with patch("urllib.request.urlopen", side_effect=err_404) as mock_open:
        with pytest.raises(urllib.error.HTTPError):
            fetch_url_bytes("https://example.com/miss", retries=2)
        assert mock_open.call_count == 1

    with pytest.raises(OfflineModeError):
        fetch_url_bytes("https://example.com/x", offline_mode=True)


def test_sanitize_statement_html_blocks_scripts_and_events() -> None:
    dirty = (
        '<div onclick="alert(1)">'
        '<script>evil()</script>'
        '<p>Hello <strong>World</strong></p>'
        '<a href="javascript:alert(2)">bad</a>'
        '<img src="https://codeforces.com/img.png" onerror="boom()">'
        '</div>'
    )
    clean = sanitize_statement_html(dirty)
    assert "<script" not in clean.lower()
    assert "onclick" not in clean.lower()
    assert "onerror" not in clean.lower()
    assert "javascript:" not in clean.lower()
    assert "Hello" in clean and "<strong>World</strong>" in clean


def test_security_log_sanitization_and_redaction() -> None:
    assert "\n" not in sanitize_log_text("line1\nline2\r\n\x1b[31mred\x1b[0m")
    assert len(sanitize_log_text("x" * 500, max_len=50)) == 50

    extra = _sanitize_extra({
        "password": "secret",
        "csrf_token": "abc",
        "token_revoked": True,
        "contest_id": "10sep-contest",
    })
    assert extra["password"] == "[REDACTED]"
    assert extra["csrf_token"] == "[REDACTED]"
    assert extra["token_revoked"] is True
    assert extra["contest_id"] == "10sep-contest"
