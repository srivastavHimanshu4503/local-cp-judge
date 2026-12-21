from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import hmac
import io
import json
import logging
import math
import mimetypes
import os
import random
import re
import secrets
import shutil
import statistics
import string
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, AsyncGenerator, Optional
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.auth import (
    AUTH_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    GUEST_PROOF_COOKIE_NAME,
    TOKEN_TTL_SEC,
    LocalAuthManager,
    RateLimitExceededError,
)
from app.core.cleanup import cleanup_expired_guest_workspaces, cleanup_stale_build_scratch
from app.routers.system import build_system_router
from app.models import (
    AnalyticsDayBucket,
    AnalyticsLangRow,
    AnalyticsOverview,
    AnalyticsRatingRow,
    AnalyticsResponse,
    AnalyticsTopicRow,
    AppConfig,
    AuthLoginRequest,
    AuthSignupRequest,
    AuthStatusResponse,
    AuthUserInfo,
    CfVerdictSyncResponse,
    CheckerConfigResponse,
    CheckerUpdateRequest,
    ChecklistPayload,
    CodeResponse,
    CodeUpdateRequest,
    ContestMeta,
    CustomRunRequest,
    CustomRunResult,
    CustomTestCaseCreate,
    CustomTestCaseItem,
    FetchStatementResult,
    GeneratorConfigResponse,
    GeneratorUpdateRequest,
    ImportStatementRequest,
    JudgeRunRequest,
    JudgeSummary,
    LinkedPracticeFolderItem,
    LinkPracticeFolderRequest,
    OfficialSolutionItem,
    OpenExternalRequest,
    PracticeSettings,
    ProblemHistoryResponse,
    ProblemMeta,
    ProblemSolutionsResponse,
    ResetWorkspaceRequest,
    SampleTestCaseItem,
    SampleTestCaseUpdate,
    SnippetItem,
    SnippetListResponse,
    SnippetUpsertRequest,
    StressTestRequest,
    StressTestResult,
    SubmissionRecord,
    TestCaseInfo,
    UserStatePayload,
    Verdict,
)
from app.parser import (
    MOCK_QUIZ_CONTEST_ID,
    SAFE_IDENTIFIER_RE,
    extract_and_parse_contest,
    generate_mock_quiz,
    get_problem_test_cases,
    is_ignored_path,
    list_contests,
    load_contest,
    natural_sort_key,
    resolve_problem_template,
)
from app.practice import PracticeRegistry, is_practice_contest_id
from app.runner import (
    check_toolchains,
    compile_source,
    load_config,
    run_command_to_file,
    run_custom_input,
    run_generator_with_seed,
    run_interactive_test,
    run_single_test,
)
from app.sanitizer import (
    LOCAL_FONTS_CSS_SRI,
    LOCAL_FONTS_CSS_URL,
    build_katex_head_tags,
    sanitize_statement_html,
)

# Register font/asset MIME types explicitly so Windows hosts with minimal registry mappings
# never serve .woff2 or .ttf under generic types blocked by X-Content-Type-Options: nosniff.
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
from app.security_log import audit_security_event, configure_security_audit_logger

BASE_DIR = Path(__file__).resolve().parent.parent
WORKSPACES_ROOT = BASE_DIR / "workspaces"
USER_WORKSPACES_ROOT = BASE_DIR / "user_workspaces"
BUILD_ROOT = BASE_DIR / "build"
AUTH_DATA_DIR = BASE_DIR / ".local_auth"
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

WORKSPACES_ROOT.mkdir(parents=True, exist_ok=True)
USER_WORKSPACES_ROOT.mkdir(parents=True, exist_ok=True)
AUTH_DATA_DIR.mkdir(parents=True, exist_ok=True)
configure_security_audit_logger(AUTH_DATA_DIR)
TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

practice_registry = PracticeRegistry(BASE_DIR)
auth_manager = LocalAuthManager(
    USER_WORKSPACES_ROOT,
    auth_data_dir=AUTH_DATA_DIR,
    legacy_global_checklist_path=WORKSPACES_ROOT / ".checklist.json",
)

SESSION_COOKIE_NAME = "cp_session_id"
SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_\-]{8,64}$")

LANG_FILENAMES = {
    "python": "solution.py",
    "py": "solution.py",
    "java": "Main.java",
    "cpp": "solution.cpp",
    "c++": "solution.cpp",
}

EXTENSION_TO_LANG = {
    ".py": "python",
    ".java": "java",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
}

GLOBAL_TEMPLATES = {
    "python": "python_template.py",
    "java": "java_template.java",
    "cpp": "cpp_template.cpp",
}


def _resolve_supported_lang(lang: str) -> str:
    """Validates and normalizes language to 'python', 'java', or 'cpp'."""
    lang_key = (lang or "").lower().strip()
    if lang_key in ("python", "py"):
        return "python"
    if lang_key == "java":
        return "java"
    if lang_key in ("cpp", "c++"):
        return "cpp"
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Unsupported language '{lang}'. Supported: Python, Java, C++.",
    )

LOCAL_ORIGIN_RE = re.compile(r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", re.IGNORECASE)
ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]", "::1", "testserver"})
BOOKMARKLET_ALLOWED_ORIGINS = frozenset({
    "https://codeforces.com",
    "https://www.codeforces.com",
    "https://mirror.codeforces.com",
    "https://cses.fi",
    "https://atcoder.jp",
    "https://www.codechef.com",
    "https://codechef.com",
})
IMPORT_BOOKMARKLET_PATH = "/api/practice/import-from-url"

_ENABLE_API_DOCS = os.environ.get("LOCALCP_ENABLE_DOCS") == "1"
_logger = logging.getLogger("local_cp_judge.app")

_SAFE_REQUEST_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
_TOOLCHAIN_CACHE_TTL_SEC = 30.0
_toolchain_cache_lock = threading.Lock()
_toolchain_cache: dict[str, Any] = {"ts": 0.0, "data": None}
_judge_semaphore: Optional[asyncio.Semaphore] = None
_judge_semaphore_limit: int = 0


def _get_judge_semaphore() -> asyncio.Semaphore:
    """Lazily creates/updates the event-loop-bound execution semaphore from AppConfig."""
    global _judge_semaphore, _judge_semaphore_limit
    limit = max(1, int(load_config().max_concurrent_runs or 2))
    if _judge_semaphore is None or _judge_semaphore_limit != limit:
        _judge_semaphore = asyncio.Semaphore(limit)
        _judge_semaphore_limit = limit
    return _judge_semaphore


def _get_cached_toolchains(cfg: AppConfig, *, force_refresh: bool = False) -> dict[str, dict[str, Any]]:
    now = time.monotonic()
    with _toolchain_cache_lock:
        cached = _toolchain_cache.get("data")
        if not force_refresh and cached is not None and (now - float(_toolchain_cache.get("ts") or 0.0)) < _TOOLCHAIN_CACHE_TTL_SEC:
            return cached
    data = check_toolchains(cfg)
    with _toolchain_cache_lock:
        _toolchain_cache["ts"] = time.monotonic()
        _toolchain_cache["data"] = data
    return data


@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    try:
        purged = auth_manager.purge_expired_sessions()
        if purged:
            _logger.info("Purged %d expired auth session row(s) on startup.", purged)
    except Exception:
        _logger.exception("Failed to purge expired auth sessions during startup.")
    try:
        cleanup_stale_build_scratch(BUILD_ROOT, max_age_sec=24 * 3600)
        cleanup_expired_guest_workspaces(USER_WORKSPACES_ROOT, max_age_days=30)
    except Exception:
        _logger.exception("Failed during startup temp/guest cleanup.")
    _logger.info("Local CP Judge v%s started.", __version__)
    try:
        yield
    finally:
        _logger.info("Local CP Judge v%s shutting down cleanly.", __version__)


app = FastAPI(
    title="Local CP Judge",
    description="Standalone Local CP Web Judge & Workspace Manager for DOMjudge/ICPC archives",
    version=__version__,
    lifespan=_app_lifespan,
    docs_url="/docs" if _ENABLE_API_DOCS else None,
    redoc_url="/redoc" if _ENABLE_API_DOCS else None,
    openapi_url="/openapi.json" if _ENABLE_API_DOCS else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Session-Id", "X-CSRF-Token", "X-Requested-With"],
)


def _sanitize_guest_session_id(raw: Optional[str]) -> Optional[str]:
    return LocalAuthManager.sanitize_guest_scope_id(raw)


def _sanitize_session_id(raw: Optional[str], *, allow_registered_user: bool = False) -> Optional[str]:
    if allow_registered_user:
        return LocalAuthManager.sanitize_user_id(raw) or LocalAuthManager.sanitize_guest_scope_id(raw)
    return LocalAuthManager.sanitize_guest_scope_id(raw)


def get_session_id(
    request: Request,
    session_id: Optional[str] = Query(default=None),
) -> Optional[str]:
    """
    Resolves effective workspace scope:
    authenticated account user_id (verified via signed HttpOnly session cookie) takes priority;
    unauthenticated callers are strictly restricted to guest scopes (usr_* and reserved IDs rejected).
    """
    auth_token = request.cookies.get(AUTH_COOKIE_NAME)
    user = auth_manager.verify_token(auth_token)
    if user:
        return str(user["user_id"])

    proof_sid = auth_manager.verify_guest_token(request.cookies.get(GUEST_PROOF_COOKIE_NAME))
    candidate = (
        _sanitize_guest_session_id(session_id)
        or _sanitize_guest_session_id(request.headers.get("X-Session-Id"))
        or _sanitize_guest_session_id(request.cookies.get(SESSION_COOKIE_NAME))
    )
    return candidate or proof_sid


def _extract_host_without_port(host_header: str) -> str:
    h = (host_header or "").strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end_idx = h.find("]")
        return h[: end_idx + 1] if end_idx != -1 else h
    return h.split(":", 1)[0]


def _is_local_request(request: Request) -> bool:
    """Checks whether the HTTP request originated directly from localhost without proxies or cross-site forgery."""
    proxy_headers = ("cf-connecting-ip", "x-forwarded-for", "forwarded", "via", "true-client-ip", "x-real-ip")
    if any(h in request.headers for h in proxy_headers):
        return False
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost"):
        return False
    hostname = _extract_host_without_port(request.headers.get("host", ""))
    if hostname and hostname not in ALLOWED_LOCAL_HOSTS:
        return False
    origin = (request.headers.get("origin") or "").strip()
    if origin and not LOCAL_ORIGIN_RE.match(origin):
        return False
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site == "cross-site":
        return False
    return True


_WORKSPACE_SEED_LOCK = threading.Lock()


def _atomic_copy_file(src: Path, target_file: Path) -> None:
    """Copies src to target_file atomically via a same-directory temporary file."""
    tmp_path = target_file.with_name(f".{target_file.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        shutil.copy2(src, tmp_path)
        os.replace(tmp_path, target_file)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _seed_single_workspace_file(
    shared_problem_dir: Path,
    target_file: Path,
    lang_key: str,
    prob: Optional[ProblemMeta] = None,
    prefer_original: bool = True,
) -> None:
    """
    Populates target_file without overwriting non-empty user edits unless called explicitly.
    For practice problems, performs read-only copy-on-edit from source_file_map if prefer_original=True.
    Falls back to problem-specific template/ or global language template.
    """
    target_file.parent.mkdir(parents=True, exist_ok=True)
    if prefer_original and prob and prob.source_file_map.get(lang_key):
        src_orig = Path(prob.source_file_map[lang_key])
        if src_orig.exists() and src_orig.is_file() and src_orig.stat().st_size > 0:
            _atomic_copy_file(src_orig, target_file)
            return

    prob_tpl = resolve_problem_template(shared_problem_dir, lang_key)
    global_tpl = TEMPLATES_DIR / GLOBAL_TEMPLATES[lang_key]
    if prob_tpl and prob_tpl.exists():
        _atomic_copy_file(prob_tpl, target_file)
    elif global_tpl.exists():
        _atomic_copy_file(global_tpl, target_file)
    else:
        target_file.write_text("", encoding="utf-8")


def _seed_user_workspace(
    shared_problem_dir: Path,
    workspace_dir: Path,
    prob: Optional[ProblemMeta] = None,
) -> None:
    """Initializes an isolated per-user workspace from read-only source/templates without touching originals."""
    with _WORKSPACE_SEED_LOCK:
        workspace_dir.mkdir(parents=True, exist_ok=True)
        for lang_key in ("python", "java", "cpp"):
            dst = workspace_dir / LANG_FILENAMES[lang_key]
            uninitialized = dst.exists() and dst.stat().st_size == 0
            if not dst.exists() or uninitialized:
                _seed_single_workspace_file(shared_problem_dir, dst, lang_key, prob=prob, prefer_original=True)


MAX_UPLOAD_ZIP_BYTES = 100 * 1024 * 1024  # 100 MB compressed contest archive cap
MAX_CODE_BYTES = 1 * 1024 * 1024              # 1 MB per source code file
MAX_CUSTOM_INPUT_BYTES = 10 * 1024 * 1024     # 10 MB per custom stdin or saved custom test
MAX_IMPORT_STATEMENT_BYTES = 2 * 1024 * 1024  # 2 MB for imported practice statements/samples
MAX_CUSTOM_TESTS_PER_PROBLEM = 100
MAX_IMPORT_SAMPLES_COUNT = 25


def _utf8_byte_len(text: Optional[str]) -> int:
    """Returns UTF-8 encoded byte length of optional string content."""
    if not text:
        return 0
    return len(text.encode("utf-8", errors="replace"))


def _enforce_text_byte_limit(text: Optional[str], max_bytes: int, label: str) -> int:
    """Enforces an explicit UTF-8 byte ceiling and raises HTTP 413 when exceeded."""
    size = _utf8_byte_len(text)
    if size > max_bytes:
        limit_mb = max_bytes / (1024 * 1024)
        limit_str = f"{int(limit_mb)} MB" if limit_mb.is_integer() else f"{max_bytes} bytes"
        audit_security_event(
            "payload_limit_exceeded",
            severity="warning",
            detail=f"{label} exceeded {limit_str} limit.",
            extra={"bytes": size, "limit_bytes": max_bytes},
        )
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"{label} exceeds the {limit_str} size limit.",
        )
    return size
_WINDOWS_RESERVED_STEMS = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})


def _validate_safe_component(value: str, label: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned or not SAFE_IDENTIFIER_RE.match(cleaned) or ".." in cleaned or cleaned in {".", ".."}:
        audit_security_event(
            "path_validation_rejected",
            severity="warning",
            detail=f"Rejected unsafe {label} identifier.",
            extra={"component": label},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {label} identifier.",
        )
    return cleaned


def _resolve_contained(base_dir: Path, *parts: str) -> Path:
    root = base_dir.resolve()
    target = (root.joinpath(*parts)).resolve()
    if not target.is_relative_to(root):
        audit_security_event(
            "path_traversal_blocked",
            severity="warning",
            detail="Blocked path escaping container directory.",
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Illegal path traversal detected.",
        )
    return target


def get_problem_dirs(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str] = None,
    prob: Optional[ProblemMeta] = None,
) -> tuple[Path, Path, Path, Path]:
    """
    Resolves (shared_problem_dir, workspace_dir, build_dir, custom_tests_dir).
    Shared contest data/statements/submissions remain read-only in WORKSPACES_ROOT or practice_cache.
    User code, builds, and custom tests live in isolated user_workspaces/<session_id>/ folders.
    Original linked practice directories are NEVER written to.
    """
    clean_cid = _validate_safe_component(contest_id, "contest_id")
    clean_pid = _validate_safe_component(problem_id, "problem_id")

    if prob is None and is_practice_contest_id(clean_cid):
        _, prob = get_contest_and_problem(clean_cid, clean_pid)

    if prob and prob.is_practice:
        shared_dir = practice_registry.get_cache_problem_dir(clean_cid, clean_pid).resolve()
        shared_dir.mkdir(parents=True, exist_ok=True)
        sid = _sanitize_session_id(session_id, allow_registered_user=True) or "default"
        user_prob_dir = _resolve_contained(USER_WORKSPACES_ROOT, sid, clean_cid, clean_pid)
        workspace_dir = user_prob_dir / "workspace"
        custom_dir = user_prob_dir / "custom_tests"
        _seed_user_workspace(shared_dir, workspace_dir, prob=prob)
    else:
        shared_dir = _resolve_contained(WORKSPACES_ROOT, clean_cid, clean_pid)
        sid = _sanitize_session_id(session_id, allow_registered_user=True)
        if sid:
            user_prob_dir = _resolve_contained(USER_WORKSPACES_ROOT, sid, clean_cid, clean_pid)
            workspace_dir = user_prob_dir / "workspace"
            custom_dir = user_prob_dir / "custom_tests"
            _seed_user_workspace(shared_dir, workspace_dir, prob=prob)
        else:
            workspace_dir = shared_dir / "workspace"
            workspace_dir.mkdir(parents=True, exist_ok=True)
            custom_dir = shared_dir / "custom_tests"

    build_dir = workspace_dir / ".build"
    build_dir.mkdir(parents=True, exist_ok=True)
    custom_dir.mkdir(parents=True, exist_ok=True)
    return shared_dir, workspace_dir, build_dir, custom_dir


def _get_shared_problem_dir(contest_id: str, prob: ProblemMeta) -> Path:
    clean_cid = _validate_safe_component(contest_id, "contest_id")
    clean_pid = _validate_safe_component(prob.problem_id, "problem_id")
    if prob.is_practice:
        return practice_registry.get_cache_problem_dir(clean_cid, clean_pid)
    return _resolve_contained(WORKSPACES_ROOT, clean_cid, clean_pid)


def _get_sample_overrides_dir(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str] = None,
) -> Path:
    """
    Returns per-session directory for edited sample testcases without ever touching
    canonical problem data/sample or data/secret files.
    """
    clean_cid = _validate_safe_component(contest_id, "contest_id")
    clean_pid = _validate_safe_component(problem_id, "problem_id")
    sid = _sanitize_session_id(session_id, allow_registered_user=True)
    if is_practice_contest_id(clean_cid):
        sample_dir = _resolve_contained(USER_WORKSPACES_ROOT, sid or "default", clean_cid, clean_pid, "sample_overrides")
    elif sid:
        sample_dir = _resolve_contained(USER_WORKSPACES_ROOT, sid, clean_cid, clean_pid, "sample_overrides")
    else:
        sample_dir = _resolve_contained(WORKSPACES_ROOT, clean_cid, clean_pid, "workspace", "sample_overrides")
    sample_dir.mkdir(parents=True, exist_ok=True)
    return sample_dir


_CHECKER_LANG_FILENAMES = {
    "python": "checker.py",
    "java": "Checker.java",
    "cpp": "checker.cpp",
}
_INTERACTOR_LANG_FILENAMES = {
    "python": "interactor.py",
    "java": "Interactor.java",
    "cpp": "interactor.cpp",
}
_GENERATOR_LANG_FILENAMES = {
    "python": "gen.py",
    "java": "Gen.java",
    "cpp": "gen.cpp",
}
_MAX_STRESS_INPUT_BYTES = 256 * 1024
_CHECKER_MODES = frozenset({"checker", "interactive"})
_CHECKER_CONVENTIONS = frozenset({"standard", "domjudge"})
_ALLOWED_COMPARE_MODES = frozenset({"auto", "exact", "tokens", "float", "float_1e6", "float_1e9", "custom", "interactive"})
_MAX_BUNDLED_VALIDATOR_READ_BYTES = 256 * 1024


def _get_checker_filename(lang: str, mode: str) -> str:
    table = _INTERACTOR_LANG_FILENAMES if mode == "interactive" else _CHECKER_LANG_FILENAMES
    default_name = "interactor.py" if mode == "interactive" else "checker.py"
    return table.get(lang, default_name)


def _get_checker_dir(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str] = None,
    prob: Optional[ProblemMeta] = None,
) -> Path:
    """
    Returns per-session directory for isolated user-saved custom checker scripts.
    Archive output_validators/ are NEVER executed directly from shared contest directories.
    """
    clean_cid = _validate_safe_component(contest_id, "contest_id")
    clean_pid = _validate_safe_component(problem_id, "problem_id")
    sid = _sanitize_session_id(session_id, allow_registered_user=True)
    is_prac = (prob.is_practice if prob else False) or is_practice_contest_id(clean_cid)
    if is_prac:
        checker_dir = _resolve_contained(USER_WORKSPACES_ROOT, sid or "default", clean_cid, clean_pid, "checker")
    elif sid:
        checker_dir = _resolve_contained(USER_WORKSPACES_ROOT, sid, clean_cid, clean_pid, "checker")
    else:
        checker_dir = _resolve_contained(WORKSPACES_ROOT, clean_cid, clean_pid, "workspace", "checker")
    checker_dir.mkdir(parents=True, exist_ok=True)
    return checker_dir


def _load_checker_meta(checker_dir: Path) -> dict[str, Any]:
    meta_path = checker_dir / "checker_meta.json"
    default_meta = {"enabled": False, "lang": "python", "convention": "standard", "mode": "checker"}
    if not meta_path.exists() or not meta_path.is_file():
        return default_meta
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(raw, dict):
            return default_meta
        lang = str(raw.get("lang", "python")).lower().strip()
        if lang not in _CHECKER_LANG_FILENAMES:
            lang = "python"
        conv = str(raw.get("convention", "standard")).lower().strip()
        if conv not in _CHECKER_CONVENTIONS:
            conv = "standard"
        mode = str(raw.get("mode", "checker")).lower().strip()
        if mode not in _CHECKER_MODES:
            mode = "checker"
        return {
            "enabled": bool(raw.get("enabled", False)),
            "lang": lang,
            "convention": conv,
            "mode": mode,
        }
    except Exception:
        return default_meta


def _save_checker_meta(checker_dir: Path, *, enabled: bool, lang: str, convention: str, mode: str = "checker") -> None:
    meta_path = checker_dir / "checker_meta.json"
    tmp_path = checker_dir / f".checker_meta.{uuid.uuid4().hex[:8]}.tmp"
    safe_mode = mode if mode in _CHECKER_MODES else "checker"
    payload = {
        "enabled": bool(enabled),
        "lang": lang,
        "convention": convention,
        "mode": safe_mode,
    }
    try:
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, meta_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _get_stress_dir(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str] = None,
    prob: Optional[ProblemMeta] = None,
) -> Path:
    """Returns isolated per-session directory for user-saved stress-test generator scripts."""
    clean_cid = _validate_safe_component(contest_id, "contest_id")
    clean_pid = _validate_safe_component(problem_id, "problem_id")
    sid = _sanitize_session_id(session_id, allow_registered_user=True)
    is_prac = (prob.is_practice if prob else False) or is_practice_contest_id(clean_cid)
    if is_prac:
        stress_dir = _resolve_contained(USER_WORKSPACES_ROOT, sid or "default", clean_cid, clean_pid, "stress")
    elif sid:
        stress_dir = _resolve_contained(USER_WORKSPACES_ROOT, sid, clean_cid, clean_pid, "stress")
    else:
        stress_dir = _resolve_contained(WORKSPACES_ROOT, clean_cid, clean_pid, "workspace", "stress")
    stress_dir.mkdir(parents=True, exist_ok=True)
    return stress_dir


def _load_generator_meta(stress_dir: Path) -> dict[str, Any]:
    meta_path = stress_dir / "generator_meta.json"
    default_meta = {"enabled": False, "lang": "python"}
    if not meta_path.exists() or not meta_path.is_file():
        return default_meta
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(raw, dict):
            return default_meta
        lang = str(raw.get("lang", "python")).lower().strip()
        if lang not in _GENERATOR_LANG_FILENAMES:
            lang = "python"
        return {"enabled": bool(raw.get("enabled", False)), "lang": lang}
    except Exception:
        return default_meta


def _save_generator_meta(stress_dir: Path, *, enabled: bool, lang: str) -> None:
    meta_path = stress_dir / "generator_meta.json"
    tmp_path = stress_dir / f".generator_meta.{uuid.uuid4().hex[:8]}.tmp"
    payload = {"enabled": bool(enabled), "lang": lang}
    try:
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, meta_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _read_bundled_validators(problem_dir: Path, prob: ProblemMeta) -> list[dict[str, str]]:
    """Reads problem output_validators/ files safely as read-only inspection previews."""
    if not prob.bundled_validator_files:
        return []
    validators_root = (problem_dir / "output_validators").resolve()
    if not validators_root.exists() or not validators_root.is_dir() or validators_root.is_symlink():
        return []

    bundled: list[dict[str, str]] = []
    for rel_path in prob.bundled_validator_files[:16]:
        if not rel_path or ".." in rel_path or rel_path.startswith("/") or rel_path.startswith("\\"):
            continue
        candidate = (validators_root / rel_path).resolve()
        if not candidate.is_relative_to(validators_root):
            continue
        if not candidate.exists() or not candidate.is_file() or candidate.is_symlink():
            continue
        try:
            size_bytes = candidate.stat().st_size
            if size_bytes > _MAX_BUNDLED_VALIDATOR_READ_BYTES:
                content = f"# File '{rel_path}' exceeds 256 KB preview limit ({size_bytes} bytes)."
            else:
                raw_bytes = candidate.read_bytes()
                if b"\x00" in raw_bytes:
                    content = f"# Binary validator file '{rel_path}' ({size_bytes} bytes)."
                else:
                    content = raw_bytes.decode("utf-8", errors="replace")
        except OSError:
            continue

        ext = candidate.suffix.lower()
        lang = EXTENSION_TO_LANG.get(ext, "text")
        bundled.append({
            "filename": rel_path,
            "lang": lang,
            "code": content,
        })
    return bundled


def _resolve_compare_settings(
    prob: ProblemMeta,
    compare_mode: Optional[str],
    float_tolerance: Optional[float],
    checker_dir: Path,
) -> tuple[str, Optional[float], Optional[float], bool, dict[str, Any]]:
    """
    Resolves effective comparison strategy:
    ('exact' | 'tokens' | 'float' | 'custom', abs_tol, rel_tol, case_sensitive, checker_meta).
    Bundled archive validators are NEVER auto-executed without explicit user opt-in/save.
    """
    checker_meta = _load_checker_meta(checker_dir)
    mode = (compare_mode or "auto").strip().lower()
    if mode not in _ALLOWED_COMPARE_MODES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported compare_mode '{compare_mode}'.",
        )

    explicit_tol: Optional[float] = None
    if float_tolerance is not None:
        if not math.isfinite(float_tolerance) or float_tolerance < 0.0 or float_tolerance > 1.0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="float_tolerance must be finite and between 0.0 and 1.0.",
            )
        explicit_tol = float(float_tolerance)

    if mode == "interactive":
        return "interactive", None, None, prob.case_sensitive, checker_meta
    if mode == "custom":
        return "custom", None, None, prob.case_sensitive, checker_meta
    if mode == "exact":
        return "exact", None, None, True, checker_meta
    if mode == "tokens":
        return "tokens", None, None, prob.case_sensitive, checker_meta
    if mode == "float_1e6":
        return "float", 1e-6, 1e-6, prob.case_sensitive, checker_meta
    if mode == "float_1e9":
        return "float", 1e-9, 1e-9, prob.case_sensitive, checker_meta
    if mode == "float":
        abs_t = explicit_tol if explicit_tol is not None else (prob.float_abs_tol if prob.float_abs_tol is not None else 1e-6)
        rel_t = explicit_tol if explicit_tol is not None else (prob.float_rel_tol if prob.float_rel_tol is not None else 1e-6)
        return "float", abs_t, rel_t, prob.case_sensitive, checker_meta

    # mode == "auto"
    if checker_meta.get("enabled"):
        chk_mode = checker_meta.get("mode", "checker")
        chk_lang = checker_meta.get("lang", "python")
        chk_file = checker_dir / _get_checker_filename(chk_lang, chk_mode)
        if chk_file.exists() and chk_file.is_file():
            return ("interactive" if chk_mode == "interactive" else "custom"), None, None, prob.case_sensitive, checker_meta

    if prob.validation_mode == "float":
        abs_t = explicit_tol if explicit_tol is not None else prob.float_abs_tol
        rel_t = explicit_tol if explicit_tol is not None else prob.float_rel_tol
        return "float", abs_t, rel_t, prob.case_sensitive, checker_meta

    if not prob.case_sensitive:
        return "tokens", None, None, False, checker_meta

    return "exact", None, None, True, checker_meta


def _set_guest_session_cookies(response: Response, guest_sid: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=guest_sid,
        max_age=365 * 24 * 3600,
        samesite="lax",
        httponly=False,
        path="/",
    )
    response.set_cookie(
        key=GUEST_PROOF_COOKIE_NAME,
        value=auth_manager.create_guest_token(guest_sid),
        max_age=365 * 24 * 3600,
        samesite="lax",
        httponly=True,
        path="/",
    )


def _ensure_csrf_cookie(request: Request, response: Response) -> str:
    """Sets an HMAC-signed CSRF cookie for browser double-submit verification if absent/invalid."""
    existing = request.cookies.get(CSRF_COOKIE_NAME)
    if existing and auth_manager.verify_csrf_token(existing):
        return existing
    token = auth_manager.create_csrf_token()
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=token,
        max_age=TOKEN_TTL_SEC,
        samesite="lax",
        httponly=False,
        path="/",
    )
    return token


def _is_browser_request(request: Request) -> bool:
    if any(k in request.cookies for k in (AUTH_COOKIE_NAME, GUEST_PROOF_COOKIE_NAME, SESSION_COOKIE_NAME, CSRF_COOKIE_NAME)):
        return True
    if any(h in request.headers for h in ("origin", "referer", "sec-fetch-site", "sec-fetch-mode")):
        return True
    return False


def _apply_security_headers(response: Response) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response


def _deny_with_audit(
    request: Request,
    event: str,
    detail: str,
    *,
    status_code: int = status.HTTP_403_FORBIDDEN,
    plain_text: bool = False,
) -> Response:
    audit_security_event(event, severity="warning", detail=detail, request=request)
    if plain_text:
        return PlainTextResponse(detail, status_code=status_code)
    return JSONResponse({"detail": detail}, status_code=status_code)


def _require_local_request(
    request: Request,
    detail: str,
    *,
    event: str = "local_only_endpoint_rejected",
) -> None:
    if not _is_local_request(request):
        audit_security_event(event, severity="warning", detail=detail, request=request)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


async def _dispatch_security_and_session(request: Request, call_next) -> Response:
    # 1. Host header validation (defends against DNS rebinding attacks on localhost)
    hostname = _extract_host_without_port(request.headers.get("host", ""))
    if hostname and hostname not in ALLOWED_LOCAL_HOSTS:
        return _deny_with_audit(request, "host_rejected", "Forbidden Host header.")

    origin = (request.headers.get("origin") or "").strip()
    path = request.url.path
    method = request.method.upper()

    # 2. Tightly scoped bookmarklet CORS/PNA allowance for /api/practice/import-from-url ONLY
    if path == IMPORT_BOOKMARKLET_PATH and method == "OPTIONS":
        if origin in BOOKMARKLET_ALLOWED_ORIGINS:
            hdrs = {
                "Access-Control-Allow-Origin": origin,
                "Vary": "Origin, Access-Control-Request-Private-Network",
                "Access-Control-Allow-Methods": "POST, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, X-Import-Token",
                "Access-Control-Max-Age": "600",
            }
            if (request.headers.get("access-control-request-private-network") or "").strip().lower() == "true":
                hdrs["Access-Control-Allow-Private-Network"] = "true"
            return Response(status_code=status.HTTP_200_OK, headers=hdrs)
        if origin and not LOCAL_ORIGIN_RE.match(origin):
            return _deny_with_audit(
                request, "cors_origin_rejected", "Disallowed CORS origin.", plain_text=True
            )

    is_bookmarklet_post = path == IMPORT_BOOKMARKLET_PATH and method == "POST" and origin in BOOKMARKLET_ALLOWED_ORIGINS
    if is_bookmarklet_post:
        if not auth_manager.verify_import_token(request.headers.get("X-Import-Token")):
            return _deny_with_audit(
                request, "bookmarklet_token_rejected", "Missing or invalid X-Import-Token."
            )
        response = await call_next(request)
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        return response

    # 3. Cross-site & CSRF enforcement for all unsafe HTTP methods
    if method in {"POST", "PUT", "DELETE", "PATCH"}:
        sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
        if sec_fetch_site == "cross-site":
            return _deny_with_audit(request, "cross_site_rejected", "Blocked cross-site request.")

        if origin and not LOCAL_ORIGIN_RE.match(origin):
            return _deny_with_audit(request, "origin_rejected", "Blocked non-local request Origin.")

        referer = (request.headers.get("referer") or "").strip()
        if not origin and referer:
            ref_host = (urlparse(referer).hostname or "").lower()
            if ref_host not in {"127.0.0.1", "localhost", "::1"}:
                return _deny_with_audit(request, "referer_rejected", "Blocked non-local request Referer.")

        if _is_browser_request(request):
            csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME) or ""
            csrf_header = request.headers.get("X-CSRF-Token") or ""
            if (
                not csrf_cookie
                or not csrf_header
                or not hmac.compare_digest(csrf_cookie, csrf_header)
                or not auth_manager.verify_csrf_token(csrf_cookie)
            ):
                return _deny_with_audit(request, "csrf_rejected", "Invalid or missing CSRF token.")

    sid = (
        _sanitize_guest_session_id(request.query_params.get("session_id"))
        or _sanitize_guest_session_id(request.headers.get("X-Session-Id"))
        or _sanitize_guest_session_id(request.cookies.get(SESSION_COOKIE_NAME))
    )
    response = await call_next(request)
    if path.startswith("/static/vendor/") and method in {"GET", "HEAD"}:
        response.headers.setdefault("Access-Control-Allow-Origin", "*")
    if sid and request.cookies.get(SESSION_COOKIE_NAME) != sid:
        response.set_cookie(key=SESSION_COOKIE_NAME, value=sid, samesite="lax", httponly=False, path="/")
    return response


@app.middleware("http")
async def security_and_session_middleware(request: Request, call_next):
    raw_rid = (request.headers.get("X-Request-ID") or "").strip()
    request_id = raw_rid if _SAFE_REQUEST_ID_RE.match(raw_rid) else uuid.uuid4().hex[:16]
    request.state.request_id = request_id
    t0 = time.perf_counter()
    response = await _dispatch_security_and_session(request, call_next)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    response.headers.setdefault("X-Request-ID", request_id)
    if response.status_code >= 400 or elapsed_ms >= 2000.0:
        _logger.info(
            "http_req id=%s method=%s path=%s status=%d latency_ms=%.1f",
            request_id,
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
        )
    return _apply_security_headers(response)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> Response:
    _logger.exception("Unhandled internal error on %s %s", request.method, request.url.path)
    audit_security_event(
        "unhandled_server_error",
        severity="error",
        request=request,
        detail=f"Unhandled {type(exc).__name__}",
    )
    return _apply_security_headers(
        JSONResponse(
            {"detail": "Internal server error."},
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
    )


def get_contest_and_problem(contest_id: str, problem_id: str) -> tuple[ContestMeta, ProblemMeta]:
    """Resolves contest or practice sheet metadata, or raises 404 HTTPException."""
    clean_cid = _validate_safe_component(contest_id, "contest_id")
    clean_pid = _validate_safe_component(problem_id, "problem_id")
    if is_practice_contest_id(clean_cid):
        contest = practice_registry.get_sheet(clean_cid)
        if not contest:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Practice sheet '{clean_cid}' not found."
            )
    else:
        try:
            contest = load_contest(clean_cid, WORKSPACES_ROOT)
        except FileNotFoundError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Contest '{clean_cid}' not found in workspaces."
            )

    for p in contest.problems:
        if p.problem_id == clean_pid:
            return contest, p

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Problem '{problem_id}' not found in contest '{contest_id}'."
    )


# =====================================================================
# REST Endpoints
# =====================================================================

@app.get("/api/session")
def get_or_create_session(request: Request, response: Response):
    """Returns verified active session ID or provisions a fresh server-signed guest session."""
    _ensure_csrf_cookie(request, response)
    user = auth_manager.verify_token(request.cookies.get(AUTH_COOKIE_NAME))
    if user:
        return {"session_id": str(user["user_id"]), "authenticated": True}
    proof_sid = auth_manager.verify_guest_token(request.cookies.get(GUEST_PROOF_COOKIE_NAME))
    sid = proof_sid or f"u_{secrets.token_hex(12)}"
    if not proof_sid or request.cookies.get(SESSION_COOKIE_NAME) != sid:
        _set_guest_session_cookies(response, sid)
    return {"session_id": sid, "authenticated": False}


def _build_auth_status(
    user: Optional[dict],
    scope_id: Optional[str],
    migrated: bool = False,
) -> AuthStatusResponse:
    if not user:
        user_state = auth_manager.load_user_state(scope_id) if scope_id else {}
        return AuthStatusResponse(
            authenticated=False,
            user=None,
            effective_scope_id=scope_id,
            migrated_guest_data=False,
            user_state=user_state,
        )
    uid = str(user["user_id"])
    stats = auth_manager.count_user_solved_stats(uid)
    user_info = AuthUserInfo(
        user_id=uid,
        username=str(user["username"]),
        display_name=str(user.get("display_name") or user["username"]),
        created_at=int(user.get("created_at") or 0),
        last_login_at=int(user.get("last_login_at") or 0),
        accepted_problems=stats["accepted_problems"],
        submissions_count=stats["submissions_count"],
    )
    return AuthStatusResponse(
        authenticated=True,
        user=user_info,
        effective_scope_id=uid,
        migrated_guest_data=migrated,
        user_state=auth_manager.load_user_state(uid),
    )


@app.get("/api/auth/me", response_model=AuthStatusResponse)
def auth_me(request: Request, response: Response) -> AuthStatusResponse:
    """Returns active authenticated user profile & persisted state, or verified guest session state."""
    _ensure_csrf_cookie(request, response)
    user = auth_manager.verify_token(request.cookies.get(AUTH_COOKIE_NAME))
    if user:
        return _build_auth_status(user, str(user["user_id"]))
    proof_sid = auth_manager.verify_guest_token(request.cookies.get(GUEST_PROOF_COOKIE_NAME))
    if not proof_sid:
        proof_sid = f"u_{secrets.token_hex(12)}"
        _set_guest_session_cookies(response, proof_sid)
    return _build_auth_status(None, proof_sid)


@app.post("/api/auth/signup", response_model=AuthStatusResponse)
def auth_signup(payload: AuthSignupRequest, response: Response, request: Request) -> AuthStatusResponse:
    """Creates a local user account, migrates verified guest progress, and issues signed session cookie."""
    raw_migrate = (payload.migrate_guest_session_id or "").strip()
    if raw_migrate and not _sanitize_guest_session_id(raw_migrate):
        audit_security_event(
            "auth_signup_rejected",
            severity="warning",
            request=request,
            actor=payload.username,
            detail="Invalid or forbidden guest session ID for migration.",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or forbidden guest session ID for migration.",
        )

    validated_initial_state: Optional[dict] = None
    if isinstance(payload.initial_state, dict) and payload.initial_state:
        try:
            validated_initial_state = UserStatePayload.model_validate(payload.initial_state).model_dump(exclude_none=True)
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid initial state payload: {exc}")

    try:
        user = auth_manager.signup_user(payload.username, payload.password, payload.display_name)
    except ValueError as exc:
        audit_security_event(
            "auth_signup_failed",
            severity="warning",
            request=request,
            actor=payload.username,
            detail=str(exc),
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except FileExistsError as exc:
        audit_security_event(
            "auth_signup_failed",
            severity="warning",
            request=request,
            actor=payload.username,
            detail=str(exc),
        )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    guest_sid = (
        _sanitize_guest_session_id(raw_migrate)
        or _sanitize_guest_session_id(request.cookies.get(SESSION_COOKIE_NAME))
    )
    proof_cookie = request.cookies.get(GUEST_PROOF_COOKIE_NAME)
    verified_guest_sid = (
        guest_sid
        if guest_sid and auth_manager.verify_guest_token(proof_cookie, expected_guest_sid=guest_sid)
        else None
    )
    migrated = auth_manager.migrate_guest_workspace(verified_guest_sid, user["user_id"]) if verified_guest_sid else False
    if validated_initial_state:
        try:
            auth_manager.save_user_state(user["user_id"], validated_initial_state)
        except ValueError as exc:
            audit_security_event(
                "auth_signup_failed",
                severity="warning",
                request=request,
                actor=user["user_id"],
                detail=str(exc),
            )
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc))

    token = auth_manager.create_token(user["user_id"], user["username"])
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=TOKEN_TTL_SEC,
        samesite="lax",
        httponly=True,
        path="/",
    )
    audit_security_event(
        "auth_signup_success",
        severity="info",
        request=request,
        actor=user["user_id"],
        detail="User account created.",
        extra={"username": user["username"], "migrated_guest": migrated},
    )
    return _build_auth_status(user, user["user_id"], migrated=migrated)


@app.post("/api/auth/login", response_model=AuthStatusResponse)
def auth_login(payload: AuthLoginRequest, response: Response, request: Request) -> AuthStatusResponse:
    """Authenticates a local user account with rate limiting and issues a signed session cookie."""
    client_key = request.client.host if request.client else "local"
    try:
        user = auth_manager.authenticate_user(payload.username, payload.password, client_key=client_key)
    except RateLimitExceededError as exc:
        audit_security_event(
            "auth_login_rate_limited",
            severity="warning",
            request=request,
            actor=payload.username,
            detail=f"Login rate limit exceeded (retry_after={exc.retry_after_sec}s).",
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_sec)},
        )
    if not user:
        audit_security_event(
            "auth_login_failed",
            severity="warning",
            request=request,
            actor=payload.username,
            detail="Invalid username or password.",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    token = auth_manager.create_token(user["user_id"], user["username"])
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=TOKEN_TTL_SEC,
        samesite="lax",
        httponly=True,
        path="/",
    )
    audit_security_event(
        "auth_login_success",
        severity="info",
        request=request,
        actor=user["user_id"],
        detail="User logged in.",
        extra={"username": user["username"]},
    )
    return _build_auth_status(user, user["user_id"])


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response):
    """Revokes the active auth token server-side and clears the signed auth cookie."""
    raw_token = request.cookies.get(AUTH_COOKIE_NAME)
    user = auth_manager.verify_token(raw_token) if raw_token else None
    revoked = auth_manager.revoke_token(raw_token)
    response.delete_cookie(key=AUTH_COOKIE_NAME, path="/")
    audit_security_event(
        "auth_logout",
        severity="info",
        request=request,
        actor=str(user["user_id"]) if user else None,
        detail="Session logged out.",
        extra={"token_revoked": revoked},
    )
    return {"status": "logged_out"}


@app.get("/api/user/state", response_model=UserStatePayload)
def get_user_state(session_id: Optional[str] = Depends(get_session_id)) -> UserStatePayload:
    """Loads persisted theme, drag-drop layout, timers, statuses & preferences for current user/session."""
    sid = _sanitize_session_id(session_id, allow_registered_user=True)
    if not sid:
        return UserStatePayload()
    data = auth_manager.load_user_state(sid)
    return UserStatePayload.model_validate(data) if data else UserStatePayload()


@app.put("/api/user/state", response_model=UserStatePayload)
def save_user_state(
    payload: UserStatePayload,
    session_id: Optional[str] = Depends(get_session_id),
) -> UserStatePayload:
    """Persists theme, drag-drop layout, timers, statuses & preferences for current user/session."""
    sid = _sanitize_session_id(session_id, allow_registered_user=True)
    if not sid:
        return payload
    raw_update = payload.model_dump(exclude_none=True)
    try:
        saved = auth_manager.save_user_state(sid, raw_update)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc))
    return UserStatePayload.model_validate(saved)


# =====================================================================
# Custom CP Snippet Library (Per-User Isolated CRUD API)
# =====================================================================

MAX_SNIPPETS = 100
MAX_SNIPPET_TITLE_LEN = 80
MAX_SNIPPET_CATEGORY_LEN = 40
MAX_SNIPPET_CODE_BYTES = 64 * 1024
MAX_SNIPPETS_TOTAL_BYTES = 512 * 1024
_SAFE_SNIPPET_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,48}$")


def _get_snippets_file(session_id: Optional[str]) -> Optional[Path]:
    sid = _sanitize_session_id(session_id, allow_registered_user=True)
    if not sid:
        return None
    user_dir = _resolve_contained(USER_WORKSPACES_ROOT, sid)
    user_dir.mkdir(parents=True, exist_ok=True)
    return user_dir / "snippets.json"


def _load_snippets_list(snippets_file: Path) -> list[dict[str, Any]]:
    if not snippets_file.exists() or not snippets_file.is_file():
        return []
    try:
        raw = json.loads(snippets_file.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(raw, list):
            return []
        cleaned: list[dict[str, Any]] = []
        for item in raw[:MAX_SNIPPETS]:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id", "")).strip()
            title = str(item.get("title", "")).strip()
            lang = str(item.get("lang", "")).strip().lower()
            code = str(item.get("code", ""))
            if not _SAFE_SNIPPET_ID_RE.match(sid) or not title or lang not in LANG_FILENAMES:
                continue
            cleaned.append({
                "id": sid,
                "title": title[:MAX_SNIPPET_TITLE_LEN],
                "lang": lang,
                "category": (str(item.get("category", "Custom")).strip() or "Custom")[:MAX_SNIPPET_CATEGORY_LEN],
                "code": code,
                "updated_at": int(item.get("updated_at") or 0),
            })
        return cleaned
    except Exception:
        return []


def _save_snippets_list(snippets_file: Path, items: list[dict[str, Any]]) -> None:
    encoded = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_SNIPPETS_TOTAL_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Snippet library exceeds {MAX_SNIPPETS_TOTAL_BYTES // 1024} KB total limit.",
        )
    tmp_path = snippets_file.parent / f".snippets.{uuid.uuid4().hex[:8]}.tmp"
    try:
        tmp_path.write_text(encoded, encoding="utf-8")
        os.replace(tmp_path, snippets_file)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _validate_snippet_payload(payload: SnippetUpsertRequest) -> tuple[str, str, str, str]:
    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Snippet title cannot be empty.")
    if len(title) > MAX_SNIPPET_TITLE_LEN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Snippet title must be at most {MAX_SNIPPET_TITLE_LEN} characters.",
        )
    lang_raw = (payload.lang or "").strip().lower()
    if lang_raw not in LANG_FILENAMES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported snippet language. Supported: 'python', 'cpp', 'java'.",
        )
    lang_key = _resolve_supported_lang(lang_raw)
    category = (payload.category or "Custom").strip() or "Custom"
    category = category[:MAX_SNIPPET_CATEGORY_LEN]
    code = payload.code or ""
    if not code.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Snippet code cannot be empty.")
    _enforce_text_byte_limit(code, MAX_SNIPPET_CODE_BYTES, "Snippet code")
    return title, lang_key, category, code


@app.get("/api/snippets", response_model=SnippetListResponse)
def list_custom_snippets(
    lang: Optional[str] = Query(default=None),
    session_id: Optional[str] = Depends(get_session_id),
) -> SnippetListResponse:
    """Lists caller's saved custom CP snippets (optionally filtered by language)."""
    snippets_file = _get_snippets_file(session_id)
    if snippets_file is None:
        return SnippetListResponse(snippets=[], max_snippets=MAX_SNIPPETS)
    items = _load_snippets_list(snippets_file)
    if lang is not None and lang.strip():
        norm_lang = _resolve_supported_lang(lang.strip().lower())
        items = [it for it in items if it["lang"] == norm_lang]
    items.sort(key=lambda x: (-int(x.get("updated_at") or 0), x["title"].lower()))
    return SnippetListResponse(snippets=[SnippetItem(**it) for it in items], max_snippets=MAX_SNIPPETS)


@app.post("/api/snippets", response_model=SnippetItem, status_code=status.HTTP_201_CREATED)
def create_custom_snippet(
    payload: SnippetUpsertRequest,
    session_id: Optional[str] = Depends(get_session_id),
) -> SnippetItem:
    """Creates a new per-user custom CP code snippet."""
    snippets_file = _get_snippets_file(session_id)
    if snippets_file is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Active session required to save snippets.")
    title, lang_key, category, code = _validate_snippet_payload(payload)
    items = _load_snippets_list(snippets_file)
    if len(items) >= MAX_SNIPPETS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Snippet library limit reached ({MAX_SNIPPETS} snippets max).",
        )
    now_ms = int(time.time() * 1000)
    new_item = {
        "id": f"snp_{uuid.uuid4().hex[:12]}",
        "title": title,
        "lang": lang_key,
        "category": category,
        "code": code,
        "updated_at": now_ms,
    }
    items.append(new_item)
    _save_snippets_list(snippets_file, items)
    return SnippetItem(**new_item)


@app.put("/api/snippets/{snippet_id}", response_model=SnippetItem)
def update_custom_snippet(
    snippet_id: str,
    payload: SnippetUpsertRequest,
    session_id: Optional[str] = Depends(get_session_id),
) -> SnippetItem:
    """Updates an existing snippet owned by the caller."""
    if not _SAFE_SNIPPET_ID_RE.match(snippet_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid snippet ID.")
    snippets_file = _get_snippets_file(session_id)
    if snippets_file is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Active session required to update snippets.")
    title, lang_key, category, code = _validate_snippet_payload(payload)
    items = _load_snippets_list(snippets_file)
    now_ms = int(time.time() * 1000)
    for it in items:
        if it["id"] == snippet_id:
            it["title"] = title
            it["lang"] = lang_key
            it["category"] = category
            it["code"] = code
            it["updated_at"] = now_ms
            _save_snippets_list(snippets_file, items)
            return SnippetItem(**it)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snippet not found.")


@app.delete("/api/snippets/{snippet_id}")
def delete_custom_snippet(
    snippet_id: str,
    session_id: Optional[str] = Depends(get_session_id),
) -> dict[str, Any]:
    """Deletes an existing snippet owned by the caller."""
    if not _SAFE_SNIPPET_ID_RE.match(snippet_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid snippet ID.")
    snippets_file = _get_snippets_file(session_id)
    if snippets_file is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Active session required to delete snippets.")
    items = _load_snippets_list(snippets_file)
    remaining = [it for it in items if it["id"] != snippet_id]
    if len(remaining) == len(items):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snippet not found.")
    _save_snippets_list(snippets_file, remaining)
    return {"deleted": True, "id": snippet_id}


@app.get("/api/checklist", response_model=ChecklistPayload)
def get_contest_checklist(session_id: Optional[str] = Depends(get_session_id)) -> ChecklistPayload:
    """Loads persisted contest completion checklist for the active session from SQLite."""
    try:
        raw = auth_manager.load_checklist(session_id)
        if isinstance(raw, dict):
            return ChecklistPayload.model_validate(raw)
    except Exception:
        pass
    return ChecklistPayload(contests={}, updated_at=None)


_MAX_ANALYTICS_HISTORY_BYTES = 2 * 1024 * 1024
_VERDICT_KEYS = ("AC", "WA", "TLE", "MLE", "RE", "CE")


def _build_user_analytics(session_id: Optional[str]) -> AnalyticsResponse:
    """Aggregates read-only topic mastery, accuracy, solve-time, and SM-2 load strictly for session_id."""
    sid = _sanitize_session_id(session_id, allow_registered_user=True)
    now_dt = datetime.now().astimezone()
    today = now_dt.date()
    now_ms = int(now_dt.timestamp() * 1000)

    user_state = auth_manager.load_user_state(sid) if sid else {}
    if not isinstance(user_state, dict):
        user_state = {}
    reviews_map = user_state.get("reviews") if isinstance(user_state.get("reviews"), dict) else {}
    timers_root = user_state.get("timers") if isinstance(user_state.get("timers"), dict) else {}
    timers_contests = timers_root.get("contests") if isinstance(timers_root.get("contests"), dict) else {}

    checklist_raw = auth_manager.load_checklist(session_id)
    cl_contests = checklist_raw.get("contests") if isinstance(checklist_raw, dict) and isinstance(checklist_raw.get("contests"), dict) else {}

    all_contests = list_contests(WORKSPACES_ROOT) + practice_registry.list_sheets()

    total_problems = 0
    solved_count = 0
    total_attempts = 0
    ac_attempts = 0
    verdict_counts: dict[str, int] = {k: 0 for k in _VERDICT_KEYS}
    global_solve_secs: list[float] = []

    topic_acc: dict[str, dict] = {}
    rating_acc: dict[str, dict] = {}
    lang_acc: dict[str, dict] = {}

    activity_map: dict[str, dict[str, int]] = {}
    activity_days = [today - timedelta(days=offset) for offset in range(13, -1, -1)]
    for d in activity_days:
        activity_map[d.isoformat()] = {"total": 0, "ac": 0}

    forecast_days = [today + timedelta(days=offset) for offset in range(14)]
    forecast_counts: dict[str, int] = {d.isoformat(): 0 for d in forecast_days}
    due_now_count = 0
    ease_factors: list[float] = []

    def _ensure_topic(tag_name: str) -> dict:
        if tag_name not in topic_acc:
            topic_acc[tag_name] = {
                "tag": tag_name,
                "solved": 0,
                "total": 0,
                "attempts": 0,
                "ac_attempts": 0,
                "solve_secs": [],
                "efs": [],
                "due_count": 0,
                "sample_contest_id": "",
                "sample_problem_id": "",
                "sample_label": "",
                "has_unsolved_sample": False,
            }
        return topic_acc[tag_name]

    def _ensure_rating(rating_val: Optional[int]) -> dict:
        if isinstance(rating_val, int) and rating_val > 0:
            label = str(rating_val)
            rsort = rating_val
        else:
            label = "Unrated"
            rsort = 999999
        if label not in rating_acc:
            rating_acc[label] = {
                "label": label,
                "rating_sort": rsort,
                "solved": 0,
                "total": 0,
                "attempts": 0,
                "ac_attempts": 0,
            }
        return rating_acc[label]

    seen_reviews: set[str] = set()
    for contest in all_contests:
        cid = contest.contest_id
        is_mock = cid == MOCK_QUIZ_CONTEST_ID
        cl_probs = (cl_contests.get(cid) or {}).get("problems") if isinstance(cl_contests.get(cid), dict) else {}
        if not isinstance(cl_probs, dict):
            cl_probs = {}
        t_probs = (timers_contests.get(cid) or {}).get("problems") if isinstance(timers_contests.get(cid), dict) else {}
        if not isinstance(t_probs, dict):
            t_probs = {}

        for prob in contest.problems:
            pid = prob.problem_id
            rev_key = f"{cid}::{pid}"
            rev_entry = reviews_map.get(rev_key) if isinstance(reviews_map.get(rev_key), dict) else None

            # Read isolated submission history without creating directories or writing files
            entries: list[dict] = []
            try:
                clean_cid = _validate_safe_component(cid, "contest_id")
                clean_pid = _validate_safe_component(pid, "problem_id")
                if sid:
                    hist_file = _resolve_contained(USER_WORKSPACES_ROOT, sid, clean_cid, clean_pid, "submissions_history.json")
                elif prob.is_practice:
                    hist_file = _resolve_contained(USER_WORKSPACES_ROOT, "default", clean_cid, clean_pid, "submissions_history.json")
                else:
                    hist_file = _resolve_contained(WORKSPACES_ROOT, clean_cid, clean_pid, "submissions_history.json")

                if (
                    hist_file.exists()
                    and hist_file.is_file()
                    and not hist_file.is_symlink()
                    and hist_file.stat().st_size <= _MAX_ANALYTICS_HISTORY_BYTES
                ):
                    raw_hist = json.loads(hist_file.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(raw_hist, list):
                        entries = [
                            item for item in raw_hist
                            if isinstance(item, dict) and not item.get("isReference", False)
                        ]
            except Exception:
                entries = []

            if is_mock and not entries and not rev_entry:
                continue

            cl_entry = cl_probs.get(pid) if isinstance(cl_probs.get(pid), dict) else {}
            t_entry = t_probs.get(pid) if isinstance(t_probs.get(pid), dict) else {}
            is_solved = bool(cl_entry.get("checked")) or bool(t_entry.get("solved"))

            solve_sec: Optional[float] = None
            raw_solved_at = t_entry.get("solvedAtSec")
            raw_elapsed = t_entry.get("elapsedSec")
            if isinstance(raw_solved_at, (int, float)) and raw_solved_at > 0:
                solve_sec = float(raw_solved_at)
            elif is_solved and isinstance(raw_elapsed, (int, float)) and raw_elapsed > 0:
                solve_sec = float(raw_elapsed)

            if not is_mock:
                total_problems += 1
                if is_solved:
                    solved_count += 1
                if solve_sec is not None:
                    global_solve_secs.append(solve_sec)

            tags = [str(t).strip() for t in (prob.tags or []) if str(t).strip()]
            if not tags:
                tags = ["Untagged"]
            r_bucket = _ensure_rating(prob.rating)
            if not is_mock:
                r_bucket["total"] += 1
                if is_solved:
                    r_bucket["solved"] += 1

            prob_attempts = 0
            prob_ac = 0
            for rec in entries:
                verdict = str(rec.get("verdict") or "").upper().strip()
                if verdict in verdict_counts:
                    verdict_counts[verdict] += 1
                lang_key = str(rec.get("lang") or "python").lower().strip()
                if lang_key == "py":
                    lang_key = "python"
                elif lang_key == "c++":
                    lang_key = "cpp"
                l_bucket = lang_acc.setdefault(lang_key, {"lang": lang_key, "attempts": 0, "ac_attempts": 0})
                l_bucket["attempts"] += 1
                prob_attempts += 1
                total_attempts += 1
                is_ac = verdict == "AC"
                if is_ac:
                    l_bucket["ac_attempts"] += 1
                    prob_ac += 1
                    ac_attempts += 1

                ts_raw = rec.get("timestamp")
                if isinstance(ts_raw, (int, float)) and ts_raw > 0:
                    rec_iso = datetime.fromtimestamp(float(ts_raw) / 1000.0, tz=now_dt.tzinfo).date().isoformat()
                    if rec_iso in activity_map:
                        activity_map[rec_iso]["total"] += 1
                        if is_ac:
                            activity_map[rec_iso]["ac"] += 1

            r_bucket["attempts"] += prob_attempts
            r_bucket["ac_attempts"] += prob_ac

            prob_ef: Optional[float] = None
            prob_due = False
            if rev_entry is not None:
                seen_reviews.add(rev_key)
                ef_raw = rev_entry.get("ease_factor")
                if isinstance(ef_raw, (int, float)) and ef_raw > 0:
                    prob_ef = float(ef_raw)
                    ease_factors.append(prob_ef)
                due_raw = rev_entry.get("due_at")
                if isinstance(due_raw, (int, float)) and due_raw > 0:
                    due_date = datetime.fromtimestamp(float(due_raw) / 1000.0, tz=now_dt.tzinfo).date()
                    if float(due_raw) <= now_ms or due_date <= today:
                        due_now_count += 1
                        forecast_counts[today.isoformat()] += 1
                        prob_due = True
                    else:
                        due_iso = due_date.isoformat()
                        if due_iso in forecast_counts:
                            forecast_counts[due_iso] += 1

            for tag in tags:
                tb = _ensure_topic(tag)
                if not is_mock:
                    tb["total"] += 1
                    if is_solved:
                        tb["solved"] += 1
                tb["attempts"] += prob_attempts
                tb["ac_attempts"] += prob_ac
                if solve_sec is not None:
                    tb["solve_secs"].append(solve_sec)
                if prob_ef is not None:
                    tb["efs"].append(prob_ef)
                if prob_due:
                    tb["due_count"] += 1
                if not tb["sample_problem_id"] or (not is_solved and not tb["has_unsolved_sample"]):
                    tb["sample_contest_id"] = cid
                    tb["sample_problem_id"] = pid
                    tb["sample_label"] = f"{prob.short_name} · {prob.name}"
                    if not is_solved:
                        tb["has_unsolved_sample"] = True

    # Account for any review entries whose contest/problem is no longer loaded in catalog
    for rev_key, rev_entry in reviews_map.items():
        if rev_key in seen_reviews or not isinstance(rev_entry, dict):
            continue
        ef_raw = rev_entry.get("ease_factor")
        if isinstance(ef_raw, (int, float)) and ef_raw > 0:
            ease_factors.append(float(ef_raw))
        due_raw = rev_entry.get("due_at")
        if isinstance(due_raw, (int, float)) and due_raw > 0:
            due_date = datetime.fromtimestamp(float(due_raw) / 1000.0, tz=now_dt.tzinfo).date()
            if float(due_raw) <= now_ms or due_date <= today:
                due_now_count += 1
                forecast_counts[today.isoformat()] += 1
            else:
                due_iso = due_date.isoformat()
                if due_iso in forecast_counts:
                    forecast_counts[due_iso] += 1

    topic_rows: list[AnalyticsTopicRow] = []
    for tb in topic_acc.values():
        acc_pct = round((tb["ac_attempts"] / tb["attempts"]) * 100.0, 1) if tb["attempts"] > 0 else None
        med_sec = round(float(statistics.median(tb["solve_secs"])), 1) if tb["solve_secs"] else None
        avg_ef = round(sum(tb["efs"]) / len(tb["efs"]), 2) if tb["efs"] else None
        acc_penalty = (100.0 - acc_pct) if acc_pct is not None else 0.0
        unsolved_penalty = ((tb["total"] - tb["solved"]) / max(1, tb["total"])) * 25.0
        ef_penalty = max(0.0, (2.5 - avg_ef) * 35.0) if avg_ef is not None else 0.0
        due_penalty = min(tb["due_count"] * 12.0, 36.0)
        weakness = round(
            acc_penalty + ef_penalty + due_penalty + (unsolved_penalty if tb["attempts"] > 0 else 0.0),
            2,
        )
        topic_rows.append(
            AnalyticsTopicRow(
                tag=tb["tag"],
                solved=tb["solved"],
                total=tb["total"],
                attempts=tb["attempts"],
                ac_attempts=tb["ac_attempts"],
                accuracy_pct=acc_pct,
                median_solve_sec=med_sec,
                avg_ease_factor=avg_ef,
                due_count=tb["due_count"],
                weakness_score=weakness,
                sample_contest_id=tb["sample_contest_id"],
                sample_problem_id=tb["sample_problem_id"],
                sample_label=tb["sample_label"],
            )
        )
    topic_rows.sort(key=lambda r: (-r.weakness_score, -r.due_count, -r.attempts, -r.total, r.tag.lower()))

    rating_rows = [
        AnalyticsRatingRow(
            label=rb["label"],
            rating_sort=rb["rating_sort"],
            solved=rb["solved"],
            total=rb["total"],
            attempts=rb["attempts"],
            ac_attempts=rb["ac_attempts"],
            accuracy_pct=round((rb["ac_attempts"] / rb["attempts"]) * 100.0, 1) if rb["attempts"] > 0 else None,
        )
        for rb in rating_acc.values()
    ]
    rating_rows.sort(key=lambda r: (r.rating_sort, r.label))

    lang_rows = [
        AnalyticsLangRow(
            lang=lb["lang"],
            attempts=lb["attempts"],
            ac_attempts=lb["ac_attempts"],
            accuracy_pct=round((lb["ac_attempts"] / lb["attempts"]) * 100.0, 1) if lb["attempts"] > 0 else 0.0,
        )
        for lb in lang_acc.values()
    ]
    lang_rows.sort(key=lambda r: (-r.attempts, r.lang))

    forecast_rows = [
        AnalyticsDayBucket(
            label="Due" if idx == 0 else f"D+{idx}",
            date_iso=d.isoformat(),
            total=forecast_counts[d.isoformat()],
            ac=0,
        )
        for idx, d in enumerate(forecast_days)
    ]

    activity_rows = [
        AnalyticsDayBucket(
            label=d.strftime("%b %d"),
            date_iso=d.isoformat(),
            total=activity_map[d.isoformat()]["total"],
            ac=activity_map[d.isoformat()]["ac"],
        )
        for d in activity_days
    ]

    overview = AnalyticsOverview(
        solved_count=solved_count,
        total_problems=total_problems,
        total_attempts=total_attempts,
        ac_attempts=ac_attempts,
        accuracy_pct=round((ac_attempts / total_attempts) * 100.0, 1) if total_attempts > 0 else 0.0,
        median_solve_sec=round(float(statistics.median(global_solve_secs)), 1) if global_solve_secs else None,
        due_now_count=due_now_count,
        scheduled_reviews=len(reviews_map),
        avg_ease_factor=round(sum(ease_factors) / len(ease_factors), 2) if ease_factors else None,
    )

    return AnalyticsResponse(
        overview=overview,
        verdict_counts=verdict_counts,
        topics=topic_rows,
        ratings=rating_rows,
        languages=lang_rows,
        review_forecast=forecast_rows,
        activity_14d=activity_rows,
        generated_at_ms=now_ms,
    )


@app.get("/api/analytics", response_model=AnalyticsResponse)
def get_user_analytics(session_id: Optional[str] = Depends(get_session_id)) -> AnalyticsResponse:
    """Returns per-user Topic Mastery, Verdict Accuracy, Solve-Time, and 14-day SM-2 Analytics."""
    return _build_user_analytics(session_id)


_HISTORY_LOCK = threading.Lock()


def _get_problem_history_root(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str],
    prob: Optional[ProblemMeta] = None,
) -> Path:
    _, workspace_dir, _, _ = get_problem_dirs(contest_id, problem_id, session_id, prob=prob)
    return workspace_dir.parent


def _load_problem_history_payload(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str],
    prob: Optional[ProblemMeta] = None,
) -> ProblemHistoryResponse:
    root = _get_problem_history_root(contest_id, problem_id, session_id, prob=prob)
    hist_file = root / "submissions_history.json"
    acc_dir = root / "accepted_code"
    acc_meta_file = acc_dir / "accepted_meta.json"

    entries: list[SubmissionRecord] = []
    if hist_file.exists() and hist_file.is_file():
        try:
            raw = json.loads(hist_file.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict):
                        entries.append(SubmissionRecord.model_validate(item))
        except Exception:
            entries = []

    accepted_code: dict[str, str] = {}
    for lang_key, fname in LANG_FILENAMES.items():
        acc_path = acc_dir / fname
        if acc_path.exists() and acc_path.is_file():
            try:
                text = acc_path.read_text(encoding="utf-8", errors="replace")
                if text.strip():
                    accepted_code[lang_key] = text
            except Exception:
                pass

    accepted_meta: dict[str, dict] = {}
    if acc_meta_file.exists() and acc_meta_file.is_file():
        try:
            raw_meta = json.loads(acc_meta_file.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw_meta, dict):
                accepted_meta = raw_meta
        except Exception:
            accepted_meta = {}

    return ProblemHistoryResponse(
        contest_id=contest_id,
        problem_id=problem_id,
        entries=entries,
        accepted_code=accepted_code,
        accepted_meta=accepted_meta,
    )


def _record_problem_submission(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str],
    prob: Optional[ProblemMeta],
    lang: str,
    suite: str,
    verdict: str,
    passed: int,
    total: int,
    max_time_ms: float,
    max_memory_mb: float,
    compile_error: str,
    results: list[dict],
    source_path: Path,
    is_reference: bool = False,
) -> None:
    if suite not in {"all", "custom"}:
        return
    try:
        code_text = source_path.read_text(encoding="utf-8", errors="replace") if source_path.exists() else ""
    except Exception:
        code_text = ""

    kind = "My Tests" if suite == "custom" else "Submission"
    ts_ms = int(time.time() * 1000)
    rec = SubmissionRecord(
        id=f"run_{ts_ms}_{secrets.token_hex(2)}",
        timestamp=ts_ms,
        kind=kind,
        suite=suite,
        lang=lang,
        verdict=verdict,
        passed=passed,
        total=total,
        maxTimeMs=round(float(max_time_ms or 0.0), 2),
        maxMemoryMb=round(float(max_memory_mb or 0.0), 2),
        compileError=compile_error or "",
        results=results,
        code=code_text,
        isReference=is_reference,
    )

    with _HISTORY_LOCK:
        root = _get_problem_history_root(contest_id, problem_id, session_id, prob=prob)
        root.mkdir(parents=True, exist_ok=True)
        hist_file = root / "submissions_history.json"
        existing: list[dict] = []
        if hist_file.exists() and hist_file.is_file():
            try:
                raw = json.loads(hist_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(raw, list):
                    existing = [x for x in raw if isinstance(x, dict)]
            except Exception:
                existing = []

        updated = [rec.model_dump(), *existing][:25]
        tmp_hist = hist_file.with_suffix(".json.tmp")
        tmp_hist.write_text(json.dumps(updated, indent=2), encoding="utf-8")
        tmp_hist.replace(hist_file)

        if verdict == Verdict.AC.value and suite == "all" and not is_reference and code_text.strip() and lang in LANG_FILENAMES:
            acc_dir = root / "accepted_code"
            acc_dir.mkdir(parents=True, exist_ok=True)
            acc_file = acc_dir / LANG_FILENAMES[lang]
            tmp_acc = acc_file.with_suffix(acc_file.suffix + ".tmp")
            tmp_acc.write_text(code_text, encoding="utf-8")
            tmp_acc.replace(acc_file)

            meta_file = acc_dir / "accepted_meta.json"
            meta_map: dict = {}
            if meta_file.exists() and meta_file.is_file():
                try:
                    raw_m = json.loads(meta_file.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(raw_m, dict):
                        meta_map = raw_m
                except Exception:
                    meta_map = {}
            meta_map[lang] = {
                "timestamp": ts_ms,
                "maxTimeMs": rec.maxTimeMs,
                "maxMemoryMb": rec.maxMemoryMb,
                "passed": passed,
                "total": total,
            }
            tmp_meta = meta_file.with_suffix(".json.tmp")
            tmp_meta.write_text(json.dumps(meta_map, indent=2), encoding="utf-8")
            tmp_meta.replace(meta_file)


@app.get("/api/problems/{contest_id}/{problem_id}/history", response_model=ProblemHistoryResponse)
def get_problem_history_endpoint(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str] = Depends(get_session_id),
) -> ProblemHistoryResponse:
    """Returns persisted submission history and saved AC code snapshots for a problem."""
    _, prob = get_contest_and_problem(contest_id, problem_id)
    with _HISTORY_LOCK:
        return _load_problem_history_payload(contest_id, prob.problem_id, session_id, prob=prob)


@app.delete("/api/problems/{contest_id}/{problem_id}/history")
def clear_problem_history_endpoint(
    contest_id: str,
    problem_id: str,
    include_accepted: bool = Query(default=False),
    session_id: Optional[str] = Depends(get_session_id),
):
    """Clears persisted submission history entries (and optionally saved AC code)."""
    _, prob = get_contest_and_problem(contest_id, problem_id)
    with _HISTORY_LOCK:
        root = _get_problem_history_root(contest_id, prob.problem_id, session_id, prob=prob)
        hist_file = root / "submissions_history.json"
        if hist_file.exists():
            hist_file.unlink()
        if include_accepted:
            acc_dir = root / "accepted_code"
            if acc_dir.exists():
                shutil.rmtree(acc_dir, ignore_errors=True)
    return {"status": "cleared", "contest_id": contest_id, "problem_id": prob.problem_id}


@app.put("/api/checklist", response_model=ChecklistPayload)
def save_contest_checklist(
    payload: ChecklistPayload,
    session_id: Optional[str] = Depends(get_session_id),
) -> ChecklistPayload:
    """Persists contest completion checklist state into SQLite for the active session."""
    try:
        auth_manager.save_checklist(session_id, payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc))
    return payload


app.include_router(
    build_system_router(
        load_config_fn=load_config,
        get_cached_toolchains_fn=_get_cached_toolchains,
        check_db_ready_fn=lambda: auth_manager.check_db_ready(),
        get_workspaces_root_fn=lambda: WORKSPACES_ROOT,
        get_linked_practice_count_fn=lambda: len(practice_registry.get_linked_paths()),
    )
)


@app.post("/api/contests/upload", response_model=ContestMeta)
async def upload_contest(file: UploadFile = File(...)) -> ContestMeta:
    """
    Accepts .zip contest archive, enforces upload size and traversal limits, extracts safely,
    scaffolds workspaces without executing untrusted generators, and returns contest metadata.
    """
    raw_filename = (file.filename or "").strip()
    if not raw_filename.lower().endswith(".zip"):
        audit_security_event(
            "upload_rejected",
            severity="warning",
            detail="Rejected non-zip archive upload.",
            extra={"filename": raw_filename},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file must be a .zip archive."
        )

    base_name = Path(raw_filename.replace("\\", "/")).name
    safe_stem = re.sub(r"[^a-zA-Z0-9_\-]+", "-", Path(base_name).stem).strip("-._")
    if not safe_stem or safe_stem.upper() in _WINDOWS_RESERVED_STEMS:
        safe_stem = f"contest-{uuid.uuid4().hex[:8]}"

    temp_dir = Path(tempfile.mkdtemp(prefix="local_cp_upload_"))
    temp_zip = (temp_dir / f"{safe_stem}.zip").resolve()
    if not temp_zip.is_relative_to(temp_dir.resolve()):
        shutil.rmtree(temp_dir, ignore_errors=True)
        audit_security_event(
            "upload_rejected",
            severity="warning",
            detail="Invalid upload archive path.",
            extra={"filename": base_name},
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid upload filename.")

    total_bytes = 0
    try:
        with open(temp_zip, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_ZIP_BYTES:
                    audit_security_event(
                        "upload_rejected",
                        severity="warning",
                        detail=f"Archive upload exceeded {MAX_UPLOAD_ZIP_BYTES // (1024 * 1024)} MB limit.",
                        extra={"filename": base_name, "bytes": total_bytes},
                    )
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"Archive upload exceeds {MAX_UPLOAD_ZIP_BYTES // (1024 * 1024)} MB limit.",
                    )
                f.write(chunk)

        contest_meta = await asyncio.to_thread(
            extract_and_parse_contest,
            temp_zip,
            WORKSPACES_ROOT,
            TEMPLATES_DIR,
            run_generators=False,
        )
        audit_security_event(
            "upload_success",
            severity="info",
            detail="Contest archive imported.",
            extra={"contest_id": contest_meta.contest_id, "bytes": total_bytes},
        )
        return contest_meta
    except HTTPException:
        raise
    except ValueError as ve:
        audit_security_event(
            "upload_rejected",
            severity="warning",
            detail=f"Rejected contest archive: {ve}",
            extra={"filename": base_name},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Rejected contest archive: {ve}",
        )
    except Exception:
        _logger.exception("Failed to extract and parse contest archive")
        audit_security_event(
            "upload_error",
            severity="error",
            detail="Failed to extract and parse contest archive.",
            extra={"filename": base_name},
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to extract and parse contest archive.",
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _ensure_mock_quiz_exists() -> None:
    """Seeds an initial 4-question Mock Quiz contest if none exists yet."""
    mock_meta = WORKSPACES_ROOT / MOCK_QUIZ_CONTEST_ID / "contest_meta.json"
    if mock_meta.exists():
        return
    try:
        generate_mock_quiz(WORKSPACES_ROOT, TEMPLATES_DIR, contest_id=MOCK_QUIZ_CONTEST_ID, seed=42)
    except Exception:
        pass


@app.post("/api/contests/mock-quiz", response_model=ContestMeta)
async def create_or_shuffle_mock_quiz(
    seed: Optional[int] = Query(default=None),
    session_id: Optional[str] = Depends(get_session_id),
) -> ContestMeta:
    """Generates a fresh 4-question Mockup Quiz (A, B, C, D) from different available contests."""
    try:
        contest_meta = await asyncio.to_thread(
            generate_mock_quiz,
            WORKSPACES_ROOT,
            TEMPLATES_DIR,
            MOCK_QUIZ_CONTEST_ID,
            seed,
        )
        sid = _sanitize_session_id(session_id, allow_registered_user=True)
        if sid:
            user_mock_dir = USER_WORKSPACES_ROOT / sid / MOCK_QUIZ_CONTEST_ID
            if user_mock_dir.exists():
                shutil.rmtree(user_mock_dir, ignore_errors=True)
        return contest_meta
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception:
        _logger.exception("Failed to generate mock quiz")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate mock quiz.",
        )


@app.get("/api/contests", response_model=list[ContestMeta])
def list_all_contests(include_practice: bool = Query(default=True)) -> list[ContestMeta]:
    """Lists all imported contests in workspaces_root plus linked CP practice sheets."""
    _ensure_mock_quiz_exists()
    contests = list_contests(WORKSPACES_ROOT)
    if include_practice:
        contests.extend(practice_registry.list_sheets())
    return contests


@app.get("/api/contests/{contest_id}", response_model=ContestMeta)
def get_single_contest(contest_id: str) -> ContestMeta:
    """Returns details and problem catalog for a specific contest or practice sheet."""
    if is_practice_contest_id(contest_id):
        sheet = practice_registry.get_sheet(contest_id)
        if sheet:
            return sheet
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Practice sheet '{contest_id}' not found."
        )
    try:
        return load_contest(contest_id, WORKSPACES_ROOT)
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Contest '{contest_id}' not found."
        )


@app.get("/api/practice/folders", response_model=list[LinkedPracticeFolderItem])
def get_linked_practice_folders() -> list[LinkedPracticeFolderItem]:
    """Returns all linked local CP practice folders with discovered sheet and problem counts."""
    return practice_registry.list_linked_folders()


@app.post("/api/practice/folders", response_model=LinkedPracticeFolderItem)
async def add_linked_practice_folder(payload: LinkPracticeFolderRequest, request: Request) -> LinkedPracticeFolderItem:
    """Links an existing local CP practice folder as read-only copy-on-edit source (localhost only)."""
    _require_local_request(request, "Linking local directories is restricted to direct localhost requests.")
    try:
        return await asyncio.to_thread(practice_registry.link_folder, payload.path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Failed to link folder: {exc}")


@app.post("/api/practice/folders/rescan", response_model=list[LinkedPracticeFolderItem])
async def rescan_linked_practice_folders() -> list[LinkedPracticeFolderItem]:
    """Rescans all linked practice directories to pick up new files or .cph test cases."""
    await asyncio.to_thread(practice_registry.rescan_all)
    return practice_registry.list_linked_folders()


@app.delete("/api/practice/folders")
async def remove_linked_practice_folder(request: Request, path: str = Query(...)):
    """Unlinks a local CP practice folder without deleting any original files on disk (localhost only)."""
    _require_local_request(request, "Unlinking local directories is restricted to direct localhost requests.")
    removed = await asyncio.to_thread(practice_registry.unlink_folder, path)
    if not removed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Linked folder not found.")
    return {"status": "unlinked", "path": path, "folders": practice_registry.list_linked_folders()}


@app.post("/api/practice/enrich-cf")
async def enrich_practice_cf_metadata(force: bool = Query(default=True)):
    """Fetches/refreshes Codeforces API & CSES indexes and enriches linked sheets."""
    ok, count, msg = await asyncio.to_thread(practice_registry.enrich_from_cf_api, force)
    await asyncio.to_thread(practice_registry.enrich_from_cses_list, force)
    return {"success": ok, "cached_count": count, "message": msg, "folders": practice_registry.list_linked_folders()}


@app.get("/api/practice/settings", response_model=PracticeSettings)
def get_practice_settings() -> PracticeSettings:
    """Returns persisted practice settings such as Codeforces handle."""
    return practice_registry.get_settings()


@app.put("/api/practice/settings", response_model=PracticeSettings)
def update_practice_settings(payload: PracticeSettings) -> PracticeSettings:
    """Persists practice settings cleanly."""
    return practice_registry.save_settings(payload)


@app.post("/api/practice/sync-cf-verdicts", response_model=CfVerdictSyncResponse)
async def sync_practice_cf_verdicts(handle: str = Query(default="")) -> CfVerdictSyncResponse:
    """Queries public Codeforces user.status API and matches accepted problems across linked sheets."""
    eff_handle = handle.strip() or practice_registry.get_settings().cf_handle
    return await asyncio.to_thread(practice_registry.sync_cf_user_verdicts, eff_handle)


@app.post("/api/practice/fetch-all-cses")
async def fetch_all_open_cses_statements():
    """Fetches and caches all open CSES problem statements & examples locally."""
    res = await asyncio.to_thread(practice_registry.fetch_all_cses_statements)
    return {"success": True, **res}


@app.get("/api/practice/bookmarklet-token")
def get_practice_bookmarklet_token(request: Request):
    """Returns the per-installation secret token used by the Codeforces/CSES browser bookmarklet."""
    _require_local_request(request, "Bookmarklet token can only be retrieved from localhost.")
    return {"token": auth_manager.get_import_token()}


@app.post("/api/practice/import-statement", response_model=FetchStatementResult)
@app.post("/api/practice/import-from-url", response_model=FetchStatementResult)
async def import_practice_statement(payload: ImportStatementRequest) -> FetchStatementResult:
    """
    Imports HTML/text question statement & sample tests from browser bookmarklet or UI paste.
    Matches explicitly by (contest_id, problem_id) or automatically by external URL.
    """
    samples = payload.samples or []
    if len(samples) > MAX_IMPORT_SAMPLES_COUNT:
        audit_security_event(
            "payload_limit_exceeded",
            severity="warning",
            detail="Imported sample count exceeded maximum limit.",
            extra={"sample_count": len(samples), "limit": MAX_IMPORT_SAMPLES_COUNT},
        )
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Imported sample count exceeds the maximum of {MAX_IMPORT_SAMPLES_COUNT} samples.",
        )
    html_bytes = _enforce_text_byte_limit(
        payload.statement_html, MAX_IMPORT_STATEMENT_BYTES, "Imported statement HTML"
    )
    text_bytes = _enforce_text_byte_limit(
        payload.raw_text, MAX_IMPORT_STATEMENT_BYTES, "Imported statement text"
    )
    samples_bytes = sum(
        _utf8_byte_len(sample.input) + _utf8_byte_len(sample.output)
        for sample in samples
    )
    if (
        samples_bytes > MAX_IMPORT_STATEMENT_BYTES
        or (html_bytes + text_bytes + samples_bytes) > MAX_IMPORT_STATEMENT_BYTES
    ):
        total_import_bytes = html_bytes + text_bytes + samples_bytes
        audit_security_event(
            "payload_limit_exceeded",
            severity="warning",
            detail="Imported statement payload exceeded size limit.",
            extra={"bytes": total_import_bytes, "limit_bytes": MAX_IMPORT_STATEMENT_BYTES},
        )
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=(
                f"Imported statement payload exceeds the "
                f"{MAX_IMPORT_STATEMENT_BYTES // (1024 * 1024)} MB size limit."
            ),
        )
    try:
        return await asyncio.to_thread(
            practice_registry.save_imported_statement,
            payload.contest_id,
            payload.problem_id,
            payload,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@app.post("/api/problems/{contest_id}/{problem_id}/fetch-statement", response_model=FetchStatementResult)
async def fetch_external_problem_statement(contest_id: str, problem_id: str) -> FetchStatementResult:
    """Enriches metadata via CF API and politely attempts to cache problem statement/samples."""
    if not is_practice_contest_id(contest_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only supported for linked practice problems.")
    try:
        return await asyncio.to_thread(practice_registry.fetch_problem_statement, contest_id, problem_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@app.post("/api/problems/{contest_id}/{problem_id}/reset-workspace", response_model=CodeResponse)
def reset_user_workspace_code(
    contest_id: str,
    problem_id: str,
    payload: ResetWorkspaceRequest,
    session_id: Optional[str] = Depends(get_session_id),
) -> CodeResponse:
    """Resets the isolated workspace file either to a blank template or original linked file copy."""
    _, prob = get_contest_and_problem(contest_id, problem_id)
    shared_dir, workspace_dir, _, _ = get_problem_dirs(contest_id, prob.problem_id, session_id, prob=prob)
    lang_key = _resolve_supported_lang(payload.lang)
    target_file = workspace_dir / LANG_FILENAMES[lang_key]
    prefer_orig = (payload.mode or "blank").lower().strip() == "original"
    _seed_single_workspace_file(shared_dir, target_file, lang_key, prob=prob, prefer_original=prefer_orig)
    code_text = target_file.read_text(encoding="utf-8", errors="replace")
    return CodeResponse(
        lang=lang_key,
        code=code_text,
        file_path=str(target_file.resolve()),
        last_modified=target_file.stat().st_mtime,
        is_reference=False,
    )


OBSIDIAN_STATEMENT_CSS = """<style id="obsidian-markdown-v2">
/* obsidian-markdown-v2 */
:root {
  color-scheme: dark;
  --ink: #E5E7EB !important;
  --muted: #A1A1AA !important;
  --accent: #F5F5F5 !important;
  --paper: #1A1A1A !important;
  --panel: #262626 !important;
  --rule: rgba(255, 255, 255, 0.08) !important;
  --line: rgba(255, 255, 255, 0.08) !important;
  --bg-app: #1A1A1A !important;
  --bg-panel: #262626 !important;
  --bg-surface-subtle: #2F2F2F !important;
  --border-subtle: rgba(255, 255, 255, 0.09) !important;
  --text-primary: #F5F5F5 !important;
  --text-secondary: #D4D4D8 !important;
  --text-muted: #A1A1AA !important;
}
* {
  box-sizing: border-box;
}
html {
  background: #1A1A1A !important;
  color: #E5E7EB !important;
  scrollbar-width: thin;
  scrollbar-color: #45454A transparent;
  max-width: 100% !important;
  margin: 0 !important;
  padding: 0 !important;
}
body {
  background: #1A1A1A !important;
  color: #E5E7EB !important;
  font-family: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif !important;
  font-size: 15px !important;
  line-height: 1.68 !important;
  max-width: 100% !important;
  margin: 0 !important;
  padding: 18px 22px 36px !important;
  -webkit-font-smoothing: antialiased;
}
main, .statement-container {
  max-width: 82ch !important;
  margin: 0 auto !important;
  padding: 0 !important;
}
header, header#title-block-header {
  margin: 0 0 16px 0 !important;
  text-align: left !important;
  padding-bottom: 12px !important;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08) !important;
}
h1, h1.title, .title-row h1 {
  font-size: 22px !important;
  line-height: 1.3 !important;
  font-weight: 700 !important;
  letter-spacing: -0.015em !important;
  color: #F5F5F5 !important;
  margin: 0 0 8px 0 !important;
}
.letter {
  font-family: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif !important;
  font-size: 14px !important;
  font-weight: 700 !important;
  color: #2CBA5C !important;
  margin: 0 0 6px 0 !important;
}
h1 .letter {
  font-size: 1.05em !important;
  color: #2CBA5C !important;
  margin-right: 0.35em !important;
}
h2, .section-title {
  font-size: 17px !important;
  line-height: 1.35 !important;
  font-weight: 600 !important;
  color: #F5F5F5 !important;
  margin: 22px 0 10px 0 !important;
  padding-bottom: 6px !important;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08) !important;
}
h3 {
  font-size: 15.5px !important;
  font-weight: 600 !important;
  color: #F4F4F5 !important;
  margin: 16px 0 8px 0 !important;
}
p, li {
  font-size: 15px !important;
  line-height: 1.68 !important;
  color: #D4D4D8 !important;
  max-width: none !important;
}
p { margin: 0 0 13px 0 !important; }
ul, ol { padding-left: 1.45em !important; margin: 8px 0 16px 0 !important; }
li { margin: 6px 0 !important; }
strong, b { color: #FAFAFA !important; font-weight: 600 !important; }
em {
  font-size: inherit !important;
  color: #F4F4F5 !important;
  font-style: italic;
}
.subtitle, .meta, h1 + p em {
  color: #A1A1AA !important;
  font-size: 15.5px !important;
  font-style: normal !important;
}
.explain, .example-explanation {
  font-size: 17px !important;
  line-height: 1.72 !important;
  color: #E4E4E7 !important;
  background: #111115 !important;
  border: 1px solid #27272A !important;
  padding: 12px 14px !important;
  border-radius: 8px !important;
}
.dp-analysis-card {
  background: #111115 !important;
  border: 1px solid #3F3F46 !important;
  border-left: 3px solid #10B981 !important;
  border-radius: 10px !important;
  padding: 18px 20px !important;
  margin-top: 26px !important;
  color: #E4E4E7 !important;
}
.dp-analysis-card h3 {
  font-size: 20px !important;
  color: #34D399 !important;
  margin: 0 0 12px 0 !important;
}
.dp-analysis-card p, .dp-analysis-card li {
  font-size: 18px !important;
  line-height: 1.75 !important;
  color: #E4E4E7 !important;
}
.dp-analysis-card pre {
  background: #09090B !important;
  border: 1px solid #27272A !important;
  border-left: 3px solid #10B981 !important;
}
.sample h3, .example h3 {
  font-size: 15px !important;
  color: #D4D4D8 !important;
  margin: 0 0 8px 0 !important;
}
hr, .page-break {
  border-color: #27272A !important;
}
a, a:visited, .source-link { color: #60A5FA !important; font-size: 15px !important; }
.meta-chip {
  font-size: 14px !important;
  padding: 5px 12px !important;
  background: #18181B !important;
  border: 1px solid #27272A !important;
  color: #E4E4E7 !important;
}
code {
  background: #18181B !important;
  border: 1px solid #27272A !important;
  color: #FAFAFA !important;
  font-family: "JetBrains Mono", Consolas, monospace !important;
  font-size: 0.92em !important;
  padding: 2px 6px !important;
  border-radius: 5px !important;
}
pre, div.sourceCode, .io-card, .insight-box {
  background: #111115 !important;
  border: 1px solid #27272A !important;
  border-radius: 10px !important;
  color: #FAFAFA !important;
}
pre, .io-card pre {
  border-left: 3px solid #3F3F46 !important;
  padding: 13px 16px !important;
  margin: 10px 0 16px 0 !important;
  font-family: "JetBrains Mono", Consolas, monospace !important;
  font-size: 16px !important;
  line-height: 1.62 !important;
  color: #FAFAFA !important;
  overflow-x: auto !important;
}
.io-card pre {
  background: transparent !important;
  border: none !important;
  border-radius: 0 !important;
  padding: 2px 0 !important;
  margin: 0 !important;
}
pre code {
  background: transparent !important;
  border: none !important;
  padding: 0 !important;
  font-size: 16px !important;
}
.io-card .io-header, .io-card-header {
  background: #18181B !important;
  border-bottom: 1px solid #27272A !important;
  font-size: 15px !important;
  color: #E4E4E7 !important;
}
.io-card-title {
  font-size: 15px !important;
  font-weight: 600 !important;
  color: #FAFAFA !important;
}
.btn-copy-sample {
  font-size: 13.5px !important;
  color: #A1A1AA !important;
}
.io-card .io-body {
  font-size: 16px !important;
  color: #FAFAFA !important;
}
table {
  border-collapse: collapse !important;
  width: 100% !important;
  margin: 14px 0 20px 0 !important;
  font-size: 16.5px !important;
  display: table !important;
}
tbody { border-color: #27272A !important; }
th {
  background: #18181B !important;
  color: #FAFAFA !important;
  border: 1px solid #27272A !important;
  padding: 8px 12px !important;
}
td {
  background: #09090B !important;
  color: #D4D4D8 !important;
  border: 1px solid #27272A !important;
  padding: 8px 12px !important;
}
blockquote {
  background: #111115 !important;
  border: 1px solid #27272A !important;
  border-left: 3px solid #10B981 !important;
  color: #D4D4D8 !important;
  padding: 12px 16px !important;
  margin: 14px 0 !important;
  border-radius: 8px !important;
}
blockquote p { margin: 0 !important; }
.obsidian-origin-banner {
  display: flex !important;
  align-items: center !important;
  justify-content: space-between !important;
  flex-wrap: wrap !important;
  gap: 8px !important;
  padding: 9px 14px !important;
  margin-bottom: 16px !important;
  background: rgba(139, 92, 246, 0.1) !important;
  border: 1px solid rgba(139, 92, 246, 0.32) !important;
  border-radius: 8px !important;
  font-size: 14px !important;
  color: #E4E4E7 !important;
}
.obsidian-origin-tag {
  font-size: 11px !important;
  font-weight: 700 !important;
  letter-spacing: 0.05em !important;
  text-transform: uppercase !important;
  color: #DDD6FE !important;
  background: rgba(139, 92, 246, 0.22) !important;
  padding: 2px 7px !important;
  border-radius: 5px !important;
  margin-right: 8px !important;
}
/* Codeforces imported .problem-statement Obsidian formatting */
.problem-statement .header {
  display: flex !important;
  flex-wrap: wrap !important;
  align-items: center !important;
  gap: 8px 10px !important;
  margin: 0 0 18px 0 !important;
  padding: 0 0 14px 0 !important;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08) !important;
  text-align: left !important;
}
.problem-statement .header .title {
  flex: 0 0 100% !important;
  font-size: 22px !important;
  font-weight: 700 !important;
  line-height: 1.3 !important;
  letter-spacing: -0.015em !important;
  color: #F5F5F5 !important;
  margin: 0 0 4px 0 !important;
}
.problem-statement .header .time-limit,
.problem-statement .header .memory-limit,
.problem-statement .header .input-file,
.problem-statement .header .output-file {
  display: inline-flex !important;
  align-items: center !important;
  gap: 6px !important;
  padding: 3px 10px !important;
  border-radius: 999px !important;
  background: #262626 !important;
  border: 1px solid rgba(255, 255, 255, 0.08) !important;
  font-size: 12.5px !important;
  line-height: 1.4 !important;
  color: #E5E7EB !important;
}
.problem-statement .header .property-title {
  color: #A1A1AA !important;
  font-weight: 500 !important;
}
.problem-statement .header .property-title::after {
  content: ":" !important;
}
.problem-statement .tex-font-style-tt {
  font-family: "JetBrains Mono", Consolas, monospace !important;
  background: #18181B !important;
  border: 1px solid #27272A !important;
  color: #FAFAFA !important;
  font-size: 0.9em !important;
  padding: 1px 6px !important;
  border-radius: 5px !important;
}
.problem-statement .tex-font-style-bf {
  font-weight: 700 !important;
  color: #FAFAFA !important;
}
.problem-statement .tex-font-style-it {
  font-style: italic !important;
  color: #F4F4F5 !important;
}
.problem-statement .sample-tests .section-title {
  margin-bottom: 12px !important;
}
.problem-statement .sample-test {
  border: 1px solid rgba(255, 255, 255, 0.08) !important;
  border-radius: 8px !important;
  overflow: hidden !important;
  background: #262626 !important;
  margin-bottom: 14px !important;
}
.problem-statement .sample-test .input,
.problem-statement .sample-test .output {
  margin: 0 !important;
  padding: 0 !important;
}
.problem-statement .sample-test .output {
  border-top: 1px solid rgba(255, 255, 255, 0.08) !important;
}
.problem-statement .sample-test .input .title,
.problem-statement .sample-test .output .title {
  background: #2B2B2B !important;
  color: #A1A1AA !important;
  font-size: 12px !important;
  font-weight: 700 !important;
  text-transform: uppercase !important;
  letter-spacing: 0.05em !important;
  padding: 6px 12px !important;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06) !important;
}
.problem-statement .sample-test pre,
.problem-statement pre.cf-sample-pre {
  background: #212121 !important;
  border: none !important;
  border-left: none !important;
  border-radius: 0 !important;
  margin: 0 !important;
  padding: 10px 12px !important;
  font-size: 14px !important;
  line-height: 1.55 !important;
  color: #F5F5F5 !important;
  white-space: pre-wrap !important;
}
.problem-statement .test-example-line {
  line-height: 1.55 !important;
}
.katex {
  font-size: 1.03em !important;
  color: #F4F4F5 !important;
}
.katex-mathml {
  user-select: none !important;
}
</style>"""


def _render_plain_markdown_to_html(md_text: str, title: str = "Problem Statement") -> str:
    """Lightweight Markdown-to-HTML fallback when only .md or extracted PDF text is present."""
    import html as html_lib

    lines = md_text.splitlines()
    out: list[str] = []
    in_code = False
    in_list = False
    for line in lines:
        if line.strip().startswith("```"):
            if in_list:
                out.append("</ul>")
                in_list = False
            if not in_code:
                out.append("<pre><code>")
                in_code = True
            else:
                out.append("</code></pre>")
                in_code = False
            continue
        if in_code:
            out.append(html_lib.escape(line))
            continue
        s = line.strip()
        if not s:
            if in_list:
                out.append("</ul>")
                in_list = False
            continue
        if s.startswith("# "):
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<h1>{html_lib.escape(s[2:].strip())}</h1>")
        elif s.startswith("## "):
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<h2>{html_lib.escape(s[3:].strip())}</h2>")
        elif s.startswith("### "):
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<h3>{html_lib.escape(s[4:].strip())}</h3>")
        elif s.startswith(("- ", "* ")):
            if not in_list:
                out.append("<ul>")
                in_list = True
            item = re.sub(r"`([^`]+)`", lambda m: f"<code>{html_lib.escape(m.group(1))}</code>", html_lib.escape(s[2:].strip()))
            out.append(f"<li>{item}</li>")
        else:
            if in_list:
                out.append("</ul>")
                in_list = False
            para = re.sub(r"`([^`]+)`", lambda m: f"<code>{html_lib.escape(m.group(1))}</code>", html_lib.escape(s))
            para = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", para)
            out.append(f"<p>{para}</p>")
    if in_list:
        out.append("</ul>")
    if in_code:
        out.append("</code></pre>")
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{html_lib.escape(title)}</title></head><body><main>{''.join(out)}</main></body></html>"


def _build_statement_csp(csp_nonce: str) -> str:
    return (
        "default-src 'self' https://codeforces.com https://cses.fi; "
        f"script-src 'nonce-{csp_nonce}' 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self' data:; "
        "img-src * data: https:; "
        "connect-src 'none'; "
        "form-action 'none'; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "frame-ancestors 'self'"
    )


_STATEMENT_LIGHT_CSS = """<style id="lc-statement-light-css">
html[data-statement-theme="light"],
html[data-statement-theme="light"] body { background: #FFFFFF !important; background-color: #FFFFFF !important; color: #0F172A !important; color-scheme: light !important; }
html[data-statement-theme="light"] h1,
html[data-statement-theme="light"] h2,
html[data-statement-theme="light"] h3,
html[data-statement-theme="light"] h4,
html[data-statement-theme="light"] strong,
html[data-statement-theme="light"] b { color: #0F172A !important; }
html[data-statement-theme="light"] p,
html[data-statement-theme="light"] li,
html[data-statement-theme="light"] span,
html[data-statement-theme="light"] em { color: #1E293B !important; }
html[data-statement-theme="light"] header,
html[data-statement-theme="light"] h2,
html[data-statement-theme="light"] hr { border-color: #E2E8F0 !important; }
html[data-statement-theme="light"] .meta-chip,
html[data-statement-theme="light"] .obsidian-origin-banner,
html[data-statement-theme="light"] .p-bar-pill { background: #F1F5F9 !important; color: #334155 !important; border-color: #CBD5E1 !important; }
html[data-statement-theme="light"] code,
html[data-statement-theme="light"] pre,
html[data-statement-theme="light"] .io-card,
html[data-statement-theme="light"] .insight-box,
html[data-statement-theme="light"] .sample-test,
html[data-statement-theme="light"] blockquote { background: #F8FAFC !important; color: #0F172A !important; border-color: #CBD5E1 !important; }
html[data-statement-theme="light"] .io-card .io-header,
html[data-statement-theme="light"] th { background: #F1F5F9 !important; color: #0F172A !important; border-color: #CBD5E1 !important; }
html[data-statement-theme="light"] td { background: #FFFFFF !important; color: #1E293B !important; border-color: #CBD5E1 !important; }
html[data-statement-theme="light"] a { color: #2563EB !important; }
</style>"""


def _build_statement_bridge_html(csp_nonce: str, initial_light: bool, include_katex: bool) -> str:
    fonts_tag = f'<link rel="stylesheet" href="{LOCAL_FONTS_CSS_URL}" integrity="{LOCAL_FONTS_CSS_SRI}" crossorigin="anonymous">\n'
    katex_tags = ""
    if include_katex:
        katex_tags = build_katex_head_tags(csp_nonce=csp_nonce, include_autorender=True) + "\n"
    light_flag = "true" if initial_light else "false"
    return (
        f'{fonts_tag}'
        f'{_STATEMENT_LIGHT_CSS}\n'
        f'{katex_tags}'
        f'<script id="lc-statement-bridge" nonce="{csp_nonce}">\n'
        f'if ({light_flag}) document.documentElement.setAttribute("data-statement-theme", "light");\n'
        'window.addEventListener("message", function (evt) {\n'
        '  if (evt.source !== window.parent || !evt.data) return;\n'
        '  if (evt.data.type === "sync_statement_theme") {\n'
        '    document.documentElement.setAttribute("data-statement-theme", evt.data.isLight ? "light" : "dark");\n'
        '  }\n'
        '});\n'
        'document.addEventListener("click", function (evt) {\n'
        '  var cpBtn = evt.target && evt.target.closest ? evt.target.closest(".btn-copy-sample") : null;\n'
        '  if (cpBtn) {\n'
        '    var card = cpBtn.closest(".io-card");\n'
        '    var pre = card ? card.querySelector("pre") : null;\n'
        '    if (pre && navigator.clipboard) {\n'
        '      navigator.clipboard.writeText(pre.textContent).then(function () {\n'
        '        var lbl = cpBtn.querySelector("span");\n'
        '        if (lbl) lbl.textContent = "Copied";\n'
        '        cpBtn.classList.add("copied");\n'
        '        setTimeout(function () { if (lbl) lbl.textContent = "Copy"; cpBtn.classList.remove("copied"); }, 1400);\n'
        '      }).catch(function () {});\n'
        '    }\n'
        '    return;\n'
        '  }\n'
        '  var actBtn = evt.target && evt.target.closest ? evt.target.closest("[data-action]") : null;\n'
        '  if (!actBtn) return;\n'
        '  var act = actBtn.getAttribute("data-action");\n'
        '  var cid = actBtn.getAttribute("data-contest-id") || "";\n'
        '  var pid = actBtn.getAttribute("data-problem-id") || "";\n'
        '  if (act === "open-practice-importer") window.parent.postMessage({ type: "open_practice_importer", contestId: cid, problemId: pid }, "*");\n'
        '  else if (act === "submit-practice-external") window.parent.postMessage({ type: "submit_practice_external", contestId: cid, problemId: pid }, "*");\n'
        '});\n'
        'document.addEventListener("DOMContentLoaded", function () {\n'
        '  if (window.renderMathInElement) {\n'
        '    try {\n'
        '      window.renderMathInElement(document.body, {\n'
        '        delimiters: [{left:"$$",right:"$$",display:true},{left:"\\\\[",right:"\\\\]",display:true},{left:"$",right:"$",display:false},{left:"\\\\(",right:"\\\\)",display:false}],\n'
        '        throwOnError: false, strict: false\n'
        '      });\n'
        '    } catch (e) {}\n'
        '  } else if (window.katex) {\n'
        '    document.querySelectorAll(".math").forEach(function (el) {\n'
        '      try { window.katex.render(el.textContent, el, { displayMode: el.classList.contains("math-display"), throwOnError: false }); } catch (e) {}\n'
        '    });\n'
        '  }\n'
        '});\n'
        '</script>'
    )


def _inject_obsidian_css(
    raw_html: str,
    prob: Optional[ProblemMeta] = None,
    *,
    csp_nonce: str = "",
    initial_light: bool = False,
) -> str:
    """Appends Obsidian Dark Markdown CSS, escaped mock origin banner, and nonced statement bridge."""
    import html as html_lib

    html_out = raw_html
    if prob and prob.source_contest_title and "obsidian-origin-banner" not in html_out:
        origin_text = f"{html_lib.escape(prob.source_contest_title)} &bull; Problem {html_lib.escape(prob.short_name)}"
        if prob.source_problem_id:
            origin_text += f" ({html_lib.escape(prob.source_problem_id)})"
        banner_html = (
            '<div class="obsidian-origin-banner">'
            '<div><span class="obsidian-origin-tag">Mockup Source</span>'
            f'<span>Belongs to <strong>{origin_text}</strong></span></div>'
            '</div>'
        )
        if "<main>" in html_out:
            html_out = html_out.replace("<main>", f"<main>\n{banner_html}", 1)
        elif re.search(r"<body[^>]*>", html_out, flags=re.IGNORECASE):
            html_out = re.sub(r"(<body[^>]*>)", rf"\1\n{banner_html}", html_out, count=1, flags=re.IGNORECASE)

    include_katex = ("katex" in html_out.lower()) or ('class="math' in html_out) or ("statement-container" in html_out)
    injected = ""
    if "obsidian-markdown-v2" not in html_out:
        injected += OBSIDIAN_STATEMENT_CSS + "\n"
    if csp_nonce:
        injected += _build_statement_bridge_html(csp_nonce, initial_light=initial_light, include_katex=include_katex)

    if not injected:
        return html_out
    if "</body>" in html_out:
        return html_out.replace("</body>", injected + "\n</body>", 1)
    if "</html>" in html_out:
        return html_out.replace("</html>", injected + "\n</html>", 1)
    return html_out + "\n" + injected


@app.get("/api/problems/{contest_id}/{problem_id}/statement")
async def get_problem_statement(
    contest_id: str,
    problem_id: str,
    format: str = Query(default="auto"),
    embed: int = Query(default=0),
    theme: str = Query(default="dark"),
):
    """Serves sanitized Dark/Light Markdown/HTML statement with strict CSP, or PDF when format='pdf'."""
    contest, prob = get_contest_and_problem(contest_id, problem_id)
    problem_dir = _get_shared_problem_dir(contest_id, prob)
    req_fmt = (format or "auto").lower().strip()
    initial_light = (theme or "").lower().strip() == "light"
    banner_prob = None if embed else prob
    csp_nonce = secrets.token_urlsafe(16)
    stmt_headers = {"Content-Security-Policy": _build_statement_csp(csp_nonce)}

    pdf_candidates = [problem_dir / "problem.pdf", problem_dir / "statement" / "problem.pdf"]

    # Explicit PDF request
    if req_fmt == "pdf":
        for candidate in pdf_candidates:
            if candidate.exists() and candidate.is_file():
                return FileResponse(
                    path=candidate,
                    media_type="application/pdf",
                    headers={"Content-Disposition": "inline; filename=problem.pdf"},
                )

    # 0. Auto-fetch open CSES HTML statement & samples on first open if not yet cached
    if prob.is_practice and prob.platform == "cses" and not (problem_dir / "statement.html").exists() and req_fmt != "pdf":
        await asyncio.to_thread(practice_registry.fetch_cses_statement, contest_id, prob, True)

    # 1. Prefer HTML statements: sanitize untrusted HTML, add trusted banner/CSS/nonced bridge
    for candidate in [problem_dir / "statement.html", problem_dir / "problem.html", problem_dir / "statement" / "problem.html"]:
        if candidate.exists() and candidate.is_file():
            raw_html = candidate.read_text(encoding="utf-8", errors="replace")
            if prob.is_practice and "problem-statement" in raw_html and (
                "$$$" in raw_html
                or "mathjax" in raw_html
                or "test-example-line" in raw_html
                or r'left: "\["' in raw_html
                or r'left: "\("' in raw_html
            ):
                raw_html = practice_registry.normalize_cf_statement_html(raw_html, title=prob.name)
                try:
                    candidate.write_text(raw_html, encoding="utf-8")
                except OSError:
                    pass
            raw_html = sanitize_statement_html(raw_html)
            if prob.is_practice:
                action_bar = practice_registry.render_practice_action_banner(contest, prob)
                if re.search(r"<body[^>]*>", raw_html, re.IGNORECASE):
                    raw_html = re.sub(
                        r"(<body[^>]*>)",
                        lambda m, bar=action_bar: m.group(1) + bar,
                        raw_html,
                        count=1,
                        flags=re.IGNORECASE,
                    )
                else:
                    raw_html = action_bar + raw_html
            styled_html = _inject_obsidian_css(
                raw_html,
                prob=banner_prob,
                csp_nonce=csp_nonce,
                initial_light=initial_light,
            )
            return HTMLResponse(content=styled_html, headers=stmt_headers)

    # 2. Markdown fallback if only .md exists
    for candidate in [problem_dir / "problem.md", problem_dir / "statement.md", problem_dir / "statement" / "problem.md"]:
        if candidate.exists() and candidate.is_file():
            md_html = _render_plain_markdown_to_html(candidate.read_text(encoding="utf-8", errors="replace"), title=prob.name)
            return HTMLResponse(
                content=_inject_obsidian_css(md_html, prob=banner_prob, csp_nonce=csp_nonce, initial_light=initial_light),
                headers=stmt_headers,
            )

    # 3. PDF-only fallback (try pdftotext -> dark view, else inline PDF)
    for candidate in pdf_candidates:
        if candidate.exists() and candidate.is_file():
            pdftotext_cmd = shutil.which("pdftotext") or (
                r"C:\Program Files\poppler-25.12.0\Library\bin\pdftotext.exe"
                if Path(r"C:\Program Files\poppler-25.12.0\Library\bin\pdftotext.exe").exists()
                else None
            )
            if req_fmt != "pdf" and pdftotext_cmd:
                try:
                    ext = subprocess.run([pdftotext_cmd, str(candidate), "-"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
                    if ext.returncode == 0 and ext.stdout.strip():
                        md_html = _render_plain_markdown_to_html(ext.stdout, title=prob.name)
                        return HTMLResponse(
                            content=_inject_obsidian_css(md_html, prob=banner_prob, csp_nonce=csp_nonce, initial_light=initial_light),
                            headers=stmt_headers,
                        )
                except Exception:
                    pass
            return FileResponse(
                path=candidate,
                media_type="application/pdf",
                headers={"Content-Disposition": "inline; filename=problem.pdf"},
            )

    if prob.is_practice:
        sample_tests = get_problem_test_cases(problem_dir, suite="sample")
        overview_html = practice_registry.render_practice_overview_html(
            contest,
            prob,
            sample_tests,
            csp_nonce=csp_nonce,
            initial_light=initial_light,
        )
        return HTMLResponse(content=overview_html, headers=stmt_headers)

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Statement not found for problem '{problem_id}'."
    )


@app.get("/api/problems/{contest_id}/{problem_id}/pdf")
def get_problem_pdf(contest_id: str, problem_id: str):
    """Serves the problem statement PDF with inline content disposition."""
    return get_problem_statement(contest_id, problem_id, format="pdf")


def _solution_priority(file_path: Path, short_name: str, lang: str) -> tuple[int, list[int | str]]:
    """Orders accepted solutions so the clearest canonical reference appears first."""
    name_lower = file_path.name.lower()
    stem_lower = file_path.stem.lower()
    short_lower = (short_name or "").lower()
    if lang == "python":
        if name_lower == "ref.py":
            rank = 0
        elif name_lower == "solution.py":
            rank = 1
        elif short_lower and stem_lower == short_lower:
            rank = 2
        else:
            rank = 3
    elif lang == "java":
        if name_lower == "ref.java":
            rank = 0
        elif name_lower == "main.java":
            rank = 1
        elif name_lower == "solution.java":
            rank = 2
        elif short_lower and stem_lower == short_lower:
            rank = 3
        else:
            rank = 4
    else:
        if name_lower in ("ref.cpp", "solution.cpp"):
            rank = 0
        elif short_lower and stem_lower == short_lower:
            rank = 1
        else:
            rank = 2
    return (rank, natural_sort_key(file_path.name))


def _resolve_reference_source(problem_dir: Path, prob: ProblemMeta, ref_path: str) -> Path:
    """
    Safely resolves a reference submission path either from a read-only practice file
    under prob.source_file_map or from problem_dir/submissions/.
    """
    clean_ref = ref_path.replace("\\", "/").strip().lstrip("/")
    if prob.is_practice:
        target_name = Path(clean_ref).name
        for orig_str in prob.source_file_map.values():
            orig_path = Path(orig_str)
            if orig_path.name == target_name and orig_path.exists() and orig_path.is_file():
                return orig_path.resolve()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Practice reference file '{ref_path}' not found."
        )

    submissions_root = (problem_dir / "submissions").resolve()
    target_file = (submissions_root / clean_ref).resolve()

    if not target_file.is_relative_to(submissions_root) or target_file.is_symlink():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Illegal path traversal attempt in ref_path."
        )

    if not target_file.exists() or not target_file.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reference submission '{ref_path}' not found."
        )
    return target_file


@app.get("/api/problems/{contest_id}/{problem_id}/solutions", response_model=ProblemSolutionsResponse)
def get_problem_solutions(contest_id: str, problem_id: str) -> ProblemSolutionsResponse:
    """Returns official/original accepted Python, Java, and C++ solutions for Practice Mode inspection."""
    _, prob = get_contest_and_problem(contest_id, problem_id)
    problem_dir = _get_shared_problem_dir(contest_id, prob)

    by_lang_files: dict[str, dict[str, Path]] = {"python": {}, "java": {}, "cpp": {}}

    if prob.is_practice:
        for _, orig_str in prob.source_file_map.items():
            f = Path(orig_str)
            if f.exists() and f.is_file() and not is_ignored_path(f):
                lang_key = EXTENSION_TO_LANG.get(f.suffix.lower())
                if lang_key and f.name not in by_lang_files[lang_key]:
                    by_lang_files[lang_key][f.name] = f
    else:
        candidate_roots = [problem_dir / "submissions" / "accepted", problem_dir / "solutions" / "accepted"]
        if prob.source_contest_id and prob.source_problem_id:
            src_dir = WORKSPACES_ROOT / prob.source_contest_id / prob.source_problem_id
            candidate_roots.extend([src_dir / "submissions" / "accepted", src_dir / "solutions" / "accepted"])

        for acc_dir in candidate_roots:
            if not acc_dir.exists() or not acc_dir.is_dir():
                continue
            for f in acc_dir.iterdir():
                if not f.is_file() or is_ignored_path(f):
                    continue
                lang_key = EXTENSION_TO_LANG.get(f.suffix.lower())
                if lang_key and f.name not in by_lang_files[lang_key]:
                    by_lang_files[lang_key][f.name] = f

    grouped: dict[str, list[OfficialSolutionItem]] = {"python": [], "java": [], "cpp": []}
    for lang_key in ("python", "java", "cpp"):
        files = sorted(by_lang_files[lang_key].values(), key=lambda p: _solution_priority(p, prob.short_name, lang_key))
        for idx, sol_file in enumerate(files):
            grouped[lang_key].append(
                OfficialSolutionItem(
                    lang=lang_key,
                    filename=sol_file.name,
                    ref_path=f"accepted/{sol_file.name}",
                    code=sol_file.read_text(encoding="utf-8", errors="replace"),
                    is_primary=(idx == 0),
                )
            )

    return ProblemSolutionsResponse(
        contest_id=contest_id,
        problem_id=prob.problem_id,
        python=grouped["python"],
        java=grouped["java"],
        cpp=grouped["cpp"],
    )


@app.get("/api/problems/{contest_id}/{problem_id}/code", response_model=CodeResponse)
def get_problem_code(
    contest_id: str,
    problem_id: str,
    lang: str = Query(default="python"),
    ref_path: Optional[str] = Query(default=None),
    session_id: Optional[str] = Depends(get_session_id),
) -> CodeResponse:
    """
    Reads code from either the user's isolated workspace (solution.py, Main.java, solution.cpp)
    or an included read-only reference / practice original file.
    """
    _, prob = get_contest_and_problem(contest_id, problem_id)
    problem_dir, workspace_dir, _, _ = get_problem_dirs(contest_id, prob.problem_id, session_id, prob=prob)

    if ref_path:
        target_file = _resolve_reference_source(problem_dir, prob, ref_path)
        ext = target_file.suffix.lower()
        if ext not in EXTENSION_TO_LANG:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported reference submission extension '{ext}'. Supported: Python, Java, C++.",
            )
        inferred_lang = EXTENSION_TO_LANG[ext]
        code_text = target_file.read_text(encoding="utf-8", errors="replace")
        mtime = target_file.stat().st_mtime

        return CodeResponse(
            lang=inferred_lang,
            code=code_text,
            file_path=str(target_file.resolve()),
            last_modified=mtime,
            is_reference=True,
        )
    else:
        lang_key = _resolve_supported_lang(lang)
        filename = LANG_FILENAMES[lang_key]
        target_file = workspace_dir / filename

        # Treat missing or 0-byte files as un-initialized so template/source is seeded cleanly.
        file_uninitialized = target_file.exists() and target_file.stat().st_size == 0
        if not target_file.exists() or file_uninitialized:
            _seed_single_workspace_file(problem_dir, target_file, lang_key, prob=prob, prefer_original=True)

        code_text = target_file.read_text(encoding="utf-8", errors="replace")
        mtime = target_file.stat().st_mtime

        return CodeResponse(
            lang=lang_key,
            code=code_text,
            file_path=str(target_file.resolve()),
            last_modified=mtime,
            is_reference=False,
        )


@app.put("/api/problems/{contest_id}/{problem_id}/code", response_model=CodeResponse)
def update_problem_code(
    contest_id: str,
    problem_id: str,
    payload: CodeUpdateRequest,
    session_id: Optional[str] = Depends(get_session_id),
) -> CodeResponse:
    """Writes updated source code directly to the user's isolated workspace file on disk."""
    _enforce_text_byte_limit(payload.code, MAX_CODE_BYTES, "Source code")
    _, prob = get_contest_and_problem(contest_id, problem_id)
    _, workspace_dir, _, _ = get_problem_dirs(contest_id, prob.problem_id, session_id, prob=prob)

    lang_key = _resolve_supported_lang(payload.lang)
    filename = LANG_FILENAMES[lang_key]
    target_file = workspace_dir / filename

    target_file.write_text(payload.code, encoding="utf-8", errors="replace")
    mtime = target_file.stat().st_mtime

    return CodeResponse(
        lang=lang_key,
        code=payload.code,
        file_path=str(target_file.resolve()),
        last_modified=mtime,
        is_reference=False,
    )


@app.get("/api/problems/{contest_id}/{problem_id}/checker", response_model=CheckerConfigResponse)
def get_problem_checker(
    contest_id: str,
    problem_id: str,
    mode: Optional[str] = Query(default=None),
    lang: Optional[str] = Query(default=None),
    session_id: Optional[str] = Depends(get_session_id),
) -> CheckerConfigResponse:
    """Returns isolated user custom checker / interactor settings plus read-only archive validator previews."""
    _, prob = get_contest_and_problem(contest_id, problem_id)
    problem_dir = _get_shared_problem_dir(contest_id, prob)
    checker_dir = _get_checker_dir(contest_id, prob.problem_id, session_id, prob=prob)
    meta = _load_checker_meta(checker_dir)
    if mode is not None:
        req_mode = mode.strip().lower()
        if req_mode not in _CHECKER_MODES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unsupported checker mode. Supported: 'checker', 'interactive'.",
            )
        eff_mode = req_mode
    else:
        eff_mode = meta.get("mode", "checker")
    if lang is not None:
        lang_key = _resolve_supported_lang(lang)
    else:
        lang_key = meta["lang"]
    src_path = checker_dir / _get_checker_filename(lang_key, eff_mode)
    code = ""
    if src_path.exists() and src_path.is_file():
        code = src_path.read_text(encoding="utf-8", errors="replace")
    bundled = _read_bundled_validators(problem_dir, prob)
    return CheckerConfigResponse(
        mode=eff_mode,
        lang=lang_key,
        code=code,
        enabled=bool(meta["enabled"]) and (eff_mode == meta.get("mode", "checker")),
        convention=meta["convention"],
        bundled_files=bundled,
    )


@app.put("/api/problems/{contest_id}/{problem_id}/checker", response_model=CheckerConfigResponse)
def update_problem_checker(
    contest_id: str,
    problem_id: str,
    payload: CheckerUpdateRequest,
    session_id: Optional[str] = Depends(get_session_id),
) -> CheckerConfigResponse:
    """Persists a user-authored/approved custom checker or interactor inside the user's isolated directory."""
    _enforce_text_byte_limit(payload.code, MAX_CODE_BYTES, "Checker code")
    _, prob = get_contest_and_problem(contest_id, problem_id)
    problem_dir = _get_shared_problem_dir(contest_id, prob)
    checker_dir = _get_checker_dir(contest_id, prob.problem_id, session_id, prob=prob)

    mode = (payload.mode or "checker").strip().lower()
    if mode not in _CHECKER_MODES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported checker mode. Supported: 'checker', 'interactive'.",
        )
    lang_key = _resolve_supported_lang(payload.lang)
    convention = (payload.convention or "standard").strip().lower()
    if convention not in _CHECKER_CONVENTIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported checker convention. Supported: 'standard', 'domjudge'.",
        )
    if payload.enabled and not (payload.code or "").strip():
        label = "interactor" if mode == "interactive" else "custom checker"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot enable an empty {label} script.",
        )

    src_path = checker_dir / _get_checker_filename(lang_key, mode)
    src_path.write_text(payload.code or "", encoding="utf-8", errors="replace")
    _save_checker_meta(checker_dir, enabled=bool(payload.enabled), lang=lang_key, convention=convention, mode=mode)

    audit_security_event(
        "custom_checker_updated",
        severity="info",
        detail=f"Updated {mode} ({lang_key}, convention={convention}, enabled={bool(payload.enabled)}).",
        extra={"contest_id": contest_id, "problem_id": prob.problem_id},
    )

    bundled = _read_bundled_validators(problem_dir, prob)
    return CheckerConfigResponse(
        mode=mode,
        lang=lang_key,
        code=payload.code or "",
        enabled=bool(payload.enabled),
        convention=convention,
        bundled_files=bundled,
    )


@app.post("/api/problems/{contest_id}/{problem_id}/open-external")
def open_external_editor(
    contest_id: str,
    problem_id: str,
    payload: OpenExternalRequest,
    request: Request,
    session_id: Optional[str] = Depends(get_session_id),
):
    """
    Launches VS Code focusing the active workspace file, or opens the workspace
    directory in Windows File Explorer (only permitted from localhost).
    """
    _require_local_request(
        request,
        "Opening local VS Code or File Explorer is only available when accessing from localhost.",
        event="external_launch_rejected",
    )

    _, prob = get_contest_and_problem(contest_id, problem_id)
    _, workspace_dir, _, _ = get_problem_dirs(contest_id, prob.problem_id, session_id, prob=prob)

    lang_key = _resolve_supported_lang(payload.lang or "python")
    filename = LANG_FILENAMES[lang_key]
    source_file = workspace_dir / filename

    target = payload.target.lower()
    if target == "vscode":
        code_exe: Optional[str] = None
        if os.name == "nt":
            found_code = shutil.which("Code.exe") or shutil.which("code")
            candidates: list[Path] = []
            if found_code:
                fc_path = Path(found_code).resolve()
                if fc_path.suffix.lower() == ".exe" and fc_path.exists():
                    candidates.append(fc_path)
                elif fc_path.suffix.lower() in {".cmd", ".bat"}:
                    candidates.append(fc_path.parent.parent / "Code.exe")
            for base_env in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
                root_dir = os.environ.get(base_env)
                if root_dir:
                    candidates.append(Path(root_dir) / "Programs" / "Microsoft VS Code" / "Code.exe")
                    candidates.append(Path(root_dir) / "Microsoft VS Code" / "Code.exe")
            for cand in candidates:
                if cand.exists() and cand.is_file():
                    code_exe = str(cand)
                    break
        else:
            code_exe = shutil.which("code")
            if not code_exe and sys.platform == "darwin":
                mac_cands = [
                    Path("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"),
                    Path.home() / "Applications" / "Visual Studio Code.app" / "Contents" / "Resources" / "app" / "bin" / "code",
                ]
                for cand in mac_cands:
                    if cand.exists() and cand.is_file():
                        code_exe = str(cand)
                        break

        if not code_exe:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="VS Code executable was not found in PATH or standard installation paths.",
            )
        try:
            subprocess.Popen(
                [code_exe, str(workspace_dir.resolve()), str(source_file.resolve())],
                shell=False,
            )
            return {"success": True, "target": "vscode", "opened_path": str(source_file.resolve())}
        except Exception:
            _logger.exception("Failed to launch VS Code")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to launch VS Code.",
            )
    elif target == "explorer":
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer", str(workspace_dir.resolve())])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(workspace_dir.resolve())])
            else:
                subprocess.Popen(["xdg-open", str(workspace_dir.resolve())])
            return {"success": True, "target": "explorer", "opened_path": str(workspace_dir.resolve())}
        except Exception:
            _logger.exception("Failed to launch file explorer")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to launch file explorer.",
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown external target '{payload.target}'. Supported: 'vscode', 'explorer'"
        )


# =====================================================================
# Real-Time SSE Judge Stream & Custom Runner
# =====================================================================

async def stream_judge_execution(
    contest_id: str,
    problem_id: str,
    lang: str,
    suite: str = "sample",
    ref_submission: Optional[str] = None,
    fail_fast: bool = False,
    session_id: Optional[str] = None,
    compare_mode: Optional[str] = None,
    float_tolerance: Optional[float] = None,
) -> AsyncGenerator[str, None]:
    """Bounded concurrency wrapper around _stream_judge_execution_unlocked."""
    sem = _get_judge_semaphore()
    if sem.locked():
        yield f"event: status\ndata: {json.dumps({'stage': 'queued', 'message': 'Waiting for an available judge slot...'})}\n\n"
    async with sem:
        async for frame in _stream_judge_execution_unlocked(
            contest_id=contest_id,
            problem_id=problem_id,
            lang=lang,
            suite=suite,
            ref_submission=ref_submission,
            fail_fast=fail_fast,
            session_id=session_id,
            compare_mode=compare_mode,
            float_tolerance=float_tolerance,
        ):
            yield frame


async def _stream_judge_execution_unlocked(
    contest_id: str,
    problem_id: str,
    lang: str,
    suite: str = "sample",
    ref_submission: Optional[str] = None,
    fail_fast: bool = False,
    session_id: Optional[str] = None,
    compare_mode: Optional[str] = None,
    float_tolerance: Optional[float] = None,
) -> AsyncGenerator[str, None]:
    """
    Async generator executing the test suite and yielding standard SSE frames:
    status -> compile_error (if CE) -> compile_success -> test_start/test_result -> summary.
    Enforces Fail-Fast early-exit and parallel concurrent execution for fast judging.
    """
    try:
        contest, prob = get_contest_and_problem(contest_id, problem_id)
    except HTTPException as e:
        yield f"event: compile_error\ndata: {json.dumps({'verdict': 'CE', 'error': e.detail})}\n\n"
        return

    problem_dir, workspace_dir, build_dir, custom_dir = get_problem_dirs(
        contest_id, prob.problem_id, session_id, prob=prob
    )

    judge_lang = (lang or "python").lower().strip()

    if ref_submission:
        try:
            source_path = _resolve_reference_source(problem_dir, prob, ref_submission)
        except HTTPException as exc:
            yield f"event: compile_error\ndata: {json.dumps({'verdict': 'CE', 'error': exc.detail})}\n\n"
            return
        ext = source_path.suffix.lower()
        judge_lang = EXTENSION_TO_LANG.get(ext, "")
        if not judge_lang:
            yield f"event: compile_error\ndata: {json.dumps({'verdict': 'CE', 'error': f'Unsupported reference file extension {ext}. Supported: Python, Java, C++.'})}\n\n"
            return
    else:
        if judge_lang not in LANG_FILENAMES:
            yield f"event: compile_error\ndata: {json.dumps({'verdict': 'CE', 'error': f'Unsupported language {lang}. Supported: Python, Java, C++.'})}\n\n"
            return
        judge_lang = _resolve_supported_lang(judge_lang)
        filename = LANG_FILENAMES[judge_lang]
        source_path = workspace_dir / filename

    if not source_path.exists():
        yield f"event: compile_error\ndata: {json.dumps({'verdict': 'CE', 'error': f'Source file not found at {source_path}'})}\n\n"
        return

    # 1. Yield compiling status
    yield f"event: status\ndata: {json.dumps({'stage': 'compiling', 'message': f'Compiling {judge_lang} solution...'})}\n\n"

    cfg = load_config()
    compile_res = await asyncio.to_thread(
        compile_source,
        source_path,
        judge_lang,
        build_dir,
        prob.memory_limit_mb,
        cfg,
    )

    # 2. If compilation fails, persist CE attempt if full/custom run, yield compile_error and stop
    if not compile_res.success:
        if suite in {"all", "custom"}:
            await asyncio.to_thread(
                _record_problem_submission,
                contest_id,
                prob.problem_id,
                session_id,
                prob,
                judge_lang,
                suite,
                Verdict.CE.value,
                0,
                0,
                compile_res.compile_time_ms,
                0.0,
                compile_res.error,
                [],
                source_path,
                bool(ref_submission),
            )
        error_payload = {
            "verdict": Verdict.CE.value,
            "error": compile_res.error,
            "compile_time_ms": compile_res.compile_time_ms,
        }
        yield f"event: compile_error\ndata: {json.dumps(error_payload)}\n\n"
        return

    # 3. Resolve comparison mode / compile isolated user custom checker once if active
    checker_dir = _get_checker_dir(contest_id, prob.problem_id, session_id, prob=prob)
    try:
        eff_compare_mode, eff_abs_tol, eff_rel_tol, eff_case_sensitive, checker_meta = _resolve_compare_settings(
            prob,
            compare_mode,
            float_tolerance,
            checker_dir,
        )
    except HTTPException as exc:
        yield f"event: compile_error\ndata: {json.dumps({'verdict': 'CE', 'error': exc.detail})}\n\n"
        return

    checker_cmd: Optional[list[str]] = None
    checker_convention = checker_meta.get("convention", "standard")
    checker_build_dir: Optional[Path] = None

    if eff_compare_mode in ("custom", "interactive"):
        is_interactive = eff_compare_mode == "interactive"
        chk_lang = checker_meta.get("lang", "python")
        chk_mode = "interactive" if is_interactive else "checker"
        chk_src = checker_dir / _get_checker_filename(chk_lang, chk_mode)
        if not chk_src.exists() or not chk_src.is_file() or not chk_src.read_text(encoding="utf-8", errors="replace").strip():
            msg = (
                "Interactive mode selected, but no interactor source code is saved."
                if is_interactive
                else "Custom checker mode selected, but no checker source code is saved."
            )
            yield f"event: compile_error\ndata: {json.dumps({'verdict': 'CE', 'error': msg})}\n\n"
            return

        role_label = "interactor" if is_interactive else "custom checker"
        yield f"event: status\ndata: {json.dumps({'stage': 'compiling', 'message': f'Compiling {chk_lang} {role_label}...'})}\n\n"
        checker_build_dir = build_dir / "checker_build"
        chk_compile = await asyncio.to_thread(
            compile_source,
            chk_src,
            chk_lang,
            checker_build_dir,
            512,
            cfg,
        )
        if not chk_compile.success:
            title = "Interactor Compilation Error" if is_interactive else "Custom Checker Compilation Error"
            err_msg = f"{title}:\n{chk_compile.error}"
            yield f"event: compile_error\ndata: {json.dumps({'verdict': 'CE', 'error': err_msg, 'compile_time_ms': chk_compile.compile_time_ms})}\n\n"
            return
        checker_cmd = chk_compile.run_cmd

    # 4. Discover test cases (apply session sample overrides only when running sample suite)
    sample_overrides_dir = (
        _get_sample_overrides_dir(contest_id, prob.problem_id, session_id)
        if suite == "sample"
        else None
    )
    test_cases = get_problem_test_cases(
        problem_dir,
        suite=suite,
        custom_tests_dir=custom_dir,
        sample_overrides_dir=sample_overrides_dir,
        include_custom=(prob.is_practice and suite == "all"),
    )
    yield f"event: compile_success\ndata: {json.dumps({'total_tests': len(test_cases), 'compile_time_ms': compile_res.compile_time_ms, 'compare_mode': eff_compare_mode})}\n\n"

    passed_count = 0
    max_time_ms = 0.0
    max_mem_mb = 0.0
    first_failing_verdict: Optional[str] = None
    recorded_results: list[dict] = []

    def _build_test_runner(tc):
        if eff_compare_mode == "interactive" and checker_cmd:
            return functools.partial(
                run_interactive_test,
                compile_res.run_cmd,
                checker_cmd,
                tc,
                build_dir,
                convention=checker_convention,
                time_limit_sec=prob.time_limit_sec,
                memory_limit_mb=prob.memory_limit_mb,
                max_preview_bytes=cfg.max_preview_bytes,
                interactor_build_dir=checker_build_dir,
            )
        return functools.partial(
            run_single_test,
            compile_res.run_cmd,
            tc,
            build_dir,
            prob.time_limit_sec,
            prob.memory_limit_mb,
            cfg.max_preview_bytes,
            compare_mode=eff_compare_mode,
            abs_tol=eff_abs_tol,
            rel_tol=eff_rel_tol,
            case_sensitive=eff_case_sensitive,
            checker_cmd=checker_cmd,
            checker_convention=checker_convention,
            checker_build_dir=checker_build_dir,
        )

    # 5. Stream test case execution (Parallel or Sequential / Fail-Fast)
    # Interactive problems run sequentially to avoid pipe/CPU contention triggering false idleness TLEs.
    if not fail_fast and len(test_cases) > 4 and eff_compare_mode != "interactive":
        # High-performance parallel worker pool across CPU cores
        workers = min(os.cpu_count() or 4, 8)
        loop = asyncio.get_running_loop()
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            tasks = [
                loop.run_in_executor(pool, _build_test_runner(tc))
                for tc in test_cases
            ]
            for task in asyncio.as_completed(tasks):
                res = await task
                if res.verdict == Verdict.AC.value:
                    passed_count += 1
                elif first_failing_verdict is None:
                    first_failing_verdict = res.verdict

                if res.time_ms > max_time_ms:
                    max_time_ms = res.time_ms
                if res.memory_mb > max_mem_mb:
                    max_mem_mb = res.memory_mb

                recorded_results.append(res.model_dump())
                yield f"event: test_result\ndata: {res.model_dump_json()}\n\n"
    else:
        # Sequential execution (enables immediate exit on fail_fast)
        for idx, tc in enumerate(test_cases):
            yield f"event: test_start\ndata: {json.dumps({'index': idx + 1, 'total': len(test_cases), 'test_name': tc.name})}\n\n"

            res = await asyncio.to_thread(_build_test_runner(tc))

            if res.verdict == Verdict.AC.value:
                passed_count += 1
            elif first_failing_verdict is None:
                first_failing_verdict = res.verdict

            if res.time_ms > max_time_ms:
                max_time_ms = res.time_ms
            if res.memory_mb > max_mem_mb:
                max_mem_mb = res.memory_mb

            recorded_results.append(res.model_dump())
            yield f"event: test_result\ndata: {res.model_dump_json()}\n\n"

            if fail_fast and res.verdict != Verdict.AC.value:
                break

    # 5. Yield overall summary
    if len(test_cases) == 0:
        overall = Verdict.AC.value
    elif passed_count == len(test_cases):
        overall = Verdict.AC.value
    else:
        overall = first_failing_verdict or Verdict.WA.value

    if suite in {"all", "custom"}:
        await asyncio.to_thread(
            _record_problem_submission,
            contest_id,
            prob.problem_id,
            session_id,
            prob,
            judge_lang,
            suite,
            overall,
            passed_count,
            len(test_cases),
            max_time_ms,
            max_mem_mb,
            "",
            recorded_results,
            source_path,
            bool(ref_submission),
        )

    summary = JudgeSummary(
        contest_id=contest_id,
        problem_id=problem_id,
        lang=judge_lang,
        suite=suite,
        total=len(test_cases),
        passed=passed_count,
        overall_verdict=overall,
        max_time_ms=max_time_ms,
        max_memory_mb=max_mem_mb,
    )
    yield f"event: summary\ndata: {summary.model_dump_json()}\n\n"


@app.post("/api/judge/run-stream")
async def run_judge_stream_post(
    payload: JudgeRunRequest,
    session_id: Optional[str] = Depends(get_session_id),
):
    """POST endpoint for real-time Server-Sent Events test case judging stream."""
    if payload.compare_mode is not None:
        norm_mode = payload.compare_mode.strip().lower()
        if norm_mode not in _ALLOWED_COMPARE_MODES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported compare_mode '{payload.compare_mode}'.",
            )
    return StreamingResponse(
        stream_judge_execution(
            contest_id=payload.contest_id,
            problem_id=payload.problem_id,
            lang=payload.lang,
            suite=payload.suite,
            ref_submission=payload.ref_submission,
            fail_fast=payload.fail_fast,
            session_id=session_id,
            compare_mode=payload.compare_mode,
            float_tolerance=payload.float_tolerance,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/judge/custom", response_model=CustomRunResult)
async def judge_custom_input(
    payload: CustomRunRequest,
    session_id: Optional[str] = Depends(get_session_id),
) -> CustomRunResult:
    """Executes user code or reference submission against custom stdin text."""
    async with _get_judge_semaphore():
        return await _judge_custom_input_unlocked(payload, session_id)


async def _judge_custom_input_unlocked(
    payload: CustomRunRequest,
    session_id: Optional[str] = None,
) -> CustomRunResult:
    _enforce_text_byte_limit(payload.custom_input, MAX_CUSTOM_INPUT_BYTES, "Custom stdin input")
    contest, prob = get_contest_and_problem(payload.contest_id, payload.problem_id)
    problem_dir, workspace_dir, build_dir, _ = get_problem_dirs(
        payload.contest_id, prob.problem_id, session_id, prob=prob
    )

    if payload.ref_submission:
        source_path = _resolve_reference_source(problem_dir, prob, payload.ref_submission)
        ext = source_path.suffix.lower()
        if ext not in EXTENSION_TO_LANG:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported reference file extension '{ext}'. Supported: Python, Java, C++.",
            )
        judge_lang = EXTENSION_TO_LANG[ext]
    else:
        judge_lang = _resolve_supported_lang(payload.lang)
        filename = LANG_FILENAMES[judge_lang]
        source_path = workspace_dir / filename

    if not source_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Source file not found at {source_path}"
        )

    cfg = load_config()
    compile_res = await asyncio.to_thread(
        compile_source,
        source_path,
        judge_lang,
        build_dir,
        prob.memory_limit_mb,
        cfg,
    )

    if not compile_res.success:
        return CustomRunResult(
            verdict=Verdict.CE.value,
            time_ms=compile_res.compile_time_ms,
            memory_mb=0.0,
            stdout_preview="",
            stderr_preview=compile_res.error,
            exit_code=1,
        )

    return await asyncio.to_thread(
        run_custom_input,
        compile_res.run_cmd,
        payload.custom_input,
        build_dir,
        prob.time_limit_sec,
        prob.memory_limit_mb,
        cfg.max_preview_bytes,
    )


# =====================================================================
# Custom Persistent Test Cases Endpoints
# =====================================================================

def _get_custom_tests_dir(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str] = None,
) -> tuple[Path, ProblemMeta]:
    _, prob = get_contest_and_problem(contest_id, problem_id)
    _, _, _, custom_dir = get_problem_dirs(contest_id, prob.problem_id, session_id, prob=prob)
    return custom_dir, prob


@app.get("/api/problems/{contest_id}/{problem_id}/custom-tests", response_model=list[CustomTestCaseItem])
def list_custom_tests(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str] = Depends(get_session_id),
):
    """Lists all user-persisted custom testcases for the specified problem and session."""
    custom_dir, _ = _get_custom_tests_dir(contest_id, problem_id, session_id)
    results: list[CustomTestCaseItem] = []

    in_files = [f for f in custom_dir.glob("*.in") if f.is_file() and not f.name.startswith("._")]
    # Natural sort
    in_files.sort(key=lambda f: [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", f.stem)])

    for in_file in in_files:
        stem = in_file.stem
        ans_file = custom_dir / f"{stem}.ans"
        if not ans_file.exists():
            alt_out = custom_dir / f"{stem}.out"
            if alt_out.exists():
                ans_file = alt_out

        in_text = ""
        ans_text = ""
        try:
            in_text = in_file.read_text(encoding="utf-8", errors="replace")[:1000]
        except Exception:
            pass
        if ans_file.exists():
            try:
                ans_text = ans_file.read_text(encoding="utf-8", errors="replace")[:1000]
            except Exception:
                pass

        results.append(CustomTestCaseItem(
            name=stem,
            input_text=in_text,
            expected_text=ans_text,
        ))

    return results


@app.post("/api/problems/{contest_id}/{problem_id}/custom-tests")
def save_custom_test(
    contest_id: str,
    problem_id: str,
    payload: CustomTestCaseCreate,
    session_id: Optional[str] = Depends(get_session_id),
):
    """Saves or updates a persistent custom testcase in the user's isolated directory."""
    _enforce_text_byte_limit(payload.input_text, MAX_CUSTOM_INPUT_BYTES, "Custom test input")
    _enforce_text_byte_limit(payload.expected_text, MAX_CUSTOM_INPUT_BYTES, "Custom test expected output")
    custom_dir, _ = _get_custom_tests_dir(contest_id, problem_id, session_id)

    raw_name = payload.name.strip() if payload.name else ""
    safe_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", raw_name)[:80]
    existing_in_files = [
        f for f in custom_dir.glob("*.in") if f.is_file() and not f.name.startswith("._")
    ]
    if not safe_name:
        safe_name = f"custom-{len(existing_in_files) + 1}"

    in_file = custom_dir / f"{safe_name}.in"
    ans_file = custom_dir / f"{safe_name}.ans"

    if not in_file.exists() and len(existing_in_files) >= MAX_CUSTOM_TESTS_PER_PROBLEM:
        audit_security_event(
            "resource_quota_exceeded",
            severity="warning",
            detail="Custom test count quota exceeded for problem.",
            extra={"limit": MAX_CUSTOM_TESTS_PER_PROBLEM},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Custom test limit reached (maximum {MAX_CUSTOM_TESTS_PER_PROBLEM} custom tests per problem).",
        )

    in_file.write_text(payload.input_text or "", encoding="utf-8", errors="replace")
    ans_file.write_text(payload.expected_text or "", encoding="utf-8", errors="replace")

    return {"status": "saved", "name": safe_name}


@app.delete("/api/problems/{contest_id}/{problem_id}/custom-tests/{name}")
def delete_custom_test(
    contest_id: str,
    problem_id: str,
    name: str,
    session_id: Optional[str] = Depends(get_session_id),
):
    """Deletes a persistent custom testcase from the user's isolated directory."""
    custom_dir, _ = _get_custom_tests_dir(contest_id, problem_id, session_id)
    safe_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", name)

    deleted = False
    for ext in [".in", ".ans", ".out", ".desc"]:
        target = custom_dir / f"{safe_name}{ext}"
        if target.exists() and target.is_file():
            try:
                target.unlink()
                deleted = True
            except OSError:
                pass

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Custom testcase '{name}' not found"
        )
    return {"status": "deleted", "name": safe_name}


# =====================================================================
# Editable Sample Test Cases Endpoints (Sample Suite Only; Secret Locked)
# =====================================================================

MAX_EDITABLE_SAMPLE_BYTES = 65536


def _find_canonical_sample_dir(problem_dir: Path) -> Optional[Path]:
    for sub in (problem_dir / "data" / "sample", problem_dir / "tests" / "sample"):
        if sub.exists() and sub.is_dir():
            return sub
    return None


def _safe_read_sample_file(path: Optional[Path]) -> tuple[str, bool]:
    if not path or not path.exists() or not path.is_file():
        return "", False
    try:
        size = path.stat().st_size
    except OSError:
        return "", False
    if size > MAX_EDITABLE_SAMPLE_BYTES:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(MAX_EDITABLE_SAMPLE_BYTES), True
    return path.read_text(encoding="utf-8", errors="replace"), False


def _iter_canonical_samples(problem_dir: Path) -> list[tuple[str, Path, Optional[Path], Optional[Path]]]:
    sample_dir = _find_canonical_sample_dir(problem_dir)
    if not sample_dir:
        return []

    in_files = [
        f for f in sample_dir.glob("*.in")
        if f.is_file() and not is_ignored_path(f)
    ]
    in_files.sort(key=lambda f: natural_sort_key(f.stem))

    entries: list[tuple[str, Path, Optional[Path], Optional[Path]]] = []
    for in_file in in_files:
        stem = in_file.stem
        ans_file: Optional[Path] = sample_dir / f"{stem}.ans"
        if not ans_file.exists():
            alt_out = sample_dir / f"{stem}.out"
            ans_file = alt_out if alt_out.exists() else None
        desc_file = sample_dir / f"{stem}.desc"
        entries.append((
            stem,
            in_file,
            ans_file,
            desc_file if desc_file.exists() and not is_ignored_path(desc_file) else None,
        ))
    return entries


def _resolve_canonical_sample_entry(
    problem_dir: Path,
    sample_name: str,
) -> tuple[str, Path, Optional[Path], Optional[Path]]:
    raw = (sample_name or "").strip()
    if (
        not raw
        or ".." in raw
        or "/" in raw
        or "\\" in raw
        or raw.lower().startswith("secret")
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only sample test cases can be edited; secret or path-qualified test names are not allowed.",
        )

    for stem, in_file, ans_file, desc_file in _iter_canonical_samples(problem_dir):
        if stem == raw:
            return stem, in_file, ans_file, desc_file

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Sample test case '{raw}' not found. Only existing sample test cases can be edited.",
    )


def _build_sample_item(
    stem: str,
    canon_in: Path,
    canon_ans: Optional[Path],
    desc_file: Optional[Path],
    overrides_dir: Path,
) -> SampleTestCaseItem:
    ov_in = overrides_dir / f"{stem}.in"
    ov_ans = overrides_dir / f"{stem}.ans"
    has_ov_in = ov_in.exists() and ov_in.is_file()
    has_ov_ans = ov_ans.exists() and ov_ans.is_file()

    in_text, in_trunc = _safe_read_sample_file(ov_in if has_ov_in else canon_in)
    ans_text, ans_trunc = _safe_read_sample_file(ov_ans if has_ov_ans else canon_ans)

    desc_text = ""
    if desc_file:
        try:
            desc_text = desc_file.read_text(encoding="utf-8", errors="replace").strip()
        except Exception:
            desc_text = ""

    return SampleTestCaseItem(
        name=stem,
        test_name=f"sample/{stem}",
        input_text=in_text,
        expected_text=ans_text,
        description=desc_text,
        is_edited=(has_ov_in or has_ov_ans),
        is_truncated=(in_trunc or ans_trunc),
    )


@app.get("/api/problems/{contest_id}/{problem_id}/sample-tests", response_model=list[SampleTestCaseItem])
def list_sample_tests(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str] = Depends(get_session_id),
):
    """Lists canonical sample test cases merged with any active session edits (never secret tests)."""
    _, prob = get_contest_and_problem(contest_id, problem_id)
    problem_dir = _get_shared_problem_dir(contest_id, prob)
    overrides_dir = _get_sample_overrides_dir(contest_id, prob.problem_id, session_id)

    return [
        _build_sample_item(stem, in_file, ans_file, desc_file, overrides_dir)
        for stem, in_file, ans_file, desc_file in _iter_canonical_samples(problem_dir)
    ]


@app.put("/api/problems/{contest_id}/{problem_id}/sample-tests/{sample_name}", response_model=SampleTestCaseItem)
def update_sample_test(
    contest_id: str,
    problem_id: str,
    sample_name: str,
    payload: SampleTestCaseUpdate,
    session_id: Optional[str] = Depends(get_session_id),
):
    """Saves session-isolated edits for an existing sample test case only."""
    _, prob = get_contest_and_problem(contest_id, problem_id)
    problem_dir = _get_shared_problem_dir(contest_id, prob)
    stem, canon_in, canon_ans, desc_file = _resolve_canonical_sample_entry(problem_dir, sample_name)

    _, in_trunc = _safe_read_sample_file(canon_in)
    _, ans_trunc = _safe_read_sample_file(canon_ans)
    if in_trunc or ans_trunc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Sample test case '{stem}' exceeds {MAX_EDITABLE_SAMPLE_BYTES} bytes and cannot be edited in the UI.",
        )

    in_text = payload.input_text or ""
    exp_text = payload.expected_text or ""
    if (
        len(in_text.encode("utf-8", errors="replace")) > MAX_EDITABLE_SAMPLE_BYTES
        or len(exp_text.encode("utf-8", errors="replace")) > MAX_EDITABLE_SAMPLE_BYTES
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Edited sample content exceeds the {MAX_EDITABLE_SAMPLE_BYTES}-byte limit.",
        )

    overrides_dir = _get_sample_overrides_dir(contest_id, prob.problem_id, session_id)
    ov_in = overrides_dir / f"{stem}.in"
    ov_ans = overrides_dir / f"{stem}.ans"

    with open(ov_in, "w", encoding="utf-8", errors="replace", newline="\n") as f:
        f.write(in_text)
    with open(ov_ans, "w", encoding="utf-8", errors="replace", newline="\n") as f:
        f.write(exp_text)

    return _build_sample_item(stem, canon_in, canon_ans, desc_file, overrides_dir)


@app.delete("/api/problems/{contest_id}/{problem_id}/sample-tests/{sample_name}", response_model=SampleTestCaseItem)
def reset_sample_test(
    contest_id: str,
    problem_id: str,
    sample_name: str,
    session_id: Optional[str] = Depends(get_session_id),
):
    """Resets a single edited sample test case back to the original contest file."""
    _, prob = get_contest_and_problem(contest_id, problem_id)
    problem_dir = _get_shared_problem_dir(contest_id, prob)
    stem, canon_in, canon_ans, desc_file = _resolve_canonical_sample_entry(problem_dir, sample_name)
    overrides_dir = _get_sample_overrides_dir(contest_id, prob.problem_id, session_id)

    for ext in (".in", ".ans"):
        target = overrides_dir / f"{stem}{ext}"
        if target.exists() and target.is_file():
            target.unlink(missing_ok=True)

    return _build_sample_item(stem, canon_in, canon_ans, desc_file, overrides_dir)


@app.delete("/api/problems/{contest_id}/{problem_id}/sample-tests", response_model=list[SampleTestCaseItem])
def reset_all_sample_tests(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str] = Depends(get_session_id),
):
    """Resets all edited sample test cases for this problem back to original contest files."""
    _, prob = get_contest_and_problem(contest_id, problem_id)
    problem_dir = _get_shared_problem_dir(contest_id, prob)
    overrides_dir = _get_sample_overrides_dir(contest_id, prob.problem_id, session_id)

    for f in overrides_dir.iterdir():
        if f.is_file():
            f.unlink(missing_ok=True)

    return [
        _build_sample_item(stem, in_file, ans_file, desc_file, overrides_dir)
        for stem, in_file, ans_file, desc_file in _iter_canonical_samples(problem_dir)
    ]


# =====================================================================
# Differential Stress Testing
# =====================================================================

def _generate_stress_input(
    prob_dir: Path,
    workspace_dir: Path,
    iteration: int,
    custom_dir: Optional[Path] = None,
) -> str:
    """Generates valid random stdin for differential fuzzing via gen.py or sample-derived fuzzing."""
    # 1. Custom generator in workspace or problem folder
    for gen_candidate in [workspace_dir / "gen.py", prob_dir / "gen.py"]:
        if gen_candidate.exists() and gen_candidate.is_file():
            try:
                res = subprocess.run(
                    [sys.executable, str(gen_candidate), str(iteration)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=2,
                )
                if res.returncode == 0 and res.stdout.strip():
                    return res.stdout
            except Exception:
                pass

    # 2. Derive structure from existing sample / secret .in files
    candidate_ins = []
    candidate_dirs = [prob_dir / sub for sub in ("data/sample", "tests/sample", "data/secret")]
    candidate_dirs.append(custom_dir if custom_dir is not None else (prob_dir / "custom_tests"))
    for d in candidate_dirs:
        if d.exists() and d.is_dir():
            for f in sorted(d.glob("*.in")):
                # Filter out macOS resource forks and huge files (> 30KB)
                if f.is_file() and not f.name.startswith("._") and f.stat().st_size <= 30000:
                    candidate_ins.append(f)

    if candidate_ins:
        chosen = candidate_ins[iteration % len(candidate_ins)]
        try:
            content = chosen.read_text(encoding="utf-8", errors="replace").strip()
            # Every 4th iteration, use the exact validated testcase directly
            if iteration % 4 == 0:
                return content + "\n"

            lines = [ln.strip() for ln in content.splitlines() if ln.strip()]

            # Pattern A: Single line of text or single number
            if len(lines) == 1:
                parts = lines[0].split()
                if len(parts) == 1:
                    if parts[0].isdigit():
                        v = int(parts[0])
                        return f"{random.randint(max(1, v // 2), max(2, v * 2 + 5))}\n"
                    elif parts[0].isalpha():
                        chars = list(set(parts[0].lower()))
                        new_len = random.randint(max(1, len(parts[0]) - 3), len(parts[0]) + 3)
                        return "".join(random.choices(chars, k=new_len)) + "\n"
                elif all(p.isdigit() or (p.startswith("-") and p[1:].isdigit()) for p in parts):
                    fuzzed = [str(random.randint(max(1, int(p) // 2), int(p) * 2 + 5)) for p in parts]
                    return " ".join(fuzzed) + "\n"

            # Pattern B1: Line 1 is N, Line 2 is N space-separated tokens
            if len(lines) == 2 and lines[0].isdigit():
                toks = lines[1].split()
                orig_n = int(lines[0])
                if len(toks) == orig_n:
                    new_n = random.randint(max(2, orig_n // 2), max(3, min(25, orig_n * 2)))
                    if all(t.isdigit() or (t.startswith("-") and t[1:].isdigit()) for t in toks):
                        int_vals = [int(t) for t in toks]
                        min_v, max_v = min(int_vals), max(int_vals)
                        new_toks = [str(random.randint(min_v, max(min_v + 1, max_v))) for _ in range(new_n)]
                    else:
                        new_toks = random.choices(toks, k=new_n)
                    return f"{new_n}\n" + " ".join(new_toks) + "\n"

            # Pattern B2: Line 1 is "N K" (or "N"), Line 2 is a single string of length N (e.g. Medical Certificates)
            hdr_parts = lines[0].split()
            if len(lines) == 2 and hdr_parts and hdr_parts[0].isdigit() and " " not in lines[1]:
                orig_n = int(hdr_parts[0])
                if len(lines[1]) == orig_n:
                    alphabet = sorted(set(lines[1])) or ["A", "P"]
                    new_n = random.randint(max(2, orig_n // 2), max(4, min(30, orig_n * 2)))
                    new_str = "".join(random.choices(alphabet, k=new_n))
                    if len(hdr_parts) == 2 and hdr_parts[1].isdigit():
                        new_k = random.randint(0, min(new_n, max(1, int(hdr_parts[1]) * 2)))
                        return f"{new_n} {new_k}\n{new_str}\n"
                    return f"{new_n}\n{new_str}\n"

            # Pattern B3: Line 1 is "N M", Line 2 has N items, Line 3 has M items (e.g. Exam Halls)
            if len(lines) == 3 and len(hdr_parts) == 2 and hdr_parts[0].isdigit() and hdr_parts[1].isdigit():
                n0, m0 = int(hdr_parts[0]), int(hdr_parts[1])
                t1, t2 = lines[1].split(), lines[2].split()
                if len(t1) == n0 and len(t2) == m0:
                    def _fuzz_arr(arr: list[str], new_len: int) -> list[str]:
                        if all(x.isdigit() or (x.startswith("-") and x[1:].isdigit()) for x in arr):
                            iv = [int(x) for x in arr]
                            lo, hi = min(iv), max(iv)
                            return [str(random.randint(lo, max(lo + 1, hi))) for _ in range(new_len)]
                        return random.choices(arr, k=new_len)

                    new_n = random.randint(1, max(3, min(15, n0 * 2)))
                    new_m = random.randint(1, max(3, min(15, m0 * 2)))
                    return f"{new_n} {new_m}\n" + " ".join(_fuzz_arr(t1, new_n)) + "\n" + " ".join(_fuzz_arr(t2, new_m)) + "\n"

            # Pattern B4: Line 1 is N followed by N grid strings of length N (e.g. Damaged Board Queens)
            if len(lines) >= 3 and lines[0].isdigit():
                n0 = int(lines[0])
                if len(lines) - 1 == n0 and all(" " not in row and len(row) == n0 for row in lines[1:]):
                    grid_chars = list(set("".join(lines[1:]))) or [".", "#"]
                    new_n = random.randint(4, min(9, max(4, n0 + 2)))
                    rows = ["".join(random.choices(grid_chars, k=new_n)) for _ in range(new_n)]
                    return f"{new_n}\n" + "\n".join(rows) + "\n"

            # Pattern C: Two strings on separate lines (e.g. anagram check, subsequence)
            if len(lines) == 2 and all(not ln.isdigit() for ln in lines):
                chars = list(string.ascii_lowercase)
                s1_len = random.randint(4, 12)
                s1 = "".join(random.choices(chars[:6], k=s1_len))
                if random.random() < 0.5:
                    s2_chars = list(s1)
                    random.shuffle(s2_chars)
                    s2 = "".join(s2_chars)
                else:
                    s2 = "".join(random.choices(chars[:6], k=random.randint(4, 12)))
                return f"{s1}\n{s2}\n"

            # Pattern D: Structure-preserving perturbation (keeps header line 0 fixed so counts/dims remain valid)
            data_ints = [
                int(tok)
                for line in lines[1:]
                for tok in line.split()
                if tok.isdigit() or (tok.startswith("-") and tok[1:].isdigit())
            ]
            hdr_n = int(hdr_parts[0]) if hdr_parts and hdr_parts[0].isdigit() else None
            is_vertex_indexed = bool(
                hdr_n is not None and data_ints and min(data_ints) >= 1 and max(data_ints) <= hdr_n and len(lines) > 2
            )

            fuzzed_lines = [lines[0]]
            for line in lines[1:]:
                parts = line.split()
                fuzzed_parts = []
                for p in parts:
                    if p.isdigit() or (p.startswith("-") and p[1:].isdigit()):
                        val = int(p)
                        if is_vertex_indexed:
                            fuzzed_parts.append(str(random.randint(1, max(1, hdr_n))))
                        else:
                            lo = min(data_ints) if data_ints else val
                            hi = max(data_ints) if data_ints else val + 5
                            if val >= 1:
                                lo = max(1, lo)
                            fuzzed_parts.append(str(random.randint(lo, max(lo + 1, hi))))
                    elif p.isalpha():
                        chars = list(set(p.lower())) or list("abcde")
                        fuzzed_parts.append("".join(random.choices(chars, k=len(p))))
                    else:
                        fuzzed_parts.append(p)
                fuzzed_lines.append(" ".join(fuzzed_parts))
            return "\n".join(fuzzed_lines) + "\n"
        except Exception:
            pass

    # 3. Standard fallback: N integers
    n = random.randint(3, 10)
    nums = [str(random.randint(1, 50)) for _ in range(n)]
    return f"{n}\n" + " ".join(nums) + "\n"


def _compare_stress_outputs(actual_out: str, expected_out: str) -> tuple[bool, str]:
    """CRLF & trailing whitespace insensitive line comparison."""
    act_lines = [ln.rstrip("\r\n \t") for ln in actual_out.splitlines()]
    exp_lines = [ln.rstrip("\r\n \t") for ln in expected_out.splitlines()]

    while act_lines and act_lines[-1] == "":
        act_lines.pop()
    while exp_lines and exp_lines[-1] == "":
        exp_lines.pop()

    if act_lines == exp_lines:
        return True, "Outputs match exactly"

    max_len = max(len(act_lines), len(exp_lines))
    for i in range(max_len):
        act_line = act_lines[i] if i < len(act_lines) else "<EOF>"
        exp_line = exp_lines[i] if i < len(exp_lines) else "<EOF>"
        if act_line != exp_line:
            return False, f"Mismatch at line {i + 1}: expected '{exp_line[:60]}', got '{act_line[:60]}'"

    return False, "Outputs differ"


@app.get("/api/problems/{contest_id}/{problem_id}/generator", response_model=GeneratorConfigResponse)
def get_problem_generator(
    contest_id: str,
    problem_id: str,
    lang: Optional[str] = Query(default=None),
    session_id: Optional[str] = Depends(get_session_id),
) -> GeneratorConfigResponse:
    """Returns isolated user custom stress-test generator settings and source code."""
    _, prob = get_contest_and_problem(contest_id, problem_id)
    stress_dir = _get_stress_dir(contest_id, prob.problem_id, session_id, prob=prob)
    meta = _load_generator_meta(stress_dir)
    lang_key = _resolve_supported_lang(lang) if lang is not None else meta["lang"]
    src_path = stress_dir / _GENERATOR_LANG_FILENAMES.get(lang_key, "gen.py")
    code = src_path.read_text(encoding="utf-8", errors="replace") if (src_path.exists() and src_path.is_file()) else ""
    return GeneratorConfigResponse(
        lang=lang_key,
        code=code,
        enabled=bool(meta["enabled"]) and (lang_key == meta["lang"]),
    )


@app.put("/api/problems/{contest_id}/{problem_id}/generator", response_model=GeneratorConfigResponse)
def update_problem_generator(
    contest_id: str,
    problem_id: str,
    payload: GeneratorUpdateRequest,
    session_id: Optional[str] = Depends(get_session_id),
) -> GeneratorConfigResponse:
    """Persists a user-authored stress-test generator inside the user's isolated directory."""
    _enforce_text_byte_limit(payload.code, MAX_CODE_BYTES, "Generator code")
    _, prob = get_contest_and_problem(contest_id, problem_id)
    stress_dir = _get_stress_dir(contest_id, prob.problem_id, session_id, prob=prob)
    lang_key = _resolve_supported_lang(payload.lang)
    if payload.enabled and not (payload.code or "").strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot enable an empty generator script.",
        )
    src_path = stress_dir / _GENERATOR_LANG_FILENAMES[lang_key]
    src_path.write_text(payload.code or "", encoding="utf-8", errors="replace")
    _save_generator_meta(stress_dir, enabled=bool(payload.enabled), lang=lang_key)
    audit_security_event(
        "stress_generator_updated",
        severity="info",
        detail=f"Updated stress generator ({lang_key}, enabled={bool(payload.enabled)}).",
        extra={"contest_id": contest_id, "problem_id": prob.problem_id},
    )
    return GeneratorConfigResponse(lang=lang_key, code=payload.code or "", enabled=bool(payload.enabled))


@app.post("/api/problems/{contest_id}/{problem_id}/stress-test", response_model=StressTestResult)
async def run_stress_test(
    contest_id: str,
    problem_id: str,
    payload: StressTestRequest,
    session_id: Optional[str] = Depends(get_session_id),
):
    """Bounded concurrency wrapper around _run_stress_test_unlocked."""
    async with _get_judge_semaphore():
        return await _run_stress_test_unlocked(contest_id, problem_id, payload, session_id)


async def _run_stress_test_unlocked(
    contest_id: str,
    problem_id: str,
    payload: StressTestRequest,
    session_id: Optional[str] = None,
):
    """
    Executes automated randomized differential testing with full-file comparison,
    optional seeded custom generator (gen.py/gen.cpp/Gen.java), custom checkers,
    and direct interactive interactor support.
    """
    _, prob = get_contest_and_problem(contest_id, problem_id)
    sid = session_id if isinstance(session_id, str) else None
    prob_dir, workspace_dir, build_dir, custom_dir = get_problem_dirs(
        contest_id, prob.problem_id, sid, prob=prob
    )
    checker_dir = _get_checker_dir(contest_id, prob.problem_id, sid, prob=prob)
    stress_dir = _get_stress_dir(contest_id, prob.problem_id, sid, prob=prob)
    cfg = load_config()

    # 0. Resolve comparison settings (honors auto/custom/interactive/float/tokens/exact)
    eff_compare_mode, eff_abs_tol, eff_rel_tol, eff_case_sensitive, checker_meta = _resolve_compare_settings(
        prob,
        payload.compare_mode,
        payload.float_tolerance,
        checker_dir,
    )
    require_ref = eff_compare_mode not in ("custom", "interactive")

    raw_user_lang = (payload.lang or "python").lower().strip()
    if raw_user_lang not in LANG_FILENAMES:
        return StressTestResult(
            status="error",
            compare_mode=eff_compare_mode,
            message=f"Unsupported language '{payload.lang}'. Supported: Python, Java, C++.",
        )
    user_lang = _resolve_supported_lang(raw_user_lang)
    user_filename = LANG_FILENAMES[user_lang]
    user_source = workspace_dir / user_filename

    if not user_source.exists():
        return StressTestResult(
            status="error",
            compare_mode=eff_compare_mode,
            message=f"User solution not found at {user_source.name}. Please write or save your solution first.",
        )

    base_seed = payload.seed if payload.seed is not None else random.randint(1, 2_000_000_000)
    stress_work = build_dir / f"stress_{uuid.uuid4().hex[:10]}"
    stress_work.mkdir(parents=True, exist_ok=True)
    generator_used = "builtin"

    try:
        # 1. Compile User Solution
        user_compile = await asyncio.to_thread(
            compile_source,
            user_source,
            user_lang,
            build_dir,
            prob.memory_limit_mb,
            cfg,
        )
        if not user_compile.success:
            return StressTestResult(
                status="error",
                seed=base_seed,
                compare_mode=eff_compare_mode,
                message=f"Compilation error in user solution:\n{user_compile.error}",
            )

        # 2. Compile Custom Checker / Interactive Interactor if active
        checker_cmd: Optional[list[str]] = None
        checker_convention = checker_meta.get("convention", "standard")
        checker_build_dir: Optional[Path] = None
        if eff_compare_mode in ("custom", "interactive"):
            is_int = eff_compare_mode == "interactive"
            chk_lang = checker_meta.get("lang", "python")
            chk_mode = "interactive" if is_int else "checker"
            chk_src = checker_dir / _get_checker_filename(chk_lang, chk_mode)
            if not chk_src.exists() or not chk_src.is_file() or not chk_src.read_text(encoding="utf-8", errors="replace").strip():
                label = "interactor" if is_int else "custom checker"
                return StressTestResult(
                    status="error",
                    seed=base_seed,
                    compare_mode=eff_compare_mode,
                    message=f"{eff_compare_mode.title()} mode selected, but no {label} script is saved.",
                )
            checker_build_dir = stress_work / "checker_build"
            chk_compile = await asyncio.to_thread(
                compile_source,
                chk_src,
                chk_lang,
                checker_build_dir,
                512,
                cfg,
            )
            if not chk_compile.success:
                return StressTestResult(
                    status="error",
                    seed=base_seed,
                    compare_mode=eff_compare_mode,
                    message=f"{'Interactor' if is_int else 'Custom checker'} compilation error:\n{chk_compile.error}",
                )
            checker_cmd = chk_compile.run_cmd

        # 3. Compile Optional Saved Custom Generator
        gen_cmd: Optional[list[str]] = None
        gen_build_dir: Optional[Path] = None
        if payload.use_generator:
            gen_meta = _load_generator_meta(stress_dir)
            if gen_meta.get("enabled"):
                gen_lang = gen_meta.get("lang", "python")
                gen_src = stress_dir / _GENERATOR_LANG_FILENAMES.get(gen_lang, "gen.py")
                if gen_src.exists() and gen_src.is_file() and gen_src.read_text(encoding="utf-8", errors="replace").strip():
                    gen_build_dir = stress_work / "gen_build"
                    gen_compile = await asyncio.to_thread(
                        compile_source,
                        gen_src,
                        gen_lang,
                        gen_build_dir,
                        256,
                        cfg,
                    )
                    if not gen_compile.success:
                        return StressTestResult(
                            status="error",
                            seed=base_seed,
                            compare_mode=eff_compare_mode,
                            generator_used=f"custom ({gen_lang})",
                            message=f"Generator compilation error:\n{gen_compile.error}",
                        )
                    gen_cmd = gen_compile.run_cmd
                    generator_used = f"custom ({gen_lang})"

        # 4. Locate & Compile Reference Solution (optional for custom checker / interactive)
        ref_compile = None
        ref_path: Optional[Path] = None
        ref_build_dir = stress_work / "ref_build"
        if eff_compare_mode != "interactive" and (require_ref or bool(payload.brute_ref)):
            sub_dir = prob_dir / "submissions"
            ref_candidates: list[Path] = []
            if payload.brute_ref:
                clean_ref = payload.brute_ref.replace("\\", "/").strip().lstrip("/")
                stripped_sub = clean_ref[12:] if clean_ref.startswith("submissions/") else clean_ref
                if prob.is_practice:
                    try:
                        ref_candidates.append(_resolve_reference_source(prob_dir, prob, clean_ref))
                    except HTTPException:
                        pass
                if not ref_candidates:
                    ws_root = workspace_dir.resolve()
                    prob_root = prob_dir.resolve()
                    sub_root = sub_dir.resolve()
                    for base_root, cand in [
                        (ws_root, workspace_dir / clean_ref),
                        (prob_root, prob_dir / clean_ref),
                        (sub_root, sub_dir / clean_ref),
                        (sub_root, sub_dir / stripped_sub),
                        (prob_root, prob_dir / stripped_sub),
                    ]:
                        try:
                            resolved_cand = cand.resolve()
                            if (
                                resolved_cand.is_relative_to(base_root)
                                and resolved_cand.exists()
                                and resolved_cand.is_file()
                                and not resolved_cand.is_symlink()
                            ):
                                ref_candidates.append(resolved_cand)
                                break
                        except OSError:
                            continue
                    if not ref_candidates and (".." in clean_ref or ":" in clean_ref):
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Illegal path traversal attempt in brute_ref.",
                        )

            if not ref_candidates and require_ref:
                for w_cand in [
                    workspace_dir / "brute.py",
                    workspace_dir / "brute.cpp",
                    workspace_dir / "Brute.java",
                    workspace_dir / "solution_brute.py",
                    workspace_dir / "ref.py",
                ]:
                    if w_cand.exists() and w_cand.is_file():
                        ref_candidates.append(w_cand)

                if prob.is_practice:
                    for orig_str in prob.source_file_map.values():
                        op = Path(orig_str)
                        if op.exists() and op.is_file():
                            ref_candidates.append(op)

                sub_files: list[tuple[bool, int, int, Path]] = []
                for ref_root in (sub_dir, prob_dir / "solutions"):
                    if ref_root.exists():
                        for f in ref_root.rglob("*"):
                            if f.is_file() and not f.name.startswith("._") and f.suffix.lower() in EXTENSION_TO_LANG:
                                is_accepted = "accepted" in [p.lower() for p in f.parts]
                                f_lang = EXTENSION_TO_LANG.get(f.suffix.lower(), "")
                                lang_score = 3 if f_lang == user_lang else (2 if f_lang == "python" else (1 if f_lang == "java" else 0))
                                canonical_score = 1 if f.name.lower() in ("ref.py", "solution.py", "ref.java", "brute.py", "brute.java") else 0
                                sub_files.append((is_accepted, lang_score, canonical_score, f))

                sub_files.sort(key=lambda x: (1 if x[0] else 0, x[1], x[2]), reverse=True)
                for _, _, _, f in sub_files:
                    ref_candidates.append(f)

            if not ref_candidates and require_ref:
                return StressTestResult(
                    status="error",
                    seed=base_seed,
                    generator_used=generator_used,
                    compare_mode=eff_compare_mode,
                    message="No brute-force or reference submission found for differential testing on this problem.",
                )

            if ref_candidates:
                ref_build_dir.mkdir(parents=True, exist_ok=True)
                for cand_path in ref_candidates:
                    cand_lang = EXTENSION_TO_LANG.get(cand_path.suffix.lower(), "")
                    if not cand_lang:
                        continue
                    c_res = await asyncio.to_thread(
                        compile_source,
                        cand_path,
                        cand_lang,
                        ref_build_dir,
                        prob.memory_limit_mb,
                        cfg,
                    )
                    if c_res.success:
                        ref_compile = c_res
                        ref_path = cand_path
                        break
                if (not ref_compile or not ref_path) and require_ref:
                    return StressTestResult(
                        status="error",
                        seed=base_seed,
                        generator_used=generator_used,
                        compare_mode=eff_compare_mode,
                        message=f"Failed to compile reference solution from available candidates ({ref_candidates[0].name}).",
                    )

        # 5. Execute Iterations (full-file disk comparison; no 500-byte preview truncation!)
        iterations = max(1, min(payload.max_iterations, 300))
        valid_tested = 0
        max_attempts = iterations * 2
        stress_in_path = stress_work / "case.in"
        ref_out_path = stress_work / "ref.out"
        empty_ans_path = stress_work / "empty.ans"
        empty_ans_path.write_text("", encoding="utf-8")

        for it in range(1, max_attempts + 1):
            if valid_tested >= iterations:
                break

            case_seed = base_seed + it - 1
            if gen_cmd is not None and gen_build_dir is not None:
                ok_gen, test_input, gen_err = await asyncio.to_thread(
                    run_generator_with_seed,
                    gen_cmd,
                    case_seed,
                    gen_build_dir,
                    time_limit_sec=2.0,
                    memory_limit_mb=256,
                    max_output_bytes=_MAX_STRESS_INPUT_BYTES,
                )
                if not ok_gen:
                    return StressTestResult(
                        status="error",
                        iteration=valid_tested,
                        seed=case_seed,
                        generator_used=generator_used,
                        compare_mode=eff_compare_mode,
                        message=gen_err,
                    )
            else:
                test_input = _generate_stress_input(prob_dir, workspace_dir, it, custom_dir=custom_dir)

            stress_in_path.write_text(test_input, encoding="utf-8", errors="replace")

            # Run reference oracle to full disk file when available
            ans_path_for_test = empty_ans_path
            if ref_compile is not None and eff_compare_mode != "interactive":
                ref_verdict, _ = await asyncio.to_thread(
                    run_command_to_file,
                    ref_compile.run_cmd,
                    stress_in_path,
                    ref_out_path,
                    ref_build_dir,
                    time_limit_sec=prob.time_limit_sec,
                    memory_limit_mb=prob.memory_limit_mb,
                )
                if ref_verdict != Verdict.AC.value:
                    continue
                ans_path_for_test = ref_out_path

            valid_tested += 1
            tc = TestCaseInfo(
                name=f"stress/{valid_tested}",
                suite="custom",
                in_path=str(stress_in_path.resolve()),
                ans_path=str(ans_path_for_test.resolve()),
                input_size_bytes=stress_in_path.stat().st_size,
            )

            if eff_compare_mode == "interactive" and checker_cmd is not None:
                res = await asyncio.to_thread(
                    run_interactive_test,
                    user_compile.run_cmd,
                    checker_cmd,
                    tc,
                    build_dir,
                    convention=checker_convention,
                    time_limit_sec=prob.time_limit_sec,
                    memory_limit_mb=prob.memory_limit_mb,
                    max_preview_bytes=cfg.max_preview_bytes,
                    interactor_build_dir=checker_build_dir,
                )
            else:
                res = await asyncio.to_thread(
                    run_single_test,
                    user_compile.run_cmd,
                    tc,
                    build_dir,
                    prob.time_limit_sec,
                    prob.memory_limit_mb,
                    cfg.max_preview_bytes,
                    compare_mode=eff_compare_mode,
                    abs_tol=eff_abs_tol,
                    rel_tol=eff_rel_tol,
                    case_sensitive=eff_case_sensitive,
                    checker_cmd=checker_cmd,
                    checker_convention=checker_convention,
                    checker_build_dir=checker_build_dir,
                )

            if res.verdict != Verdict.AC.value:
                return StressTestResult(
                    status="mismatch",
                    iteration=valid_tested,
                    input_text=test_input[:2000],
                    actual_output=res.actual_preview or res.stderr_preview,
                    expected_output=res.expected_preview if ref_compile is not None else "",
                    diff_message=res.diff_message,
                    message=f"{res.verdict} found on iteration #{valid_tested} (seed {case_seed})!",
                    seed=case_seed,
                    generator_used=generator_used,
                    compare_mode=eff_compare_mode,
                    interaction_transcript=res.interaction_transcript,
                )

        if valid_tested == 0:
            ref_label = ref_path.name if ref_path else "reference"
            return StressTestResult(
                status="error",
                iteration=0,
                seed=base_seed,
                generator_used=generator_used,
                compare_mode=eff_compare_mode,
                message=f"Reference solution ({ref_label}) failed on generated inputs. Enable a custom generator above for this problem.",
            )

        target_desc = (
            "interactor"
            if eff_compare_mode == "interactive"
            else (f"{ref_path.name}" if ref_path else "custom checker")
        )
        return StressTestResult(
            status="passed",
            iteration=valid_tested,
            seed=base_seed,
            generator_used=generator_used,
            compare_mode=eff_compare_mode,
            message=f"Passed all {valid_tested} stress test iterations against {target_desc} (mode: {eff_compare_mode}, generator: {generator_used}, seed: {base_seed})!",
        )
    finally:
        shutil.rmtree(stress_work, ignore_errors=True)


# =====================================================================
# Static File Mount & Root Route
# =====================================================================

@app.get("/favicon.ico")
def get_favicon():
    """Serves inline SVG favicon so browsers never log a 404 on /favicon.ico."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        '<rect x="2" y="2" width="20" height="20" rx="6" fill="#1A1A1A" stroke="#FFA116" stroke-width="1.6"/>'
        '<path d="M9.5 8.5L6.5 12L9.5 15.5" stroke="#FFA116" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M14.5 8.5L17.5 12L14.5 15.5" stroke="#FAFAFA" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    )
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/visualizer")
def get_visualizer():
    """Serves AlgoLens interactive Recursion / DP / Graph DSA visualizer."""
    candidates = [
        BASE_DIR.parent / "algo_visualizer.html",
        STATIC_DIR / "algo_visualizer.html",
    ]
    for path in candidates:
        if path.exists() and path.is_file():
            return FileResponse(path, media_type="text/html")
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="algo_visualizer.html not found.",
    )


@app.get("/api/export/solved-zip")
def export_solved_solutions_zip(session_id: Optional[str] = Depends(get_session_id)):
    """Exports all saved AC solutions (and checked contest workspace code) as a ZIP archive."""
    sid = _sanitize_session_id(session_id, allow_registered_user=True)
    buf = io.BytesIO()
    exported_entries: list[str] = []
    written_paths: set[str] = set()

    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. Include all persisted AC code snapshots from accepted_code/
        search_roots = [USER_WORKSPACES_ROOT / sid] if sid else [WORKSPACES_ROOT]
        for root in search_roots:
            if not root.exists():
                continue
            for acc_dir in root.rglob("accepted_code"):
                if not acc_dir.is_dir() or acc_dir.is_symlink():
                    continue
                prob_dir = acc_dir.parent
                try:
                    rel_prob = prob_dir.relative_to(root).as_posix()
                except ValueError:
                    continue
                for lang_fname in LANG_FILENAMES.values():
                    src = acc_dir / lang_fname
                    if src.exists() and src.is_file() and not src.is_symlink():
                        arcname = f"{rel_prob}/{lang_fname}"
                        if arcname not in written_paths:
                            zf.write(src, arcname=arcname)
                            written_paths.add(arcname)
                            exported_entries.append(arcname)

        # 2. Include workspace files for checklist-checked problems if no accepted_code snapshot existed yet
        raw_cl = auth_manager.load_checklist(session_id)
        contests_map = raw_cl.get("contests") if isinstance(raw_cl, dict) else {}
        if isinstance(contests_map, dict):
            for cid, cobj in contests_map.items():
                if not isinstance(cid, str) or ".." in cid or not re.fullmatch(r"[a-zA-Z0-9_\-\.]+", cid):
                    continue
                probs_map = cobj.get("problems") if isinstance(cobj, dict) else {}
                if not isinstance(probs_map, dict):
                    continue
                for pid, pobj in probs_map.items():
                    if not isinstance(pid, str) or ".." in pid or not re.fullmatch(r"[a-zA-Z0-9_\-\.]+", pid):
                        continue
                    if not isinstance(pobj, dict) or not pobj.get("checked"):
                        continue
                    try:
                        _, ws_dir, _, _ = get_problem_dirs(cid, pid, session_id)
                    except Exception:
                        continue
                    for lang_fname in set(LANG_FILENAMES.values()):
                        src = ws_dir / lang_fname
                        arcname = f"{cid}/{pid}/{lang_fname}"
                        if src.exists() and src.is_file() and not src.is_symlink() and src.stat().st_size > 0 and arcname not in written_paths:
                            zf.write(src, arcname=arcname)
                            written_paths.add(arcname)
                            exported_entries.append(arcname)

        manifest = "Local CP Judge — Exported Solved Solutions\n" + "=" * 48 + "\n"
        manifest += "\n".join(sorted(exported_entries)) if exported_entries else "No accepted/checked solutions found yet."
        zf.writestr("MANIFEST.txt", manifest)

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="local-cp-judge-solved.zip"'},
    )


@app.get("/")
def get_index(request: Request):
    """Serves index.html or welcome placeholder while ensuring a signed CSRF cookie is set."""
    index_html = STATIC_DIR / "index.html"
    if index_html.exists() and index_html.is_file():
        resp = FileResponse(index_html, media_type="text/html")
        _ensure_csrf_cookie(request, resp)
        return resp

    resp = HTMLResponse(
        content="""<!DOCTYPE html>
<html>
<head><title>Local CP Judge</title></head>
<body style="background:#1e1e1e;color:#eee;font-family:sans-serif;padding:2rem;">
  <h2>Local CP Judge Backend Running</h2>
  <p>Visit <a href="/docs" style="color:#58a6ff;">/docs</a> for interactive Swagger API documentation.</p>
</body>
</html>"""
    )
    _ensure_csrf_cookie(request, resp)
    return resp


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
