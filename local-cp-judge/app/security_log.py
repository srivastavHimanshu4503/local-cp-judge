from __future__ import annotations

import getpass
import json
import logging
import os
import re
import subprocess
import threading
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Optional

SECURITY_LOGGER_NAME = "local_cp_judge.security"
DEFAULT_AUDIT_FILENAME = "security_audit.log"

security_logger = logging.getLogger(SECURITY_LOGGER_NAME)

_CONFIG_LOCK = threading.Lock()
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_SENSITIVE_KEY_RE = re.compile(
    r"(password|passwd|secret|token|cookie|authorization|auth_header|signature|csrf)",
    re.IGNORECASE,
)
_SAFE_EXTRA_KEYS = frozenset({"token_revoked", "migrated_guest"})
_SEVERITY_TO_LEVEL = {
    "info": logging.INFO,
    "warning": logging.WARNING,
    "warn": logging.WARNING,
    "error": logging.ERROR,
    "critical": logging.CRITICAL,
}


def restrict_path_permissions(path: Path, is_dir: bool) -> None:
    """Best-effort restriction of file/directory permissions to the current OS user only."""
    try:
        if os.name == "nt":
            username = getpass.getuser()
            if not username:
                return
            perm = "(OI)(CI)F" if is_dir else "F"
            subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", f"{username}:{perm}"],
                capture_output=True,
                text=True,
                timeout=5,
                shell=False,
            )
        else:
            os.chmod(path, 0o700 if is_dir else 0o600)
    except Exception:
        # Non-fatal on restricted filesystems or non-standard Windows account contexts.
        pass


def sanitize_log_text(value: Any, max_len: int = 240) -> str:
    """Strips ANSI escapes and control characters (CR/LF/tabs) to prevent log injection."""
    if value is None:
        return ""
    text = str(value)
    text = _ANSI_ESCAPE_RE.sub("", text)
    text = _CONTROL_CHARS_RE.sub(" ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 3] + "..."
    return text


def _sanitize_extra(extra: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Filters sensitive keys and normalizes extra audit fields into safe primitives."""
    if not extra:
        return {}
    cleaned: dict[str, Any] = {}
    for raw_key, val in extra.items():
        key = sanitize_log_text(raw_key, max_len=64)
        if not key:
            continue
        if key not in _SAFE_EXTRA_KEYS and _SENSITIVE_KEY_RE.search(key):
            cleaned[key] = "[REDACTED]"
            continue
        if isinstance(val, (bool, int, float)) or val is None:
            cleaned[key] = val
        else:
            cleaned[key] = sanitize_log_text(val, max_len=160)
    return cleaned


def _extract_request_context(request: Optional[Any]) -> dict[str, str]:
    """Extracts scrubbed HTTP request metadata for audit records without exposing secrets."""
    if request is None:
        return {}
    ctx: dict[str, str] = {}
    try:
        client = getattr(request, "client", None)
        if client and getattr(client, "host", None):
            ctx["client_ip"] = sanitize_log_text(client.host, max_len=64)
        method = getattr(request, "method", None)
        if method:
            ctx["method"] = sanitize_log_text(method, max_len=16).upper()
        url = getattr(request, "url", None)
        if url and getattr(url, "path", None):
            ctx["path"] = sanitize_log_text(url.path, max_len=200)
        headers = getattr(request, "headers", None)
        if headers:
            host = headers.get("host")
            if host:
                ctx["host"] = sanitize_log_text(host, max_len=120)
    except Exception:
        pass
    return ctx


def configure_security_audit_logger(
    log_dir: Path,
    filename: str = DEFAULT_AUDIT_FILENAME,
) -> Path:
    """Configures a rotating private JSON-lines security audit log file for local_cp_judge.security."""
    resolved_dir = log_dir.resolve()
    resolved_dir.mkdir(parents=True, exist_ok=True)
    restrict_path_permissions(resolved_dir, is_dir=True)
    log_path = (resolved_dir / filename).resolve()
    if not log_path.is_relative_to(resolved_dir):
        raise ValueError("Invalid security audit log filename.")

    try:
        if not log_path.exists():
            log_path.touch(exist_ok=True)
        restrict_path_permissions(log_path, is_dir=False)
    except OSError:
        pass

    with _CONFIG_LOCK:
        target_str = str(log_path)
        has_handler = any(
            isinstance(h, RotatingFileHandler) and Path(h.baseFilename).resolve() == log_path
            for h in security_logger.handlers
        )
        if not has_handler:
            handler = RotatingFileHandler(
                target_str,
                maxBytes=2 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
                delay=True,
            )
            handler.setFormatter(logging.Formatter("%(message)s"))
            security_logger.addHandler(handler)
        security_logger.setLevel(logging.INFO)
        security_logger.propagate = False

    return log_path


def audit_security_event(
    event: str,
    *,
    severity: str = "info",
    detail: str = "",
    actor: Optional[str] = None,
    request: Optional[Any] = None,
    client_ip: Optional[str] = None,
    method: Optional[str] = None,
    path: Optional[str] = None,
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Emits a sanitized structured JSON security audit log record to local_cp_judge.security."""
    sev_norm = (severity or "info").strip().lower()
    if sev_norm not in _SEVERITY_TO_LEVEL:
        sev_norm = "info"
    level = _SEVERITY_TO_LEVEL[sev_norm]

    req_ctx = _extract_request_context(request)
    record: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "event": sanitize_log_text(event, max_len=80) or "security_event",
        "severity": sev_norm,
    }

    eff_ip = sanitize_log_text(client_ip, max_len=64) or req_ctx.get("client_ip", "")
    if eff_ip:
        record["client_ip"] = eff_ip

    eff_actor = sanitize_log_text(actor, max_len=80)
    if eff_actor:
        record["actor"] = eff_actor

    eff_method = sanitize_log_text(method, max_len=16).upper() or req_ctx.get("method", "")
    if eff_method:
        record["method"] = eff_method

    eff_path = sanitize_log_text(path, max_len=200) or req_ctx.get("path", "")
    if eff_path:
        record["path"] = eff_path

    if req_ctx.get("host"):
        record["host"] = req_ctx["host"]

    clean_detail = sanitize_log_text(detail, max_len=240)
    if clean_detail:
        record["detail"] = clean_detail

    clean_meta = _sanitize_extra(extra)
    if clean_meta:
        record["meta"] = clean_meta

    try:
        security_logger.log(level, json.dumps(record, ensure_ascii=False, separators=(",", ":")))
    except Exception:
        # Security logging must never interrupt request handling if disk I/O fails.
        pass

    return record
