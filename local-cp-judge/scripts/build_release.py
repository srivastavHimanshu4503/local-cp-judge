"""Reproducible Portable Offline Release Packager for Local CP Judge."""
from __future__ import annotations

import argparse
import os
import tarfile
import zipfile
from pathlib import Path
from typing import Optional

APP_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = APP_DIR.parent

_EXCLUDED_DIRS = frozenset({
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".local_auth",
    "user_workspaces",
    "practice_cache",
    "build",
    "dist",
    ".git",
    ".build",
    ".cph",
    "accepted_code",
    "checker",
    "sample_overrides",
    "custom_tests",
    "tests",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "htmlcov",
    "__MACOSX",
})

_EXCLUDED_FILES = frozenset({
    "linked_practice_folders.json",
    "practice_settings.json",
    ".checklist.json",
    ".auth.db",
    ".auth.db-wal",
    ".auth.db-shm",
    ".auth_secret",
    "submissions_history.json",
    ".DS_Store",
    "Thumbs.db",
})

_EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".exe", ".class", ".out", ".tmp")

_TRACKED_ROOT_FILES = (
    "README.md",
    "agents.md",
    "architecture.md",
    "tasks.md",
    "run.bat",
    "run.sh",
    "bootstrap_contests.py",
    "populate_15oct_statements.py",
    ".gitignore",
)

_TRACKED_APP_FILES = (
    "config.json",
    "requirements.txt",
    "requirements.lock",
    "run.bat",
    "run.sh",
    "launch_desktop.py",
    "test_api.py",
    "test_security_owasp.py",
    "verify_contest.py",
    "verify_advanced_features.py",
)

_TRACKED_APP_SUBDIRS = (
    "app",
    "static",
    "templates",
    "contest_templates",
    "scripts",
    "workspaces",
)

_EXECUTABLE_ARCHIVE_PATHS = frozenset({
    "run.sh",
    "local-cp-judge/run.sh",
    "local-cp-judge/launch_desktop.py",
    "bootstrap_contests.py",
    "local-cp-judge/scripts/sync_vendor_assets.py",
    "local-cp-judge/scripts/build_release.py",
})


def collect_portable_files(repo_root: Path = REPO_ROOT) -> list[tuple[Path, str]]:
    """
    Collects all clean tracked runtime, offline vendor assets, templates, and contest archives
    strictly excluding user workspaces, auth databases, secrets, caches, and duplicate extractions.
    Returns sorted (source_path, archive_relative_posix) pairs.
    """
    root = repo_root.resolve()
    app_dir = root / "local-cp-judge"
    if not app_dir.is_dir():
        raise FileNotFoundError(f"Expected local-cp-judge directory under {root}")

    zip_stems: set[str] = set()
    contests_dir = root / "contests"
    items: dict[str, Path] = {}

    if contests_dir.is_dir():
        for zp in sorted(contests_dir.glob("*.zip")):
            if zp.is_file() and not zp.is_symlink():
                zip_stems.add(zp.stem)
                items[f"contests/{zp.name}"] = zp

    excluded_extracted_contests = zip_stems | {"mock-quiz"}

    def _is_clean(path: Path) -> bool:
        if path.is_symlink():
            return False
        for part in path.parts:
            if part in _EXCLUDED_DIRS or part.startswith("._"):
                return False
        if path.name in _EXCLUDED_FILES or path.name.startswith("._"):
            return False
        if path.suffix.lower() in _EXCLUDED_SUFFIXES:
            return False
        return True

    for fname in _TRACKED_ROOT_FILES:
        src = root / fname
        if src.is_file() and _is_clean(src):
            items[fname] = src

    for fname in _TRACKED_APP_FILES:
        src = app_dir / fname
        if src.is_file() and _is_clean(src):
            items[f"local-cp-judge/{fname}"] = src

    for subdir_name in _TRACKED_APP_SUBDIRS:
        base_sub = app_dir / subdir_name
        if not base_sub.is_dir():
            continue
        for f in sorted(base_sub.rglob("*")):
            if not f.is_file() or not _is_clean(f):
                continue
            rel = f.relative_to(root)
            if subdir_name == "workspaces":
                try:
                    ws_rel = f.relative_to(base_sub)
                    if ws_rel.parts and ws_rel.parts[0] in excluded_extracted_contests:
                        continue
                except ValueError:
                    continue
            arcname = rel.as_posix()
            items[arcname] = f

    return [(items[k], k) for k in sorted(items.keys())]


def build_release(
    *,
    output_dir: Optional[Path] = None,
    version: str = "portable",
    fmt: str = "zip",
    dry_run: bool = False,
) -> dict[str, object]:
    entries = collect_portable_files(REPO_ROOT)
    out_dir = (output_dir or (REPO_ROOT / "dist")).resolve()
    artifacts: list[str] = []

    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        root_prefix = f"local-cp-judge-{version}"

        if fmt in ("zip", "all"):
            zip_path = out_dir / f"local-cp-judge-{version}.zip"
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for src, rel_posix in entries:
                    zinfo = zipfile.ZipInfo.from_file(src, arcname=f"{root_prefix}/{rel_posix}")
                    is_precompressed = rel_posix.lower().endswith((".zip", ".woff2", ".png", ".jpg", ".gz"))
                    zinfo.compress_type = zipfile.ZIP_STORED if is_precompressed else zipfile.ZIP_DEFLATED
                    if rel_posix in _EXECUTABLE_ARCHIVE_PATHS or rel_posix.endswith(".sh"):
                        zinfo.external_attr = (0o100755 & 0xFFFF) << 16
                    else:
                        zinfo.external_attr = (0o100644 & 0xFFFF) << 16
                    zf.writestr(zinfo, src.read_bytes())
            artifacts.append(str(zip_path))

        if fmt in ("tar.gz", "all"):
            tar_path = out_dir / f"local-cp-judge-{version}.tar.gz"
            with tarfile.open(tar_path, "w:gz") as tf:
                for src, rel_posix in entries:
                    tinfo = tf.gettarinfo(src, arcname=f"{root_prefix}/{rel_posix}")
                    tinfo.mode = 0o755 if (rel_posix in _EXECUTABLE_ARCHIVE_PATHS or rel_posix.endswith(".sh")) else 0o644
                    with open(src, "rb") as fobj:
                        tf.addfile(tinfo, fobj)
            artifacts.append(str(tar_path))

    total_bytes = sum(src.stat().st_size for src, _ in entries)
    return {
        "files_count": len(entries),
        "raw_mb": round(total_bytes / (1024 * 1024), 2),
        "artifacts": artifacts,
        "sample_paths": [rel for _, rel in entries[:10]],
        "all_paths": [rel for _, rel in entries],
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build portable release archive for Local CP Judge.")
    parser.add_argument("--output-dir", type=Path, default=None, help="Output directory (default: repo root dist/).")
    parser.add_argument("--version", default="1.4.0", help="Release tag suffix.")
    parser.add_argument("--format", choices=("zip", "tar.gz", "all"), default="zip")
    parser.add_argument("--dry-run", action="store_true", help="Inspect file manifest without writing archives.")
    args = parser.parse_args(argv)

    summary = build_release(
        output_dir=args.output_dir,
        version=args.version,
        fmt=args.format,
        dry_run=args.dry_run,
    )
    print(
        f"PORTABLE_BUNDLE files={summary['files_count']} raw_mb={summary['raw_mb']} "
        f"artifacts={summary['artifacts']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
