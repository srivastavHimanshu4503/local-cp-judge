from __future__ import annotations

import asyncio
import concurrent.futures
import io
import json
import os
import random
import re
import secrets
import shutil
import string
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import AsyncGenerator, Optional

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.auth import AUTH_COOKIE_NAME, LocalAuthManager
from app.models import (
    AppConfig,
    AuthLoginRequest,
    AuthSignupRequest,
    AuthStatusResponse,
    AuthUserInfo,
    CfVerdictSyncResponse,
    ChecklistPayload,
    CodeResponse,
    CodeUpdateRequest,
    CompileResult,
    ContestMeta,
    CustomRunRequest,
    CustomRunResult,
    CustomTestCaseCreate,
    CustomTestCaseItem,
    FetchStatementResult,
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
    StressTestRequest,
    StressTestResult,
    SubmissionRecord,
    SystemStatus,
    UserStatePayload,
    Verdict,
)
from app.parser import (
    MOCK_QUIZ_CONTEST_ID,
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
    run_custom_input,
    run_single_test,
)

BASE_DIR = Path(__file__).resolve().parent.parent
WORKSPACES_ROOT = BASE_DIR / "workspaces"
USER_WORKSPACES_ROOT = BASE_DIR / "user_workspaces"
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

WORKSPACES_ROOT.mkdir(parents=True, exist_ok=True)
USER_WORKSPACES_ROOT.mkdir(parents=True, exist_ok=True)
TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

practice_registry = PracticeRegistry(BASE_DIR)
auth_manager = LocalAuthManager(USER_WORKSPACES_ROOT)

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

app = FastAPI(
    title="Local CP Judge",
    description="Standalone Local CP Web Judge & Workspace Manager for DOMjudge/ICPC archives",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _sanitize_session_id(raw: Optional[str]) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    return cleaned if SESSION_ID_RE.match(cleaned) else None


def get_session_id(
    request: Request,
    session_id: Optional[str] = Query(default=None),
) -> Optional[str]:
    """
    Resolves effective workspace scope:
    authenticated account user_id takes priority over guest session parameters.
    """
    auth_token = request.cookies.get(AUTH_COOKIE_NAME)
    user = auth_manager.verify_token(auth_token)
    if user:
        return str(user["user_id"])
    return (
        _sanitize_session_id(session_id)
        or _sanitize_session_id(request.headers.get("X-Session-Id"))
        or _sanitize_session_id(request.cookies.get(SESSION_COOKIE_NAME))
    )


def _is_local_request(request: Request) -> bool:
    """Checks whether the HTTP request originated directly from localhost (not via tunnel/proxy)."""
    if "cf-connecting-ip" in request.headers or "x-forwarded-for" in request.headers:
        return False
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost")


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
    Original linked folders (e.g. E:\\CP Practice) are NEVER written to.
    """
    if prob is None and is_practice_contest_id(contest_id):
        _, prob = get_contest_and_problem(contest_id, problem_id)

    if prob and prob.is_practice:
        shared_dir = practice_registry.get_cache_problem_dir(contest_id, problem_id)
        shared_dir.mkdir(parents=True, exist_ok=True)
        sid = _sanitize_session_id(session_id) or "default"
        user_prob_dir = USER_WORKSPACES_ROOT / sid / contest_id / problem_id
        workspace_dir = user_prob_dir / "workspace"
        custom_dir = user_prob_dir / "custom_tests"
        _seed_user_workspace(shared_dir, workspace_dir, prob=prob)
    else:
        shared_dir = WORKSPACES_ROOT / contest_id / problem_id
        sid = _sanitize_session_id(session_id)
        if sid:
            user_prob_dir = USER_WORKSPACES_ROOT / sid / contest_id / problem_id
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
    if prob.is_practice:
        return practice_registry.get_cache_problem_dir(contest_id, prob.problem_id)
    return WORKSPACES_ROOT / contest_id / prob.problem_id


def _get_sample_overrides_dir(
    contest_id: str,
    problem_id: str,
    session_id: Optional[str] = None,
) -> Path:
    """
    Returns per-session directory for edited sample testcases without ever touching
    canonical problem data/sample or data/secret files.
    """
    sid = _sanitize_session_id(session_id)
    if is_practice_contest_id(contest_id):
        sample_dir = USER_WORKSPACES_ROOT / (sid or "default") / contest_id / problem_id / "sample_overrides"
    elif sid:
        sample_dir = USER_WORKSPACES_ROOT / sid / contest_id / problem_id / "sample_overrides"
    else:
        sample_dir = WORKSPACES_ROOT / contest_id / problem_id / "workspace" / "sample_overrides"
    sample_dir.mkdir(parents=True, exist_ok=True)
    return sample_dir


@app.middleware("http")
async def session_cookie_middleware(request: Request, call_next):
    sid = (
        _sanitize_session_id(request.query_params.get("session_id"))
        or _sanitize_session_id(request.headers.get("X-Session-Id"))
        or _sanitize_session_id(request.cookies.get(SESSION_COOKIE_NAME))
    )
    response = await call_next(request)
    if request.headers.get("access-control-request-private-network") == "true":
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    if sid and request.cookies.get(SESSION_COOKIE_NAME) != sid:
        response.set_cookie(key=SESSION_COOKIE_NAME, value=sid, samesite="lax", httponly=False)
    return response


def get_contest_and_problem(contest_id: str, problem_id: str) -> tuple[ContestMeta, ProblemMeta]:
    """Resolves contest or practice sheet metadata, or raises 404 HTTPException."""
    if is_practice_contest_id(contest_id):
        contest = practice_registry.get_sheet(contest_id)
        if not contest:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Practice sheet '{contest_id}' not found."
            )
    else:
        try:
            contest = load_contest(contest_id, WORKSPACES_ROOT)
        except FileNotFoundError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Contest '{contest_id}' not found in workspaces."
            )

    for p in contest.problems:
        if p.problem_id == problem_id:
            return contest, p

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Problem '{problem_id}' not found in contest '{contest_id}'."
    )


# =====================================================================
# REST Endpoints
# =====================================================================

@app.get("/api/session")
def get_or_create_session(response: Response, session_id: Optional[str] = Depends(get_session_id)):
    """Returns active user session ID or provisions a fresh isolated session."""
    sid = _sanitize_session_id(session_id) or f"u_{secrets.token_hex(12)}"
    response.set_cookie(key=SESSION_COOKIE_NAME, value=sid, samesite="lax", httponly=False)
    return {"session_id": sid}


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
def auth_me(request: Request, session_id: Optional[str] = Depends(get_session_id)) -> AuthStatusResponse:
    """Returns active authenticated user profile & persisted state, or guest state."""
    user = auth_manager.verify_token(request.cookies.get(AUTH_COOKIE_NAME))
    return _build_auth_status(user, session_id)


@app.post("/api/auth/signup", response_model=AuthStatusResponse)
def auth_signup(payload: AuthSignupRequest, response: Response, request: Request) -> AuthStatusResponse:
    """Creates a local user account, migrates optional guest progress, and issues signed cookie."""
    try:
        user = auth_manager.signup_user(payload.username, payload.password, payload.display_name)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except FileExistsError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    guest_sid = (
        _sanitize_session_id(payload.migrate_guest_session_id)
        or _sanitize_session_id(request.headers.get("X-Session-Id"))
        or _sanitize_session_id(request.cookies.get(SESSION_COOKIE_NAME))
    )
    migrated = auth_manager.migrate_guest_workspace(guest_sid, user["user_id"])
    if isinstance(payload.initial_state, dict) and payload.initial_state:
        auth_manager.save_user_state(user["user_id"], payload.initial_state)

    token = auth_manager.create_token(user["user_id"], user["username"])
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=30 * 24 * 3600,
        samesite="lax",
        httponly=True,
        path="/",
    )
    return _build_auth_status(user, user["user_id"], migrated=migrated)


@app.post("/api/auth/login", response_model=AuthStatusResponse)
def auth_login(payload: AuthLoginRequest, response: Response) -> AuthStatusResponse:
    """Authenticates a local user account and issues a signed session cookie."""
    user = auth_manager.authenticate_user(payload.username, payload.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    token = auth_manager.create_token(user["user_id"], user["username"])
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=30 * 24 * 3600,
        samesite="lax",
        httponly=True,
        path="/",
    )
    return _build_auth_status(user, user["user_id"])


@app.post("/api/auth/logout")
def auth_logout(response: Response):
    """Logs out the authenticated user and clears the signed auth cookie."""
    response.delete_cookie(key=AUTH_COOKIE_NAME, path="/")
    return {"status": "logged_out"}


@app.get("/api/user/state", response_model=UserStatePayload)
def get_user_state(session_id: Optional[str] = Depends(get_session_id)) -> UserStatePayload:
    """Loads persisted theme, drag-drop layout, timers, statuses & preferences for current user/session."""
    sid = _sanitize_session_id(session_id)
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
    sid = _sanitize_session_id(session_id)
    if not sid:
        return payload
    raw_update = payload.model_dump(exclude_none=True)
    saved = auth_manager.save_user_state(sid, raw_update)
    return UserStatePayload.model_validate(saved)


def _get_checklist_file(session_id: Optional[str]) -> Path:
    sid = _sanitize_session_id(session_id)
    if sid:
        base = USER_WORKSPACES_ROOT / sid
        base.mkdir(parents=True, exist_ok=True)
        return base / "checklist.json"
    return WORKSPACES_ROOT / ".checklist.json"


@app.get("/api/checklist", response_model=ChecklistPayload)
def get_contest_checklist(session_id: Optional[str] = Depends(get_session_id)) -> ChecklistPayload:
    """Loads persisted contest completion checklist for the active session."""
    path = _get_checklist_file(session_id)
    if not path.exists() or not path.is_file():
        return ChecklistPayload(contests={}, updated_at=None)
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if isinstance(raw, dict):
            return ChecklistPayload.model_validate(raw)
    except Exception:
        pass
    return ChecklistPayload(contests={}, updated_at=None)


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
    """Persists contest completion checklist state to disk for the active session."""
    path = _get_checklist_file(session_id)
    path.write_text(payload.model_dump_json(indent=2), encoding="utf-8")
    return payload


@app.get("/api/system/status", response_model=SystemStatus)
def get_system_status() -> SystemStatus:
    """Returns installed compiler toolchain versions, active workspace root, and OS name."""
    cfg = load_config()
    toolchains = check_toolchains(cfg)
    return SystemStatus(
        compilers=toolchains,
        workspace_root=str(WORKSPACES_ROOT.resolve()),
        os_name=os.name,
    )


@app.post("/api/contests/upload", response_model=ContestMeta)
async def upload_contest(file: UploadFile = File(...)) -> ContestMeta:
    """
    Accepts .zip contest archive, extracts with macOS filtering, scaffolds workspaces,
    and returns contest metadata.
    """
    if not file.filename.endswith(".zip"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file must be a .zip archive."
        )

    temp_dir = Path(tempfile.mkdtemp(prefix="local_cp_upload_"))
    temp_zip = temp_dir / file.filename

    try:
        with open(temp_zip, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                f.write(chunk)

        contest_meta = await asyncio.to_thread(
            extract_and_parse_contest,
            temp_zip,
            WORKSPACES_ROOT,
            TEMPLATES_DIR,
        )
        return contest_meta
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to extract and parse contest archive: {e}"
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
        sid = _sanitize_session_id(session_id)
        if sid:
            user_mock_dir = USER_WORKSPACES_ROOT / sid / MOCK_QUIZ_CONTEST_ID
            if user_mock_dir.exists():
                shutil.rmtree(user_mock_dir, ignore_errors=True)
        return contest_meta
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate mock quiz: {e}",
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
async def add_linked_practice_folder(payload: LinkPracticeFolderRequest) -> LinkedPracticeFolderItem:
    """Links an existing local CP practice folder (e.g. E:\\CP Practice) as read-only source."""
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
async def remove_linked_practice_folder(path: str = Query(...)):
    """Unlinks a local CP practice folder without deleting any original files on disk."""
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


@app.post("/api/practice/import-statement", response_model=FetchStatementResult)
@app.post("/api/practice/import-from-url", response_model=FetchStatementResult)
async def import_practice_statement(payload: ImportStatementRequest) -> FetchStatementResult:
    """
    Imports HTML/text question statement & sample tests from browser bookmarklet or UI paste.
    Matches explicitly by (contest_id, problem_id) or automatically by external URL.
    """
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
            if in_list: out.append("</ul>"); in_list = False
            out.append(f"<h1>{html_lib.escape(s[2:].strip())}</h1>")
        elif s.startswith("## "):
            if in_list: out.append("</ul>"); in_list = False
            out.append(f"<h2>{html_lib.escape(s[3:].strip())}</h2>")
        elif s.startswith("### "):
            if in_list: out.append("</ul>"); in_list = False
            out.append(f"<h3>{html_lib.escape(s[4:].strip())}</h3>")
        elif s.startswith(("- ", "* ")):
            if not in_list:
                out.append("<ul>")
                in_list = True
            item = re.sub(r"`([^`]+)`", lambda m: f"<code>{html_lib.escape(m.group(1))}</code>", html_lib.escape(s[2:].strip()))
            out.append(f"<li>{item}</li>")
        else:
            if in_list: out.append("</ul>"); in_list = False
            para = re.sub(r"`([^`]+)`", lambda m: f"<code>{html_lib.escape(m.group(1))}</code>", html_lib.escape(s))
            para = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", para)
            out.append(f"<p>{para}</p>")
    if in_list:
        out.append("</ul>")
    if in_code:
        out.append("</code></pre>")
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{html_lib.escape(title)}</title></head><body><main>{''.join(out)}</main></body></html>"


def _inject_obsidian_css(raw_html: str, prob: Optional[ProblemMeta] = None) -> str:
    """Appends Obsidian Dark Markdown CSS last in document order and optional mock source banner."""
    import html as html_lib

    html_out = raw_html
    if prob and prob.source_contest_title and "obsidian-origin-banner" not in html_out:
        origin_text = f"{prob.source_contest_title} &bull; Problem {html_lib.escape(prob.short_name)}"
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

    if "obsidian-markdown-v2" in html_out:
        return html_out
    if "</body>" in html_out:
        return html_out.replace("</body>", OBSIDIAN_STATEMENT_CSS + "\n</body>", 1)
    if "</html>" in html_out:
        return html_out.replace("</html>", OBSIDIAN_STATEMENT_CSS + "\n</html>", 1)
    return html_out + "\n" + OBSIDIAN_STATEMENT_CSS


@app.get("/api/problems/{contest_id}/{problem_id}/statement")
async def get_problem_statement(
    contest_id: str,
    problem_id: str,
    format: str = Query(default="auto"),
    embed: int = Query(default=0),
):
    """Serves unified dark Markdown/HTML statement by default, or PDF when format='pdf'."""
    contest, prob = get_contest_and_problem(contest_id, problem_id)
    problem_dir = _get_shared_problem_dir(contest_id, prob)
    req_fmt = (format or "auto").lower().strip()
    banner_prob = None if embed else prob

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

    # 1. Prefer HTML statements and wrap/override uniformly in Obsidian Dark Markdown v2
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
            if prob.is_practice:
                action_bar = practice_registry.render_practice_action_banner(contest, prob)
                if re.search(r"<body[^>]*>", raw_html, re.IGNORECASE):
                    raw_html = re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + action_bar, raw_html, count=1, flags=re.IGNORECASE)
                else:
                    raw_html = action_bar + raw_html
            styled_html = _inject_obsidian_css(raw_html, prob=banner_prob)
            return HTMLResponse(content=styled_html)

    # 2. Markdown fallback if only .md exists
    for candidate in [problem_dir / "problem.md", problem_dir / "statement.md", problem_dir / "statement" / "problem.md"]:
        if candidate.exists() and candidate.is_file():
            md_html = _render_plain_markdown_to_html(candidate.read_text(encoding="utf-8", errors="replace"), title=prob.name)
            return HTMLResponse(content=_inject_obsidian_css(md_html, prob=banner_prob))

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
                        return HTMLResponse(content=_inject_obsidian_css(md_html, prob=banner_prob))
                except Exception:
                    pass
            return FileResponse(
                path=candidate,
                media_type="application/pdf",
                headers={"Content-Disposition": "inline; filename=problem.pdf"},
            )

    if prob.is_practice:
        sample_tests = get_problem_test_cases(problem_dir, suite="sample")
        overview_html = practice_registry.render_practice_overview_html(contest, prob, sample_tests)
        return HTMLResponse(content=overview_html)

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

    if not str(target_file).startswith(str(submissions_root)):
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
    if not _is_local_request(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Opening local VS Code or File Explorer is only available when accessing from localhost."
        )

    _, prob = get_contest_and_problem(contest_id, problem_id)
    _, workspace_dir, _, _ = get_problem_dirs(contest_id, prob.problem_id, session_id, prob=prob)

    lang_key = _resolve_supported_lang(payload.lang or "python")
    filename = LANG_FILENAMES[lang_key]
    source_file = workspace_dir / filename

    target = payload.target.lower()
    if target == "vscode":
        code_cmd = shutil.which("code") or "code"
        try:
            subprocess.Popen(
                [code_cmd, str(workspace_dir.resolve()), str(source_file.resolve())],
                shell=(os.name == "nt"),
            )
            return {"success": True, "target": "vscode", "opened_path": str(source_file.resolve())}
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to launch VS Code: {e}"
            )
    elif target == "explorer":
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer", str(workspace_dir.resolve())])
            else:
                subprocess.Popen(["xdg-open", str(workspace_dir.resolve())])
            return {"success": True, "target": "explorer", "opened_path": str(workspace_dir.resolve())}
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to launch file explorer: {e}"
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

    # 3. Discover test cases (apply session sample overrides only when running sample suite)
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
    yield f"event: compile_success\ndata: {json.dumps({'total_tests': len(test_cases), 'compile_time_ms': compile_res.compile_time_ms})}\n\n"

    passed_count = 0
    max_time_ms = 0.0
    max_mem_mb = 0.0
    first_failing_verdict: Optional[str] = None
    recorded_results: list[dict] = []

    # 4. Stream test case execution (Parallel or Fail-Fast)
    if not fail_fast and len(test_cases) > 4:
        # High-performance parallel worker pool across CPU cores
        workers = min(os.cpu_count() or 4, 8)
        loop = asyncio.get_running_loop()
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            tasks = [
                loop.run_in_executor(
                    pool,
                    run_single_test,
                    compile_res.run_cmd,
                    tc,
                    build_dir,
                    prob.time_limit_sec,
                    prob.memory_limit_mb,
                    cfg.max_preview_bytes,
                )
                for tc in test_cases
            ]
            for idx, task in enumerate(asyncio.as_completed(tasks)):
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

            res = await asyncio.to_thread(
                run_single_test,
                compile_res.run_cmd,
                tc,
                build_dir,
                prob.time_limit_sec,
                prob.memory_limit_mb,
                cfg.max_preview_bytes,
            )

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
    return StreamingResponse(
        stream_judge_execution(
            contest_id=payload.contest_id,
            problem_id=payload.problem_id,
            lang=payload.lang,
            suite=payload.suite,
            ref_submission=payload.ref_submission,
            fail_fast=payload.fail_fast,
            session_id=session_id,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/judge/run-stream")
async def run_judge_stream_get(
    contest_id: str = Query(...),
    problem_id: str = Query(...),
    lang: str = Query(default="python"),
    suite: str = Query(default="sample"),
    ref_submission: Optional[str] = Query(default=None),
    fail_fast: bool = Query(default=False),
    session_id: Optional[str] = Depends(get_session_id),
):
    """GET endpoint for real-time Server-Sent Events test case judging stream."""
    return StreamingResponse(
        stream_judge_execution(
            contest_id=contest_id,
            problem_id=problem_id,
            lang=lang,
            suite=suite,
            ref_submission=ref_submission,
            fail_fast=fail_fast,
            session_id=session_id,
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
    custom_dir, _ = _get_custom_tests_dir(contest_id, problem_id, session_id)

    raw_name = payload.name.strip() if payload.name else ""
    safe_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", raw_name)
    if not safe_name:
        existing_count = len(list(custom_dir.glob("*.in")))
        safe_name = f"custom-{existing_count + 1}"

    in_file = custom_dir / f"{safe_name}.in"
    ans_file = custom_dir / f"{safe_name}.ans"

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

            lines = [l.strip() for l in content.splitlines() if l.strip()]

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
            if len(lines) == 2 and all(not l.isdigit() for l in lines):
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
    act_lines = [l.rstrip("\r\n \t") for l in actual_out.splitlines()]
    exp_lines = [l.rstrip("\r\n \t") for l in expected_out.splitlines()]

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


@app.post("/api/problems/{contest_id}/{problem_id}/stress-test", response_model=StressTestResult)
async def run_stress_test(
    contest_id: str,
    problem_id: str,
    payload: StressTestRequest,
    session_id: Optional[str] = Depends(get_session_id),
):
    """
    Executes automated randomized differential testing comparing user solution
    against a reference brute-force solution until discrepancy or max iterations.
    """
    _, prob = get_contest_and_problem(contest_id, problem_id)
    sid = session_id if isinstance(session_id, str) else None
    prob_dir, workspace_dir, build_dir, custom_dir = get_problem_dirs(
        contest_id, prob.problem_id, sid, prob=prob
    )
    cfg = load_config()

    raw_user_lang = (payload.lang or "python").lower().strip()
    if raw_user_lang not in LANG_FILENAMES:
        return StressTestResult(
            status="error",
            message=f"Unsupported language '{payload.lang}'. Supported: Python, Java, C++.",
        )
    user_lang = _resolve_supported_lang(raw_user_lang)
    user_filename = LANG_FILENAMES[user_lang]
    user_source = workspace_dir / user_filename

    if not user_source.exists():
        return StressTestResult(
            status="error",
            message=f"User solution not found at {user_source.name}. Please write or save your solution first.",
        )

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
            message=f"Compilation error in user solution:\n{user_compile.error}",
        )

    # 2. Locate Reference Solution candidates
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
            for cand in [
                workspace_dir / clean_ref,
                prob_dir / clean_ref,
                sub_dir / clean_ref,
                sub_dir / stripped_sub,
                prob_dir / stripped_sub,
            ]:
                if cand.exists() and cand.is_file():
                    ref_candidates.append(cand)
                    break

    if not ref_candidates:
        # Check workspace first for custom brute force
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

        # Collect all viable reference files under submissions/ (or solutions/ fallback)
        sub_files: list[tuple[bool, int, int, Path]] = []
        for ref_root in (sub_dir, prob_dir / "solutions"):
            if ref_root.exists():
                for f in ref_root.rglob("*"):
                    if f.is_file() and not f.name.startswith("._") and f.suffix.lower() in EXTENSION_TO_LANG:
                        is_accepted = "accepted" in [p.lower() for p in f.parts]
                        f_ext = f.suffix.lower()
                        f_lang = EXTENSION_TO_LANG.get(f_ext, "")
                        # Prioritize matching user language, then Python, then Java
                        lang_score = 0
                        if f_lang == user_lang:
                            lang_score = 3
                        elif f_lang == "python":
                            lang_score = 2
                        elif f_lang == "java":
                            lang_score = 1
                        # Prefer canonical ref.py / solution.py first
                        canonical_score = 1 if f.name.lower() in ("ref.py", "solution.py", "ref.java", "brute.py", "brute.java") else 0
                        sub_files.append((is_accepted, lang_score, canonical_score, f))

        # Sort: accepted first, then highest lang score, then canonical filename
        sub_files.sort(key=lambda x: (1 if x[0] else 0, x[1], x[2]), reverse=True)
        for _, _, _, f in sub_files:
            ref_candidates.append(f)

    if not ref_candidates:
        return StressTestResult(
            status="error",
            message="No brute-force or reference submission found for differential testing on this problem.",
        )

    # 3. Compile Reference Solution (try candidates until one compiles successfully)
    ref_compile = None
    ref_path = None
    ref_build_dir = build_dir / "ref_build"
    ref_build_dir.mkdir(parents=True, exist_ok=True)

    for cand_path in ref_candidates:
        cand_ext = cand_path.suffix.lower()
        cand_lang = EXTENSION_TO_LANG.get(cand_ext, "")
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

    if not ref_compile or not ref_path:
        return StressTestResult(
            status="error",
            message=f"Failed to compile reference solution from available candidates ({ref_candidates[0].name}).",
        )

    # 4. Run Iterations
    iterations = max(1, min(payload.max_iterations, 300))
    valid_tested = 0
    max_attempts = iterations * 2

    for it in range(1, max_attempts + 1):
        if valid_tested >= iterations:
            break

        test_input = _generate_stress_input(prob_dir, workspace_dir, it, custom_dir=custom_dir)

        # Run reference solution first (acts as the oracle)
        ref_res: CustomRunResult = await asyncio.to_thread(
            run_custom_input,
            ref_compile.run_cmd,
            test_input,
            ref_build_dir,
            prob.time_limit_sec,
            prob.memory_limit_mb,
            cfg.max_preview_bytes,
        )

        # If reference solution did not succeed (e.g. invalid input for problem), skip
        if ref_res.verdict != Verdict.AC.value:
            continue

        valid_tested += 1

        # Run user solution
        user_res: CustomRunResult = await asyncio.to_thread(
            run_custom_input,
            user_compile.run_cmd,
            test_input,
            build_dir,
            prob.time_limit_sec,
            prob.memory_limit_mb,
            cfg.max_preview_bytes,
        )

        # Check if user solution failed while reference succeeded
        if user_res.verdict != Verdict.AC.value:
            return StressTestResult(
                status="mismatch",
                iteration=valid_tested,
                input_text=test_input[:1000],
                actual_output=user_res.stdout_preview or user_res.stderr_preview,
                expected_output=ref_res.stdout_preview,
                diff_message=f"User solution encountered {user_res.verdict} on valid testcase #{valid_tested} (Reference gave AC)",
                message=f"Failed on testcase #{valid_tested} with {user_res.verdict}",
            )

        # Compare outputs
        is_match, diff_msg = _compare_stress_outputs(user_res.stdout_preview, ref_res.stdout_preview)
        if not is_match:
            return StressTestResult(
                status="mismatch",
                iteration=valid_tested,
                input_text=test_input[:1000],
                actual_output=user_res.stdout_preview,
                expected_output=ref_res.stdout_preview,
                diff_message=diff_msg,
                message=f"Discrepancy found on iteration #{valid_tested}!",
            )

    if valid_tested == 0:
        return StressTestResult(
            status="error",
            iteration=0,
            message=f"Reference solution ({ref_path.name}) failed on generated inputs. Add a custom workspace/gen.py generator for this problem.",
        )

    return StressTestResult(
        status="passed",
        iteration=valid_tested,
        message=f"Passed all {valid_tested} randomized stress test iterations against {ref_path.name} with zero discrepancies!",
    )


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
    sid = _sanitize_session_id(session_id)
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
                if not acc_dir.is_dir():
                    continue
                prob_dir = acc_dir.parent
                try:
                    rel_prob = prob_dir.relative_to(root).as_posix()
                except ValueError:
                    continue
                for lang_fname in LANG_FILENAMES.values():
                    src = acc_dir / lang_fname
                    if src.exists() and src.is_file():
                        arcname = f"{rel_prob}/{lang_fname}"
                        if arcname not in written_paths:
                            zf.write(src, arcname=arcname)
                            written_paths.add(arcname)
                            exported_entries.append(arcname)

        # 2. Include workspace files for checklist-checked problems if no accepted_code snapshot existed yet
        checklist_file = _get_checklist_file(session_id)
        if checklist_file.exists() and checklist_file.is_file():
            try:
                raw_cl = json.loads(checklist_file.read_text(encoding="utf-8", errors="replace"))
                contests_map = raw_cl.get("contests") if isinstance(raw_cl, dict) else {}
                if isinstance(contests_map, dict):
                    for cid, cobj in contests_map.items():
                        probs_map = cobj.get("problems") if isinstance(cobj, dict) else {}
                        if not isinstance(probs_map, dict):
                            continue
                        for pid, pobj in probs_map.items():
                            if not isinstance(pobj, dict) or not pobj.get("checked"):
                                continue
                            try:
                                _, ws_dir, _, _ = get_problem_dirs(cid, pid, session_id)
                            except Exception:
                                continue
                            for lang_fname in set(LANG_FILENAMES.values()):
                                src = ws_dir / lang_fname
                                arcname = f"{cid}/{pid}/{lang_fname}"
                                if src.exists() and src.is_file() and src.stat().st_size > 0 and arcname not in written_paths:
                                    zf.write(src, arcname=arcname)
                                    written_paths.add(arcname)
                                    exported_entries.append(arcname)
            except Exception:
                pass

        manifest = "Local CP Judge — Exported Solved Solutions\n" + "=" * 48 + "\n"
        manifest += "\n".join(sorted(exported_entries)) if exported_entries else "No accepted/checked solutions found yet."
        zf.writestr("MANIFEST.txt", manifest)

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="local-cp-judge-solved.zip"'},
    )


@app.get("/")
def get_index():
    """Serves index.html or welcome placeholder if frontend is not yet created."""
    index_html = STATIC_DIR / "index.html"
    if index_html.exists() and index_html.is_file():
        return FileResponse(index_html, media_type="text/html")

    return HTMLResponse(
        content="""<!DOCTYPE html>
<html>
<head><title>Local CP Judge</title></head>
<body style="background:#1e1e1e;color:#eee;font-family:sans-serif;padding:2rem;">
  <h2>Local CP Judge Backend Running</h2>
  <p>Visit <a href="/docs" style="color:#58a6ff;">/docs</a> for interactive Swagger API documentation.</p>
</body>
</html>"""
    )


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
