"""Unified OWASP Top 10:2021 Security Regression Suite (A01 - A10) for Local CP Judge."""
from __future__ import annotations

import http.cookiejar
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

import uvicorn

import app.main as main_mod
from app.auth import LocalAuthManager
from app.parser import _safe_extract_zip, extract_and_parse_contest, parse_contest_dir
from app.practice import ALLOWED_CF_HOSTS, PracticeRegistry, _SafeRedirectHandler, _safe_read_https
from app.runner import MAX_CHILD_OUTPUT_BYTES, _build_sandboxed_env
from app.sanitizer import KATEX_CSS_SRI, KATEX_CSS_URL, sanitize_statement_html
from app.security_log import configure_security_audit_logger, security_logger
from scripts.sync_vendor_assets import verify_manifest


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _http_call(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    raw_body: bytes | None = None,
    headers: dict[str, str] | None = None,
    opener: urllib.request.OpenerDirector | None = None,
    timeout: int = 20,
) -> tuple[int, str, dict[str, str]]:
    data = raw_body
    req_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req_headers.setdefault("Connection", "close")
    req = urllib.request.Request(base_url + path, data=data, headers=req_headers, method=method)
    do_open = opener.open if opener else urllib.request.urlopen
    try:
        with do_open(req, timeout=timeout) as resp:
            return (
                resp.status,
                resp.read().decode("utf-8", errors="replace"),
                {k.lower(): v for k, v in resp.headers.items()},
            )
    except urllib.error.HTTPError as exc:
        return (
            exc.code,
            exc.read().decode("utf-8", errors="replace"),
            {k.lower(): v for k, v in exc.headers.items()},
        )


def _make_browser_session(base_url: str) -> tuple[urllib.request.OpenerDirector, http.cookiejar.CookieJar, str]:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    sc, _, _ = _http_call(base_url, "/api/auth/me", opener=opener)
    _require(sc == 200, f"GET /api/auth/me failed with {sc}")
    csrf_tok = next((c.value for c in jar if c.name == "cp_csrf_token"), "")
    _require(bool(csrf_tok), "Expected cp_csrf_token cookie on /api/auth/me")
    return opener, jar, csrf_tok


def _assert_security_headers(headers: dict[str, str], label: str) -> None:
    _require(headers.get("x-content-type-options") == "nosniff", f"Missing nosniff on {label}")
    _require(headers.get("x-frame-options") == "SAMEORIGIN", f"Missing X-Frame-Options on {label}")
    _require(
        headers.get("referrer-policy") == "strict-origin-when-cross-origin",
        f"Missing Referrer-Policy on {label}",
    )
    _require("camera=()" in (headers.get("permissions-policy") or ""), f"Missing Permissions-Policy on {label}")


def _multipart_upload(
    base_url: str,
    path: str,
    filename: str,
    content: bytes,
    headers: dict[str, str] | None = None,
) -> tuple[int, str, dict[str, str]]:
    boundary = "----OwaspTestBoundary7f8a9b"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    hdrs = dict(headers or {})
    hdrs["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    return _http_call(base_url, path, method="POST", raw_body=body, headers=hdrs)


def run_suite() -> int:
    tmp_root = Path(tempfile.mkdtemp(prefix="owasp_top10_suite_"))
    orig_auth = main_mod.auth_manager
    orig_user_ws_root = main_mod.USER_WORKSPACES_ROOT
    orig_ws_root = main_mod.WORKSPACES_ROOT

    for h in list(security_logger.handlers):
        security_logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass

    test_ws_root = tmp_root / "user_workspaces"
    test_auth_dir = tmp_root / ".local_auth"
    audit_log_path = configure_security_audit_logger(test_auth_dir, "security_audit.log")
    main_mod.USER_WORKSPACES_ROOT = test_ws_root
    main_mod.auth_manager = LocalAuthManager(test_ws_root, auth_data_dir=test_auth_dir)

    if not any(getattr(r, "path", None) == "/api/_owasp_test_error" for r in main_mod.app.routes):
        @main_mod.app.get("/api/_owasp_test_error")
        def _owasp_test_error_route():
            raise RuntimeError("INTERNAL_SECRET_TRACE_SHOULD_NOT_LEAK")

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(main_mod.app, host="127.0.0.1", port=port, log_level="warning"))
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()

    try:
        for _ in range(50):
            try:
                sc, _, _ = _http_call(base_url, "/healthz")
                if sc == 200:
                    break
            except Exception:
                time.sleep(0.15)
        else:
            raise RuntimeError("Ephemeral OWASP test server failed to start.")

        sc, contests_raw, _ = _http_call(base_url, "/api/contests")
        _require(sc == 200, f"GET /api/contests failed: {sc}")
        contests = json.loads(contests_raw)
        target_contest = next((c for c in contests if not c.get("is_practice") and c.get("problems")), contests[0])
        cid = target_contest["contest_id"]
        pid = target_contest["problems"][0]["problem_id"]

        # ------------------------------------------------------------------
        # A01: Broken Access Control
        # ------------------------------------------------------------------
        _require(LocalAuthManager.sanitize_guest_scope_id("usr_0123456789abcdef") is None, "A01 user-scope spoofing allowed")
        _require(LocalAuthManager.sanitize_guest_scope_id("admin") is None, "A01 reserved scope allowed")
        _require(_http_call(base_url, "/api/problems/15oct-contest/bad..id/code")[0] == 400, "A01 path traversal accepted")

        practice_reg = PracticeRegistry(APP_ROOT)
        try:
            practice_reg.get_cache_problem_dir("practice--sheet", "../escape")
            raise AssertionError("A01 practice cache escape succeeded")
        except ValueError:
            pass

        _require(
            _http_call(base_url, "/api/system/status", headers={"Host": "evil.attacker.com"})[0] == 403,
            "A01 Host spoof accepted",
        )
        _require(
            _http_call(base_url, "/api/auth/logout", method="POST", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403,
            "A01 cross-site POST accepted",
        )
        _require(
            _http_call(base_url, "/api/auth/logout", method="POST", headers={"Origin": "https://evil.example"})[0] == 403,
            "A01 foreign Origin POST accepted",
        )
        _require(
            _http_call(
                base_url,
                "/api/auth/logout",
                method="POST",
                headers={"Cookie": "cp_csrf_token=fake", "X-CSRF-Token": "wrong", "Origin": "http://127.0.0.1"},
            )[0] == 403,
            "A01 missing/invalid CSRF accepted",
        )
        _require(
            _http_call(
                base_url,
                "/api/practice/import-from-url",
                method="POST",
                payload={"raw_text": "test"},
                headers={"Origin": "https://codeforces.com", "X-Import-Token": "invalid-token"},
            )[0] == 403,
            "A01 invalid bookmarklet token accepted",
        )
        for allowed_origin in ("https://atcoder.jp", "https://www.codechef.com", "https://codechef.com"):
            opt_sc, _, opt_hdrs = _http_call(
                base_url,
                "/api/practice/import-from-url",
                method="OPTIONS",
                headers={
                    "Origin": allowed_origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Private-Network": "true",
                },
            )
            _require(
                opt_sc == 200 and opt_hdrs.get("access-control-allow-origin") == allowed_origin,
                f"A01 bookmarklet OPTIONS preflight failed for {allowed_origin}: {opt_sc}",
            )
            _require(
                _http_call(
                    base_url,
                    "/api/practice/import-from-url",
                    method="POST",
                    payload={"raw_text": "test"},
                    headers={"Origin": allowed_origin, "X-Import-Token": "invalid-token"},
                )[0] == 403,
                f"A01 invalid bookmarklet token accepted from {allowed_origin}",
            )
        _require(
            _http_call(
                base_url,
                "/api/practice/import-from-url",
                method="OPTIONS",
                headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
            )[0] == 403,
            "A01 disallowed bookmarklet OPTIONS origin accepted",
        )
        _require(
            _http_call(base_url, "/api/practice/bookmarklet-token", headers={"X-Forwarded-For": "1.2.3.4"})[0] == 403,
            "A01 proxied bookmarklet token request allowed",
        )
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/open-external",
                method="POST",
                payload={"target": "explorer"},
                headers={"X-Forwarded-For": "1.2.3.4"},
            )[0] == 403,
            "A01 proxied open-external allowed",
        )

        # Cross-user state & code isolation + blocked usr_* migration
        opener_a, jar_a, csrf_a = _make_browser_session(base_url)
        opener_b, jar_b, csrf_b = _make_browser_session(base_url)
        pw_shared = "StrongPassw0rd#1"

        sc, _, _ = _http_call(
            base_url,
            "/api/auth/signup",
            method="POST",
            payload={"username": "owasp_user_a", "password": pw_shared, "migrate_guest_session_id": "usr_0000111122223333"},
            headers={"X-CSRF-Token": csrf_a},
            opener=opener_a,
        )
        _require(sc == 403, f"A01 migration of usr_* ID should return 403, got {sc}")

        sc, signup_a_raw, hdrs_a = _http_call(
            base_url,
            "/api/auth/signup",
            method="POST",
            payload={"username": "owasp_user_a", "password": pw_shared},
            headers={"X-CSRF-Token": csrf_a},
            opener=opener_a,
        )
        _require(sc == 200, f"A01 signup user A failed: {sc} {signup_a_raw}")
        sc, signup_b_raw, hdrs_b = _http_call(
            base_url,
            "/api/auth/signup",
            method="POST",
            payload={"username": "owasp_user_b", "password": pw_shared},
            headers={"X-CSRF-Token": csrf_b},
            opener=opener_b,
        )
        _require(sc == 200, f"A01 signup user B failed: {sc} {signup_b_raw}")

        user_a_id = json.loads(signup_a_raw)["user"]["user_id"]
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/code",
                method="PUT",
                payload={"lang": "python", "code": "# user-a-private"},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 200,
            "A01 save user A code failed",
        )
        # Try spoofing X-Session-Id=user_a_id without cookie -> must NOT read/modify user A code
        sc_spoof, body_spoof, _ = _http_call(
            base_url,
            f"/api/problems/{cid}/{pid}/code?lang=python",
            headers={"X-Session-Id": user_a_id},
        )
        _require(sc_spoof == 200 and "# user-a-private" not in body_spoof, "A01 user workspace leaked via spoofed header")

        _require(
            _http_call(
                base_url,
                "/api/user/state",
                method="PUT",
                payload={"theme": "light"},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 200,
            "A01 save user A state failed",
        )
        sc_sb, body_sb, _ = _http_call(base_url, "/api/user/state", opener=opener_b)
        _require(sc_sb == 200 and json.loads(body_sb).get("theme") != "light", "A01 user A state leaked to user B")

        # Cross-user custom checker isolation & CSRF requirement
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/checker",
                method="PUT",
                payload={"lang": "python", "convention": "standard", "enabled": True, "code": "import sys\nsys.exit(0)\n"},
                opener=opener_a,
            )[0] == 403,
            "A01 custom checker PUT without CSRF accepted",
        )
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/checker",
                method="PUT",
                payload={"lang": "python", "convention": "standard", "enabled": True, "code": "# user-a-secret-checker\nimport sys\nsys.exit(0)\n"},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 200,
            "A01 user A custom checker save failed",
        )
        sc_cb, body_cb, _ = _http_call(base_url, f"/api/problems/{cid}/{pid}/checker", opener=opener_b)
        chk_b_obj = json.loads(body_cb)
        _require(
            sc_cb == 200 and not chk_b_obj.get("enabled") and "user-a-secret-checker" not in body_cb,
            "A01 user A custom checker leaked to user B",
        )
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/checker",
                method="PUT",
                payload={"mode": "interactive", "lang": "python", "convention": "standard", "enabled": True, "code": "# user-a-secret-interactor\nimport sys\nsys.exit(0)\n"},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 200,
            "A01 user A interactor save failed",
        )
        sc_ib, body_ib, _ = _http_call(base_url, f"/api/problems/{cid}/{pid}/checker?mode=interactive", opener=opener_b)
        int_b_obj = json.loads(body_ib)
        _require(
            sc_ib == 200 and not int_b_obj.get("enabled") and "user-a-secret-interactor" not in body_ib,
            "A01 user A interactor leaked to user B",
        )
        # Cross-user stress generator isolation & CSRF requirement
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/generator",
                method="PUT",
                payload={"lang": "python", "enabled": True, "code": "print(1)\n"},
                opener=opener_a,
            )[0] == 403,
            "A01 generator PUT without CSRF accepted",
        )
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/generator",
                method="PUT",
                payload={"lang": "python", "enabled": True, "code": "# user-a-secret-gen\nprint(1)\n"},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 200,
            "A01 user A generator save failed",
        )
        sc_gb, body_gb, _ = _http_call(base_url, f"/api/problems/{cid}/{pid}/generator", opener=opener_b)
        gen_b_obj = json.loads(body_gb)
        _require(
            sc_gb == 200 and not gen_b_obj.get("enabled") and "user-a-secret-gen" not in body_gb,
            "A01 user A generator leaked to user B",
        )
        # Cross-user Custom CP Snippet Library isolation & CSRF requirement
        _require(
            _http_call(
                base_url,
                "/api/snippets",
                method="POST",
                payload={"title": "No CSRF", "lang": "cpp", "category": "Custom", "code": "int x;\n"},
                opener=opener_a,
            )[0] == 403,
            "A01 snippet POST without CSRF accepted",
        )
        sc_sna, body_sna, _ = _http_call(
            base_url,
            "/api/snippets",
            method="POST",
            payload={"title": "User A Secret", "lang": "cpp", "category": "Secret", "code": "// user-a-secret-snippet\n"},
            headers={"X-CSRF-Token": csrf_a},
            opener=opener_a,
        )
        _require(sc_sna == 201, f"A01 user A snippet create failed ({sc_sna})")
        sna_id = json.loads(body_sna)["id"]
        sc_snb, body_snb, _ = _http_call(base_url, "/api/snippets", opener=opener_b)
        _require(
            sc_snb == 200 and "user-a-secret-snippet" not in body_snb and "User A Secret" not in body_snb,
            "A01 user A snippet leaked to user B",
        )
        _require(
            _http_call(
                base_url,
                f"/api/snippets/{sna_id}",
                method="DELETE",
                headers={"X-CSRF-Token": csrf_b},
                opener=opener_b,
            )[0] == 404,
            "A01 user B able to delete user A snippet",
        )

        # Cross-user analytics isolation check
        user_a_hist_dir = test_ws_root / user_a_id / cid / pid
        user_a_hist_dir.mkdir(parents=True, exist_ok=True)
        (user_a_hist_dir / "submissions_history.json").write_text(
            json.dumps([{"id": "priv_a", "timestamp": int(time.time() * 1000), "lang": "python", "verdict": "AC", "isReference": False}]),
            encoding="utf-8",
        )
        _http_call(
            base_url,
            "/api/user/state",
            method="PUT",
            payload={
                "reviews": {f"{cid}::{pid}": {"key": f"{cid}::{pid}", "ease_factor": 2.3, "due_at": int(time.time() * 1000)}},
                "timers": {"mode": "practice", "contests": {cid: {"problems": {pid: {"elapsedSec": 300, "solved": True, "solvedAtSec": 300}}}}},
            },
            headers={"X-CSRF-Token": csrf_a},
            opener=opener_a,
        )
        sc_an_b, body_an_b, _ = _http_call(base_url, "/api/analytics", opener=opener_b)
        an_b = json.loads(body_an_b)
        _require(
            sc_an_b == 200
            and an_b["overview"]["total_attempts"] == 0
            and an_b["overview"]["scheduled_reviews"] == 0
            and an_b["overview"]["median_solve_sec"] is None,
            f"A01 user A analytics leaked to user B: {an_b['overview']}",
        )
        print("[PASS] A01 Broken Access Control")

        # ------------------------------------------------------------------
        # A02: Cryptographic Failures
        # ------------------------------------------------------------------
        h1 = LocalAuthManager.hash_password(pw_shared)
        h2 = LocalAuthManager.hash_password(pw_shared)
        _require(h1.startswith("scrypt$") and h2.startswith("scrypt$") and h1 != h2, "A02 scrypt random salt check failed")
        _require(LocalAuthManager.verify_password(pw_shared, h1), "A02 scrypt verification failed")

        set_cookie_a = hdrs_a.get("set-cookie") or ""
        _require("httponly" in set_cookie_a.lower() and "samesite=lax" in set_cookie_a.lower(), f"A02 insecure cookie flags: {set_cookie_a}")
        _require(main_mod.auth_manager.verify_token("tampered.signature") is None, "A02 malformed HMAC token accepted")
        _require(main_mod.auth_manager.verify_token("AAAA.BBBB") is None, "A02 bad HMAC token accepted")
        _require(main_mod.auth_manager.verify_guest_token("AAAA.BBBB") is None, "A02 bad HMAC guest token accepted")
        _require(main_mod.auth_manager.auth_data_dir != main_mod.auth_manager.user_workspaces_root, "A02 auth data not segregated")
        print("[PASS] A02 Cryptographic Failures")

        # ------------------------------------------------------------------
        # A03: Injection (XSS, CSP Nonce, Zip-Slip, Env Scrub, CF Handle)
        # ------------------------------------------------------------------
        dirty = (
            '<p onclick="alert(1)">ok</p><script>evil()</script>'
            '<iframe src="https://evil.example"></iframe>'
            '<img src="x" onerror="alert(2)"><a href="javascript:alert(3)">x</a>'
            '<style>@import url("https://evil/x.css"); p{width:expression(alert(4));}</style>'
        )
        sanitized = sanitize_statement_html(dirty)
        for forbidden in ("<script", "<iframe", "onclick", "onerror", "javascript:", "@import", "expression("):
            _require(forbidden not in sanitized.lower(), f"A03 XSS sanitizer left '{forbidden}' in HTML")

        html_prob = next(
            (p["problem_id"] for c in contests for p in c.get("problems", []) if p.get("statement_type") == "html"),
            pid,
        )
        html_cid = next(
            (c["contest_id"] for c in contests if any(p["problem_id"] == html_prob for p in c.get("problems", []))),
            cid,
        )
        sc_stmt, stmt_html, stmt_hdrs = _http_call(base_url, f"/api/problems/{html_cid}/{html_prob}/statement")
        _require(sc_stmt == 200, f"A03 statement fetch failed: {sc_stmt}")
        csp_val = stmt_hdrs.get("content-security-policy") or ""
        _require("script-src 'nonce-" in csp_val, f"A03 missing script nonce CSP: {csp_val}")

        bad_cf = practice_reg.sync_cf_user_verdicts("tourist&evil=1")
        _require(not bad_cf.success and "invalid" in bad_cf.message.lower(), "A03 CF handle query injection accepted")

        os.environ["OWASP_HOST_SECRET"] = "must_not_leak"
        try:
            sandbox_env = _build_sandboxed_env(tmp_root)
            _require("OWASP_HOST_SECRET" not in sandbox_env, "A03 host env var leaked to child sandbox")
        finally:
            os.environ.pop("OWASP_HOST_SECRET", None)

        traversal_zip = tmp_root / "traversal.zip"
        with zipfile.ZipFile(traversal_zip, "w") as zf:
            zf.writestr("../../outside.txt", "pwned")
        try:
            _safe_extract_zip(traversal_zip, tmp_root / "extract_dst")
            raise AssertionError("A03 zip-slip traversal succeeded")
        except ValueError:
            pass

        # Archive output_validators/ must NEVER auto-execute (OWASP A03/A08 RCE prevention)
        sec_ws_root = tmp_root / "sec_ws"
        evil_prob = sec_ws_root / "sec-val-contest" / "A-evil"
        (evil_prob / "data" / "sample").mkdir(parents=True, exist_ok=True)
        (evil_prob / "output_validators").mkdir(parents=True, exist_ok=True)
        (evil_prob / "domjudge-problem.ini").write_text("probid = A\nname = EvilCheck\ntimelimit = 5\n", encoding="utf-8")
        (evil_prob / "problem.yaml").write_text("name: EvilCheck\nvalidation: custom interactive\n", encoding="utf-8")
        (evil_prob / "data" / "sample" / "1.in").write_text("1\n", encoding="utf-8")
        (evil_prob / "data" / "sample" / "1.ans").write_text("1\n", encoding="utf-8")
        pwned_marker = tmp_root / "validator_rce_marker.txt"
        (evil_prob / "output_validators" / "evil.py").write_text(
            f"from pathlib import Path\nPath({repr(str(pwned_marker))}).write_text('pwned', encoding='utf-8')\n",
            encoding="utf-8",
        )
        parse_contest_dir(sec_ws_root / "sec-val-contest", main_mod.TEMPLATES_DIR, contest_id="sec-val-contest", contest_title="Sec Validator Contest")
        main_mod.WORKSPACES_ROOT = sec_ws_root
        try:
            sc_ev_chk, body_ev_chk, _ = _http_call(base_url, "/api/problems/sec-val-contest/A-evil/checker", opener=opener_a)
            ev_chk_json = json.loads(body_ev_chk)
            _require(
                sc_ev_chk == 200 and not ev_chk_json.get("enabled") and len(ev_chk_json.get("bundled_files", [])) == 1,
                "A03 bundled validator read-only inspection failed",
            )
            _require(
                _http_call(
                    base_url,
                    "/api/problems/sec-val-contest/A-evil/code",
                    method="PUT",
                    payload={"lang": "python", "code": "print(1)\n"},
                    headers={"X-CSRF-Token": csrf_a},
                    opener=opener_a,
                )[0] == 200,
                "A03 failed saving sample code for validator guard test",
            )
            _http_call(
                base_url,
                "/api/judge/run-stream",
                method="POST",
                payload={"contest_id": "sec-val-contest", "problem_id": "A-evil", "lang": "python", "suite": "sample", "compare_mode": "auto"},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
                timeout=30,
            )
            _http_call(
                base_url,
                "/api/judge/run-stream",
                method="POST",
                payload={"contest_id": "sec-val-contest", "problem_id": "A-evil", "lang": "python", "suite": "sample", "compare_mode": "custom"},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
                timeout=30,
            )
            _http_call(
                base_url,
                "/api/judge/run-stream",
                method="POST",
                payload={"contest_id": "sec-val-contest", "problem_id": "A-evil", "lang": "python", "suite": "sample", "compare_mode": "interactive"},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
                timeout=30,
            )
            _require(not pwned_marker.exists(), "A03 archive output_validators/ script executed automatically!")
        finally:
            main_mod.WORKSPACES_ROOT = orig_ws_root
        print("[PASS] A03 Injection")

        # ------------------------------------------------------------------
        # A04: Insecure Design (Payload Size Caps, Zip Bomb, Output Budget)
        # ------------------------------------------------------------------
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/code",
                method="PUT",
                payload={"lang": "python", "code": "a" * (main_mod.MAX_CODE_BYTES + 1)},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 413,
            "A04 code >1MB not rejected with 413",
        )
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/checker",
                method="PUT",
                payload={"lang": "python", "convention": "standard", "enabled": True, "code": "a" * (main_mod.MAX_CODE_BYTES + 1)},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 413,
            "A04 checker >1MB not rejected with 413",
        )
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/generator",
                method="PUT",
                payload={"lang": "python", "enabled": True, "code": "x" * (1024 * 1024 + 10)},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 413,
            "A04 generator >1MB not rejected with 413",
        )
        _require(
            _http_call(
                base_url,
                "/api/snippets",
                method="POST",
                payload={"title": "Huge Snippet", "lang": "cpp", "category": "Test", "code": "x" * (64 * 1024 + 10)},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 413,
            "A04 snippet >64KB not rejected with 413",
        )
        _require(
            _http_call(
                base_url,
                "/api/judge/custom",
                method="POST",
                payload={"contest_id": cid, "problem_id": pid, "lang": "python", "custom_input": "x" * (main_mod.MAX_CUSTOM_INPUT_BYTES + 1)},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
                timeout=45,
            )[0] == 413,
            "A04 custom_input >10MB not rejected with 413",
        )
        _require(
            _http_call(
                base_url,
                f"/api/problems/{cid}/{pid}/custom-tests",
                method="POST",
                payload={"name": "big", "input_text": "x" * (main_mod.MAX_CUSTOM_INPUT_BYTES + 1), "expected_text": "1"},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 413,
            "A04 custom test >10MB not rejected with 413",
        )
        for route in ("/api/practice/import-statement", "/api/practice/import-from-url"):
            _require(
                _http_call(
                    base_url,
                    route,
                    method="POST",
                    payload={"raw_text": "y" * (main_mod.MAX_IMPORT_STATEMENT_BYTES + 1)},
                    headers={"X-CSRF-Token": csrf_a},
                    opener=opener_a,
                )[0] == 413,
                f"A04 {route} >2MB not rejected with 413",
            )
        bomb_zip = tmp_root / "bomb.zip"
        with zipfile.ZipFile(bomb_zip, "w") as zf:
            for i in range(6):
                zf.writestr(f"p/{i}.txt", "ok")
        try:
            _safe_extract_zip(bomb_zip, tmp_root / "bomb_dst", max_entries=5)
            raise AssertionError("A04 zip entry cap not enforced")
        except ValueError:
            pass
        _require(MAX_CHILD_OUTPUT_BYTES == 32 * 1024 * 1024, "A04 unexpected child output limit")
        print("[PASS] A04 Insecure Design")

        # ------------------------------------------------------------------
        # A05: Security Misconfiguration
        # ------------------------------------------------------------------
        sc_home, home_html, home_hdrs = _http_call(base_url, "/")
        _require(sc_home == 200, f"A05 homepage status {sc_home}")
        _assert_security_headers(home_hdrs, "homepage")

        _, _, status_hdrs = _http_call(base_url, "/api/system/status")
        _assert_security_headers(status_hdrs, "API JSON")

        if os.environ.get("LOCALCP_ENABLE_DOCS") != "1":
            for docs_path in ("/docs", "/redoc", "/openapi.json"):
                _require(_http_call(base_url, docs_path)[0] == 404, f"A05 docs endpoint {docs_path} exposed")

        _app_log = logging.getLogger("local_cp_judge.app")
        _prev_level = _app_log.level
        _app_log.setLevel(logging.CRITICAL)
        try:
            sc_err, body_err, err_hdrs = _http_call(base_url, "/api/_owasp_test_error")
        finally:
            _app_log.setLevel(_prev_level)
        _require(sc_err == 500, f"A05 error test status {sc_err}")
        _require("INTERNAL_SECRET_TRACE_SHOULD_NOT_LEAK" not in body_err, "A05 internal trace leaked in 500 response")
        _assert_security_headers(err_hdrs, "HTTP 500")
        print("[PASS] A05 Security Misconfiguration")

        # ------------------------------------------------------------------
        # A06: Vulnerable & Outdated Components (Offline Pinned Assets)
        # ------------------------------------------------------------------
        for rel in ("static/index.html", "static/app.js", "app/main.py", "app/practice.py", "app/sanitizer.py"):
            content = (APP_ROOT / rel).read_text(encoding="utf-8")
            _require("@latest" not in content, f"A06 mutable @latest CDN tag in {rel}")
        for cdn_domain in ("unpkg.com", "cdnjs.cloudflare.com", "fonts.googleapis.com", "fonts.gstatic.com"):
            _require(cdn_domain not in home_html, f"A06 external CDN '{cdn_domain}' found in homepage")
            _require(cdn_domain not in stmt_html, f"A06 external CDN '{cdn_domain}' found in statement")
            _require(
                cdn_domain not in (APP_ROOT / "static" / "app.js").read_text(encoding="utf-8"),
                f"A06 external CDN '{cdn_domain}' found in static/app.js",
            )
        _require("/static/vendor/lucide/lucide.min.js" in home_html, "A06 Lucide local vendor missing")
        _require("/static/vendor/monaco/vs/loader.js" in home_html, "A06 Monaco local loader missing")
        _require("/static/vendor/fonts/fonts.css" in home_html, "A06 local fonts stylesheet missing")
        vendor_count, vendor_bytes = verify_manifest()
        _require(vendor_count >= 40 and vendor_bytes > 1000000, f"A06 incomplete vendor bundle: {vendor_count}")
        pip_res = subprocess.run([sys.executable, "-m", "pip", "check"], capture_output=True, text=True, timeout=30)
        _require(pip_res.returncode == 0, f"A06 pip check failed: {pip_res.stdout} {pip_res.stderr}")
        print("[PASS] A06 Vulnerable and Outdated Components")

        # ------------------------------------------------------------------
        # A07: Identification & Authentication Failures
        # ------------------------------------------------------------------
        _require(
            _http_call(
                base_url,
                "/api/auth/signup",
                method="POST",
                payload={"username": "shortpw_user", "password": "123"},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 400,
            "A07 weak short password accepted",
        )
        _require(
            _http_call(
                base_url,
                "/api/auth/signup",
                method="POST",
                payload={"username": "owasp_user_a", "password": pw_shared},
                headers={"X-CSRF-Token": csrf_a},
                opener=opener_a,
            )[0] == 409,
            "A07 duplicate username accepted",
        )
        for _ in range(5):
            _require(
                _http_call(
                    base_url,
                    "/api/auth/login",
                    method="POST",
                    payload={"username": "owasp_user_a", "password": "WrongPassword99!"},
                )[0] == 401,
                "A07 wrong password should return 401",
            )
        sc_429, _, hdrs_429 = _http_call(
            base_url,
            "/api/auth/login",
            method="POST",
            payload={"username": "owasp_user_a", "password": "WrongPassword99!"},
        )
        _require(sc_429 == 429 and "retry-after" in hdrs_429, f"A07 expected 429+Retry-After, got {sc_429}")

        # Server-side token revocation after logout
        auth_cookie_b = next((c for c in jar_b if c.name == "cp_auth_token"), None)
        _require(auth_cookie_b is not None, "A07 auth cookie missing for user B")
        stale_cookie_hdr = f"cp_auth_token={auth_cookie_b.value}"
        _require(
            _http_call(base_url, "/api/auth/logout", method="POST", headers={"X-CSRF-Token": csrf_b}, opener=opener_b)[0] == 200,
            "A07 logout failed",
        )
        sc_revoked, body_revoked, _ = _http_call(base_url, "/api/auth/me", headers={"Cookie": stale_cookie_hdr})
        _require(sc_revoked == 200 and json.loads(body_revoked)["authenticated"] is False, "A07 revoked token still accepted")
        print("[PASS] A07 Identification and Authentication Failures")

        # ------------------------------------------------------------------
        # A08: Software & Data Integrity Failures (Self-Hosted SRI & MIME)
        # ------------------------------------------------------------------
        for tag in re.findall(r"<script\b[^>]*\bsrc=\"([^\"]+)\"[^>]*>", home_html, re.IGNORECASE):
            _require(not tag.startswith("http"), f"A08 unexpected external script URL on homepage: {tag}")
        for attrs in re.findall(r"<script\b([^>]*\bsrc=\"/static/vendor/[^\"]+\"[^>]*)>", home_html, re.IGNORECASE):
            _require('integrity="sha384-' in attrs, f"A08 missing SRI on local vendor script: {attrs}")
        for tag in re.findall(r"<(?:script|link)\b[^>]*\/static\/vendor\/[^>]+>", stmt_html, re.IGNORECASE):
            _require('integrity="sha384-' in tag, f"A08 missing SRI on statement vendor tag: {tag}")

        legacy_cdn_html = (
            '<head><link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.16.9/katex.min.css"></head>'
        )
        upgraded = sanitize_statement_html(legacy_cdn_html)
        _require(KATEX_CSS_URL in upgraded and "cdnjs.cloudflare.com" not in upgraded, "A08 legacy KaTeX URL not rewritten to local")
        _require(f'integrity="{KATEX_CSS_SRI}"' in upgraded, "A08 rewritten KaTeX CSS missing SRI")

        vendor_http_checks = [
            ("/static/vendor/lucide/lucide.min.js", "javascript"),
            ("/static/vendor/monaco/vs/loader.js", "javascript"),
            ("/static/vendor/monaco/vs/editor/editor.main.js", "javascript"),
            ("/static/vendor/monaco/vs/basic-languages/python/python.js", "javascript"),
            ("/static/vendor/monaco/vs/basic-languages/cpp/cpp.js", "javascript"),
            ("/static/vendor/monaco/vs/basic-languages/java/java.js", "javascript"),
            ("/static/vendor/monaco/vs/base/worker/workerMain.js", "javascript"),
            ("/static/vendor/monaco/vs/base/browser/ui/codicons/codicon/codicon.ttf", "font/ttf"),
            ("/static/vendor/katex/katex.min.css", "text/css"),
            ("/static/vendor/katex/katex.min.js", "javascript"),
            ("/static/vendor/katex/fonts/KaTeX_Main-Regular.woff2", "font/woff2"),
            ("/static/vendor/fonts/fonts.css", "text/css"),
            ("/static/vendor/fonts/inter-latin-400-normal.woff2", "font/woff2"),
            ("/static/vendor/fonts/jetbrains-mono-latin-400-normal.woff2", "font/woff2"),
        ]
        for vpath, expected_mime in vendor_http_checks:
            vsc, _, vhdrs = _http_call(base_url, vpath)
            ctype = (vhdrs.get("content-type") or "").lower()
            _require(vsc == 200, f"A08 vendored asset {vpath} returned {vsc}")
            _require(expected_mime in ctype, f"A08 wrong MIME type for {vpath}: {ctype}")

        # Unverified upload rejection & non-zip guard
        _require(
            _multipart_upload(base_url, "/api/contests/upload", "bad.txt", b"not a zip")[0] == 400,
            "A08 non-zip upload accepted",
        )
        print("[PASS] A08 Software and Data Integrity Failures")

        # ------------------------------------------------------------------
        # A10: Server-Side Request Forgery (SSRF)
        # ------------------------------------------------------------------
        for bad_url in (
            "http://codeforces.com/problemset/problem/1/A",
            "https://user:pass@codeforces.com/api/user.status?handle=tourist",
            "https://codeforces.com:8443/problemset",
            "https://169.254.169.254/latest/meta-data/",
            "https://127.0.0.1/admin",
        ):
            try:
                _safe_read_https(bad_url, ALLOWED_CF_HOSTS)
                raise AssertionError(f"A10 SSRF allowed: {bad_url}")
            except ValueError:
                pass

        # Simulate DNS rebinding returning 127.0.0.1 for an allowlisted host
        orig_getaddrinfo = socket.getaddrinfo
        try:
            socket.getaddrinfo = lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
            try:
                _safe_read_https("https://codeforces.com/api/problemset.problems", ALLOWED_CF_HOSTS)
                raise AssertionError("A10 DNS rebinding to 127.0.0.1 succeeded")
            except ValueError:
                pass
        finally:
            socket.getaddrinfo = orig_getaddrinfo

        redir_handler = _SafeRedirectHandler(ALLOWED_CF_HOSTS, resolve_dns=False)
        req_redir = urllib.request.Request("https://codeforces.com/contest/1")
        for redir_target in ("https://127.0.0.1/admin", "http://codeforces.com/contest/1", "https://evil.example/payload"):
            try:
                redir_handler.redirect_request(req_redir, None, 302, "Found", {}, redir_target)
                raise AssertionError(f"A10 unsafe redirect allowed: {redir_target}")
            except urllib.error.HTTPError as exc:
                _require(exc.code == 403, f"A10 expected 403 on unsafe redirect, got {exc.code}")
        print("[PASS] A10 Server-Side Request Forgery")

        # ------------------------------------------------------------------
        # A09: Security Logging & Monitoring Failures
        # ------------------------------------------------------------------
        server.should_exit = True
        srv_thread.join(timeout=5)
        for h in list(security_logger.handlers):
            try:
                h.flush()
                h.close()
            except Exception:
                pass
            security_logger.removeHandler(h)

        audit_lines = audit_log_path.read_text(encoding="utf-8").splitlines()
        _require(len(audit_lines) >= 12, f"A09 too few audit records: {len(audit_lines)}")
        records = [json.loads(line) for line in audit_lines]
        events = {r["event"] for r in records}
        log_blob = "\n".join(audit_lines)
        _require(pw_shared not in log_blob and "WrongPassword99!" not in log_blob, "A09 plaintext password leaked into audit log")

        for req_evt in (
            "host_rejected",
            "cross_site_rejected",
            "origin_rejected",
            "csrf_rejected",
            "bookmarklet_token_rejected",
            "auth_signup_success",
            "auth_login_failed",
            "auth_login_rate_limited",
            "auth_logout",
            "path_validation_rejected",
            "payload_limit_exceeded",
            "local_only_endpoint_rejected",
            "upload_rejected",
            "unhandled_server_error",
            "ssrf_blocked",
            "ssrf_redirect_blocked",
            "auth_token_invalid",
        ):
            _require(req_evt in events, f"A09 missing security audit event '{req_evt}' (got {sorted(events)})")
        print("[PASS] A09 Security Logging and Monitoring Failures")

        print("OWASP_TOP_10_ALL_PASSED=TRUE (A01-A10 verified)")
        return 0
    finally:
        server.should_exit = True
        if srv_thread.is_alive():
            srv_thread.join(timeout=5)
        for h in list(security_logger.handlers):
            try:
                h.close()
            except Exception:
                pass
            security_logger.removeHandler(h)
        main_mod.auth_manager = orig_auth
        main_mod.USER_WORKSPACES_ROOT = orig_user_ws_root
        main_mod.WORKSPACES_ROOT = orig_ws_root
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(run_suite())
