"""TTL-based cleanup for temporary build scratch folders and abandoned anonymous guest sessions."""
from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

_logger = logging.getLogger("local_cp_judge.cleanup")

_SCRATCH_PREFIXES = ("stress_", "int_", "chk_")


def cleanup_stale_build_scratch(build_root: Path, *, max_age_sec: float = 24 * 3600) -> int:
    """
    Removes orphaned temporary scratch directories (stress_*, int_*, chk_*) under build_root
    whose mtime is older than max_age_sec. Returns count of directories removed.
    """
    if not build_root.exists() or not build_root.is_dir():
        return 0
    cutoff = time.time() - max(0.0, float(max_age_sec))
    removed = 0
    try:
        candidates = list(build_root.rglob("*"))
    except OSError:
        return 0

    for entry in candidates:
        if not entry.name.startswith(_SCRATCH_PREFIXES):
            continue
        if entry.is_symlink() or not entry.is_dir():
            continue
        try:
            if entry.stat().st_mtime > cutoff:
                continue
            shutil.rmtree(entry, ignore_errors=True)
            if not entry.exists():
                removed += 1
        except OSError:
            continue

    if removed:
        _logger.info("Cleaned up %d stale build scratch director(ies) under %s", removed, build_root)
    return removed


def cleanup_expired_guest_workspaces(
    user_workspaces_root: Path,
    *,
    max_age_days: int = 30,
) -> int:
    """
    Removes abandoned anonymous guest workspace directories (`u_*`) older than max_age_days.
    Strictly ignores registered user accounts (`usr_*`) and any non-`u_*` directory.
    """
    if max_age_days <= 0 or not user_workspaces_root.exists() or not user_workspaces_root.is_dir():
        return 0
    cutoff = time.time() - (max_age_days * 86400.0)
    root_resolved = user_workspaces_root.resolve()
    removed = 0
    try:
        entries = list(user_workspaces_root.iterdir())
    except OSError:
        return 0

    for entry in entries:
        name = entry.name
        if not name.startswith("u_") or name.startswith("usr_"):
            continue
        if entry.is_symlink() or not entry.is_dir():
            continue
        try:
            resolved = entry.resolve()
            if not resolved.is_relative_to(root_resolved):
                continue
            if resolved.stat().st_mtime > cutoff:
                continue
            shutil.rmtree(resolved, ignore_errors=True)
            if not resolved.exists():
                removed += 1
        except OSError:
            continue

    if removed:
        _logger.info("Cleaned up %d expired guest workspace(s) under %s", removed, user_workspaces_root)
    return removed
