from __future__ import annotations

import html as html_lib
import ipaddress
import json
import os
import re
import socket
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

from app.sanitizer import build_katex_head_tags, sanitize_statement_html
from app.security_log import audit_security_event

from app.models import (
    CfSolvedProblemItem,
    CfVerdictSyncResponse,
    ContestMeta,
    FetchStatementResult,
    ImportStatementRequest,
    LinkedPracticeFolderItem,
    PracticeSettings,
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

DEFAULT_PRACTICE_CANDIDATES: list[str] = []

CSES_ALIASES = {
    "shortestpath1": "shortestroutes1",
    "shortestpath2": "shortestroutes2",
    "sum": "slidingwindowsum",
    "minimum": "slidingwindowminimum",
    "xor": "slidingwindowxor",
    "or": "slidingwindowor",
    "distinctvalues": "slidingwindowdistinctvalues",
    "mode": "slidingwindowmode",
    "mex": "slidingwindowmex",
}


ALLOWED_CF_HOSTS = frozenset({"codeforces.com", "www.codeforces.com", "mirror.codeforces.com"})
ALLOWED_CSES_HOSTS = frozenset({"cses.fi", "www.cses.fi"})
MAX_REMOTE_FETCH_BYTES = 32 * 1024 * 1024  # 32 MB remote API/HTML cap
_CF_HANDLE_RE = re.compile(r"^[a-zA-Z0-9_.\-]{1,64}$")


def _is_disallowed_ip(ip_str: str) -> bool:
    ip_obj = ipaddress.ip_address(ip_str)
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _validate_public_https_url(
    raw_url: Optional[str],
    allowed_hosts: frozenset[str],
    *,
    resolve_dns: bool = True,
    audit_on_block: bool = True,
) -> str:
    """Validates HTTPS URL, allowlisted hostname, no userinfo/non-443 ports, and non-private resolved IPs."""
    def _reject(reason: str, host: str = "") -> None:
        if audit_on_block:
            audit_security_event(
                "ssrf_blocked",
                severity="warning",
                detail=reason,
                extra={"target_host": host} if host else None,
            )
        raise ValueError(reason)

    if not raw_url or not isinstance(raw_url, str):
        _reject("Missing external URL.")
    clean_url = raw_url.strip()
    parsed = urlparse(clean_url)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https":
        _reject("Only HTTPS URLs are permitted.", hostname)
    if parsed.username or parsed.password:
        _reject("Embedded credentials in URLs are not permitted.", hostname)
    if parsed.port not in (None, 443):
        _reject("Only standard HTTPS port 443 is permitted.", hostname)
    if hostname not in allowed_hosts:
        _reject(f"Host '{hostname}' is not in outbound allowlist.", hostname)

    if resolve_dns:
        infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
        if not infos:
            _reject(f"Could not resolve host '{hostname}'.", hostname)
        for info in infos:
            ip_addr = info[4][0]
            if _is_disallowed_ip(ip_addr):
                _reject(f"Blocked non-public IP address resolved for '{hostname}'.", hostname)
    return clean_url


def _is_allowed_https_url(raw_url: Optional[str], allowed_hosts: frozenset[str]) -> bool:
    try:
        _validate_public_https_url(raw_url, allowed_hosts, resolve_dns=False, audit_on_block=False)
        return True
    except ValueError:
        return False


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validates every HTTP redirect target against the strict HTTPS/host/public-IP policy."""

    def __init__(self, allowed_hosts: frozenset[str], *, resolve_dns: bool = True) -> None:
        self.allowed_hosts = allowed_hosts
        self.resolve_dns = resolve_dns

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target_url = urljoin(req.full_url, newurl)
        try:
            _validate_public_https_url(
                target_url,
                self.allowed_hosts,
                resolve_dns=self.resolve_dns,
                audit_on_block=False,
            )
        except Exception as exc:
            audit_security_event(
                "ssrf_redirect_blocked",
                severity="warning",
                detail=f"Blocked unsafe redirect: {exc}",
                extra={"target_host": (urlparse(target_url).hostname or "").lower()},
            )
            raise urllib.error.HTTPError(
                target_url,
                403,
                f"Blocked unsafe redirect: {exc}",
                headers,
                fp,
            ) from exc
        return super().redirect_request(req, fp, code, msg, headers, target_url)


def _safe_read_https(
    url: str,
    allowed_hosts: frozenset[str],
    *,
    headers: Optional[dict[str, str]] = None,
    timeout: int = 15,
    max_bytes: int = MAX_REMOTE_FETCH_BYTES,
) -> bytes:
    """Fetches an allowlisted HTTPS URL with redirect validation, public-IP enforcement, and size limit."""
    clean_url = _validate_public_https_url(url, allowed_hosts, resolve_dns=True)
    req = urllib.request.Request(clean_url, headers=headers or {})
    opener = urllib.request.build_opener(_SafeRedirectHandler(allowed_hosts, resolve_dns=True))
    with opener.open(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"Remote response exceeded {max_bytes // (1024 * 1024)} MB limit.")
    return data


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (raw or "").strip().lower()).strip("-")
    return slug or "sheet"


def _slugify_problem_id(stem: str) -> str:
    """Produces a URL-safe, Windows-safe problem_id preserving underscores/letters/digits."""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", (stem or "").strip()).strip("-")
    return slug or "problem"


def _norm_title_key(title: str) -> str:
    """Normalizes problem title for matching CF/CSES problem names across underscores & Roman numerals."""
    s = (title or "").lower().replace("_", " ").replace("-", " ")
    # Map trailing Roman numerals to digits for consistent matching (e.g. 'II' -> '2')
    tokens = []
    roman_map = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5"}
    for tok in re.split(r"[^a-z0-9]+", s):
        if not tok:
            continue
        tokens.append(roman_map.get(tok, tok))
    joined = "".join(tokens)
    return CSES_ALIASES.get(joined, joined)


def is_practice_contest_id(contest_id: str) -> bool:
    return bool(contest_id and contest_id.startswith(PRACTICE_PREFIX))


class PracticeRegistry:
    """
    Manages linked local CP practice root folders (e.g. '~/cp-practice') in read-only
    / copy-on-edit mode. Never writes any files into linked user practice directories.
    Caches materialized .cph sample tests, CSES open HTML statements, browser-imported CF
    statements, and CF API metadata cleanly under practice_cache/.
    """

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.config_file = base_dir / "linked_practice_folders.json"
        self.settings_file = base_dir / "practice_settings.json"
        self.cache_dir = base_dir / "practice_cache"
        self.cf_cache_file = self.cache_dir / "cf_problemset_cache.json"
        self.cses_cache_file = self.cache_dir / "cses_problemset_cache.json"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._sheets_by_id: dict[str, ContestMeta] = {}
        self._folder_stats: dict[str, tuple[int, int]] = {}
        self._cf_cache: Optional[dict[str, Any]] = None
        self._cses_cache: Optional[dict[str, dict[str, str]]] = None
        self._scan_lock = threading.RLock()
        self._initialized = False

    def get_settings(self) -> PracticeSettings:
        if self.settings_file.exists() and self.settings_file.is_file():
            try:
                raw = json.loads(self.settings_file.read_text(encoding="utf-8", errors="replace"))
                return PracticeSettings.model_validate(raw)
            except Exception:
                pass
        return PracticeSettings()

    def save_settings(self, settings: PracticeSettings) -> PracticeSettings:
        self.settings_file.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
        return settings

    def _load_cf_cache(self) -> dict[str, Any]:
        if self._cf_cache is not None and "by_key" in self._cf_cache:
            return self._cf_cache
        if self.cf_cache_file.exists() and self.cf_cache_file.is_file():
            try:
                data = json.loads(self.cf_cache_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict):
                    if "by_key" in data:
                        self._cf_cache = data
                    else:
                        # Upgrade legacy flat map cleanly in-memory
                        self._cf_cache = {"by_key": data, "by_title": {}}
                    return self._cf_cache
            except Exception:
                pass
        self._cf_cache = {"by_key": {}, "by_title": {}}
        return self._cf_cache

    def _save_cf_cache(self, payload: dict[str, Any]) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._cf_cache = payload
        self.cf_cache_file.write_text(json.dumps(payload), encoding="utf-8")

    def _load_cses_cache(self) -> dict[str, dict[str, str]]:
        if self._cses_cache is not None:
            return self._cses_cache
        if self.cses_cache_file.exists() and self.cses_cache_file.is_file():
            try:
                data = json.loads(self.cses_cache_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict):
                    self._cses_cache = data
                    return self._cses_cache
            except Exception:
                pass
        self._cses_cache = {}
        return self._cses_cache

    def _save_cses_cache(self, mapping: dict[str, dict[str, str]]) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._cses_cache = mapping
        self.cses_cache_file.write_text(json.dumps(mapping), encoding="utf-8")

    @staticmethod
    def _folder_key(raw_path: str) -> str:
        return os.path.normcase(raw_path.strip())

    def get_linked_paths(self) -> list[str]:
        if not self.config_file.exists():
            env_raw = (os.environ.get("LOCALCP_PRACTICE_DIRS") or "").strip()
            raw_candidates = [x.strip() for x in env_raw.split(os.pathsep) if x.strip()] if env_raw else list(DEFAULT_PRACTICE_CANDIDATES)
            defaults = [
                str(Path(p).expanduser().resolve())
                for p in raw_candidates
                if Path(p).expanduser().exists() and Path(p).expanduser().is_dir()
            ]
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
            key = self._folder_key(norm)
            if key not in seen:
                seen.add(key)
                unique.append(norm)
        self.config_file.write_text(json.dumps({"folders": unique}, indent=2), encoding="utf-8")

    def ensure_scanned(self) -> None:
        if not self._initialized:
            self.rescan_all()
            # Warm CF and CSES caches in the background only when practice folders exist
            if self.get_linked_paths() and (not self.cf_cache_file.exists() or not self.cses_cache_file.exists()):
                def _warm_caches() -> None:
                    if not self.cf_cache_file.exists():
                        self.enrich_from_cf_api(force_refresh=False, rescan=True)
                    if not self.cses_cache_file.exists():
                        self.enrich_from_cses_list(force_refresh=False, rescan=True)

                threading.Thread(target=_warm_caches, daemon=True).start()

    def link_folder(self, folder_path: str) -> LinkedPracticeFolderItem:
        raw_clean = (folder_path or "").strip()
        if not raw_clean:
            raise FileNotFoundError("Please provide a valid practice folder path.")
        p = Path(raw_clean).expanduser()
        if not p.exists() or not p.is_dir():
            raise FileNotFoundError(f"Directory does not exist: {folder_path}")
        resolved = str(p.resolve())
        resolved_key = self._folder_key(resolved)
        paths = self.get_linked_paths()
        if resolved_key not in {self._folder_key(x) for x in paths}:
            paths.append(resolved)
            self._save_linked_paths(paths)
        self.rescan_all()
        sheets_cnt, probs_cnt = self._folder_stats.get(resolved_key, (0, 0))
        return LinkedPracticeFolderItem(
            path=resolved,
            label=p.name or resolved,
            exists=True,
            sheet_count=sheets_cnt,
            problem_count=probs_cnt,
        )

    def unlink_folder(self, folder_path: str) -> bool:
        raw_clean = (folder_path or "").strip()
        if not raw_clean:
            return False
        target = self._folder_key(str(Path(raw_clean).expanduser().resolve()))
        raw_key = self._folder_key(raw_clean)
        paths = self.get_linked_paths()
        new_paths = [
            p for p in paths
            if self._folder_key(p) != target and self._folder_key(p) != raw_key
        ]
        changed = len(new_paths) != len(paths)
        if changed:
            self._save_linked_paths(new_paths)
            self.rescan_all()
        return changed

    def list_linked_folders(self) -> list[LinkedPracticeFolderItem]:
        self.ensure_scanned()
        items: list[LinkedPracticeFolderItem] = []
        for raw in self.get_linked_paths():
            p = Path(raw).expanduser()
            exists = p.exists() and p.is_dir()
            resolved_key = self._folder_key(str(p.resolve()) if exists else raw)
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

    def _index_cph_prob_files(
        self,
        root_dir: Path,
        prob_files: Optional[list[Path]] = None,
    ) -> dict[str, dict[str, Any]]:
        """
        Builds a lookup map of all VS Code CPH .prob files beneath root_dir without modifying anything.
        """
        by_src_path: dict[str, dict[str, Any]] = {}
        by_filename: dict[str, dict[str, Any]] = {}
        by_stem: dict[str, dict[str, Any]] = {}

        if prob_files is None:
            prob_files = []
            try:
                skip_non_cph = SKIP_SCAN_DIRS - {".cph"}
                for dirpath, dirnames, filenames in os.walk(root_dir):
                    dirnames[:] = [
                        d for d in dirnames
                        if d not in skip_non_cph and (d == ".cph" or not d.startswith("."))
                    ]
                    dp = Path(dirpath)
                    for fn in filenames:
                        if fn.endswith(".prob"):
                            prob_files.append(dp / fn)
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
        for k, v in prob_index["by_stem"].items():
            if k.rstrip("s") == stem_lower.rstrip("s"):
                return v
        return None

    def _lookup_cses_task(self, title_candidate: str, cses_cache: dict[str, dict[str, str]]) -> Optional[dict[str, str]]:
        if not cses_cache:
            return None
        key = _norm_title_key(title_candidate)
        if key in cses_cache:
            return cses_cache[key]
        if key.rstrip("s") in cses_cache:
            return cses_cache[key.rstrip("s")]
        if f"{key}s" in cses_cache:
            return cses_cache[f"{key}s"]
        return None

    def _lookup_cf_by_title(self, title_candidate: str, cf_cache: dict[str, Any]) -> Optional[dict[str, Any]]:
        by_title = cf_cache.get("by_title") or {}
        key = _norm_title_key(title_candidate)
        if key in by_title:
            return by_title[key]
        # Strip punctuation aggressively (keep alphanumeric only) as fallback
        alnum = re.sub(r"[^a-z0-9]+", "", (title_candidate or "").lower())
        return by_title.get(alnum)

    def _parse_problem_identity(
        self,
        stem: str,
        rel_parts: tuple[str, ...],
        prob_data: Optional[dict[str, Any]],
        cf_cache: dict[str, Any],
        cses_cache: dict[str, dict[str, str]],
    ) -> dict[str, Any]:
        """Extracts short_name, title, platform, external_url, submit URL, CF rating & tags."""
        platform = "local"
        external_url: Optional[str] = None
        cf_contest_id: Optional[str] = None
        cf_index: Optional[str] = None
        cf_submit_url: Optional[str] = None
        rating: Optional[int] = None
        tags: list[str] = []

        is_cses_folder = any(part.lower() == "cses" for part in rel_parts)
        if is_cses_folder:
            platform = "cses"
            external_url = "https://cses.fi/problemset/"

        if prob_data and prob_data.get("url", "").startswith(("http://", "https://")):
            external_url = prob_data["url"]
            if "codeforces.com" in external_url.lower():
                platform = "codeforces"
            elif "cses.fi" in external_url.lower():
                platform = "cses"

        by_key = cf_cache.get("by_key") or {}

        # 1. Explicit Codeforces ContestId + Index in filename (e.g. A_1834, A_1866_Ambitious_Kid)
        cf_match = CF_FILENAME_RE.match(stem)
        if cf_match:
            cf_idx = cf_match.group(1).upper()
            cf_cid = cf_match.group(2)
            raw_title = (cf_match.group(3) or "").strip()
            cf_key = f"{cf_cid}{cf_idx}"
            platform = "codeforces"
            cf_contest_id = cf_cid
            cf_index = cf_idx
            external_url = external_url or f"https://codeforces.com/problemset/problem/{cf_cid}/{cf_idx}"
            cf_submit_url = f"https://codeforces.com/problemset/submit/{cf_cid}/{cf_idx}"
            short_name = f"{cf_idx}·{cf_cid}"

            cf_info = by_key.get(cf_key)
            if cf_info:
                title = str(cf_info.get("name") or "")
                rating = cf_info.get("rating")
                tags = list(cf_info.get("tags") or [])
            elif raw_title:
                title = re.sub(r"\s+", " ", raw_title.replace("_", " ").strip())
            else:
                title = f"Codeforces {cf_cid}{cf_idx}"

            return {
                "short_name": short_name,
                "name": title,
                "platform": platform,
                "external_url": external_url,
                "cf_contest_id": cf_contest_id,
                "cf_index": cf_index,
                "cf_submit_url": cf_submit_url,
                "rating": rating,
                "tags": tags,
            }

        # Extract numeric prefix / letter prefix / plain title
        num_match = NUM_PREFIX_RE.match(stem)
        let_match = None if num_match else LETTER_PREFIX_RE.match(stem)
        if num_match:
            short_name = num_match.group(1)
            clean_title = re.sub(r"\s+", " ", num_match.group(2).replace("_", " ").strip())
        elif let_match:
            short_name = let_match.group(1).upper()
            clean_title = re.sub(r"\s+", " ", let_match.group(2).replace("_", " ").strip())
        else:
            short_name = stem[:6]
            clean_title = re.sub(r"\s+", " ", stem.replace("_", " ").replace("-", " ").strip()).title() or stem

        # 2. Match CSES tasks by title
        if is_cses_folder:
            cses_hit = self._lookup_cses_task(clean_title, cses_cache)
            if cses_hit:
                clean_title = cses_hit["name"]
                external_url = cses_hit["url"]
                cf_submit_url = cses_hit["url"].replace("/task/", "/submit/") if "/task/" in cses_hit["url"] else None
            return {
                "short_name": short_name,
                "name": clean_title,
                "platform": "cses",
                "external_url": external_url,
                "cf_contest_id": None,
                "cf_index": None,
                "cf_submit_url": cf_submit_url,
                "rating": None,
                "tags": [],
            }

        # 3. Match non-CSES titled problems (Binary-Search/1_Eating Queries, Bit Manipulation/..., Graphs Problem/...) against CF API!
        cf_title_hit = self._lookup_cf_by_title(clean_title, cf_cache)
        if cf_title_hit:
            platform = "codeforces"
            cf_contest_id = str(cf_title_hit.get("contest_id") or "")
            cf_index = str(cf_title_hit.get("index") or "")
            clean_title = str(cf_title_hit.get("name") or clean_title)
            rating = cf_title_hit.get("rating")
            tags = list(cf_title_hit.get("tags") or [])
            if cf_contest_id and cf_index:
                external_url = f"https://codeforces.com/problemset/problem/{cf_contest_id}/{cf_index}"
                cf_submit_url = f"https://codeforces.com/problemset/submit/{cf_contest_id}/{cf_index}"

        return {
            "short_name": short_name,
            "name": clean_title,
            "platform": platform,
            "external_url": external_url,
            "cf_contest_id": cf_contest_id,
            "cf_index": cf_index,
            "cf_submit_url": cf_submit_url,
            "rating": rating,
            "tags": tags,
        }

    def _sync_sample_cache(
        self,
        cache_prob_dir: Path,
        prob_data: Optional[dict[str, Any]],
    ) -> int:
        """Writes .cph/*.prob sample tests strictly inside practice_cache/."""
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
        """Scans all linked local CP practice folders and builds ContestMeta sheets cleanly."""
        with self._scan_lock:
            new_sheets_by_id: dict[str, ContestMeta] = {}
            new_folder_stats: dict[str, tuple[int, int]] = {}
            cf_cache = self._load_cf_cache()
            cses_cache = self._load_cses_cache()
            templates_dir = self.base_dir / "templates"
            skip_non_cph = SKIP_SCAN_DIRS - {".cph"}

            for raw_root in self.get_linked_paths():
                root_dir = Path(raw_root)
                if not root_dir.exists() or not root_dir.is_dir():
                    continue

                resolved_root = root_dir.resolve()
                root_slug = _slugify(resolved_root.name)

                # Walk tree once, pruning .git / node_modules / hidden dirs while still collecting .cph/*.prob
                prob_files: list[Path] = []
                sheet_dirs: list[Path] = []
                for dirpath, dirnames, filenames in os.walk(resolved_root):
                    dirnames[:] = [
                        d for d in dirnames
                        if d not in skip_non_cph and (d == ".cph" or not d.startswith("."))
                    ]
                    dp = Path(dirpath)
                    if dp.name == ".cph":
                        for fn in filenames:
                            if fn.endswith(".prob"):
                                prob_files.append(dp / fn)
                        continue
                    has_code = False
                    for fn in filenames:
                        if fn.endswith(".prob"):
                            prob_files.append(dp / fn)
                        elif not has_code and Path(fn).suffix.lower() in CODE_EXT_TO_LANG:
                            fpath = dp / fn
                            if not is_ignored_path(fpath) and fpath.is_file():
                                has_code = True
                    if has_code and dp != resolved_root:
                        sheet_dirs.append(dp)

                prob_index = self._index_cph_prob_files(resolved_root, prob_files=prob_files)
                sheet_dirs.sort(key=lambda d: natural_sort_key(str(d.relative_to(resolved_root))))

                root_sheets = 0
                root_problems = 0

                for sheet_dir in sheet_dirs:
                    rel_parts = sheet_dir.relative_to(resolved_root).parts
                    sheet_id = PRACTICE_PREFIX + root_slug + "--" + "--".join(_slugify(p) for p in rel_parts)
                    sheet_title = " / ".join(rel_parts)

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
                    for _, info in sorted(grouped.items(), key=lambda kv: natural_sort_key(kv[1]["stem"])):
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
                        lang_priority = {"cpp": 0, "python": 1, "java": 2}
                        lang_files.sort(key=lambda lf: lang_priority.get(lf[0], 9))
                        default_lang = lang_files[0][0]

                        for lang, fpath in lang_files:
                            if lang not in source_file_map:
                                source_file_map[lang] = str(fpath.resolve())
                            ref_files.append(fpath.name)

                        prob_data = self._lookup_prob_data(prob_index, [lf[1] for lf in lang_files], stem)
                        ident = self._parse_problem_identity(stem, rel_parts, prob_data, cf_cache, cses_cache)

                        cache_prob_dir = self.cache_dir / sheet_id / prob_id
                        sample_count = self._sync_sample_cache(cache_prob_dir, prob_data)
                        secret_count = len(get_problem_test_cases(cache_prob_dir, suite="secret"))
                        has_cached_stmt = (cache_prob_dir / "statement.html").exists()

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
                                has_statement=True,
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
                                cf_contest_id=ident.get("cf_contest_id"),
                                cf_index=ident.get("cf_index"),
                                cf_submit_url=ident.get("cf_submit_url"),
                                has_cached_statement=has_cached_stmt,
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
                        new_sheets_by_id[sheet_id] = sheet_meta
                        root_sheets += 1
                        root_problems += len(problems)

                new_folder_stats[self._folder_key(str(resolved_root))] = (root_sheets, root_problems)

            self._sheets_by_id = new_sheets_by_id
            self._folder_stats = new_folder_stats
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
        cid = (contest_id or "").strip()
        pid = (problem_id or "").strip()
        if (
            not cid
            or not pid
            or ".." in cid
            or ".." in pid
            or "/" in cid
            or "\\" in cid
            or "/" in pid
            or "\\" in pid
        ):
            raise ValueError("Illegal path traversal component in practice cache directory lookup.")
        cache_root = self.cache_dir.resolve()
        target = (cache_root / cid / pid).resolve()
        if not target.is_relative_to(cache_root) or target == cache_root:
            raise ValueError("Practice cache path escapes cache directory.")
        return target

    def enrich_from_cf_api(self, force_refresh: bool = False, rescan: bool = True) -> tuple[bool, int, str]:
        """
        Fetches public problem metadata (title, rating, tags) from Codeforces JSON API
        and builds lookup indices by both contest+index AND normalized problem title.
        """
        existing = self._load_cf_cache()
        existing_by_key = existing.get("by_key") or {}
        if existing_by_key and (existing.get("by_title")) and not force_refresh:
            return True, len(existing_by_key), f"Loaded {len(existing_by_key)} Codeforces problems from local cache."

        try:
            raw = _safe_read_https(
                "https://codeforces.com/api/problemset.problems",
                ALLOWED_CF_HOSTS,
                headers={"User-Agent": "LocalCPJudge/1.0 (+https://codeforces.com/apiHelp)"},
                timeout=15,
            ).decode("utf-8", errors="replace")
            payload = json.loads(raw)
            if payload.get("status") != "OK":
                return False, len(existing_by_key), f"Codeforces API returned status: {payload.get('comment', 'error')}"
            problems_list = payload.get("result", {}).get("problems", [])
            by_key: dict[str, dict[str, Any]] = {}
            by_title: dict[str, dict[str, Any]] = {}
            for item in problems_list:
                cid = item.get("contestId")
                idx = str(item.get("index") or "").upper()
                pname = str(item.get("name") or "")
                if cid and idx:
                    key = f"{cid}{idx}"
                    entry = {
                        "key": key,
                        "contest_id": str(cid),
                        "index": idx,
                        "name": pname,
                        "rating": item.get("rating"),
                        "tags": list(item.get("tags") or []),
                    }
                    by_key[key] = entry
                    if pname:
                        norm_t = _norm_title_key(pname)
                        alnum_t = re.sub(r"[^a-z0-9]+", "", pname.lower())
                        by_title.setdefault(norm_t, entry)
                        by_title.setdefault(alnum_t, entry)

            self._save_cf_cache({"by_key": by_key, "by_title": by_title})
            if rescan and self._initialized:
                self.rescan_all()
            return True, len(by_key), f"Synced {len(by_key)} Codeforces problem titles, ratings & tags."
        except Exception as exc:
            return False, len(existing_by_key), f"Could not reach Codeforces API: {exc}"

    def enrich_from_cses_list(self, force_refresh: bool = False, rescan: bool = True) -> tuple[bool, int, str]:
        """Fetches the open CSES problemset index (HTTP 200) so all CSES filenames resolve to task URLs."""
        existing = self._load_cses_cache()
        if existing and not force_refresh:
            return True, len(existing), f"Loaded {len(existing)} CSES tasks from cache."

        try:
            html_text = _safe_read_https(
                "https://cses.fi/problemset/",
                ALLOWED_CSES_HOSTS,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0"},
                timeout=15,
            ).decode("utf-8", errors="replace")
            matches = re.findall(r'<a\s+href="/problemset/task/(\d+)"[^>]*>([^<]+)</a>', html_text)
            mapping: dict[str, dict[str, str]] = {}
            for tid, name in matches:
                clean_name = html_lib.unescape(name).strip()
                item = {
                    "task_id": tid,
                    "name": clean_name,
                    "url": f"https://cses.fi/problemset/task/{tid}/",
                }
                norm_t = _norm_title_key(clean_name)
                alnum_t = re.sub(r"[^a-z0-9]+", "", clean_name.lower())
                mapping[norm_t] = item
                mapping.setdefault(alnum_t, item)
                mapping.setdefault(norm_t.rstrip("s"), item)
            if mapping:
                self._save_cses_cache(mapping)
                if rescan and self._initialized:
                    self.rescan_all()
            return True, len(matches), f"Synced {len(matches)} CSES Problemset tasks."
        except Exception as exc:
            return False, len(existing), f"Could not fetch CSES index: {exc}"

    def fetch_cses_statement(self, contest_id: str, prob: ProblemMeta, rescan_after: bool = True) -> FetchStatementResult:
        """
        Scrapes and caches full HTML statement, constraints, KaTeX math, and sample examples
        from open CSES task pages (HTTP 200).
        """
        if not _is_allowed_https_url(prob.external_url, ALLOWED_CSES_HOSTS) or "/task/" not in (prob.external_url or ""):
            self.enrich_from_cses_list(force_refresh=True, rescan=True)
            sheet = self.get_sheet(contest_id)
            prob = next((p for p in sheet.problems if p.problem_id == prob.problem_id), prob) if sheet else prob

        if not _is_allowed_https_url(prob.external_url, ALLOWED_CSES_HOSTS) or "/task/" not in (prob.external_url or ""):
            return FetchStatementResult(
                success=False,
                message=f"Could not match valid CSES HTTPS task URL automatically for '{prob.name}'.",
                problem=prob,
            )

        try:
            raw_html = _safe_read_https(
                prob.external_url or "",
                ALLOWED_CSES_HOSTS,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0"},
                timeout=15,
            ).decode("utf-8", errors="replace")
        except Exception as exc:
            return FetchStatementResult(success=False, message=f"Failed fetching CSES page: {exc}", problem=prob)

        # Extract constraints + markdown statement body
        constraints_m = re.search(r'(<ul\s+class="task-constraints">[\s\S]*?</ul>)', raw_html, re.IGNORECASE)
        md_m = re.search(r'(<div\s+class="md">[\s\S]*?)<script|(<div\s+class="md">[\s\S]*?</div>\s*</div>)', raw_html, re.IGNORECASE)
        # Reliable extraction from <div class="md"> up to right before navigation/end script
        md_idx = raw_html.find('<div class="md">')
        if md_idx < 0:
            return FetchStatementResult(success=False, message="CSES statement block not found in HTML.", problem=prob)

        tail = raw_html[md_idx:]
        end_idx = tail.find("</div>\n</div>")
        if end_idx < 0:
            end_idx = tail.find('<div class="nav')
        md_block = tail[:end_idx + 6] if end_idx > 0 else tail

        constraints_html = sanitize_statement_html(constraints_m.group(1)) if constraints_m else ""
        # Fix relative image links if any, then sanitize untrusted HTML elements/scripts/attributes
        md_block = re.sub(r'src="/', 'src="https://cses.fi/', md_block)
        md_block = sanitize_statement_html(md_block)

        doc_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>{html_lib.escape(prob.name)}</title>
{build_katex_head_tags(include_autorender=False, indent="  ")}
</head>
<body>
  <main class="statement-container">
    <header>
      <div class="title-row"><h1>{html_lib.escape(prob.short_name)} &mdash; {html_lib.escape(prob.name)}</h1></div>
      {constraints_html}
    </header>
    {md_block}
  </main>
  <script>
    document.addEventListener("DOMContentLoaded", function () {{
      if (window.katex) {{
        document.querySelectorAll(".math").forEach(function (el) {{
          try {{
            window.katex.render(el.textContent, el, {{
              displayMode: el.classList.contains("math-display"),
              throwOnError: false
            }});
          }} catch (e) {{}}
        }});
      }}
    }});
  </script>
</body>
</html>"""

        cache_prob_dir = self.get_cache_problem_dir(contest_id, prob.problem_id)
        cache_prob_dir.mkdir(parents=True, exist_ok=True)
        (cache_prob_dir / "statement.html").write_text(doc_html, encoding="utf-8")

        # Extract Example Input/Output <pre> blocks
        added = 0
        sample_pairs = re.findall(
            r'<p>\s*Input:?\s*</p>\s*<pre[^>]*>([\s\S]*?)</pre>\s*<p>\s*Output:?\s*</p>\s*<pre[^>]*>([\s\S]*?)</pre>',
            md_block,
            re.IGNORECASE,
        )
        if sample_pairs:
            sample_dir = cache_prob_dir / "data" / "sample"
            sample_dir.mkdir(parents=True, exist_ok=True)
            existing_ins = list(sample_dir.glob("*.in"))
            if not existing_ins:
                for idx, (raw_in, raw_out) in enumerate(sample_pairs, start=1):
                    in_txt = html_lib.unescape(re.sub(r"<[^>]+>", "", raw_in)).strip() + "\n"
                    out_txt = html_lib.unescape(re.sub(r"<[^>]+>", "", raw_out)).strip() + "\n"
                    (sample_dir / f"{idx}.in").write_text(in_txt, encoding="utf-8")
                    (sample_dir / f"{idx}.ans").write_text(out_txt, encoding="utf-8")
                    added += 1

        if rescan_after:
            self.rescan_all()
        sheet = self.get_sheet(contest_id)
        updated_prob = next((p for p in sheet.problems if p.problem_id == prob.problem_id), prob) if sheet else prob
        return FetchStatementResult(
            success=True,
            enriched_metadata=True,
            statement_fetched=True,
            samples_added=added,
            cf_blocked=False,
            message=f"Fetched CSES statement for '{prob.name}' ({added} sample(s) added).",
            problem=updated_prob,
        )

    def fetch_all_cses_statements(self) -> dict[str, Any]:
        """Batch-fetches open CSES statements for all indexed CSES problems missing cached HTML."""
        self.enrich_from_cses_list(force_refresh=False, rescan=True)
        fetched = 0
        failed = 0
        for sheet in self.list_sheets():
            for p in sheet.problems:
                if p.platform == "cses" and not p.has_cached_statement:
                    res = self.fetch_cses_statement(sheet.contest_id, p, rescan_after=False)
                    if res.statement_fetched:
                        fetched += 1
                    else:
                        failed += 1
        self.rescan_all()
        return {"fetched": fetched, "failed": failed}

    def fetch_problem_statement(self, contest_id: str, problem_id: str) -> FetchStatementResult:
        """
        Dispatches open scraping for CSES, or CF API enrichment + polite check for Codeforces.
        """
        sheet = self.get_sheet(contest_id)
        if not sheet:
            raise FileNotFoundError(f"Practice sheet '{contest_id}' not found.")
        prob = next((p for p in sheet.problems if p.problem_id == problem_id), None)
        if not prob:
            raise FileNotFoundError(f"Problem '{problem_id}' not found in '{contest_id}'.")

        if prob.platform == "cses":
            return self.fetch_cses_statement(contest_id, prob, rescan_after=True)

        enriched = False
        if prob.platform == "codeforces" or CF_FILENAME_RE.match(prob.problem_id):
            ok, _, _ = self.enrich_from_cf_api(force_refresh=False, rescan=True)
            if ok:
                enriched = True
                sheet = self.get_sheet(contest_id) or sheet
                prob = next((p for p in sheet.problems if p.problem_id == problem_id), prob)

        if not _is_allowed_https_url(prob.external_url, ALLOWED_CF_HOSTS):
            return FetchStatementResult(
                success=True,
                enriched_metadata=enriched,
                statement_fetched=False,
                samples_added=0,
                cf_blocked=False,
                message="Local practice metadata ready. Open external URL or paste statement.",
                problem=prob,
            )

        # Polite GET against Codeforces page (stops cleanly on HTTP 403/Turnstile; zero bypass!)
        try:
            html_body = _safe_read_https(
                prob.external_url or "",
                ALLOWED_CF_HOSTS,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0",
                    "Accept": "text/html,application/xhtml+xml",
                },
                timeout=10,
            ).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429, 503):
                return FetchStatementResult(
                    success=enriched,
                    enriched_metadata=enriched,
                    statement_fetched=False,
                    samples_added=0,
                    cf_blocked=True,
                    message=(
                        f"Title, rating & tags synced via Codeforces API. Codeforces returned HTTP {exc.code} (Cloudflare) "
                        "for automated HTML scraping — use the 1-Click Browser Bookmarklet or 'Paste Statement' after opening on Codeforces."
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
                message=f"Network error: {exc}",
                problem=prob,
            )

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
                    "Title, rating & tags synced via Codeforces API. Codeforces gated HTML access "
                    "— click 'Open on Codeforces' and send via Bookmarklet or Paste Statement."
                ),
                problem=prob,
            )

        res = self.save_imported_statement(
            contest_id,
            problem_id,
            ImportStatementRequest(
                contest_id=contest_id,
                problem_id=problem_id,
                url=prob.external_url,
                title=prob.name,
                statement_html=stmt_match.group(1),
            ),
        )
        return res

    def _detect_import_platform(
        self,
        url: Optional[str],
        raw_html: str = "",
        raw_text: str = "",
    ) -> str:
        """Detects judge platform ('atcoder', 'codechef', 'cses', or 'codeforces') from URL or content."""
        u = (url or "").strip().lower()
        if u:
            host = (urlparse(u).hostname or "").lower()
            if host == "atcoder.jp" or host.endswith(".atcoder.jp"):
                return "atcoder"
            if host == "codechef.com" or host.endswith(".codechef.com"):
                return "codechef"
            if host == "cses.fi" or host.endswith(".cses.fi"):
                return "cses"
            if host == "codeforces.com" or host.endswith(".codeforces.com"):
                return "codeforces"

        low_html = (raw_html or "").lower()
        low_text = (raw_text or "").lower()
        if "task-statement" in low_html or 'class="lang-en"' in low_html or "class='lang-en'" in low_html:
            return "atcoder"
        if re.search(r"(?:^|\n)\s*sample input\s+1\b", low_text) and re.search(r"(?:^|\n)\s*sample output\s+1\b", low_text):
            return "atcoder"
        if "problem-statement-container" in low_html or "data-testid=\"sample-input" in low_html or "codechef" in low_html:
            return "codechef"
        if re.search(r"(?:^|\n)\s*sample\s+\d+\s*:", low_text) and re.search(r"(?:^|\n)\s*input\s*(?:\n|$)", low_text):
            return "codechef"
        if "cses" in low_html and "problemset" in low_html:
            return "cses"
        return "codeforces"

    @staticmethod
    def _strip_lang_span_by_class(raw_html: str, drop_class: str) -> str:
        """Removes balanced <span class='...drop_class...'> blocks (used to drop AtCoder .lang-ja duplicates)."""
        token_re = re.compile(r"<(/?)span\b([^>]*)>", re.IGNORECASE)
        out: list[str] = []
        pos = 0
        drop_depth = 0
        for m in token_re.finditer(raw_html):
            if drop_depth == 0:
                out.append(raw_html[pos:m.start()])
            is_close = m.group(1) == "/"
            attrs = m.group(2) or ""
            if not is_close:
                cls_match = re.search(r'\bclass\s*=\s*["\']([^"\']*)["\']', attrs, re.IGNORECASE)
                classes = cls_match.group(1).lower().split() if cls_match else []
                if drop_depth > 0:
                    drop_depth += 1
                elif drop_class.lower() in classes:
                    drop_depth = 1
                else:
                    out.append(m.group(0))
            else:
                if drop_depth > 0:
                    drop_depth -= 1
                else:
                    out.append(m.group(0))
            pos = m.end()
        if drop_depth == 0:
            out.append(raw_html[pos:])
        return "".join(out)

    @staticmethod
    def _clean_pre_text(raw_pre_inner: str) -> str:
        ci = re.sub(r'<div[^>]*class=["\']test-example-line[^"\']*["\'][^>]*>', "", raw_pre_inner)
        ci = ci.replace("</div>", "\n")
        ci = re.sub(r"<br\s*/?>", "\n", ci, flags=re.IGNORECASE)
        return html_lib.unescape(re.sub(r"<[^>]+>", "", ci)).strip("\r\n")

    def _extract_atcoder_samples_from_html(self, raw_html: str) -> list[dict[str, str]]:
        """Extracts ordered Sample Input/Output N pairs from AtCoder HTML (preferring English)."""
        src = raw_html
        if re.search(r'\bclass=["\'][^"\']*\blang-en\b', src, re.IGNORECASE):
            src = self._strip_lang_span_by_class(src, "lang-ja")

        in_map: dict[int, str] = {}
        out_map: dict[int, str] = {}
        in_pat = re.compile(
            r"<h3[^>]*>\s*Sample\s+Input\s*(\d+)[\s\S]*?</h3>\s*(?:<div[^>]*>[\s\S]*?</div>\s*)?<pre[^>]*>([\s\S]*?)</pre>",
            re.IGNORECASE,
        )
        out_pat = re.compile(
            r"<h3[^>]*>\s*Sample\s+Output\s*(\d+)[\s\S]*?</h3>\s*(?:<div[^>]*>[\s\S]*?</div>\s*)?<pre[^>]*>([\s\S]*?)</pre>",
            re.IGNORECASE,
        )
        for m in in_pat.finditer(src):
            in_map[int(m.group(1))] = self._clean_pre_text(m.group(2))
        for m in out_pat.finditer(src):
            out_map[int(m.group(1))] = self._clean_pre_text(m.group(2))

        samples: list[dict[str, str]] = []
        for idx in sorted(in_map.keys()):
            if idx in out_map and in_map[idx].strip():
                samples.append({"input": in_map[idx] + "\n", "output": out_map[idx] + "\n"})
        return samples

    def _extract_codechef_samples_from_html(self, raw_html: str) -> list[dict[str, str]]:
        """Extracts sample input/output pairs from CodeChef HTML containers."""
        samples: list[dict[str, str]] = []
        # 1. Explicit data-testid / sample-input / sample-output blocks
        ins = re.findall(
            r'(?:data-testid|class)=["\'][^"\']*sample[-_]?input[^"\']*["\'][^>]*>[\s\S]*?<pre[^>]*>([\s\S]*?)</pre>',
            raw_html,
            re.IGNORECASE,
        )
        outs = re.findall(
            r'(?:data-testid|class)=["\'][^"\']*sample[-_]?output[^"\']*["\'][^>]*>[\s\S]*?<pre[^>]*>([\s\S]*?)</pre>',
            raw_html,
            re.IGNORECASE,
        )
        if ins and outs and len(ins) == len(outs):
            for ri, ro in zip(ins, outs):
                ci = self._clean_pre_text(ri)
                co = self._clean_pre_text(ro)
                if ci.strip():
                    samples.append({"input": ci + "\n", "output": (co + "\n") if co else ""})
            if samples:
                return samples

        # 2. Classic CodeChef / table-style `Sample 1: ... Input ... <pre> ... Output ... <pre>`
        blk_pat = re.compile(
            r"Input\s*:?\s*</(?:h[2-5]|strong|b|div|p|th)>\s*<pre[^>]*>([\s\S]*?)</pre>"
            r"[\s\S]{0,400}?"
            r"Output\s*:?\s*</(?:h[2-5]|strong|b|div|p|th)>\s*<pre[^>]*>([\s\S]*?)</pre>",
            re.IGNORECASE,
        )
        for m in blk_pat.finditer(raw_html):
            ci = self._clean_pre_text(m.group(1))
            co = self._clean_pre_text(m.group(2))
            if ci.strip():
                samples.append({"input": ci + "\n", "output": (co + "\n") if co else ""})
        return samples

    @staticmethod
    def _strip_copy_lines(block: str) -> str:
        kept = [ln for ln in (block or "").splitlines() if ln.strip().lower() not in {"copy", "copied!"}]
        return "\n".join(kept).strip()

    def normalize_cf_statement_html(
        self,
        raw_html: str,
        title: str = "Problem Statement",
        platform: str = "codeforces",
    ) -> str:
        """
        Formats imported Codeforces / AtCoder / CodeChef / CSES HTML into crisp dark/light-compatible
        HTML with offline KaTeX auto-rendering and safe absolute asset links.
        """
        eff_platform = (platform or "codeforces").strip().lower()
        body_html = (raw_html or "").strip()

        if eff_platform == "atcoder":
            if re.search(r'\bclass=["\'][^"\']*\blang-en\b', body_html, re.IGNORECASE):
                body_html = self._strip_lang_span_by_class(body_html, "lang-ja")
            body_html = re.sub(
                r'<span[^>]*class=["\'][^"\']*\bbtn-copy\b[^"\']*["\'][^>]*>[\s\S]*?</span>',
                "",
                body_html,
                flags=re.IGNORECASE,
            )

        stmt_match = re.search(
            r'(<div\s+class=["\'][^"\']*\bproblem-statement\b[^"\']*["\'][^>]*>[\s\S]*)$',
            body_html,
            re.IGNORECASE,
        )
        if "<main" in body_html and stmt_match:
            inner = stmt_match.group(1)
            inner = re.sub(r"</main>\s*</body>\s*</html>\s*$", "", inner, flags=re.IGNORECASE)
            body_html = inner

        # Strip leftover MathJax assistive DOM / script tags if copied after MathJax rendered
        body_html = re.sub(r"<mjx-assistive-mml[\s\S]*?</mjx-assistive-mml>", "", body_html, flags=re.IGNORECASE)
        body_html = re.sub(r'<script[^>]*type=["\']math/tex[^"\']*["\'][^>]*>[\s\S]*?</script>', "", body_html, flags=re.IGNORECASE)

        # Resolve relative platform asset URLs without rewriting local /static/vendor/ paths
        base_hosts = {
            "atcoder": "https://atcoder.jp/",
            "codechef": "https://www.codechef.com/",
            "cses": "https://cses.fi/",
            "codeforces": "https://codeforces.com/",
        }
        origin_prefix = base_hosts.get(eff_platform, "https://codeforces.com/")
        body_html = re.sub(
            r'(\b(?:src|href)=["\'])/(?!/|static/vendor/)',
            rf"\1{origin_prefix}",
            body_html,
            flags=re.IGNORECASE,
        )

        # Normalize sample <pre> blocks containing CF .test-example-line children into clean text
        def _clean_cf_pre(m: re.Match[str]) -> str:
            clean_txt = self._clean_pre_text(m.group(1))
            return f'<pre class="cf-sample-pre">{html_lib.escape(clean_txt)}</pre>'

        body_html = re.sub(
            r"<pre(?:\s+[^>]*)?>([\s\S]*?)</pre>",
            _clean_cf_pre,
            body_html,
            flags=re.IGNORECASE,
        )

        # Convert Codeforces $$$...$$$ delimiters to KaTeX $$...$$ (display) and $...$ (inline)
        body_html = re.sub(r"\${6}([\s\S]*?)\${6}", lambda m: f"$$ {m.group(1).strip()} $$", body_html)
        body_html = re.sub(r"\${3}([\s\S]*?)\${3}", lambda m: f"${m.group(1).strip()}$", body_html)

        # Clean stray blank spacer paragraphs CF leaves at the bottom
        body_html = re.sub(r"<p>\s*(?:&nbsp;)?\s*</p>", "", body_html, flags=re.IGNORECASE)
        body_html = sanitize_statement_html(body_html)

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>{html_lib.escape(title)}</title>
{build_katex_head_tags(include_autorender=True, indent="  ")}
  <script>
    document.addEventListener("DOMContentLoaded", function() {{
      if (window.renderMathInElement) {{
        window.renderMathInElement(document.body, {{
          delimiters: [
            {{left: "$$", right: "$$", display: true}},
            {{left: "\\\\[", right: "\\\\]", display: true}},
            {{left: "$", right: "$", display: false}},
            {{left: "\\\\(", right: "\\\\)", display: false}}
          ],
          throwOnError: false,
          strict: false
        }});
      }}
    }});
  </script>
</head>
<body>
  <main class="statement-container">{body_html}</main>
</body>
</html>"""

    def _raw_text_to_html_and_samples(
        self,
        title: str,
        raw_text: str,
        platform: str = "codeforces",
    ) -> tuple[str, list[dict[str, str]]]:
        """
        Converts pasted Codeforces/AtCoder/CodeChef/CSES plain text (e.g. Ctrl+A -> Ctrl+C from browser)
        into clean semantic HTML with KaTeX math rendering AND extracts sample pairs automatically.
        """
        lines = [ln.rstrip() for ln in (raw_text or "").splitlines()]
        samples: list[dict[str, str]] = []
        eff_platform = (platform or "codeforces").strip().lower()
        text_norm = "\n".join(lines)

        # 1. AtCoder: Sample Input N / Sample Output N
        if eff_platform == "atcoder" or re.search(r"(?:^|\n)\s*Sample\s+Input\s+\d+", text_norm, re.IGNORECASE):
            ac_in_map: dict[int, str] = {}
            ac_out_map: dict[int, str] = {}
            ac_pat = re.compile(
                r"(?:^|\n)\s*Sample\s+(Input|Output)\s+(\d+)(?:\s*Copy)?\s*\n([\s\S]*?)(?=\n\s*(?:Sample\s+(?:Input|Output)\s+\d+|Constraints|Notes?|Problem\s+Statement)\b|\Z)",
                re.IGNORECASE,
            )
            for m in ac_pat.finditer(text_norm):
                kind = m.group(1).lower()
                idx = int(m.group(2))
                blk = self._strip_copy_lines(m.group(3))
                if kind == "input":
                    ac_in_map[idx] = blk
                else:
                    ac_out_map[idx] = blk
            for idx in sorted(ac_in_map.keys()):
                if idx in ac_out_map and ac_in_map[idx]:
                    samples.append({"input": ac_in_map[idx] + "\n", "output": ac_out_map[idx] + "\n"})

        # 2. CodeChef: Sample N: / Input / Output
        if not samples and (eff_platform == "codechef" or re.search(r"(?:^|\n)\s*Sample\s+\d+\s*:", text_norm, re.IGNORECASE)):
            cc_pat = re.compile(
                r"(?:^|\n)\s*Sample\s+\d+\s*:?\s*\n\s*Input\s*:?(?:\s*Copy)?\s*\n([\s\S]*?)\n\s*Output\s*:?(?:\s*Copy)?\s*\n([\s\S]*?)(?=\n\s*(?:Sample\s+\d+|Explanation|Subtasks?|Constraints|Note)\b|\Z)",
                re.IGNORECASE,
            )
            for m in cc_pat.finditer(text_norm):
                in_blk = self._strip_copy_lines(m.group(1))
                out_blk = self._strip_copy_lines(m.group(2))
                if in_blk:
                    samples.append({"input": in_blk + "\n", "output": (out_blk + "\n") if out_blk else ""})

        # 3. Codeforces / Generic: Input(Copy) / Output(Copy)
        if not samples:
            pair_pattern = re.compile(
                r"(?:^|\n)\s*Input\s*:?(?:\s*Copy)?\s*\n([\s\S]*?)\n\s*Output\s*:?(?:\s*Copy)?\s*\n([\s\S]*?)(?=\n\s*(?:Input\s*:?(?:\s*Copy)?|Note|Examples?|Explanation|Constraints|Subtasks?)\s*(?:\n|$)|\Z)",
                re.IGNORECASE,
            )
            for m in pair_pattern.finditer(text_norm):
                in_blk = self._strip_copy_lines(m.group(1))
                out_blk = self._strip_copy_lines(m.group(2))
                if in_blk:
                    samples.append({"input": in_blk + "\n", "output": (out_blk + "\n") if out_blk else ""})

        # Trim noisy navigation header before actual statement if pasted whole page
        start_idx = 0
        for idx, ln in enumerate(lines):
            low_ln = ln.lower()
            if "memory limit per test" in low_ln or "standard input" in low_ln:
                start_idx = max(0, idx - 2)
                break
            if low_ln.strip() in ("problem statement", "time limit:") and idx > 0:
                start_idx = idx
                break

        section_heads = {
            "problem statement", "input", "output", "input:", "output:",
            "example", "examples", "note", "notes", "constraints",
            "explanation", "subtasks", "input format", "output format",
        }
        html_parts = [f"<h1>{html_lib.escape(title)}</h1>"]
        for ln in lines[start_idx:]:
            stripped = ln.strip()
            if not stripped:
                continue
            low = stripped.lower()
            if low in section_heads:
                html_parts.append(f"<h2>{html_lib.escape(stripped)}</h2>")
            elif low in ("inputcopy", "outputcopy"):
                lbl = "Input" if low.startswith("input") else "Output"
                html_parts.append(f"<h3>{lbl}</h3>")
            elif stripped.startswith("time limit per test") or stripped.startswith("memory limit per test"):
                html_parts.append(f"<p><em>{html_lib.escape(stripped)}</em></p>")
            else:
                conv = re.sub(r"\${6}([\s\S]*?)\${6}", lambda m: f"$$ {m.group(1).strip()} $$", stripped)
                conv = re.sub(r"\${3}([\s\S]*?)\${3}", lambda m: f"${m.group(1).strip()}$", conv)
                html_parts.append(f"<p>{html_lib.escape(conv)}</p>")

        doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>{html_lib.escape(title)}</title>
{build_katex_head_tags(include_autorender=True, indent="  ")}
  <script>
    document.addEventListener("DOMContentLoaded", function() {{
      if (window.renderMathInElement) {{
        window.renderMathInElement(document.body, {{
          delimiters: [
            {{left: "$$", right: "$$", display: true}},
            {{left: "\\\\[", right: "\\\\]", display: true}},
            {{left: "$", right: "$", display: false}},
            {{left: "\\\\(", right: "\\\\)", display: false}}
          ],
          throwOnError: false,
          strict: false
        }});
      }}
    }});
  </script>
</head>
<body>
  <main class="statement-container">
    {''.join(html_parts)}
  </main>
</body>
</html>"""
        return doc, samples

    def _find_problems_by_url(self, url: str) -> list[tuple[str, ProblemMeta]]:
        """Matches an imported URL (Codeforces, AtCoder, CodeChef, or CSES) across linked practice sheets."""
        u = (url or "").strip()
        cf_cid: Optional[str] = None
        cf_idx: Optional[str] = None
        ac_task: Optional[str] = None
        cc_code: Optional[str] = None

        m1 = re.search(r"codeforces\.com/(?:contest|problemset/problem)/(\d+)/([A-Za-z0-9]+)", u, re.IGNORECASE)
        if m1:
            cf_cid, cf_idx = m1.group(1), m1.group(2).upper()
        else:
            m2 = re.search(r"codeforces\.com/problemset/problem/(\d+)/([A-Za-z0-9]+)", u, re.IGNORECASE)
            if m2:
                cf_cid, cf_idx = m2.group(1), m2.group(2).upper()

        m_ac = re.search(r"atcoder\.jp/contests/[A-Za-z0-9_\-]+/tasks/([A-Za-z0-9_\-]+)", u, re.IGNORECASE)
        if m_ac:
            ac_task = m_ac.group(1).lower()

        m_cc = re.search(r"codechef\.com/(?:[A-Za-z0-9_\-]+/)?problems/([A-Za-z0-9_\-]+)", u, re.IGNORECASE)
        if m_cc:
            cc_code = m_cc.group(1).upper()

        hits: list[tuple[str, ProblemMeta]] = []
        for sheet in self.list_sheets():
            for p in sheet.problems:
                pid_low = p.problem_id.lower()
                if cf_cid and cf_idx and p.cf_contest_id == cf_cid and (p.cf_index or "").upper() == cf_idx:
                    hits.append((sheet.contest_id, p))
                elif u and p.external_url and u.rstrip("/").lower() == p.external_url.rstrip("/").lower():
                    hits.append((sheet.contest_id, p))
                elif ac_task and (pid_low == ac_task or pid_low.endswith(f"_{ac_task}")):
                    hits.append((sheet.contest_id, p))
                elif cc_code and (p.problem_id.upper() == cc_code or p.short_name.upper() == cc_code):
                    hits.append((sheet.contest_id, p))
        return hits

    def save_imported_statement(
        self,
        contest_id: Optional[str],
        problem_id: Optional[str],
        payload: ImportStatementRequest,
    ) -> FetchStatementResult:
        """
        Persists browser-imported HTML or pasted text statement + extracted sample test cases
        permanently inside practice_cache/. Supports auto-matching by URL when contest_id/problem_id omitted.
        """
        self.ensure_scanned()
        targets: list[tuple[str, ProblemMeta]] = []
        if contest_id and problem_id:
            sheet = self.get_sheet(contest_id)
            if sheet:
                p = next((x for x in sheet.problems if x.problem_id == problem_id), None)
                if p:
                    targets.append((contest_id, p))
        if not targets and payload.url:
            targets = self._find_problems_by_url(payload.url)

        if not targets:
            raise FileNotFoundError("Could not match any linked practice problem for this import.")

        first_cid, first_prob = targets[0]
        raw_html = (payload.statement_html or "").strip()
        raw_text = (payload.raw_text or "").strip()
        extracted_samples: list[dict[str, str]] = [
            {"input": s.input, "output": s.output} for s in (payload.samples or []) if (s.input or "").strip()
        ]

        platform = self._detect_import_platform(payload.url, raw_html, raw_text)
        if raw_html:
            # Extract sample tests cleanly if bookmarklet didn't pass explicit samples array
            if not extracted_samples:
                if platform == "atcoder":
                    extracted_samples = self._extract_atcoder_samples_from_html(raw_html)
                elif platform == "codechef":
                    extracted_samples = self._extract_codechef_samples_from_html(raw_html)
                if not extracted_samples:
                    inputs = re.findall(r'<div\s+class=["\']input["\'][^>]*>[\s\S]*?<pre[^>]*>([\s\S]*?)</pre>', raw_html, re.IGNORECASE)
                    outputs = re.findall(r'<div\s+class=["\']output["\'][^>]*>[\s\S]*?<pre[^>]*>([\s\S]*?)</pre>', raw_html, re.IGNORECASE)
                    if inputs and outputs and len(inputs) == len(outputs):
                        for raw_in, raw_out in zip(inputs, outputs):
                            ci = self._clean_pre_text(raw_in).strip() + "\n"
                            co = self._clean_pre_text(raw_out).strip() + "\n"
                            extracted_samples.append({"input": ci, "output": co})

            doc_html = self.normalize_cf_statement_html(
                raw_html,
                title=payload.title or first_prob.name,
                platform=platform,
            )
        elif raw_text:
            doc_html, text_samples = self._raw_text_to_html_and_samples(
                payload.title or first_prob.name,
                raw_text,
                platform=platform,
            )
            if not extracted_samples:
                extracted_samples = text_samples
        else:
            raise ValueError("Please provide statement HTML, copied question text, or sample tests.")

        total_added = 0
        for cid, prob in targets:
            cache_prob_dir = self.get_cache_problem_dir(cid, prob.problem_id)
            cache_prob_dir.mkdir(parents=True, exist_ok=True)
            (cache_prob_dir / "statement.html").write_text(doc_html, encoding="utf-8")

            if extracted_samples:
                sample_dir = cache_prob_dir / "data" / "sample"
                sample_dir.mkdir(parents=True, exist_ok=True)
                for idx, smp in enumerate(extracted_samples, start=1):
                    in_txt = (smp["input"] or "").rstrip("\n") + "\n"
                    out_txt = (smp["output"] or "").rstrip("\n") + "\n"
                    (sample_dir / f"{idx}.in").write_text(in_txt, encoding="utf-8")
                    (sample_dir / f"{idx}.ans").write_text(out_txt, encoding="utf-8")
                    if cid == first_cid:
                        total_added += 1

        self.rescan_all()
        updated_sheet = self.get_sheet(first_cid)
        updated_prob = next((p for p in updated_sheet.problems if p.problem_id == first_prob.problem_id), first_prob) if updated_sheet else first_prob

        return FetchStatementResult(
            success=True,
            enriched_metadata=True,
            statement_fetched=True,
            samples_added=total_added,
            cf_blocked=False,
            message=f"Saved question statement for {len(targets)} matching problem(s) with {total_added} sample test(s).",
            problem=updated_prob,
        )

    def sync_cf_user_verdicts(self, handle: str) -> CfVerdictSyncResponse:
        """
        Queries official Codeforces user.status REST API (HTTP 200) to find all problems
        the user has solved (verdict == 'OK') and maps them onto linked Codeforces sheets.
        """
        clean_handle = (handle or "").strip()
        if not clean_handle:
            return CfVerdictSyncResponse(success=False, handle="", message="Please enter your Codeforces handle.")
        if not _CF_HANDLE_RE.match(clean_handle):
            return CfVerdictSyncResponse(success=False, handle=clean_handle, message="Invalid Codeforces handle format.")

        # Persist handle cleanly
        self.save_settings(PracticeSettings(cf_handle=clean_handle))
        self.ensure_scanned()

        api_url = f"https://codeforces.com/api/user.status?handle={urllib.request.quote(clean_handle, safe='')}&from=1&count=2500"
        try:
            raw = _safe_read_https(
                api_url,
                ALLOWED_CF_HOSTS,
                headers={"User-Agent": "LocalCPJudge/1.0"},
                timeout=15,
            ).decode("utf-8", errors="replace")
            payload = json.loads(raw)
        except urllib.error.HTTPError as exc:
            return CfVerdictSyncResponse(
                success=False,
                handle=clean_handle,
                message=f"Codeforces API returned HTTP {exc.code} for handle '{clean_handle}'.",
            )
        except Exception as exc:
            return CfVerdictSyncResponse(
                success=False,
                handle=clean_handle,
                message=f"Network error contacting Codeforces API: {exc}",
            )

        if payload.get("status") != "OK":
            return CfVerdictSyncResponse(
                success=False,
                handle=clean_handle,
                message=payload.get("comment") or "Codeforces handle lookup failed.",
            )

        solved_by_cf_key: dict[str, dict[str, Any]] = {}
        for sub in payload.get("result", []):
            if sub.get("verdict") != "OK":
                continue
            pr = sub.get("problem") or {}
            cid = pr.get("contestId")
            idx = str(pr.get("index") or "").upper()
            if cid and idx:
                key = f"{cid}{idx}"
                if key not in solved_by_cf_key:
                    solved_by_cf_key[key] = {
                        "submission_id": int(sub.get("id") or 0),
                        "contest_id": str(cid),
                        "lang": str(sub.get("programmingLanguage") or ""),
                        "time_ms": int(sub.get("timeConsumedMillis") or 0),
                        "memory_kb": int(sub.get("memoryConsumedBytes", 0) // 1024),
                    }

        matched: list[CfSolvedProblemItem] = []
        for sheet in self.list_sheets():
            for p in sheet.problems:
                if p.cf_contest_id and p.cf_index:
                    k = f"{p.cf_contest_id}{p.cf_index.upper()}"
                    hit = solved_by_cf_key.get(k)
                    if hit:
                        sub_id = hit["submission_id"]
                        sub_url = f"https://codeforces.com/contest/{hit['contest_id']}/submission/{sub_id}"
                        matched.append(
                            CfSolvedProblemItem(
                                contest_id=sheet.contest_id,
                                problem_id=p.problem_id,
                                cf_key=k,
                                submission_id=sub_id,
                                submission_url=sub_url,
                                lang=hit["lang"],
                                time_consumed_ms=hit["time_ms"],
                                memory_consumed_kb=hit["memory_kb"],
                            )
                        )

        return CfVerdictSyncResponse(
            success=True,
            handle=clean_handle,
            total_cf_solved_keys=len(solved_by_cf_key),
            matched_problems=matched,
            message=f"Found {len(matched)} accepted Codeforces submissions for '{clean_handle}' across your practice sheets!",
        )

    def render_practice_action_banner(self, contest: ContestMeta, prob: ProblemMeta) -> str:
        """Compact action bar injected above cached HTML statements for practice problems."""
        ext_link = ""
        submit_btn = ""
        if prob.external_url:
            lbl = "Codeforces" if prob.platform == "codeforces" else ("CSES" if prob.platform == "cses" else "External")
            ext_link = (
                f'<a class="p-bar-btn" href="{html_lib.escape(prob.external_url)}" '
                f'target="_blank" rel="noopener">Open {lbl} &#8599;</a>'
            )
        if prob.cf_submit_url or prob.external_url:
            lbl_sub = "Submit CF" if prob.platform == "codeforces" else ("Submit CSES" if prob.platform == "cses" else "Submit Ext")
            submit_btn = (
                f'<button type="button" data-action="submit-practice-external" data-contest-id="{html_lib.escape(contest.contest_id)}" data-problem-id="{html_lib.escape(prob.problem_id)}" '
                f'style="background:#10b981;color:#052e16;font-weight:600;border:1px solid #34d399;border-radius:6px;padding:4px 10px;font-size:12px;cursor:pointer;">{lbl_sub} &#8599;</button>'
            )
        rating_pill = f'<span class="p-bar-pill p-bar-rate">{prob.rating}</span>' if prob.rating else ""
        return f"""
        <div class="practice-top-action-bar" style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;padding:8px 12px;background:#262626;border:1px solid rgba(255,255,255,0.08);border-radius:8px;margin-bottom:16px;font-size:12.5px;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span style="color:#2CBA5C;font-weight:600;">{html_lib.escape(contest.title)}</span>
            {rating_pill}
            <span style="color:#a1a1aa;">Copy-on-edit &bull; Original untouched</span>
          </div>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            {submit_btn}
            {ext_link}
            <button type="button" data-action="open-practice-importer" data-contest-id="{html_lib.escape(contest.contest_id)}" data-problem-id="{html_lib.escape(prob.problem_id)}" style="background:#333333;color:#e4e4e7;border:1px solid rgba(255,255,255,0.12);border-radius:6px;padding:4px 10px;font-size:12px;cursor:pointer;">Re-Import / Paste</button>
          </div>
        </div>
        """

    def render_practice_overview_html(
        self,
        contest: ContestMeta,
        prob: ProblemMeta,
        sample_tests: list[TestCaseInfo],
        csp_nonce: str = "",
        initial_light: bool = False,
    ) -> str:
        """
        Generates an interactive Obsidian Dark HTML overview card when no cached statement exists yet,
        with direct Codeforces/CSES links, Fetch button, and Paste/Bookmarklet importer trigger.
        """
        nonce_attr = f' nonce="{html_lib.escape(csp_nonce)}"' if csp_nonce else ""
        light_js = "true" if initial_light else "false"
        title_esc = html_lib.escape(prob.name)
        sheet_esc = html_lib.escape(contest.title)
        root_esc = html_lib.escape(prob.practice_root or "")
        platform_label = {
            "codeforces": "Codeforces",
            "cses": "CSES Problemset",
            "local": "Local Practice",
        }.get(prob.platform, "Practice")

        rating_html = f'<span class="p-badge p-rating">Rating: {prob.rating}</span>' if prob.rating else ""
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
        if prob.platform == "cses":
            fetch_btn_html = (
                f'<button type="button" id="btn-inline-fetch-cf" class="p-action-btn p-action-secondary" '
                f'data-action="fetch-practice-statement" data-contest-id="{html_lib.escape(contest.contest_id)}" data-problem-id="{html_lib.escape(prob.problem_id)}">Fetch CSES Statement</button>'
            )
        elif prob.platform == "codeforces":
            fetch_btn_html = (
                f'<button type="button" id="btn-inline-fetch-cf" class="p-action-btn p-action-secondary" '
                f'data-action="fetch-practice-statement" data-contest-id="{html_lib.escape(contest.contest_id)}" data-problem-id="{html_lib.escape(prob.problem_id)}">Sync CF Info</button>'
            )

        import_btn_html = (
            f'<button type="button" class="p-action-btn p-action-secondary" '
            f'data-action="open-practice-importer" data-contest-id="{html_lib.escape(contest.contest_id)}" data-problem-id="{html_lib.escape(prob.problem_id)}">'
            f'Import / Paste Statement &amp; Bookmarklet</button>'
        )

        notice_html = ""
        if prob.platform == "codeforces":
            notice_html = (
                '<div class="p-notice-box">'
                '<strong>Why isn\'t the Codeforces statement auto-scraped?</strong> '
                'Codeforces gates HTML pages behind Cloudflare (HTTP 403) for local scrapers. '
                'Click <em>Open on Codeforces</em> in your browser and hit the <strong>1-Click Bookmarklet</strong> (or <strong>Import / Paste Statement</strong>) once to save the full statement &amp; samples permanently offline.'
                '</div>'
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
                      <div class="p-sample-title">Sample Case #{idx} <span class="p-sample-src">(from .cph / Cache)</span></div>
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
              <p>Import via the Bookmarklet / Paste Statement button above, or add custom test cases in the bottom Console &rarr; <em>Custom Input / Save to My Tests</em>.</p>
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
      padding: 18px 22px 36px;
      background: #1A1A1A;
      color: #e4e4e7;
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
      font-size: 14.5px;
      line-height: 1.65;
    }}
    .p-header {{ border-bottom: 1px solid #27272a; padding-bottom: 16px; margin-bottom: 16px; }}
    .p-meta-row {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }}
    .p-badge {{
      display: inline-flex; align-items: center; padding: 3px 9px; border-radius: 999px;
      font-size: 12px; font-weight: 600; background: #18181b; border: 1px solid #27272a; color: #a1a1aa;
    }}
    .p-platform {{ color: #60a5fa; border-color: rgba(59, 130, 246, 0.35); background: rgba(59, 130, 246, 0.12); }}
    .p-rating {{ color: #fbbf24; border-color: rgba(245, 158, 11, 0.35); background: rgba(245, 158, 11, 0.12); }}
    .p-readonly {{ color: #34d399; border-color: rgba(16, 185, 129, 0.35); background: rgba(16, 185, 129, 0.10); }}
    h1 {{ margin: 0 0 8px 0; font-size: 22px; font-weight: 700; color: #fafafa; }}
    .p-limits {{ font-size: 13px; color: #a1a1aa; margin-bottom: 10px; }}
    .p-actions {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }}
    .p-action-btn {{
      display: inline-flex; align-items: center; gap: 6px; padding: 7px 13px; border-radius: 7px;
      font-size: 13px; font-weight: 600; text-decoration: none; cursor: pointer; border: 1px solid transparent;
    }}
    .p-action-primary {{ background: #2563eb; color: #ffffff; }}
    .p-action-primary:hover {{ background: #1d4ed8; }}
    .p-action-secondary {{ background: #18181b; border-color: #3f3f46; color: #e4e4e7; }}
    .p-action-secondary:hover {{ background: #27272a; }}
    .p-status-note {{ margin-top: 10px; font-size: 12.5px; color: #93c5fd; display: none; }}
    .p-tags-row {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }}
    .p-tag {{ font-size: 11.5px; padding: 2px 8px; border-radius: 5px; background: #18181b; border: 1px solid #27272a; color: #d4d4d8; }}
    .p-notice-box {{
      background: rgba(59, 130, 246, 0.08); border: 1px solid rgba(59, 130, 246, 0.25);
      border-radius: 8px; padding: 10px 14px; margin-bottom: 14px; font-size: 13px; color: #cbd5e1;
    }}
    .p-info-box {{
      background: #262626; border: 1px solid rgba(255,255,255,0.08); border-radius: 8px;
      padding: 12px 14px; margin-bottom: 16px; font-size: 13px; color: #a1a1aa;
    }}
    .p-info-box ul {{ margin: 6px 0 0 18px; padding: 0; }}
    .p-info-box code {{
      color: #e4e4e7; background: #333333; padding: 1px 5px; border-radius: 4px;
      font-family: 'JetBrains Mono', monospace; font-size: 12px;
    }}
    .p-sample-card {{ background: #262626; border: 1px solid rgba(255,255,255,0.08); border-radius: 8px; padding: 12px 14px; margin-bottom: 14px; }}
    .p-sample-title {{ font-weight: 600; font-size: 13.5px; color: #f4f4f5; margin-bottom: 10px; }}
    .p-sample-src {{ font-weight: 400; color: #71717a; font-size: 12px; }}
    .p-sample-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }}
    .p-io-label {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: #a1a1aa; margin-bottom: 4px; }}
    .p-io-pre {{
      margin: 0; padding: 10px; background: #1E1E1E; border: 1px solid rgba(255,255,255,0.08); border-radius: 6px;
      font-family: 'JetBrains Mono', monospace; font-size: 13px; color: #e4e4e7; white-space: pre-wrap; word-break: break-word;
    }}
    .p-empty-samples {{
      background: #262626; border: 1px dashed rgba(255,255,255,0.16); border-radius: 8px; padding: 16px; color: #a1a1aa; font-size: 13.5px;
    }}
    html[data-statement-theme="light"] body {{ background: #FFFFFF; color: #0F172A; }}
    html[data-statement-theme="light"] h1 {{ color: #0F172A; }}
    html[data-statement-theme="light"] .p-header {{ border-bottom-color: #E2E8F0; }}
    html[data-statement-theme="light"] .p-badge {{ background: #F1F5F9; border-color: #CBD5E1; color: #334155; }}
    html[data-statement-theme="light"] .p-info-box,
    html[data-statement-theme="light"] .p-sample-card,
    html[data-statement-theme="light"] .p-empty-samples {{ background: #F8FAFC; border-color: #CBD5E1; color: #334155; }}
    html[data-statement-theme="light"] .p-io-pre {{ background: #FFFFFF; border-color: #CBD5E1; color: #0F172A; }}
    html[data-statement-theme="light"] .p-sample-title {{ color: #0F172A; }}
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
      {import_btn_html}
    </div>
    <div id="cf-sync-status" class="p-status-note"></div>
  </div>

  {notice_html}

  <div class="p-info-box">
    <div><strong>Source Folder (Read-Only):</strong> <code>{root_esc}</code></div>
    <div><strong>Indexed Solution Files:</strong></div>
    <ul>{src_list_html}</ul>
  </div>

  {samples_html}

  <script{nonce_attr}>
    if ({light_js}) document.documentElement.setAttribute("data-statement-theme", "light");
    window.addEventListener("message", function (evt) {{
      if (evt.source !== window.parent || !evt.data) return;
      if (evt.data.type === "sync_statement_theme") {{
        document.documentElement.setAttribute("data-statement-theme", evt.data.isLight ? "light" : "dark");
      }}
    }});
    document.addEventListener("click", function (evt) {{
      const btn = evt.target && evt.target.closest ? evt.target.closest("[data-action]") : null;
      if (!btn) return;
      const action = btn.getAttribute("data-action");
      const cid = btn.getAttribute("data-contest-id") || "";
      const pid = btn.getAttribute("data-problem-id") || "";
      if (action === "open-practice-importer") {{
        window.parent.postMessage({{ type: "open_practice_importer", contestId: cid, problemId: pid }}, "*");
      }} else if (action === "submit-practice-external") {{
        window.parent.postMessage({{ type: "submit_practice_external", contestId: cid, problemId: pid }}, "*");
      }} else if (action === "fetch-practice-statement") {{
        const status = document.getElementById("cf-sync-status");
        btn.disabled = true;
        btn.textContent = "Syncing...";
        if (status) {{
          status.style.display = "block";
          status.textContent = "Fetching from external judge...";
        }}
        window.parent.postMessage({{ type: "fetch_practice_statement", contestId: cid, problemId: pid }}, "*");
      }}
    }});
  </script>
</body>
</html>
"""
