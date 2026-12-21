from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from app.security_log import audit_security_event, restrict_path_permissions

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
SCOPE_ID_RE = re.compile(r"^[a-zA-Z0-9_\-]{8,64}$")
USER_ID_RE = re.compile(r"^usr_[a-f0-9]{16}$")

TOKEN_TTL_SEC = 7 * 24 * 3600  # 7 days
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 256
MAX_PASSWORD_UTF8_BYTES = 1024
MAX_STATE_JSON_BYTES = 512 * 1024  # 512 KB limit per state/checklist JSON document

AUTH_COOKIE_NAME = "cp_auth_token"
GUEST_PROOF_COOKIE_NAME = "cp_guest_proof"
CSRF_COOKIE_NAME = "cp_csrf_token"
RESERVED_SCOPE_NAMES = frozenset({"default", "admin", "root", "system", "null", "undefined"})

_LOGIN_WINDOW_SEC = 300
_MAX_USER_LOGIN_FAILS = 5
_MAX_IP_LOGIN_FAILS = 20
_MAX_RATE_TRACKED_KEYS = 4096

_DB_LOCK = threading.Lock()
_RATE_LOCK = threading.Lock()

# Precomputed dummy scrypt hash used to equalize timing when a login username does not exist.
_DUMMY_SALT = b"0123456789abcdef"
_DUMMY_HASH = (
    f"scrypt${_DUMMY_SALT.hex()}$"
    + hashlib.scrypt(b"dummy-timing-guard", salt=_DUMMY_SALT, n=16384, r=8, p=1, dklen=32).hex()
)


class RateLimitExceededError(Exception):
    """Raised when login attempts exceed allowed brute-force thresholds."""

    def __init__(self, retry_after_sec: int, message: str = "Too many failed login attempts. Try again later.") -> None:
        super().__init__(message)
        self.retry_after_sec = max(1, int(retry_after_sec))


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64u_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


_restrict_permissions = restrict_path_permissions


class LocalAuthManager:
    """Offline-first local user authentication and per-user state storage backed by SQLite + scrypt."""

    def __init__(
        self,
        user_workspaces_root: Path,
        auth_data_dir: Optional[Path] = None,
        legacy_global_checklist_path: Optional[Path] = None,
    ) -> None:
        self.user_workspaces_root = user_workspaces_root.resolve()
        self.user_workspaces_root.mkdir(parents=True, exist_ok=True)
        self.auth_data_dir = (auth_data_dir or (self.user_workspaces_root.parent / ".local_auth")).resolve()
        self.auth_data_dir.mkdir(parents=True, exist_ok=True)
        _restrict_permissions(self.auth_data_dir, is_dir=True)

        self.db_path = self.auth_data_dir / ".auth.db"
        self.secret_path = self.auth_data_dir / ".auth_secret"
        self.legacy_global_checklist_path = (
            legacy_global_checklist_path.resolve() if legacy_global_checklist_path else None
        )

        self._login_failures: dict[str, list[float]] = {}
        self._migrate_legacy_auth_files()
        self._secret = self._load_or_create_secret()
        self._init_db()

    def _migrate_legacy_auth_files(self) -> None:
        """Relocates legacy .auth.db / .auth_secret out of user_workspaces/ into auth_data_dir."""
        legacy_names = (".auth_secret", ".auth.db", ".auth.db-wal", ".auth.db-shm")
        for name in legacy_names:
            legacy_file = self.user_workspaces_root / name
            target_file = self.auth_data_dir / name
            if legacy_file.exists() and legacy_file.is_file() and not legacy_file.is_symlink():
                if not target_file.exists():
                    shutil.move(str(legacy_file), str(target_file))
                else:
                    try:
                        legacy_file.unlink()
                    except OSError:
                        pass

    def _load_or_create_secret(self) -> bytes:
        if self.secret_path.exists() and self.secret_path.is_file() and not self.secret_path.is_symlink():
            raw = self.secret_path.read_text(encoding="utf-8", errors="replace").strip()
            if len(raw) >= 32:
                _restrict_permissions(self.secret_path, is_dir=False)
                return raw.encode("utf-8")
        new_secret = secrets.token_hex(32)
        self.secret_path.write_text(new_secret, encoding="utf-8")
        _restrict_permissions(self.secret_path, is_dir=False)
        return new_secret.encode("utf-8")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA secure_delete = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with _DB_LOCK:
            with self._connect() as conn:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
                conn.execute("PRAGMA secure_delete = ON")
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        user_id TEXT PRIMARY KEY,
                        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                        display_name TEXT NOT NULL,
                        password_hash TEXT NOT NULL,
                        token_version INTEGER NOT NULL DEFAULT 1,
                        created_at INTEGER NOT NULL,
                        last_login_at INTEGER NOT NULL
                    )
                    """
                )
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
                if "token_version" not in cols:
                    conn.execute("ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 1")

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS auth_sessions (
                        session_jti TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        expires_at INTEGER NOT NULL,
                        revoked_at INTEGER,
                        FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id, expires_at)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS user_states (
                        user_id TEXT PRIMARY KEY,
                        state_json TEXT NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS user_checklists (
                        user_id TEXT PRIMARY KEY,
                        checklist_json TEXT NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS guest_states (
                        guest_id TEXT PRIMARY KEY,
                        state_json TEXT NOT NULL,
                        updated_at INTEGER NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS guest_checklists (
                        guest_id TEXT PRIMARY KEY,
                        checklist_json TEXT NOT NULL,
                        updated_at INTEGER NOT NULL
                    )
                    """
                )
                conn.commit()
        _restrict_permissions(self.db_path, is_dir=False)

    @staticmethod
    def sanitize_guest_scope_id(raw: Optional[str]) -> Optional[str]:
        """Accepts valid anonymous/guest scope IDs while rejecting usr_* account IDs and reserved names."""
        if not raw or not isinstance(raw, str):
            return None
        cleaned = raw.strip()
        if not SCOPE_ID_RE.match(cleaned):
            return None
        lowered = cleaned.lower()
        if lowered.startswith("usr_") or lowered in RESERVED_SCOPE_NAMES:
            return None
        return cleaned

    @staticmethod
    def sanitize_user_id(raw: Optional[str]) -> Optional[str]:
        if not raw or not isinstance(raw, str):
            return None
        cleaned = raw.strip()
        return cleaned if USER_ID_RE.match(cleaned) else None

    def resolve_scope_workspace_dir(self, scope_id: str, *, allow_registered_user: bool = False) -> Path:
        """Resolves and validates containment of user_workspaces/<scope_id> without symlinks."""
        if allow_registered_user:
            clean = self.sanitize_user_id(scope_id) or self.sanitize_guest_scope_id(scope_id)
        else:
            clean = self.sanitize_guest_scope_id(scope_id)
        if not clean:
            raise ValueError("Invalid workspace scope identifier.")
        resolved = (self.user_workspaces_root / clean).resolve()
        if not resolved.is_relative_to(self.user_workspaces_root) or resolved == self.user_workspaces_root:
            raise ValueError("Workspace scope escapes root directory.")
        return resolved

    @staticmethod
    def normalize_username(raw: str) -> str:
        clean = (raw or "").strip()
        if not USERNAME_RE.match(clean):
            raise ValueError("Username must be 3-32 characters (letters, numbers, _, ., -).")
        return clean

    @staticmethod
    def hash_password(password: str) -> str:
        if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
            raise ValueError(f"Password must be at least {MIN_PASSWORD_LEN} characters long.")
        if len(password) > MAX_PASSWORD_LEN:
            raise ValueError(f"Password must be at most {MAX_PASSWORD_LEN} characters long.")
        pw_bytes = password.encode("utf-8")
        if len(pw_bytes) > MAX_PASSWORD_UTF8_BYTES:
            raise ValueError("Password exceeds maximum byte length.")
        salt = os.urandom(16)
        digest = hashlib.scrypt(pw_bytes, salt=salt, n=16384, r=8, p=1, dklen=32)
        return f"scrypt${salt.hex()}${digest.hex()}"

    @staticmethod
    def verify_password(password: str, stored_hash: str) -> bool:
        try:
            if not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LEN:
                return False
            pw_bytes = password.encode("utf-8")
            if len(pw_bytes) > MAX_PASSWORD_UTF8_BYTES:
                return False
            algo, salt_hex, hash_hex = stored_hash.split("$", 2)
            if algo != "scrypt":
                return False
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(hash_hex)
            actual = hashlib.scrypt(pw_bytes, salt=salt, n=16384, r=8, p=1, dklen=32)
            return hmac.compare_digest(actual, expected)
        except Exception:
            return False

    def _check_login_rate_limit(self, username_lower: str, client_key: str) -> None:
        now = time.monotonic()
        cutoff = now - _LOGIN_WINDOW_SEC
        with _RATE_LOCK:
            if len(self._login_failures) > _MAX_RATE_TRACKED_KEYS:
                stale_keys = [k for k, ts_list in self._login_failures.items() if not ts_list or ts_list[-1] < cutoff]
                for k in stale_keys:
                    del self._login_failures[k]
                if len(self._login_failures) > _MAX_RATE_TRACKED_KEYS:
                    self._login_failures.clear()

            for bucket_key, limit in ((f"user:{username_lower}", _MAX_USER_LOGIN_FAILS), (f"ip:{client_key}", _MAX_IP_LOGIN_FAILS)):
                recent = [t for t in self._login_failures.get(bucket_key, []) if t >= cutoff]
                self._login_failures[bucket_key] = recent
                if len(recent) >= limit:
                    retry_after = max(1, int(recent[0] + _LOGIN_WINDOW_SEC - now))
                    raise RateLimitExceededError(
                        retry_after_sec=retry_after,
                        message=f"Too many failed login attempts. Try again in {retry_after} seconds.",
                    )

    def _record_login_failure(self, username_lower: str, client_key: str) -> None:
        now = time.monotonic()
        cutoff = now - _LOGIN_WINDOW_SEC
        with _RATE_LOCK:
            for bucket_key in (f"user:{username_lower}", f"ip:{client_key}"):
                recent = [t for t in self._login_failures.get(bucket_key, []) if t >= cutoff]
                recent.append(now)
                self._login_failures[bucket_key] = recent

    def _clear_login_failures(self, username_lower: str, client_key: str) -> None:
        with _RATE_LOCK:
            self._login_failures.pop(f"user:{username_lower}", None)
            self._login_failures.pop(f"ip:{client_key}", None)

    def create_token(self, user_id: str, username: str) -> str:
        now_ts = int(time.time())
        exp_ts = now_ts + TOKEN_TTL_SEC
        jti = secrets.token_hex(16)

        with _DB_LOCK:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT token_version FROM users WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                if not row:
                    raise ValueError("Cannot issue token for unknown user.")
                token_version = int(row["token_version"] or 1)
                conn.execute(
                    "DELETE FROM auth_sessions WHERE expires_at < ? OR (revoked_at IS NOT NULL AND revoked_at < ?)",
                    (now_ts, now_ts - 86400),
                )
                conn.execute(
                    """
                    INSERT INTO auth_sessions (session_jti, user_id, created_at, expires_at, revoked_at)
                    VALUES (?, ?, ?, ?, NULL)
                    """,
                    (jti, user_id, now_ts, exp_ts),
                )
                conn.commit()

        payload = json.dumps(
            {
                "uid": user_id,
                "usr": username,
                "jti": jti,
                "ver": token_version,
                "exp": exp_ts,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        p_b64 = _b64u_encode(payload)
        sig = hmac.new(self._secret, p_b64.encode("ascii"), hashlib.sha256).digest()
        return f"{p_b64}.{_b64u_encode(sig)}"

    def verify_token(self, token: Optional[str]) -> Optional[dict[str, Any]]:
        if not token or not isinstance(token, str) or "." not in token:
            return None
        try:
            p_b64, s_b64 = token.strip().split(".", 1)
            expected_sig = hmac.new(self._secret, p_b64.encode("ascii"), hashlib.sha256).digest()
            actual_sig = _b64u_decode(s_b64)
            if not hmac.compare_digest(expected_sig, actual_sig):
                audit_security_event(
                    "auth_token_invalid",
                    severity="warning",
                    detail="Session token failed HMAC signature verification.",
                )
                return None
            payload = json.loads(_b64u_decode(p_b64).decode("utf-8"))
            if not isinstance(payload, dict):
                return None
            now_ts = int(time.time())
            if int(payload.get("exp", 0)) < now_ts:
                return None
            uid = str(payload.get("uid") or "")
            usr = str(payload.get("usr") or "")
            jti = str(payload.get("jti") or "")
            ver = int(payload.get("ver") or 0)
            if not uid or not usr or not jti or ver <= 0:
                return None

            with _DB_LOCK:
                with self._connect() as conn:
                    row = conn.execute(
                        """
                        SELECT u.user_id, u.username, u.display_name, u.token_version,
                               u.created_at, u.last_login_at,
                               s.expires_at, s.revoked_at
                        FROM users u
                        JOIN auth_sessions s ON s.user_id = u.user_id
                        WHERE u.user_id = ? AND s.session_jti = ?
                        """,
                        (uid, jti),
                    ).fetchone()
            if not row:
                return None
            if row["revoked_at"] is not None or int(row["expires_at"]) < now_ts:
                reason = "revoked" if row["revoked_at"] is not None else "expired"
                audit_security_event(
                    "auth_token_invalid",
                    severity="warning" if reason == "revoked" else "info",
                    actor=str(row["user_id"]),
                    detail=f"Rejected {reason} session token.",
                )
                return None
            if int(row["token_version"] or 1) != ver:
                return None
            if str(row["username"]).lower() != usr.lower():
                return None
            return {
                "user_id": row["user_id"],
                "username": row["username"],
                "display_name": row["display_name"],
                "created_at": row["created_at"],
                "last_login_at": row["last_login_at"],
                "jti": jti,
            }
        except Exception:
            audit_security_event(
                "auth_token_invalid",
                severity="warning",
                detail="Malformed or unparseable session token rejected.",
            )
            return None

    def revoke_token(self, token: Optional[str]) -> bool:
        """Revokes an active HMAC session token in SQLite auth_sessions."""
        if not token or not isinstance(token, str) or "." not in token:
            return False
        try:
            p_b64, s_b64 = token.strip().split(".", 1)
            expected_sig = hmac.new(self._secret, p_b64.encode("ascii"), hashlib.sha256).digest()
            actual_sig = _b64u_decode(s_b64)
            if not hmac.compare_digest(expected_sig, actual_sig):
                return False
            payload = json.loads(_b64u_decode(p_b64).decode("utf-8"))
            uid = str(payload.get("uid") or "")
            jti = str(payload.get("jti") or "")
            if not uid or not jti:
                return False
            now_ts = int(time.time())
            with _DB_LOCK:
                with self._connect() as conn:
                    cur = conn.execute(
                        "UPDATE auth_sessions SET revoked_at = ? WHERE session_jti = ? AND user_id = ? AND revoked_at IS NULL",
                        (now_ts, jti, uid),
                    )
                    conn.commit()
                    return cur.rowcount > 0
        except Exception:
            return False

    def create_guest_token(self, guest_sid: str) -> str:
        """Issues an HMAC proof token binding a browser to a server-minted guest session ID."""
        clean_gsid = self.sanitize_guest_scope_id(guest_sid)
        if not clean_gsid:
            raise ValueError("Invalid guest session ID.")
        payload = json.dumps(
            {
                "gsid": clean_gsid,
                "iat": int(time.time()),
            },
            separators=(",", ":"),
        ).encode("utf-8")
        p_b64 = _b64u_encode(payload)
        sig = hmac.new(self._secret, p_b64.encode("ascii"), hashlib.sha256).digest()
        return f"{p_b64}.{_b64u_encode(sig)}"

    def verify_guest_token(
        self,
        token: Optional[str],
        expected_guest_sid: Optional[str] = None,
    ) -> Optional[str]:
        """Verifies HMAC guest session proof and returns the verified guest scope ID."""
        if not token or not isinstance(token, str) or "." not in token:
            return None
        try:
            p_b64, s_b64 = token.strip().split(".", 1)
            expected_sig = hmac.new(self._secret, p_b64.encode("ascii"), hashlib.sha256).digest()
            actual_sig = _b64u_decode(s_b64)
            if not hmac.compare_digest(expected_sig, actual_sig):
                audit_security_event(
                    "guest_token_invalid",
                    severity="warning",
                    detail="Guest session proof token failed HMAC verification.",
                )
                return None
            payload = json.loads(_b64u_decode(p_b64).decode("utf-8"))
            if not isinstance(payload, dict):
                return None
            gsid = self.sanitize_guest_scope_id(str(payload.get("gsid") or ""))
            if not gsid:
                return None
            if expected_guest_sid is not None and not hmac.compare_digest(gsid, expected_guest_sid):
                return None
            return gsid
        except Exception:
            audit_security_event(
                "guest_token_invalid",
                severity="warning",
                detail="Malformed or unparseable guest proof token rejected.",
            )
            return None

    def create_csrf_token(self) -> str:
        """Issues an HMAC-signed CSRF token for double-submit cookie verification."""
        payload = json.dumps(
            {
                "nonce": secrets.token_hex(16),
                "iat": int(time.time()),
                "purpose": "csrf",
            },
            separators=(",", ":"),
        ).encode("utf-8")
        p_b64 = _b64u_encode(payload)
        sig = hmac.new(self._secret, p_b64.encode("ascii"), hashlib.sha256).digest()
        return f"{p_b64}.{_b64u_encode(sig)}"

    def verify_csrf_token(self, token: Optional[str]) -> bool:
        """Verifies HMAC signature, purpose, and TTL of a CSRF cookie/header token."""
        if not token or not isinstance(token, str) or "." not in token:
            return False
        try:
            p_b64, s_b64 = token.strip().split(".", 1)
            expected_sig = hmac.new(self._secret, p_b64.encode("ascii"), hashlib.sha256).digest()
            actual_sig = _b64u_decode(s_b64)
            if not hmac.compare_digest(expected_sig, actual_sig):
                return False
            payload = json.loads(_b64u_decode(p_b64).decode("utf-8"))
            if not isinstance(payload, dict) or payload.get("purpose") != "csrf":
                return False
            iat = int(payload.get("iat", 0))
            now_ts = int(time.time())
            return (now_ts - TOKEN_TTL_SEC) <= iat <= (now_ts + 300)
        except Exception:
            return False

    def get_import_token(self) -> str:
        """Returns the per-installation secret token authorizing the browser bookmarklet."""
        return hmac.new(self._secret, b"localcp-bookmarklet-import-v1", hashlib.sha256).hexdigest()

    def verify_import_token(self, token: Optional[str]) -> bool:
        if not token or not isinstance(token, str):
            return False
        return hmac.compare_digest(token.strip(), self.get_import_token())

    def get_user_by_id(self, user_id: str) -> Optional[dict[str, Any]]:
        clean_uid = self.sanitize_user_id(user_id)
        if not clean_uid:
            return None
        with _DB_LOCK:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT user_id, username, display_name, created_at, last_login_at FROM users WHERE user_id = ?",
                    (clean_uid,),
                ).fetchone()
                return dict(row) if row else None

    def signup_user(self, username: str, password: str, display_name: str = "") -> dict[str, Any]:
        clean_user = self.normalize_username(username)
        # Perform CPU/memory-heavy scrypt hashing outside _DB_LOCK.
        pw_hash = self.hash_password(password)
        clean_display = (display_name or clean_user).strip()[:48] or clean_user
        user_id = f"usr_{secrets.token_hex(8)}"
        now_ts = int(time.time())

        with _DB_LOCK:
            with self._connect() as conn:
                existing = conn.execute(
                    "SELECT 1 FROM users WHERE username = ?",
                    (clean_user,),
                ).fetchone()
                if existing:
                    raise FileExistsError(f"Username '{clean_user}' is already registered.")
                try:
                    conn.execute(
                        """
                        INSERT INTO users (user_id, username, display_name, password_hash, token_version, created_at, last_login_at)
                        VALUES (?, ?, ?, ?, 1, ?, ?)
                        """,
                        (user_id, clean_user, clean_display, pw_hash, now_ts, now_ts),
                    )
                    conn.commit()
                except sqlite3.IntegrityError as exc:
                    raise FileExistsError(f"Username '{clean_user}' is already registered.") from exc

        user_dir = self.resolve_scope_workspace_dir(user_id, allow_registered_user=True)
        user_dir.mkdir(parents=True, exist_ok=True)
        return {
            "user_id": user_id,
            "username": clean_user,
            "display_name": clean_display,
            "created_at": now_ts,
            "last_login_at": now_ts,
        }

    def authenticate_user(
        self,
        username: str,
        password: str,
        client_key: str = "local",
    ) -> Optional[dict[str, Any]]:
        clean_user = (username or "").strip()
        if not clean_user or not password:
            return None
        user_key = clean_user.lower()
        safe_client = (client_key or "local").strip()[:64] or "local"
        self._check_login_rate_limit(user_key, safe_client)

        with _DB_LOCK:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT user_id, username, display_name, password_hash, created_at
                    FROM users WHERE username = ?
                    """,
                    (clean_user,),
                ).fetchone()

        # Run scrypt verification OUTSIDE _DB_LOCK so concurrent DB reads/token checks never stall.
        if not row:
            self.verify_password(password, _DUMMY_HASH)
            self._record_login_failure(user_key, safe_client)
            return None

        if not self.verify_password(password, str(row["password_hash"])):
            self._record_login_failure(user_key, safe_client)
            return None

        self._clear_login_failures(user_key, safe_client)
        now_ts = int(time.time())
        with _DB_LOCK:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE users SET last_login_at = ? WHERE user_id = ?",
                    (now_ts, row["user_id"]),
                )
                conn.commit()
        return {
            "user_id": row["user_id"],
            "username": row["username"],
            "display_name": row["display_name"],
            "created_at": row["created_at"],
            "last_login_at": now_ts,
        }

    def _copy_dir_no_symlinks(self, src: Path, dst: Path) -> bool:
        """Copies workspace directories without dereferencing symlinks or touching legacy auth artifacts."""
        copied = False
        dst.mkdir(parents=True, exist_ok=True)
        for item in src.iterdir():
            if item.is_symlink():
                continue
            if item.name in {".auth.db", ".auth.db-wal", ".auth.db-shm", ".auth_secret", "user_state.json", "checklist.json"}:
                continue
            target = dst / item.name
            if item.is_dir():
                if self._copy_dir_no_symlinks(item, target):
                    copied = True
            elif item.is_file() and not target.exists():
                shutil.copy2(item, target)
                copied = True
        return copied

    def migrate_guest_workspace(self, guest_session_id: Optional[str], target_user_id: str) -> bool:
        """Migrates a strictly guest-scoped workspace & SQLite state/checklist to a newly created user."""
        clean_guest = self.sanitize_guest_scope_id(guest_session_id)
        clean_uid = self.sanitize_user_id(target_user_id)
        if not clean_guest or not clean_uid or clean_guest == clean_uid:
            return False

        src_dir = self.resolve_scope_workspace_dir(clean_guest, allow_registered_user=False)
        dst_dir = self.resolve_scope_workspace_dir(clean_uid, allow_registered_user=True)

        migrated_any = False
        # Migrate legacy JSON files if still present on disk before folder copy.
        guest_state = self.load_user_state(clean_guest)
        guest_checklist = self.load_checklist(clean_guest)

        with _DB_LOCK:
            with self._connect() as conn:
                if guest_state:
                    existing_st = conn.execute(
                        "SELECT 1 FROM user_states WHERE user_id = ?",
                        (clean_uid,),
                    ).fetchone()
                    if not existing_st:
                        raw_json = json.dumps(guest_state, separators=(",", ":"))
                        if len(raw_json.encode("utf-8")) <= MAX_STATE_JSON_BYTES:
                            conn.execute(
                                "INSERT INTO user_states (user_id, state_json, updated_at) VALUES (?, ?, ?)",
                                (clean_uid, raw_json, int(time.time() * 1000)),
                            )
                            migrated_any = True
                if guest_checklist and guest_checklist.get("contests"):
                    existing_cl = conn.execute(
                        "SELECT 1 FROM user_checklists WHERE user_id = ?",
                        (clean_uid,),
                    ).fetchone()
                    if not existing_cl:
                        raw_cl = json.dumps(guest_checklist, separators=(",", ":"))
                        if len(raw_cl.encode("utf-8")) <= MAX_STATE_JSON_BYTES:
                            conn.execute(
                                "INSERT INTO user_checklists (user_id, checklist_json, updated_at) VALUES (?, ?, ?)",
                                (clean_uid, raw_cl, int(time.time() * 1000)),
                            )
                            migrated_any = True
                conn.commit()

        if src_dir.exists() and src_dir.is_dir() and not src_dir.is_symlink():
            if self._copy_dir_no_symlinks(src_dir, dst_dir):
                migrated_any = True
        return migrated_any

    def _is_registered_user_scope(self, scope_id: Optional[str]) -> Optional[str]:
        uid = self.sanitize_user_id(scope_id)
        if not uid:
            return None
        with _DB_LOCK:
            with self._connect() as conn:
                row = conn.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone()
        return uid if row else None

    def _migrate_legacy_json_if_needed(self, scope_id: str, filename: str) -> Optional[dict[str, Any]]:
        try:
            root = self.resolve_scope_workspace_dir(scope_id, allow_registered_user=True)
        except ValueError:
            return None
        legacy_file = root / filename
        if not legacy_file.exists() or not legacy_file.is_file() or legacy_file.is_symlink():
            return None
        try:
            if legacy_file.stat().st_size > MAX_STATE_JSON_BYTES:
                return None
            raw = json.loads(legacy_file.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict):
                return raw
        except Exception:
            return None
        return None

    def load_user_state(self, scope_id: str) -> dict[str, Any]:
        reg_uid = self._is_registered_user_scope(scope_id)
        if reg_uid:
            with _DB_LOCK:
                with self._connect() as conn:
                    row = conn.execute(
                        "SELECT state_json FROM user_states WHERE user_id = ?",
                        (reg_uid,),
                    ).fetchone()
            if row:
                try:
                    raw = json.loads(row["state_json"])
                    return raw if isinstance(raw, dict) else {}
                except Exception:
                    return {}
            legacy = self._migrate_legacy_json_if_needed(reg_uid, "user_state.json")
            if legacy:
                self.save_user_state(reg_uid, legacy)
                return legacy
            return {}

        guest_sid = self.sanitize_guest_scope_id(scope_id)
        if not guest_sid:
            return {}
        with _DB_LOCK:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT state_json FROM guest_states WHERE guest_id = ?",
                    (guest_sid,),
                ).fetchone()
        if row:
            try:
                raw = json.loads(row["state_json"])
                return raw if isinstance(raw, dict) else {}
            except Exception:
                return {}
        legacy = self._migrate_legacy_json_if_needed(guest_sid, "user_state.json")
        if legacy:
            self.save_user_state(guest_sid, legacy)
            return legacy
        return {}

    def save_user_state(self, scope_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        reg_uid = self._is_registered_user_scope(scope_id)
        guest_sid = None if reg_uid else self.sanitize_guest_scope_id(scope_id)
        if not reg_uid and not guest_sid:
            raise ValueError("Invalid session scope for saving user state.")

        merged = self.load_user_state(reg_uid or guest_sid)
        for key, val in payload.items():
            if val is not None:
                merged[key] = val
        now_ms = int(time.time() * 1000)
        merged["updated_at"] = now_ms

        encoded = json.dumps(merged, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_STATE_JSON_BYTES:
            raise ValueError(f"User state payload exceeds {MAX_STATE_JSON_BYTES} bytes limit.")

        with _DB_LOCK:
            with self._connect() as conn:
                if reg_uid:
                    conn.execute(
                        """
                        INSERT INTO user_states (user_id, state_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(user_id) DO UPDATE SET
                            state_json = excluded.state_json,
                            updated_at = excluded.updated_at
                        """,
                        (reg_uid, encoded, now_ms),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO guest_states (guest_id, state_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(guest_id) DO UPDATE SET
                            state_json = excluded.state_json,
                            updated_at = excluded.updated_at
                        """,
                        (guest_sid, encoded, now_ms),
                    )
                conn.commit()
        return merged

    def load_checklist(self, scope_id: Optional[str]) -> dict[str, Any]:
        reg_uid = self._is_registered_user_scope(scope_id) if scope_id else None
        if reg_uid:
            with _DB_LOCK:
                with self._connect() as conn:
                    row = conn.execute(
                        "SELECT checklist_json FROM user_checklists WHERE user_id = ?",
                        (reg_uid,),
                    ).fetchone()
            if row:
                try:
                    raw = json.loads(row["checklist_json"])
                    return raw if isinstance(raw, dict) else {"contests": {}, "updated_at": None}
                except Exception:
                    return {"contests": {}, "updated_at": None}
            legacy = self._migrate_legacy_json_if_needed(reg_uid, "checklist.json")
            if legacy:
                self.save_checklist(reg_uid, legacy)
                return legacy
            return {"contests": {}, "updated_at": None}

        guest_key = self.sanitize_guest_scope_id(scope_id) if scope_id else None
        db_guest_key = guest_key or "__global__"
        with _DB_LOCK:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT checklist_json FROM guest_checklists WHERE guest_id = ?",
                    (db_guest_key,),
                ).fetchone()
        if row:
            try:
                raw = json.loads(row["checklist_json"])
                return raw if isinstance(raw, dict) else {"contests": {}, "updated_at": None}
            except Exception:
                return {"contests": {}, "updated_at": None}

        legacy: Optional[dict[str, Any]] = None
        if guest_key:
            legacy = self._migrate_legacy_json_if_needed(guest_key, "checklist.json")
        elif self.legacy_global_checklist_path and self.legacy_global_checklist_path.exists():
            try:
                if (
                    self.legacy_global_checklist_path.is_file()
                    and not self.legacy_global_checklist_path.is_symlink()
                    and self.legacy_global_checklist_path.stat().st_size <= MAX_STATE_JSON_BYTES
                ):
                    parsed = json.loads(self.legacy_global_checklist_path.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(parsed, dict):
                        legacy = parsed
            except Exception:
                legacy = None
        if legacy:
            self.save_checklist(guest_key, legacy)
            return legacy
        return {"contests": {}, "updated_at": None}

    def save_checklist(self, scope_id: Optional[str], payload: dict[str, Any]) -> dict[str, Any]:
        reg_uid = self._is_registered_user_scope(scope_id) if scope_id else None
        guest_key = None if reg_uid else (self.sanitize_guest_scope_id(scope_id) if scope_id else None)
        if scope_id and not reg_uid and not guest_key:
            raise ValueError("Invalid session scope for saving checklist.")

        encoded = json.dumps(payload, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_STATE_JSON_BYTES:
            raise ValueError(f"Checklist payload exceeds {MAX_STATE_JSON_BYTES} bytes limit.")

        now_ms = int(time.time() * 1000)
        db_guest_key = guest_key or "__global__"
        with _DB_LOCK:
            with self._connect() as conn:
                if reg_uid:
                    conn.execute(
                        """
                        INSERT INTO user_checklists (user_id, checklist_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(user_id) DO UPDATE SET
                            checklist_json = excluded.checklist_json,
                            updated_at = excluded.updated_at
                        """,
                        (reg_uid, encoded, now_ms),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO guest_checklists (guest_id, checklist_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(guest_id) DO UPDATE SET
                            checklist_json = excluded.checklist_json,
                            updated_at = excluded.updated_at
                        """,
                        (db_guest_key, encoded, now_ms),
                    )
                conn.commit()
        return payload

    def count_user_solved_stats(self, scope_id: str) -> dict[str, int]:
        try:
            root = self.resolve_scope_workspace_dir(scope_id, allow_registered_user=True)
        except ValueError:
            return {"accepted_problems": 0, "submissions_count": 0}
        if not root.exists() or not root.is_dir() or root.is_symlink():
            return {"accepted_problems": 0, "submissions_count": 0}
        accepted_probs = 0
        sub_count = 0
        for acc_dir in root.rglob("accepted_code"):
            if acc_dir.is_symlink() or not acc_dir.is_dir():
                continue
            if any(f.is_file() and not f.is_symlink() for f in acc_dir.iterdir()):
                accepted_probs += 1
        for hist_file in root.rglob("submissions_history.json"):
            if hist_file.is_symlink() or not hist_file.is_file():
                continue
            try:
                raw = json.loads(hist_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(raw, list):
                    sub_count += len(raw)
            except Exception:
                pass
        return {"accepted_problems": accepted_probs, "submissions_count": sub_count}

    def check_db_ready(self) -> bool:
        """Lightweight SQLite readiness probe for /readyz."""
        try:
            with _DB_LOCK:
                with self._connect() as conn:
                    conn.execute("SELECT 1").fetchone()
            return True
        except Exception:
            return False

    def purge_expired_sessions(self, now_ts: Optional[int] = None) -> int:
        """Deletes expired or revoked auth_sessions rows. Returns number of rows removed."""
        cutoff = int(time.time()) if now_ts is None else int(now_ts)
        with _DB_LOCK:
            with self._connect() as conn:
                cur = conn.execute(
                    "DELETE FROM auth_sessions WHERE expires_at <= ? OR revoked_at IS NOT NULL",
                    (cutoff,),
                )
                conn.commit()
                return int(cur.rowcount or 0)
