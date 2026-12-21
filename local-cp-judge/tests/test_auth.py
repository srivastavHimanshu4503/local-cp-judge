from __future__ import annotations

import time
from pathlib import Path

import pytest

from app.auth import LocalAuthManager, RateLimitExceededError


def _make_auth(tmp_path: Path) -> LocalAuthManager:
    return LocalAuthManager(tmp_path / "ws", auth_data_dir=tmp_path / ".auth")


def test_signup_login_verify_and_revoke(tmp_path: Path) -> None:
    auth = _make_auth(tmp_path)
    user = auth.signup_user("alice_cp", "Str0ngPass!99", display_name="Alice")
    assert user["user_id"].startswith("usr_")
    assert user["username"] == "alice_cp"

    # Duplicate username rejected
    with pytest.raises(FileExistsError):
        auth.signup_user("ALICE_CP", "AnotherPass!99")

    # Wrong password rejected
    assert auth.authenticate_user("alice_cp", "WrongPassword1", client_key="127.0.0.1") is None

    # Correct login issues valid token
    logged_in = auth.authenticate_user("alice_cp", "Str0ngPass!99", client_key="127.0.0.1")
    assert logged_in is not None and logged_in["user_id"] == user["user_id"]

    token = auth.create_token(user["user_id"], user["username"])
    verified = auth.verify_token(token)
    assert verified is not None and verified["user_id"] == user["user_id"]

    # Revoke removes validity
    assert auth.revoke_token(token) is True
    assert auth.verify_token(token) is None
    assert auth.purge_expired_sessions() >= 1


def test_login_rate_limiting(tmp_path: Path) -> None:
    auth = _make_auth(tmp_path)
    auth.signup_user("bob_rate", "ValidPass!123")
    for _ in range(5):
        assert auth.authenticate_user("bob_rate", "bad-pass-xx", client_key="127.0.0.1") is None
    with pytest.raises(RateLimitExceededError) as exc:
        auth.authenticate_user("bob_rate", "bad-pass-xx", client_key="127.0.0.1")
    assert exc.value.retry_after_sec >= 1


def test_csrf_guest_and_import_tokens(tmp_path: Path) -> None:
    auth = _make_auth(tmp_path)
    csrf = auth.create_csrf_token()
    assert auth.verify_csrf_token(csrf) is True
    assert auth.verify_csrf_token("tampered.token") is False

    imp = auth.get_import_token()
    assert auth.verify_import_token(imp) is True
    assert auth.verify_import_token("wrong-token") is False

    guest_sid = "u_1122334455667788"
    gtok = auth.create_guest_token(guest_sid)
    assert auth.verify_guest_token(gtok, guest_sid) == guest_sid
    assert auth.verify_guest_token(gtok, "u_other1234567890") is None


def test_user_state_and_checklist_roundtrip(tmp_path: Path) -> None:
    auth = _make_auth(tmp_path)
    user = auth.signup_user("carol_db", "CarolPass!99")
    uid = user["user_id"]

    saved = auth.save_user_state(uid, {"theme": "clean-light", "cf_handle": "tourist"})
    assert saved["theme"] == "clean-light"
    loaded = auth.load_user_state(uid)
    assert loaded["cf_handle"] == "tourist"

    auth.save_checklist(uid, {"contests": {"10sep-contest": {"A": True}}})
    cl = auth.load_checklist(uid)
    assert cl["contests"]["10sep-contest"]["A"] is True

    # Guest scope isolation
    guest_sid = "u_abcdef1234567890"
    auth.save_user_state(guest_sid, {"theme": "vscode-dark"})
    assert auth.load_user_state(guest_sid)["theme"] == "vscode-dark"
    assert auth.load_user_state(uid)["theme"] == "clean-light"


def test_guest_scope_validation_and_purge(tmp_path: Path) -> None:
    auth = _make_auth(tmp_path)
    assert auth.sanitize_guest_scope_id("u_1234567890abcdef") == "u_1234567890abcdef"
    assert auth.sanitize_guest_scope_id("usr_1234567890abcdef") is None
    assert auth.sanitize_guest_scope_id("admin") is None
    assert auth.sanitize_guest_scope_id("../evil") is None

    # Purge with future timestamp clears expired rows cleanly
    assert auth.purge_expired_sessions(now_ts=int(time.time()) + 10_000_000) == 0
