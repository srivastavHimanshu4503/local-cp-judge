from __future__ import annotations

import html as html_lib
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.models import (
    ContestMeta,
    FetchStatementResult,
    LinkedPracticeFolderItem,
    ProblemMeta,
    TestCaseInfo,
)
from app.parser import get_problem_test_cases, is_ignored_path, natural_sort_key

PRACTICE_PREFIX = "practice--"
CODE_EXT_TO_LANG = {
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".py": "python",
    ".java": "java",
}
SKIP_SCAN_DIRS = {
    ".cph",
    ".git",
    ".vscode",
    ".idea",
    ".build",
    "__pycache__",
    "node_modules",
    "workspace",
    "custom_tests",
    "sample_overrides",
    "__MACOSX",
}
CF_FILENAME_RE = re.compile(r"^([A-Za-z][0-9]?)_(\d{1,5})(?:[_ ]+(.+))?$")
NUM_PREFIX_RE = re.compile(r"^(\d+)[_ ]+(.+)$")
LETTER_PREFIX_RE = re.compile(r"^([A-Za-z][0-9]?)[_ ]+(.+)$")
PROB_HASH_SUFFIX_RE = re.compile(r"^\.(.+?)_[0-9a-fA-F]{16,64}\.prob$")

DEFAULT_PRACTICE_CANDIDATES = [
    r"E:\CP Practice",
]


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (raw or "").strip().lower()).strip("-")
    return slug or "sheet"


def _slugify_problem_id(stem: str) -> str:
    """Produces a URL-safe, Windows-safe problem_id preserving underscores/letters/digits."""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", (stem or "").strip()).strip("-")
    return slug or "problem"


def is_practice_contest_id(contest_id: str) -> bool:
    return bool(contest_id and contest_id.startswith(PRACTICE_PREFIX))


class PracticeRegistry:
    """
    Manages linked local CP practice root folders (e.g. E:\\CP Practice) in read-only
    / copy-on-edit mode. Never writes any files into linked user practice directories.
    Caches materialized .cph sample tests and optional CF metadata under practice_cache/.
    """

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.config_file = base_dir / "linked_practice_folders.json"
        self.cache_dir = base_dir / "practice_cache"
        self.cf_cache_file = self.cache_dir / "cf_problemset_cache.json"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._sheets_by_id: dict[str, ContestMeta] = {}
        self._folder_stats: dict[str, tuple[int, int]] = {}
        self._cf_cache: Optional[dict[str, dict[str, Any]]] = None
        self._initialized = False

    def _load_cf_cache(self) -> dict[str, dict[str, Any]]:
        if self._cf_cache is not None:
            return self._cf_cache
        if self.cf_cache_file.exists() and self.cf_cache_file.is_file():
            try:
                data = json.loads(self.cf_cache_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict):
                    self._cf_cache = data
                    return self._cf_cache
            except Exception:
                pass
        self._cf_cache = {}
        return self._cf_cache

    def _save_cf_cache(self, mapping: dict[str, dict[str, Any]]) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._cf_cache = mapping
        self.cf_cache_file.write_text(json.dumps(mapping), encoding="utf-8")

    def get_linked_paths(self) -> list[str]:
        if not self.config_file.exists():
            defaults = [str(Path(p).resolve()) for p in DEFAULT_PRACTICE_CANDIDATES if Path(p).exists() and Path(p).is_dir()]
            self._save_linked_paths(defaults)
            return defaults
        try:
            raw = json.loads(self.config_file.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, list):
                return [str(x) for x in raw if isinstance(x, str) and x.strip()]
            if isinstance(raw, dict) and isinstance(raw.get("folders"), list):
                return [str(x) for x in raw["folders"] if isinstance(x, str) and x.strip()]
        except Exception:
            pass
        return []

    def _save_linked_paths(self, paths: list[str]) -> None:
        unique: list[str] = []
        seen: set[str] = set()
        for raw in paths:
            norm = raw.strip()
            if not norm:
                continue
            key = norm.lower()
            if key not in seen:
                seen.add(key)
                unique.append(norm)
        self.config_file.write_text(json.dumps({"folders": unique}, indent=2), encoding="utf-8")

    def ensure_scanned(self) -> None:
        if not self._initialized:
            self.rescan_all()

    def link_folder(self, folder_path: str) -> LinkedPracticeFolderItem:
        p = Path((folder_path or "").strip())
        if not p.exists() or not p.is_dir():
            raise FileNotFoundError(f"Directory does not exist: {folder_path}")
        resolved = str(p.resolve())
        paths = self.get_linked_paths()
        if resolved.lower() not in {x.lower() for x in paths}:
            paths.append(resolved)
            self._save_linked_paths(paths)
        self.rescan_all()
        sheets_cnt, probs_cnt = self._folder_stats.get(resolved.lower(), (0, 0))
        return LinkedPracticeFolderItem(
            path=resolved,
            label=p.name or resolved,
            exists=True,
            sheet_count=sheets_cnt,
            problem_count=probs_cnt,
        )

    def unlink_folder(self, folder_path: str) -> bool:
        target = str(Path((folder_path or "").strip()).resolve()).lower() if (folder_path or "").strip() else ""
        raw_lower = (folder_path or "").strip().lower()
        paths = self.get_linked_paths()
        new_paths = [p for p in paths if p.lower() != target and p.lower() != raw_lower]
        changed = len(new_paths) != len(paths)
        if changed:
            self._save_linked_paths(new_paths)
            self.rescan_all()
        return changed

    def list_linked_folders(self) -> list[LinkedPracticeFolderItem]:
        self.ensure_scanned()
        items: list[LinkedPracticeFolderItem] = []
        for raw in self.get_linked_paths():
            p = Path(raw)
            exists = p.exists() and p.is_dir()
            resolved_key = (str(p.resolve()) if exists else raw).lower()
            sheets_cnt, probs_cnt = self._folder_stats.get(resolved_key, (0, 0))
            items.append(
                LinkedPracticeFolderItem(
                    path=str(p.resolve()) if exists else raw,
                    label=p.name or raw,
                    exists=exists,
                    sheet_count=sheets_cnt,
                    problem_count=probs_cnt,
                )
            )
        return items

    def _index_cph_prob_files(self, root_dir: Path) -> dict[str, dict[str, Any]]:
        """
        Builds a lookup map of all VS Code CPH .prob files beneath root_dir without modifying anything.
        Handles files moved between subfolders (e.g. CSES/.cph/ storing CSES/DP/coin_combinations_1.cpp).
        """
        by_src_path: dict[str, dict[str, Any]] = {}
        by_filename: dict[str, dict[str, Any]] = {}
        by_stem: dict[str, dict[str, Any]] = {}

        try:
            prob_files = list(root_dir.rglob("*.prob"))
        except Exception:
            prob_files = []

        for pf in prob_files:
            if not pf.is_file() or is_ignored_path(pf):
                continue
            try:
                data = json.loads(pf.read_text(encoding="utf-8", errors="replace"))
                if not isinstance(data, dict):
                    continue
            except Exception:
                continue

            entry = {
                "prob_path": pf,
                "name": str(data.get("name") or "").strip(),
                "url": str(data.get("url") or "").strip(),
                "tests": data.get("tests") if isinstance(data.get("tests"), list) else [],
                "time_limit_sec": max(0.5, float(data.get("timeLimit", 2000)) / 1000.0),
                "memory_limit_mb": max(64, int(data.get("memoryLimit", 1024))),
                "src_path": str(data.get("srcPath") or "").strip(),
            }

            if entry["src_path"]:
                by_src_path[entry["src_path"].replace("\\", "/").lower()] = entry
                fname = Path(entry["src_path"]).name
            else:
                m = PROB_HASH_SUFFIX_RE.match(pf.name)
                fname = m.group(1) if m else pf.stem

            if fname:
                by_filename.setdefault(fname.lower(), entry)
                by_stem.setdefault(Path(fname).stem.lower(), entry)

        return {
            "by_src_path": by_src_path,
            "by_filename": by_filename,
            "by_stem": by_stem,
        }

    def _lookup_prob_data(
        self,
        prob_index: dict[str, dict[str, Any]],
        source_files: list[Path],
        stem: str,
    ) -> Optional[dict[str, Any]]:
        for sf in source_files:
            norm_full = str(sf.resolve()).replace("\\", "/").lower()
            if norm_full in prob_index["by_src_path"]:
                return prob_index["by_src_path"][norm_full]
        for sf in source_files:
            if sf.name.lower() in prob_index["by_filename"]:
                return prob_index["by_filename"][sf.name.lower()]
        stem_lower = stem.lower()
        if stem_lower in prob_index["by_stem"]:
            return prob_index["by_stem"][stem_lower]
        # Tolerate minor singular/plural difference like coin_combination_1 vs coin_combinations_1
        for k, v in prob_index["by_stem"].items():
            if k.rstrip("s") == stem_lower.rstrip("s"):
                return v
        return None

    def _parse_problem_identity(
        self,
        stem: str,
        rel_parts: tuple[str, ...],
        prob_data: Optional[dict[str, Any]],
        cf_cache: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Extracts short_name, title, platform, external_url, CF rating & tags from filename & caches."""
        platform = "local"
        external_url: Optional[str] = None
        rating: Optional[int] = None
        tags: list[str] = []

        # Detect CSES folder hierarchy
        if any(part.lower() == "cses" for part in rel_parts):
            platform = "cses"
            external_url = "https://cses.fi/problemset/"

        if prob_data and prob_data.get("url", "").startswith(("http://", "https://")):
            external_url = prob_data["url"]
            if "codeforces.com" in external_url.lower():
                platform = "codeforces"
            elif "cses.fi" in external_url.lower():
                platform = "cses"

        cf_match = CF_FILENAME_RE.match(stem)
        if cf_match:
            cf_idx = cf_match.group(1).upper()
            cf_cid = cf_match.group(2)
            raw_title = (cf_match.group(3) or "").strip()
            cf_key = f"{cf_cid}{cf_idx}"
            platform = "codeforces"
            external_url = external_url or f"https://codeforces.com/problemset/problem/{cf_cid}/{cf_idx}"
            short_name = f"{cf_idx}·{cf_cid}"

            cf_info = cf_cache.get(cf_key)
            if cf_info:
                title = str(cf_info.get("name") or "")
                rating = cf_info.get("rating")
                tags = list(cf_info.get("tags") or [])
            elif raw_title:
                title = raw_title.replace("_", " ").strip()
                title = re.sub(r"\s+", " ", title)
            else:
                title = f"Codeforces {cf_cid}{cf_idx}"

            return {
                "short_name": short_name,
                "name": title,
                "platform": platform,
                "external_url": external_url,
                "rating": rating,
                "tags": tags,
            }

        num_match = NUM_PREFIX_RE.match(stem)
        if num_match:
            short_name = num_match.group(1)
            raw_title = num_match.group(2).replace("_", " ").strip()
            title = re.sub(r"\s+", " ", raw_title)
            return {
                "short_name": short_name,
                "name": title,
                "platform": platform,
                "external_url": external_url,
                "rating": rating,
                "tags": tags,
            }

        let_match = LETTER_PREFIX_RE.match(stem)
        if let_match:
            short_name = let_match.group(1).upper()
            raw_title = let_match.group(2).replace("_", " ").strip()
            title = re.sub(r"\s+", " ", raw_title)
            return {
                "short_name": short_name,
                "name": title,
                "platform": platform,
                "external_url": external_url,
                "rating": rating,
                "tags": tags,
            }

        cleaned = re.sub(r"\s+", " ", stem.replace("_", " ").replace("-", " ").strip()).title()
        return {
            "short_name": stem[:6],
            "name": cleaned or stem,
            "platform": platform,
            "external_url": external_url,
            "rating": rating,
            "tags": tags,
        }

    def _sync_sample_cache(
        self,
        cache_prob_dir: Path,
        prob_data: Optional[dict[str, Any]],
    ) -> int:
        """
        Writes .cph/*.prob sample tests to practice_cache/<sheet>/<problem>/data/sample/
        without writing anything inside the original E:\\CP Practice directory.
        Returns total sample count available in cache_prob_dir/data/sample/.
        """
        sample_dir = cache_prob_dir / "data" / "sample"
        if prob_data and prob_data.get("tests"):
            sample_dir.mkdir(parents=True, exist_ok=True)
            for idx, tc in enumerate(prob_data["tests"], start=1):
                if not isinstance(tc, dict):
                    continue
                in_text = str(tc.get("input", ""))
                out_text = str(tc.get("output", ""))
                in_file = sample_dir / f"{idx}.in"
                ans_file = sample_dir / f"{idx}.ans"
                if not in_file.exists() or in_file.read_text(encoding="utf-8", errors="replace") != in_text:
                    in_file.write_text(in_text, encoding="utf-8")
                if not ans_file.exists() or ans_file.read_text(encoding="utf-8", errors="replace") != out_text:
                    ans_file.write_text(out_text, encoding="utf-8")

        if sample_dir.exists() and sample_dir.is_dir():
            return len([f for f in sample_dir.glob("*.in") if f.is_file() and not is_ignored_path(f)])
        return 0

    def rescan_all(self) -> list[ContestMeta]:
        """Scans all linked local CP practice folders and builds ContestMeta sheets in memory + cache."""
        self._sheets_by_id = {}
        self._folder_stats = {}
        cf_cache = self._load_cf_cache()
        templates_dir = self.base_dir / "templates"

        for raw_root in self.get_linked_paths():
            root_dir = Path(raw_root)
            if not root_dir.exists() or not root_dir.is_dir():
                continue

            resolved_root = root_dir.resolve()
            root_slug = _slugify(resolved_root.name)
            prob_index = self._index_cph_prob_files(resolved_root)

            sheet_dirs: list[Path] = []
            for d in resolved_root.rglob("*"):
                if not d.is_dir():
                    continue
                if any(part in SKIP_SCAN_DIRS or part.startswith(".") for part in d.relative_to(resolved_root).parts):
                    continue
                has_code = any(
                    f.is_file() and not is_ignored_path(f) and f.suffix.lower() in CODE_EXT_TO_LANG
                    for f in d.iterdir()
                )
                if has_code:
                    sheet_dirs.append(d)

            sheet_dirs.sort(key=lambda d: natural_sort_key(str(d.relative_to(resolved_root))))

            root_sheets = 0
            root_problems = 0

            for sheet_dir in sheet_dirs:
                rel_parts = sheet_dir.relative_to(resolved_root).parts
                sheet_id = PRACTICE_PREFIX + root_slug + "--" + "--".join(_slugify(p) for p in rel_parts)
                sheet_title = " / ".join(rel_parts)

                # Group source files by normalized stem (so 2_Labyrinth.cpp + 2_Labyrinth.py form one Problem)
                grouped: dict[str, dict[str, Any]] = {}
                for f in sorted(sheet_dir.iterdir(), key=lambda x: natural_sort_key(x.name)):
                    if not f.is_file() or is_ignored_path(f):
                        continue
                    lang = CODE_EXT_TO_LANG.get(f.suffix.lower())
                    if not lang:
                        continue
                    key = f.stem.lower()
                    bucket = grouped.setdefault(key, {"stem": f.stem, "files": []})
                    bucket["files"].append((lang, f))

                problems: list[ProblemMeta] = []
                used_prob_ids: set[str] = set()
                for key, info in sorted(grouped.items(), key=lambda kv: natural_sort_key(kv[1]["stem"])):
                    stem: str = info["stem"]
                    lang_files: list[tuple[str, Path]] = info["files"]
                    base_prob_id = _slugify_problem_id(stem)
                    prob_id = base_prob_id
                    suffix_idx = 2
                    while prob_id.lower() in used_prob_ids:
                        prob_id = f"{base_prob_id}-{suffix_idx}"
                        suffix_idx += 1
                    used_prob_ids.add(prob_id.lower())

                    source_file_map: dict[str, str] = {}
                    ref_files: list[str] = []
                    # Prefer cpp > python > java as default_lang based on existing file(s)
                    lang_priority = {"cpp": 0, "python": 1, "java": 2}
                    lang_files.sort(key=lambda lf: lang_priority.get(lf[0], 9))
                    default_lang = lang_files[0][0]

                    for lang, fpath in lang_files:
                        if lang not in source_file_map:
                            source_file_map[lang] = str(fpath.resolve())
                        ref_files.append(fpath.name)

                    prob_data = self._lookup_prob_data(prob_index, [lf[1] for lf in lang_files], stem)
                    ident = self._parse_problem_identity(stem, rel_parts, prob_data, cf_cache)

                    cache_prob_dir = self.cache_dir / sheet_id / prob_id
                    sample_count = self._sync_sample_cache(cache_prob_dir, prob_data)
                    secret_count = len(get_problem_test_cases(cache_prob_dir, suite="secret"))

                    fetched_html = (cache_prob_dir / "statement.html").exists()
                    time_limit_sec = float(prob_data["time_limit_sec"]) if prob_data else 2.0
                    memory_limit_mb = int(prob_data["memory_limit_mb"]) if prob_data else 1024

                    problems.append(
                        ProblemMeta(
                            problem_id=prob_id,
                            short_name=ident["short_name"],
                            name=ident["name"],
                            time_limit_sec=time_limit_sec,
                            memory_limit_mb=memory_limit_mb,
                            color="#3b82f6" if ident["platform"] == "codeforces" else "#10b981",
                            has_pdf=False,
                            has_statement=True,  # Always provides rich overview HTML or cached CF statement
                            statement_type="html",
                            sample_count=sample_count,
                            secret_count=secret_count,
                            workspace_dir=str(cache_prob_dir.resolve()),
                            files={
                                "python": str((templates_dir / "python_template.py").resolve()),
                                "java": str((templates_dir / "java_template.java").resolve()),
                                "cpp": str((templates_dir / "cpp_template.cpp").resolve()),
                            },
                            reference_submissions={"accepted": ref_files},
                            is_practice=True,
                            practice_root=str(resolved_root),
                            source_file_map=source_file_map,
                            default_lang=default_lang,
                            platform=ident["platform"],
                            external_url=ident["external_url"],
                            rating=ident["rating"],
                            tags=ident["tags"],
                        )
                    )

                if problems:
                    sheet_meta = ContestMeta(
                        contest_id=sheet_id,
                        title=sheet_title,
                        created_at=datetime.now(timezone.utc).isoformat(),
                        is_practice=True,
                        practice_root=str(resolved_root),
                        sheet_path=str(sheet_dir.resolve()),
                        problems=problems,
                    )
                    self._sheets_by_id[sheet_id] = sheet_meta
                    root_sheets += 1
                    root_problems += len(problems)

            self._folder_stats[str(resolved_root).lower()] = (root_sheets, root_problems)

        self._initialized = True
        return self.list_sheets()

    def list_sheets(self) -> list[ContestMeta]:
        self.ensure_scanned()
        sheets = list(self._sheets_by_id.values())
        sheets.sort(key=lambda s: natural_sort_key(s.title))
        return sheets

    def get_sheet(self, contest_id: str) -> Optional[ContestMeta]:
        self.ensure_scanned()
        return self._sheets_by_id.get(contest_id)

    def get_cache_problem_dir(self, contest_id: str, problem_id: str) -> Path:
        return self.cache_dir / contest_id / problem_id

    def enrich_from_cf_api(self, force_refresh: bool = False) -> tuple[bool, int, str]:
        """
        Fetches public problem metadata (title, rating, tags) from Codeforces JSON API
        and caches it under practice_cache/cf_problemset_cache.json.
        """
        existing = self._load_cf_cache()
        if existing and not force_refresh:
            return True, len(existing), f"Loaded {len(existing)} Codeforces problems from local cache."

        req = urllib.request.Request(
            "https://codeforces.com/api/problemset.problems",
            headers={"User-Agent": "LocalCPJudge/1.0 (+https://codeforces.com/apiHelp)"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw)
            if payload.get("status") != "OK":
                return False, len(existing), f"Codeforces API returned status: {payload.get('comment', 'error')}"
            problems_list = payload.get("result", {}).get("problems", [])
            mapping: dict[str, dict[str, Any]] = {}
            for item in problems_list:
                cid = item.get("contestId")
                idx = str(item.get("index") or "").upper()
                if cid and idx:
                    key = f"{cid}{idx}"
                    mapping[key] = {
                        "name": str(item.get("name") or ""),
                        "rating": item.get("rating"),
                        "tags": list(item.get("tags") or []),
                    }
            self._save_cf_cache(mapping)
            self.rescan_all()
            return True, len(mapping), f"Synced {len(mapping)} Codeforces problem titles, ratings & tags."
        except Exception as exc:
            return False, len(existing), f"Could not reach Codeforces API: {exc}"

    def fetch_problem_statement(self, contest_id: str, problem_id: str) -> FetchStatementResult:
        """
        Enriches problem metadata via Codeforces API and politely attempts to fetch
        Codeforces HTML problem statement & samples into practice_cache/.
        Never bypasses Cloudflare / anti-bot gates; reports cleanly if HTTP 403 occurs.
        """
        sheet = self.get_sheet(contest_id)
        if not sheet:
            raise FileNotFoundError(f"Practice sheet '{contest_id}' not found.")
        prob = next((p for p in sheet.problems if p.problem_id == problem_id), None)
        if not prob:
            raise FileNotFoundError(f"Problem '{problem_id}' not found in '{contest_id}'.")

        enriched = False
        if prob.platform == "codeforces":
            ok, _, _ = self.enrich_from_cf_api(force_refresh=False)
            if ok:
                enriched = True
                sheet = self.get_sheet(contest_id) or sheet
                prob = next((p for p in sheet.problems if p.problem_id == problem_id), prob)

        if not prob.external_url or "codeforces.com" not in prob.external_url.lower():
            return FetchStatementResult(
                success=True,
                enriched_metadata=enriched,
                statement_fetched=False,
                samples_added=0,
                cf_blocked=False,
                message="Local practice metadata ready. Open external URL or add sample tests below.",
                problem=prob,
            )

        # Polite GET against Codeforces problem page (respects any anti-bot gate strictly)
        try:
            req = urllib.request.Request(
                prob.external_url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
                    "Accept": "text/html,application/xhtml+xml",
                },
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                html_body = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429, 503):
                return FetchStatementResult(
                    success=enriched,
                    enriched_metadata=enriched,
                    statement_fetched=False,
                    samples_added=0,
                    cf_blocked=True,
                    message=(
                        f"Metadata updated via Codeforces API. Codeforces returned HTTP {exc.code} (anti-bot protection) "
                        "for automated HTML scraping — use 'Open on Codeforces' to read in browser, or CPH/Add Sample."
                    ),
                    problem=prob,
                )
            return FetchStatementResult(
                success=enriched,
                enriched_metadata=enriched,
                statement_fetched=False,
                samples_added=0,
                cf_blocked=False,
                message=f"HTTP error {exc.code} while requesting Codeforces page.",
                problem=prob,
            )
        except Exception as exc:
            return FetchStatementResult(
                success=enriched,
                enriched_metadata=enriched,
                statement_fetched=False,
                samples_added=0,
                cf_blocked=False,
                message=f"Network error fetching statement: {exc}",
                problem=prob,
            )

        # Extract <div class="problem-statement"> if present without anti-bot gate
        stmt_match = re.search(
            r'(<div\s+class=["\']problem-statement["\'][\s\S]*?)<script\b',
            html_body,
            re.IGNORECASE,
        )
        if not stmt_match:
            return FetchStatementResult(
                success=enriched,
                enriched_metadata=enriched,
                statement_fetched=False,
                samples_added=0,
                cf_blocked=True,
                message=(
                    "Metadata enriched via Codeforces API. HTML page did not expose problem-statement block "
                    "(anti-bot challenge) — open directly on Codeforces in browser."
                ),
                problem=prob,
            )

        cache_prob_dir = self.get_cache_problem_dir(contest_id, problem_id)
        cache_prob_dir.mkdir(parents=True, exist_ok=True)
        (cache_prob_dir / "statement.html").write_text(stmt_match.group(1), encoding="utf-8")

        # Extract sample <pre> inputs & outputs if present
        inputs = re.findall(r'<div\s+class=["\']input["\'][^>]*>[\s\S]*?<pre[^>]*>([\s\S]*?)</pre>', stmt_match.group(1), re.IGNORECASE)
        outputs = re.findall(r'<div\s+class=["\']output["\'][^>]*>[\s\S]*?<pre[^>]*>([\s\S]*?)</pre>', stmt_match.group(1), re.IGNORECASE)
        added = 0
        if inputs and outputs and len(inputs) == len(outputs):
            sample_dir = cache_prob_dir / "data" / "sample"
            sample_dir.mkdir(parents=True, exist_ok=True)
            for idx, (raw_in, raw_out) in enumerate(zip(inputs, outputs), start=1):
                clean_in = html_lib.unescape(re.sub(r"<br\s*/?>", "\n", raw_in))
                clean_in = re.sub(r"<[^>]+>", "\n", clean_in).strip() + "\n"
                clean_out = html_lib.unescape(re.sub(r"<br\s*/?>", "\n", raw_out))
                clean_out = re.sub(r"<[^>]+>", "\n", clean_out).strip() + "\n"
                (sample_dir / f"{idx}.in").write_text(clean_in, encoding="utf-8")
                (sample_dir / f"{idx}.ans").write_text(clean_out, encoding="utf-8")
                added += 1
            self.rescan_all()

        updated_sheet = self.get_sheet(contest_id)
        updated_prob = next((p for p in updated_sheet.problems if p.problem_id == problem_id), prob) if updated_sheet else prob
        return FetchStatementResult(
            success=True,
            enriched_metadata=enriched,
            statement_fetched=True,
            samples_added=added,
            cf_blocked=False,
            message="Fetched and cached Codeforces problem statement cleanly.",
            problem=updated_prob,
        )

    def render_practice_overview_html(
        self,
        contest: ContestMeta,
        prob: ProblemMeta,
        sample_tests: list[TestCaseInfo],
    ) -> str:
        """
        Generates a crisp Obsidian Dark HTML problem overview page for practice problems
        when no standalone HTML/PDF statement is cached locally.
        """
        title_esc = html_lib.escape(prob.name)
        sheet_esc = html_lib.escape(contest.title)
        root_esc = html_lib.escape(prob.practice_root or "")
        platform_label = {
            "codeforces": "Codeforces",
            "cses": "CSES Problemset",
            "local": "Local Practice",
        }.get(prob.platform, "Practice")

        rating_html = ""
        if prob.rating:
            rating_html = f'<span class="p-badge p-rating">Rating: {prob.rating}</span>'

        tags_html = ""
        if prob.tags:
            tags_pills = "".join(f'<span class="p-tag">{html_lib.escape(t)}</span>' for t in prob.tags)
            tags_html = f'<div class="p-tags-row">{tags_pills}</div>'

        src_list_html = "".join(
            f'<li><code>{html_lib.escape(lang.upper())}</code> &rarr; <code>{html_lib.escape(Path(path).name)}</code></li>'
            for lang, path in prob.source_file_map.items()
        )

        ext_btn_html = ""
        if prob.external_url:
            ext_btn_html = (
                f'<a class="p-action-btn p-action-primary" href="{html_lib.escape(prob.external_url)}" '
                f'target="_blank" rel="noopener noreferrer">Open on {platform_label} &#8599;</a>'
            )

        fetch_btn_html = ""
        if prob.platform == "codeforces":
            fetch_btn_html = (
                f'<button type="button" id="btn-inline-fetch-cf" class="p-action-btn p-action-secondary" '
                f'onclick="syncCfStatement()">Sync CF Metadata &amp; Statement</button>'
            )

        samples_html = ""
        if sample_tests:
            blocks = []
            for idx, tc in enumerate(sample_tests, start=1):
                try:
                    in_txt = Path(tc.in_path).read_text(encoding="utf-8", errors="replace")
                except Exception:
                    in_txt = ""
                try:
                    ans_txt = Path(tc.ans_path).read_text(encoding="utf-8", errors="replace") if tc.ans_path else ""
                except Exception:
                    ans_txt = ""
                if len(in_txt) > 2000:
                    in_txt = in_txt[:2000] + "\n... (truncated)"
                if len(ans_txt) > 2000:
                    ans_txt = ans_txt[:2000] + "\n... (truncated)"
                blocks.append(
                    f"""
                    <div class="p-sample-card">
                      <div class="p-sample-title">Sample Case #{idx} <span class="p-sample-src">(from CPH / Cache)</span></div>
                      <div class="p-sample-grid">
                        <div>
                          <div class="p-io-label">Input</div>
                          <pre class="p-io-pre">{html_lib.escape(in_txt.strip() or "(empty)")}</pre>
                        </div>
                        <div>
                          <div class="p-io-label">Expected Output</div>
                          <pre class="p-io-pre">{html_lib.escape(ans_txt.strip() or "(empty)")}</pre>
                        </div>
                      </div>
                    </div>
                    """
                )
            samples_html = "\n".join(blocks)
        else:
            samples_html = """
            <div class="p-empty-samples">
              <strong>No .cph sample tests indexed for this file yet.</strong>
              <p>You can open the problem on Codeforces / CSES above, or add custom test cases in the bottom Console &rarr; <em>Custom Input / Save to My Tests</em>.</p>
            </div>
            """

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>{title_esc}</title>
  <style>
    body {{
      margin: 0;
      padding: 20px 24px 36px;
      background: #0b0d12;
      color: #e4e4e7;
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
      font-size: 15px;
      line-height: 1.6;
    }}
    .p-header {{
      border-bottom: 1px solid #27272a;
      padding-bottom: 16px;
      margin-bottom: 18px;
    }}
    .p-meta-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      margin-bottom: 10px;
    }}
    .p-badge {{
      display: inline-flex;
      align-items: center;
      padding: 3px 9px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 600;
      background: #18181b;
      border: 1px solid #27272a;
      color: #a1a1aa;
    }}
    .p-platform {{ color: #60a5fa; border-color: rgba(59, 130, 246, 0.35); background: rgba(59, 130, 246, 0.12); }}
    .p-rating {{ color: #fbbf24; border-color: rgba(245, 158, 11, 0.35); background: rgba(245, 158, 11, 0.12); }}
    .p-readonly {{ color: #34d399; border-color: rgba(16, 185, 129, 0.35); background: rgba(16, 185, 129, 0.10); }}
    h1 {{
      margin: 0 0 8px 0;
      font-size: 22px;
      font-weight: 700;
      color: #fafafa;
    }}
    .p-limits {{
      font-size: 13px;
      color: #a1a1aa;
      margin-bottom: 12px;
    }}
    .p-actions {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-top: 12px;
    }}
    .p-action-btn {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 7px 14px;
      border-radius: 7px;
      font-size: 13px;
      font-weight: 600;
      text-decoration: none;
      cursor: pointer;
      border: 1px solid transparent;
    }}
    .p-action-primary {{
      background: #2563eb;
      color: #ffffff;
    }}
    .p-action-primary:hover {{ background: #1d4ed8; }}
    .p-action-secondary {{
      background: #18181b;
      border-color: #3f3f46;
      color: #e4e4e7;
    }}
    .p-action-secondary:hover {{ background: #27272a; }}
    .p-status-note {{
      margin-top: 10px;
      font-size: 12.5px;
      color: #93c5fd;
      display: none;
    }}
    .p-tags-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-top: 10px;
    }}
    .p-tag {{
      font-size: 11.5px;
      padding: 2px 8px;
      border-radius: 5px;
      background: #18181b;
      border: 1px solid #27272a;
      color: #d4d4d8;
    }}
    .p-info-box {{
      background: #12151c;
      border: 1px solid #27272a;
      border-radius: 8px;
      padding: 12px 14px;
      margin-bottom: 18px;
      font-size: 13px;
      color: #a1a1aa;
    }}
    .p-info-box ul {{ margin: 6px 0 0 18px; padding: 0; }}
    .p-info-box code {{
      color: #e4e4e7;
      background: #1e222b;
      padding: 1px 5px;
      border-radius: 4px;
      font-family: 'JetBrains Mono', monospace;
      font-size: 12px;
    }}
    .p-sample-card {{
      background: #12151c;
      border: 1px solid #27272a;
      border-radius: 8px;
      padding: 12px 14px;
      margin-bottom: 14px;
    }}
    .p-sample-title {{
      font-weight: 600;
      font-size: 13.5px;
      color: #f4f4f5;
      margin-bottom: 10px;
    }}
    .p-sample-src {{
      font-weight: 400;
      color: #71717a;
      font-size: 12px;
    }}
    .p-sample-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 12px;
    }}
    .p-io-label {{
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: #a1a1aa;
      margin-bottom: 4px;
    }}
    .p-io-pre {{
      margin: 0;
      padding: 10px;
      background: #090b0f;
      border: 1px solid #27272a;
      border-radius: 6px;
      font-family: 'JetBrains Mono', monospace;
      font-size: 13px;
      color: #e4e4e7;
      white-space: pre-wrap;
      word-break: break-word;
    }}
    .p-empty-samples {{
      background: #12151c;
      border: 1px dashed #3f3f46;
      border-radius: 8px;
      padding: 16px;
      color: #a1a1aa;
      font-size: 13.5px;
    }}
  </style>
</head>
<body class="obsidian-markdown-v2">
  <div class="p-header">
    <div class="p-meta-row">
      <span class="p-badge p-platform">{html_lib.escape(platform_label)}</span>
      <span class="p-badge">{sheet_esc}</span>
      {rating_html}
      <span class="p-badge p-readonly">Copy-on-Edit &bull; Original Protected</span>
    </div>
    <h1>{html_lib.escape(prob.short_name)} &mdash; {title_esc}</h1>
    <div class="p-limits">Time Limit: <strong>{prob.time_limit_sec:g}s</strong> &nbsp;&bull;&nbsp; Memory Limit: <strong>{prob.memory_limit_mb} MB</strong></div>
    {tags_html}
    <div class="p-actions">
      {ext_btn_html}
      {fetch_btn_html}
    </div>
    <div id="cf-sync-status" class="p-status-note"></div>
  </div>

  <div class="p-info-box">
    <div><strong>Source Folder (Read-Only):</strong> <code>{root_esc}</code></div>
    <div><strong>Indexed Solution Files:</strong></div>
    <ul>{src_list_html}</ul>
    <div style="margin-top:6px;">Edits in the IDE save to your isolated session workspace without ever modifying your original folder.</div>
  </div>

  {samples_html}

  <script>
    async function syncCfStatement() {{
      const btn = document.getElementById("btn-inline-fetch-cf");
      const status = document.getElementById("cf-sync-status");
      if (!btn || !status) return;
      btn.disabled = true;
      btn.textContent = "Syncing...";
      status.style.display = "block";
      status.textContent = "Contacting Codeforces...";
      try {{
        const res = await fetch("/api/problems/{html_lib.escape(contest.contest_id)}/{html_lib.escape(prob.problem_id)}/fetch-statement", {{
          method: "POST"
        }});
        const data = await res.json();
        status.textContent = data.message || "Sync complete.";
        if (data.enriched_metadata || data.statement_fetched) {{
          try {{ window.parent.postMessage({{ type: "practice_problem_updated", contestId: "{html_lib.escape(contest.contest_id)}", problemId: "{html_lib.escape(prob.problem_id)}" }}, "*"); }} catch (e) {{}}
          setTimeout(() => location.reload(), 650);
        }}
      }} catch (err) {{
        status.textContent = "Failed to sync: " + err.message;
      }} finally {{
        btn.disabled = false;
        btn.textContent = "Sync CF Metadata & Statement";
      }}
    }}
  </script>
</body>
</html>
"""
