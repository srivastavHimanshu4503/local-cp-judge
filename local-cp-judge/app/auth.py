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
from pathlib import Path
from typing import Any, Optional

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
TOKEN_TTL_SEC = 30 * 24 * 3600  # 30 days
AUTH_COOKIE_NAME = "cp_auth_token"

_DB_LOCK = threading.Lock()


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64u_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


class LocalAuthManager:
    """Offline-first local user authentication and per-user state storage backed by SQLite + scrypt."""

    def __init__(self, user_workspaces_root: Path) -> None:
        self.user_workspaces_root = user_workspaces_root
        self.user_workspaces_root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.user_workspaces_root / ".auth.db"
        self.secret_path = self.user_workspaces_root / ".auth_secret"
        self._secret = self._load_or_create_secret()
        self._init_db()

    def _load_or_create_secret(self) -> bytes:
        if self.secret_path.exists() and self.secret_path.is_file():
            raw = self.secret_path.read_text(encoding="utf-8", errors="replace").strip()
            if len(raw) >= 32:
                return raw.encode("utf-8")
        new_secret = secrets.token_hex(32)
        self.secret_path.write_text(new_secret, encoding="utf-8")
        return new_secret.encode("utf-8")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with _DB_LOCK:
            with self._connect() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        user_id TEXT PRIMARY KEY,
                        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                        display_name TEXT NOT NULL,
                        password_hash TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        last_login_at INTEGER NOT NULL
                    )
                    """
                )
                conn.commit()

    @staticmethod
    def normalize_username(raw: str) -> str:
        clean = (raw or "").strip()
        if not USERNAME_RE.match(clean):
            raise ValueError("Username must be 3-32 characters (letters, numbers, _, ., -).")
        return clean

    @staticmethod
    def hash_password(password: str) -> str:
        if not isinstance(password, str) or len(password) < 4:
            raise ValueError("Password must be at least 4 characters long.")
        salt = os.urandom(16)
        digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
        return f"scrypt${salt.hex()}${digest.hex()}"

    @staticmethod
    def verify_password(password: str, stored_hash: str) -> bool:
        try:
            algo, salt_hex, hash_hex = stored_hash.split("$", 2)
            if algo != "scrypt":
                return False
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(hash_hex)
            actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
            return hmac.compare_digest(actual, expected)
        except Exception:
            return False

    def create_token(self, user_id: str, username: str) -> str:
        payload = json.dumps(
            {
                "uid": user_id,
                "usr": username,
                "exp": int(time.time()) + TOKEN_TTL_SEC,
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
                return None
            payload = json.loads(_b64u_decode(p_b64).decode("utf-8"))
            if int(payload.get("exp", 0)) < int(time.time()):
                return None
            uid = str(payload.get("uid") or "")
            if not uid:
                return None
            return self.get_user_by_id(uid)
        except Exception:
            return None

    def get_user_by_id(self, user_id: str) -> Optional[dict[str, Any]]:
        with _DB_LOCK:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT user_id, username, display_name, created_at, last_login_at FROM users WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                return dict(row) if row else None

    def signup_user(self, username: str, password: str, display_name: str = "") -> dict[str, Any]:
        clean_user = self.normalize_username(username)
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
                conn.execute(
                    """
                    INSERT INTO users (user_id, username, display_name, password_hash, created_at, last_login_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, clean_user, clean_display, pw_hash, now_ts, now_ts),
                )
                conn.commit()

        user_dir = self.user_workspaces_root / user_id
        user_dir.mkdir(parents=True, exist_ok=True)
        return {
            "user_id": user_id,
            "username": clean_user,
            "display_name": clean_display,
            "created_at": now_ts,
            "last_login_at": now_ts,
        }

    def authenticate_user(self, username: str, password: str) -> Optional[dict[str, Any]]:
        clean_user = (username or "").strip()
        if not clean_user or not password:
            return None
        with _DB_LOCK:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE username = ?",
                    (clean_user,),
                ).fetchone()
                if not row:
                    return None
                if not self.verify_password(password, str(row["password_hash"])):
                    return None
                now_ts = int(time.time())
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

    def migrate_guest_workspace(self, guest_session_id: Optional[str], target_user_id: str) -> bool:
        if not guest_session_id or guest_session_id == target_user_id:
            return False
        src_dir = self.user_workspaces_root / guest_session_id
        dst_dir = self.user_workspaces_root / target_user_id
        if not src_dir.exists() or not src_dir.is_dir():
            return False
        dst_dir.mkdir(parents=True, exist_ok=True)

        migrated_any = False
        for item in src_dir.iterdir():
            target = dst_dir / item.name
            if item.is_dir():
                if not target.exists():
                    shutil.copytree(item, target)
                    migrated_any = True
                else:
                    shutil.copytree(item, target, dirs_exist_ok=True)
                    migrated_any = True
            elif item.is_file() and not target.exists():
                shutil.copy2(item, target)
                migrated_any = True
        return migrated_any

    def get_user_state_file(self, scope_id: str) -> Path:
        root = self.user_workspaces_root / scope_id
        root.mkdir(parents=True, exist_ok=True)
        return root / "user_state.json"

    def load_user_state(self, scope_id: str) -> dict[str, Any]:
        state_file = self.get_user_state_file(scope_id)
        if not state_file.exists() or not state_file.is_file():
            return {}
        try:
            raw = json.loads(state_file.read_text(encoding="utf-8", errors="replace"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def save_user_state(self, scope_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        state_file = self.get_user_state_file(scope_id)
        merged = self.load_user_state(scope_id)
        for key, val in payload.items():
            if val is not None:
                merged[key] = val
        merged["updated_at"] = int(time.time() * 1000)
        tmp = state_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        tmp.replace(state_file)
        return merged

    def count_user_solved_stats(self, scope_id: str) -> dict[str, int]:
        root = self.user_workspaces_root / scope_id
        if not root.exists() or not root.is_dir():
            return {"accepted_problems": 0, "submissions_count": 0}
        accepted_probs = 0
        sub_count = 0
        for acc_dir in root.rglob("accepted_code"):
            if acc_dir.is_dir() and any(f.is_file() for f in acc_dir.iterdir()):
                accepted_probs += 1
        for hist_file in root.rglob("submissions_history.json"):
            if hist_file.is_file():
                try:
                    raw = json.loads(hist_file.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(raw, list):
                        sub_count += len(raw)
                except Exception:
                    pass
        return {"accepted_problems": accepted_probs, "submissions_count": sub_count}
