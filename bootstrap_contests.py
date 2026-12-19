"""Extract and materialize all contest *.zip archives, statements, templates, and mock quiz."""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_ROOT = ROOT / "local-cp-judge"
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from app.parser import (  # noqa: E402
    MOCK_QUIZ_CONTEST_ID,
    extract_and_parse_contest,
    generate_mock_quiz,
    parse_contest_dir,
)
from populate_15oct_statements import populate_15oct_statements  # noqa: E402


def _collect_zip_archives() -> list[Path]:
    """Collects contest .zip archives from contests/ and repo root without duplicates."""
    seen: dict[str, Path] = {}
    for directory in (ROOT / "contests", ROOT):
        if not directory.exists():
            continue
        for zp in sorted(directory.glob("*.zip")):
            if zp.stem not in seen:
                seen[zp.stem] = zp
    return [seen[k] for k in sorted(seen)]


def _apply_contest_templates_overlay(
    workspaces_root: Path,
    templates_dir: Path,
    overlays_root: Path,
    freshly_extracted: set[str],
) -> set[str]:
    """
    Applies tracked problem-specific starter templates (local-cp-judge/contest_templates/)
    into extracted problem directories without overwriting user workspace edits.
    Returns set of contest IDs whose metadata/workspace was updated.
    """
    touched_contests: set[str] = set()
    if not overlays_root.exists():
        return touched_contests

    lang_files = {
        "python": "solution.py",
        "java": "Main.java",
        "cpp": "solution.cpp",
    }
    generic_map = {
        "solution.py": templates_dir / "python_template.py",
        "Main.java": templates_dir / "java_template.java",
        "solution.cpp": templates_dir / "cpp_template.cpp",
    }

    for contest_overlay in sorted(overlays_root.iterdir()):
        if not contest_overlay.is_dir():
            continue
        cname = contest_overlay.name
        target_contest_dir = workspaces_root / cname
        if not target_contest_dir.exists():
            continue

        contest_changed = False
        for prob_overlay in sorted(contest_overlay.iterdir()):
            target_prob_dir = target_contest_dir / prob_overlay.name
            if not prob_overlay.is_dir() or not target_prob_dir.is_dir():
                continue

            tpl_src_dir = prob_overlay / "template"
            if tpl_src_dir.is_dir():
                target_tpl_dir = target_prob_dir / "template"
                target_tpl_dir.mkdir(parents=True, exist_ok=True)
                target_ws_dir = target_prob_dir / "workspace"
                target_ws_dir.mkdir(parents=True, exist_ok=True)

                for src_file in sorted(tpl_src_dir.iterdir()):
                    if not src_file.is_file():
                        continue
                    dst_tpl = target_tpl_dir / src_file.name
                    if not dst_tpl.exists() or dst_tpl.read_bytes() != src_file.read_bytes():
                        shutil.copy2(src_file, dst_tpl)
                        contest_changed = True

                    # Seed workspace file if contest was freshly extracted or still holds generic global template
                    if src_file.name in lang_files.values():
                        ws_file = target_ws_dir / src_file.name
                        generic_tpl = generic_map.get(src_file.name)
                        is_generic = (
                            generic_tpl is not None
                            and generic_tpl.exists()
                            and ws_file.exists()
                            and ws_file.read_bytes() == generic_tpl.read_bytes()
                        )
                        if not ws_file.exists() or ws_file.stat().st_size == 0 or cname in freshly_extracted or is_generic:
                            shutil.copy2(src_file, ws_file)
                            contest_changed = True

            sub_src_dir = prob_overlay / "submissions"
            if sub_src_dir.is_dir():
                for src_file in sorted(sub_src_dir.rglob("*")):
                    if not src_file.is_file():
                        continue
                    rel = src_file.relative_to(sub_src_dir)
                    dst_sub = target_prob_dir / "submissions" / rel
                    dst_sub.parent.mkdir(parents=True, exist_ok=True)
                    if not dst_sub.exists() or dst_sub.read_bytes() != src_file.read_bytes():
                        shutil.copy2(src_file, dst_sub)
                        contest_changed = True

        if contest_changed:
            touched_contests.add(cname)

    return touched_contests


def bootstrap_all(workspaces_root: Path | None = None) -> None:
    """Extracts missing contest archives, applies starter templates & statements, and prepares mock-quiz."""
    ws_root = (workspaces_root or (APP_ROOT / "workspaces")).resolve()
    templates_dir = (APP_ROOT / "templates").resolve()
    overlays_root = (APP_ROOT / "contest_templates").resolve()
    ws_root.mkdir(parents=True, exist_ok=True)

    zips = _collect_zip_archives()
    if not zips:
        print("No contest .zip archives found in contests/ or repository root.")

    freshly_extracted: set[str] = set()
    for zp in zips:
        contest_dir = ws_root / zp.stem
        if (contest_dir / "contest_meta.json").exists():
            print(f"[OK] {zp.stem} ready.")
            continue
        print(f"[EXTRACT] {zp.name} -> {contest_dir} ...")
        meta = extract_and_parse_contest(zp, ws_root, templates_dir, run_generators=True)
        nested_dup = contest_dir / zp.stem
        if nested_dup.exists() and nested_dup.is_dir():
            shutil.rmtree(nested_dup, ignore_errors=True)
        freshly_extracted.add(zp.stem)
        print(f"  -> Extracted {meta.title} ({len(meta.problems)} problems)")

    updated_15oct = populate_15oct_statements(ws_root, templates_dir=templates_dir)
    if updated_15oct:
        print(f"[STATEMENTS] Populated {updated_15oct} statements for 15oct-contest.")

    # Apply problem-specific starter templates & submissions overlays, then refresh metadata
    touched = _apply_contest_templates_overlay(ws_root, templates_dir, overlays_root, freshly_extracted)
    for cname in sorted(touched):
        parse_contest_dir(ws_root / cname, templates_dir, contest_id=cname)
        print(f"[TEMPLATES] Applied starter templates/solutions for {cname}.")

    if not (ws_root / MOCK_QUIZ_CONTEST_ID / "contest_meta.json").exists():
        mock_meta = generate_mock_quiz(ws_root, templates_dir, contest_id=MOCK_QUIZ_CONTEST_ID, seed=42)
        print(f"[MOCK] Generated {mock_meta.title} ({len(mock_meta.problems)} problems).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Bootstrap DOMjudge contest archives into workspaces/.")
    parser.add_argument("--workspaces-dir", type=Path, default=None, help="Override target workspaces directory.")
    args = parser.parse_args()
    bootstrap_all(args.workspaces_dir)


if __name__ == "__main__":
    main()
