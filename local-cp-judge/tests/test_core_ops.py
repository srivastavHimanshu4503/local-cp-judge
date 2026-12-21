from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from app import __version__
from app.auth import LocalAuthManager
from app.core.cleanup import cleanup_expired_guest_workspaces, cleanup_stale_build_scratch
from app.core.http_client import OfflineModeError, fetch_url_bytes
from tests.conftest import http_json


def test_cleanup_preserves_registered_users(tmp_path: Path) -> None:
    ws_root = tmp_path / "user_workspaces"
    ws_root.mkdir()
    old_guest = ws_root / "u_0123456789abcdef"
    fresh_guest = ws_root / "u_fedcba9876543210"
    reg_user = ws_root / "usr_0123456789abcdef"
    for d in (old_guest, fresh_guest, reg_user):
        d.mkdir()
    old_ts = time.time() - (45 * 86400)
    os.utime(old_guest, (old_ts, old_ts))
    os.utime(reg_user, (old_ts, old_ts))

    removed = cleanup_expired_guest_workspaces(ws_root, max_age_days=30)
    assert removed == 1
    assert not old_guest.exists()
    assert fresh_guest.exists()
    assert reg_user.exists()


def test_cleanup_stale_build_scratch(tmp_path: Path) -> None:
    build_root = tmp_path / "build"
    stale = build_root / "p1" / "stress_old"
    fresh = build_root / "p1" / "int_new"
    stale.mkdir(parents=True)
    fresh.mkdir(parents=True)
    old_ts = time.time() - 7200
    os.utime(stale, (old_ts, old_ts))

    removed = cleanup_stale_build_scratch(build_root, max_age_sec=3600)
    assert removed == 1
    assert not stale.exists()
    assert fresh.exists()


def test_http_client_offline_mode_short_circuits() -> None:
    with pytest.raises(OfflineModeError):
        fetch_url_bytes("https://codeforces.com/api/problemset.problems", offline_mode=True)


def test_auth_purge_expired_sessions_and_ready_probe(tmp_path: Path) -> None:
    auth = LocalAuthManager(tmp_path / "ws", auth_data_dir=tmp_path / ".auth")
    assert auth.check_db_ready() is True
    assert auth.purge_expired_sessions() == 0


def test_healthz_readyz_and_request_id(live_server: str) -> None:
    sc_h, body_h, hdrs_h = http_json(live_server, "/healthz")
    assert sc_h == 200 and body_h["status"] == "ok" and body_h["version"] == __version__
    assert hdrs_h.get("x-request-id") or hdrs_h.get("X-Request-ID")

    sc_r, body_r, _ = http_json(live_server, "/readyz")
    assert sc_r == 200 and body_r["status"] == "ready"
    assert body_r["checks"]["auth_db"] is True and body_r["checks"]["python_toolchain"] is True

    # Respect caller-supplied safe X-Request-ID
    _, _, hdrs_custom = http_json(live_server, "/healthz", headers={"X-Request-ID": "trace-abc-123"})
    rid = hdrs_custom.get("X-Request-ID") or hdrs_custom.get("x-request-id")
    assert rid == "trace-abc-123"
