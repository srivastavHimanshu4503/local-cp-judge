"""System health, readiness, and toolchain status router."""
from __future__ import annotations

import os
from typing import Any, Callable

from fastapi import APIRouter, Query, Response, status
from fastapi.responses import JSONResponse

from app import __version__
from app.models import AppConfig, SystemStatus


def build_system_router(
    *,
    load_config_fn: Callable[[], AppConfig],
    get_cached_toolchains_fn: Callable[..., dict[str, dict[str, Any]]],
    check_db_ready_fn: Callable[[], bool],
    get_workspaces_root_fn: Callable[[], Any],
    get_linked_practice_count_fn: Callable[[], int],
) -> APIRouter:
    """
    Constructs the system router using callables so runtime state remains dynamically
    resolvable (preserving test monkeypatching of main-module globals).
    """
    router = APIRouter(tags=["system"])

    @router.get("/healthz")
    def healthz() -> dict[str, str]:
        """Lightweight liveness probe with zero subprocess spawns."""
        return {"status": "ok", "version": __version__}

    @router.get("/readyz")
    def readyz() -> Response:
        """Readiness probe checking SQLite auth DB, workspace root readability, and cached toolchain state."""
        db_ok = check_db_ready_fn()
        ws_root = get_workspaces_root_fn()
        ws_ok = ws_root.exists() and ws_root.is_dir()
        cfg = load_config_fn()
        toolchains = get_cached_toolchains_fn(cfg, force_refresh=False)
        py_ok = bool(toolchains.get("python", {}).get("available"))
        ready = db_ok and ws_ok and py_ok
        payload = {
            "status": "ready" if ready else "degraded",
            "version": __version__,
            "checks": {
                "auth_db": db_ok,
                "workspaces_root": ws_ok,
                "python_toolchain": py_ok,
            },
            "max_concurrent_runs": cfg.max_concurrent_runs,
            "offline_mode": cfg.offline_mode,
        }
        return JSONResponse(payload, status_code=status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE)

    @router.get("/api/system/status", response_model=SystemStatus)
    def get_system_status(refresh: bool = Query(default=False)) -> SystemStatus:
        """Returns installed compiler toolchain versions (30s TTL cached), active workspace root, and OS name."""
        cfg = load_config_fn()
        toolchains = get_cached_toolchains_fn(cfg, force_refresh=refresh)
        return SystemStatus(
            compilers=toolchains,
            workspace_root=str(get_workspaces_root_fn().resolve()),
            os_name=os.name,
            linked_practice_count=get_linked_practice_count_fn(),
        )

    return router
