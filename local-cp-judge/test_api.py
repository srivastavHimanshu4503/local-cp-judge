from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

import launch_desktop  # noqa: E402
from app.comparator import compare_outputs_tokens  # noqa: E402
from app.main import TEMPLATES_DIR, USER_WORKSPACES_ROOT, WORKSPACES_ROOT  # noqa: E402
from app.models import TestCaseInfo  # noqa: E402
from app.parser import parse_contest_dir  # noqa: E402
from app.practice import PracticeRegistry  # noqa: E402
from app.runner import _resolve_python_command, check_toolchains, kill_process_tree, run_custom_checker, run_interactive_test  # noqa: E402
from scripts.build_release import build_release  # noqa: E402


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _get(base_url: str, path: str, headers: dict[str, str] | None = None, timeout: int = 45) -> tuple[int, str, bytes]:
    req = urllib.request.Request(base_url + path, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, (resp.headers.get("Content-Type") or ""), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, (exc.headers.get("Content-Type") or ""), exc.read()


def _request_json(
    base_url: str,
    path: str,
    method: str = "POST",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 25,
) -> tuple[int, dict]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else b""
    req_headers = dict(headers or {})
    if payload is not None:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base_url + path, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, {"detail": raw}


def main() -> int:
    sid = "verify-test-api-session"
    headers = {"X-Session-Id": sid}
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(APP_ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        for _ in range(30):
            try:
                sc, _, _ = _get(base_url, "/api/system/status")
                if sc == 200:
                    break
            except Exception:
                time.sleep(0.25)
        else:
            raise RuntimeError("Uvicorn test server failed to start.")

        # 1. Root page & system status
        sc, _, home_bytes = _get(base_url, "/")
        home_text = home_bytes.decode("utf-8", errors="replace")
        assert sc == 200
        assert 'id="lang-select"' in home_text
        assert 'id="view-samples"' in home_text
        assert 'id="btn-toggle-pdf"' in home_text
        assert 'id="btn-left-tab-solution"' in home_text
        assert 'id="btn-mode-practice"' in home_text
        assert 'id="btn-mode-contest"' in home_text
        assert 'id="description-origin-header"' in home_text
        assert 'id="compare-mode-select"' in home_text
        assert 'id="btn-open-checker"' in home_text
        assert 'id="checker-modal"' in home_text
        assert 'id="lc-banner-review-strip"' in home_text
        assert 'data-checklist-filter="reviews"' in home_text
        assert 'data-checklist-filter="analytics"' in home_text
        assert 'id="btn-contest-checklist"' in home_text
        assert 'id="contest-checklist-modal"' in home_text

        # Checklist GET/PUT persistence round-trip
        cl_sc, _, cl_bytes = _get(base_url, "/api/checklist", headers=headers)
        assert cl_sc == 200
        sample_cl = {
            "contests": {
                "10sep-contest": {
                    "problems": {
                        "A-rabbit-frog-1": {"checked": True, "source": "manual", "updatedAt": 12345}
                    },
                    "completedAt": None,
                }
            },
            "updated_at": 12345,
        }
        put_req = urllib.request.Request(
            base_url + "/api/checklist",
            data=json.dumps(sample_cl).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
            method="PUT",
        )
        with urllib.request.urlopen(put_req, timeout=10) as put_resp:
            assert put_resp.status == 200
        cl_sc2, _, cl_bytes2 = _get(base_url, "/api/checklist", headers=headers)
        assert cl_sc2 == 200
        assert json.loads(cl_bytes2.decode("utf-8"))["contests"]["10sep-contest"]["problems"]["A-rabbit-frog-1"]["checked"] is True

        sc, _, sys_bytes = _get(base_url, "/api/system/status")
        assert sc == 200
        sys_data = json.loads(sys_bytes.decode("utf-8"))
        print(
            "System status:",
            sc,
            sys_data["os_name"],
            "C++ ready:",
            sys_data["compilers"].get("cpp", {}).get("available"),
            "Linked practice:",
            sys_data.get("linked_practice_count"),
        )
        assert sys_data["compilers"].get("cpp", {}).get("available") is True
        assert isinstance(sys_data.get("linked_practice_count"), int)

        # Synthetic Cross-Platform Practice Folder Verification (runs in CI without personal paths)
        syn_tmp = Path(tempfile.mkdtemp(prefix="ci_practice_"))
        syn_sheet_id = None
        try:
            syn_sheet_dir = syn_tmp / "CiSheet"
            syn_cph_dir = syn_sheet_dir / ".cph"
            syn_cph_dir.mkdir(parents=True, exist_ok=True)
            syn_py = syn_sheet_dir / "A_1001.py"
            syn_cpp = syn_sheet_dir / "B_1002.cpp"
            syn_py.write_text("a, b = map(int, input().split())\nprint(a + b)\n", encoding="utf-8")
            syn_cpp.write_text("#include <iostream>\nint main(){ long long a, b; std::cin >> a >> b; std::cout << a * b << \"\\n\"; }\n", encoding="utf-8")
            (syn_cph_dir / ".A_1001.py_0123456789abcdef0123456789abcdef.prob").write_text(
                json.dumps({
                    "name": "A. Sum",
                    "tests": [{"id": 1, "input": "2 3\n", "output": "5\n"}],
                    "timeLimit": 5000,
                    "memoryLimit": 256,
                    "srcPath": str(syn_py),
                }),
                encoding="utf-8",
            )
            (syn_cph_dir / ".B_1002.cpp_0123456789abcdef0123456789abcdef.prob").write_text(
                json.dumps({
                    "name": "B. Mul",
                    "tests": [{"id": 1, "input": "4 5\n", "output": "20\n"}],
                    "timeLimit": 5000,
                    "memoryLimit": 256,
                    "srcPath": str(syn_cpp),
                }),
                encoding="utf-8",
            )

            link_sc, link_data = _request_json(base_url, "/api/practice/folders", method="POST", payload={"path": str(syn_tmp)})
            assert link_sc == 200 and link_data["sheet_count"] == 1 and link_data["problem_count"] == 2, f"Synthetic link failed: {link_data}"

            _, _, syn_contests_raw = _get(base_url, "/api/contests")
            syn_sheets = [
                c for c in json.loads(syn_contests_raw.decode("utf-8"))
                if c.get("is_practice") and c.get("practice_root") == str(syn_tmp.resolve())
            ]
            assert len(syn_sheets) == 1, f"Expected synthetic practice sheet in /api/contests, got {syn_sheets}"
            syn_sheet_id = syn_sheets[0]["contest_id"]

            orig_py_bytes = syn_py.read_bytes()
            sc_py_get, _, py_get_raw = _get(base_url, f"/api/problems/{syn_sheet_id}/A_1001/code?lang=python", headers=headers)
            assert sc_py_get == 200
            py_code = json.loads(py_get_raw.decode("utf-8"))["code"]
            sc_py_put, _ = _request_json(
                base_url,
                f"/api/problems/{syn_sheet_id}/A_1001/code",
                method="PUT",
                payload={"lang": "python", "code": py_code + "\n# synthetic copy-on-edit"},
                headers=headers,
            )
            assert sc_py_put == 200
            assert syn_py.read_bytes() == orig_py_bytes, "Original synthetic practice source MUST stay untouched!"

            sc_j1, j1_data = _request_json(
                base_url,
                "/api/judge/custom",
                method="POST",
                payload={"contest_id": syn_sheet_id, "problem_id": "A_1001", "lang": "python", "custom_input": "7 8\n"},
                headers=headers,
                timeout=30,
            )
            assert sc_j1 == 200 and j1_data.get("stdout_preview", "").strip() == "15", f"Expected 15 from Python practice run: {j1_data}"

            sc_j2, j2_data = _request_json(
                base_url,
                "/api/judge/custom",
                method="POST",
                payload={"contest_id": syn_sheet_id, "problem_id": "B_1002", "lang": "cpp", "custom_input": "6 7\n"},
                headers=headers,
                timeout=45,
            )
            assert sc_j2 == 200 and j2_data.get("stdout_preview", "").strip() == "42", f"Expected 42 from C++ practice run: {j2_data}"
            print("Verified synthetic practice folder onboarding, copy-on-edit, Python & C++ execution!")
        finally:
            _request_json(
                base_url,
                f"/api/practice/folders?path={urllib.parse.quote(str(syn_tmp), safe='')}",
                method="DELETE",
            )
            if syn_sheet_id:
                shutil.rmtree(APP_ROOT / "practice_cache" / syn_sheet_id, ignore_errors=True)
            shutil.rmtree(syn_tmp, ignore_errors=True)

        # Linked Practice Folders verification (local folders if configured)
        pf_sc, _, pf_bytes = _get(base_url, "/api/practice/folders")
        assert pf_sc == 200
        linked_folders = json.loads(pf_bytes.decode("utf-8"))
        print("Linked Practice Folders:", [(f["label"], f["sheet_count"], f["problem_count"]) for f in linked_folders])

        # 2. List all contests + practice sheets
        sc, _, contests_bytes = _get(base_url, "/api/contests")
        assert sc == 200
        all_items = json.loads(contests_bytes.decode("utf-8"))
        contests = [c for c in all_items if not c.get("is_practice")]
        practice_sheets = [c for c in all_items if c.get("is_practice")]
        print(f"Contests count: {len(contests)}, Practice Sheets count: {len(practice_sheets)}")
        assert len(contests) >= 9
        if any(f["exists"] for f in linked_folders):
            assert len(practice_sheets) >= 7, "Expected E:\\CP Practice subfolders as sheets"

        # Verify copy-on-edit isolation & C++ execution on Binary-Search / 1_Eating Queries
        bs_sheet = next((s for s in practice_sheets if s["contest_id"].endswith("--binary-search")), None)
        if bs_sheet:
            eq_prob = next((p for p in bs_sheet["problems"] if "Eating" in p["name"]), None)
            assert eq_prob is not None and eq_prob["default_lang"] == "cpp" and eq_prob["sample_count"] >= 1
            orig_cpp = Path(eq_prob["source_file_map"]["cpp"])
            orig_bytes_before = orig_cpp.read_bytes()

            c_sc, _, c_bytes = _get(base_url, f"/api/problems/{bs_sheet['contest_id']}/{eq_prob['problem_id']}/code?lang=cpp", headers=headers)
            assert c_sc == 200
            c_json = json.loads(c_bytes.decode("utf-8"))
            assert "Eating Queries" in eq_prob["name"] and "#include" in c_json["code"]

            # Save an edit to workspace and verify original E:\CP Practice file stays untouched!
            put_code_req = urllib.request.Request(
                base_url + f"/api/problems/{bs_sheet['contest_id']}/{eq_prob['problem_id']}/code",
                data=json.dumps({"lang": "cpp", "code": c_json["code"] + "\n// edited test"}).encode("utf-8"),
                headers={**headers, "Content-Type": "application/json"},
                method="PUT",
            )
            with urllib.request.urlopen(put_code_req, timeout=10) as p_resp:
                assert p_resp.status == 200
            assert orig_cpp.read_bytes() == orig_bytes_before, "Original E:\\CP Practice file MUST remain untouched!"

            # Run SSE sample judging with C++ (g++) via POST /api/judge/run-stream
            cpp_req = urllib.request.Request(
                base_url + "/api/judge/run-stream",
                data=json.dumps({
                    "contest_id": bs_sheet["contest_id"],
                    "problem_id": eq_prob["problem_id"],
                    "lang": "cpp",
                    "suite": "sample",
                }).encode("utf-8"),
                headers={**headers, "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(cpp_req, timeout=45) as r_resp:
                run_sc = r_resp.status
                run_sse = r_resp.read()
            assert run_sc == 200
            sse_text = run_sse.decode("utf-8", errors="replace")
            assert '"overall_verdict":"AC"' in sse_text or '"overall_verdict": "AC"' in sse_text, f"Expected C++ AC in SSE: {sse_text}"
            print(f"Verified E:\\CP Practice C++ copy-on-edit & AC run on {eq_prob['problem_id']}")

        # Verify TLE-900 / A_1904 Python sample run & Codeforces external URL
        tle900 = next((s for s in practice_sheets if s["contest_id"].endswith("--tle-900")), None)
        if tle900:
            a1904 = next((p for p in tle900["problems"] if p["problem_id"] == "A_1904"), None)
            assert a1904 is not None and a1904["platform"] == "codeforces" and "codeforces.com/problemset/problem/1904/A" in (a1904.get("external_url") or "")
            assert "problemset/submit/1904/A" in (a1904.get("cf_submit_url") or "")
            py_req = urllib.request.Request(
                base_url + "/api/judge/run-stream",
                data=json.dumps({
                    "contest_id": tle900["contest_id"],
                    "problem_id": "A_1904",
                    "lang": "python",
                    "suite": "sample",
                }).encode("utf-8"),
                headers={**headers, "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(py_req, timeout=45) as p_resp:
                py_run_sc = p_resp.status
                py_sse = p_resp.read()
            assert py_run_sc == 200
            py_sse_text = py_sse.decode("utf-8", errors="replace")
            assert '"overall_verdict":"AC"' in py_sse_text or '"overall_verdict": "AC"' in py_sse_text
            print("Verified TLE-900/A_1904 CF URL & Python AC sample run!")

        # Verify CF API enrichment (contest+index AND title-named problems like Eating Queries -> 1676E)
        if practice_sheets:
            enr_sc, enr_data = _request_json(base_url, "/api/practice/enrich-cf", method="POST", timeout=60)
            assert enr_sc == 200 and enr_data.get("success") is True, f"CF enrich failed: {enr_data}"
            _, _, refreshed_bytes = _get(base_url, "/api/contests")
            refreshed_sheets = [c for c in json.loads(refreshed_bytes.decode("utf-8")) if c.get("is_practice")]
            bs_refreshed = next((s for s in refreshed_sheets if s["contest_id"].endswith("--binary-search")), None)
            if bs_refreshed:
                eq_ref = next((p for p in bs_refreshed["problems"] if "Eating" in p["name"]), None)
                assert eq_ref is not None
                assert eq_ref.get("cf_contest_id") == "1676" and eq_ref.get("cf_index") == "E", f"Expected Eating Queries -> 1676E, got {eq_ref}"
                assert "problemset/submit/1676/E" in (eq_ref.get("cf_submit_url") or "")
                print(f"Verified CF title lookup: {eq_ref['name']} -> {eq_ref['cf_contest_id']}{eq_ref['cf_index']}")

            # Verify CSES live statement auto-scrape + automatic sample test extraction (Counting Rooms / 1192)
            cses_graph = next((s for s in refreshed_sheets if s["contest_id"].endswith("--cses--graph")), None)
            if cses_graph:
                cr_prob = next((p for p in cses_graph["problems"] if "Counting" in p["name"]), None)
                assert cr_prob is not None, "Expected Counting Rooms in CSES/Graph"
                cs_sc, _, cs_stmt = _get(base_url, f"/api/problems/{cses_graph['contest_id']}/{cr_prob['problem_id']}/statement", timeout=25)
                cs_html = cs_stmt.decode("utf-8", errors="replace")
                assert cs_sc == 200 and "obsidian-markdown-v2" in cs_html
                assert "Counting Rooms" in cs_html and ("Time limit" in cs_html or "You are given a map" in cs_html), "Expected auto-scraped CSES statement content"
                smp_sc2, _, smp_bytes2 = _get(base_url, f"/api/problems/{cses_graph['contest_id']}/{cr_prob['problem_id']}/sample-tests", headers=headers)
                assert smp_sc2 == 200 and len(json.loads(smp_bytes2.decode("utf-8"))) >= 1
                print(f"Verified CSES auto-scrape & sample extraction for {cr_prob['name']}!")

            # Verify Bookmarklet / URL importer & raw statement importer (clean up synthetic cache afterwards)
            if tle900:
                a1904_stmt_cache = APP_ROOT / "practice_cache" / tle900["contest_id"] / "A_1904" / "statement.html"
                had_cache = a1904_stmt_cache.exists()
                prev_cache_bytes = a1904_stmt_cache.read_bytes() if had_cache else b""
                try:
                    imp_sc, imp_data = _request_json(
                        base_url,
                        "/api/practice/import-from-url",
                        method="POST",
                        payload={
                            "url": "https://codeforces.com/problemset/problem/1904/A",
                            "title": "A. Forked!",
                            "statement_html": "<div class='problem-statement'><div class='header'><div class='title'>A. Forked!</div><div class='time-limit'>1 second</div></div><div><p>Lunchbox needs to fork two pieces.</p></div><div class='sample-tests'><div class='sample-test'><div class='input'><pre>1\n2 1\n0 0\n3 3\n</pre></div><div class='output'><pre>2\n</pre></div></div></div></div>",
                            "samples": [{"input": "1\n2 1\n0 0\n3 3\n", "output": "2\n"}],
                        },
                        headers=headers,
                    )
                    assert imp_sc == 200 and imp_data.get("success") is True and imp_data.get("statement_fetched") is True
                    st_chk_sc, _, st_chk_bytes = _get(base_url, f"/api/problems/{tle900['contest_id']}/A_1904/statement")
                    assert st_chk_sc == 200 and "Lunchbox needs to fork two pieces" in st_chk_bytes.decode("utf-8", errors="replace")
                    print("Verified Bookmarklet /api/practice/import-from-url & cached offline render!")
                finally:
                    if had_cache:
                        a1904_stmt_cache.write_bytes(prev_cache_bytes)
                    elif a1904_stmt_cache.exists():
                        a1904_stmt_cache.unlink()

            # Verify /api/practice/settings and /api/practice/sync-cf-verdicts (restore original cf_handle afterwards)
            _, prev_settings = _request_json(base_url, "/api/practice/settings", method="GET")
            try:
                cf_sc, cf_sync = _request_json(base_url, "/api/practice/sync-cf-verdicts?handle=tourist", method="POST", timeout=60)
                assert cf_sc == 200 and cf_sync.get("success") is True and cf_sync.get("total_cf_solved_keys", 0) > 0
                print(f"Verified CF verdict sync API: {cf_sync['message']}")
            finally:
                _request_json(
                    base_url,
                    "/api/practice/settings",
                    method="PUT",
                    payload={"cf_handle": prev_settings.get("cf_handle", "")},
                )

        pdf_contests = {"15oct-contest", "22oct-contest", "makeup-contest", "29oct-source"}
        total_problems = 0
        total_samples = 0
        total_secrets = 0

        for c in contests:
            cid = c["contest_id"]
            probs = c["problems"]
            print(f"\n--- Contest: {cid} ({len(probs)} problems) ---")
            for p in probs:
                pid = p["problem_id"]
                total_problems += 1
                total_samples += p["sample_count"]
                total_secrets += p["secret_count"]
                assert p["statement_type"] == "html", f"{cid}/{pid} expected html statement"

                st_sc, content_type, st_bytes = _get(base_url, f"/api/problems/{cid}/{pid}/statement")
                st_text = st_bytes.decode("utf-8", errors="replace")
                assert st_sc == 200
                assert "obsidian-markdown-v2" in st_text

                if cid in pdf_contests:
                    assert p["has_pdf"] is True
                    pdf_sc, _, pdf_bytes = _get(base_url, f"/api/problems/{cid}/{pid}/statement?format=pdf")
                    assert pdf_sc == 200
                    assert pdf_bytes.startswith(b"%PDF")

                py_sc, _, _ = _get(base_url, f"/api/problems/{cid}/{pid}/code?lang=python", headers=headers)
                java_sc, _, _ = _get(base_url, f"/api/problems/{cid}/{pid}/code?lang=java", headers=headers)
                assert py_sc == 200 and java_sc == 200

                if cid == "mock-quiz":
                    assert p.get("source_contest_id"), f"mock-quiz/{pid} missing source_contest_id"
                    assert p.get("source_contest_title"), f"mock-quiz/{pid} missing source_contest_title"
                    assert p.get("source_problem_id"), f"mock-quiz/{pid} missing source_problem_id"
                    assert "obsidian-origin-banner" in st_text, f"mock-quiz/{pid} missing origin banner in statement"

                sol_sc, _, sol_bytes = _get(base_url, f"/api/problems/{cid}/{pid}/solutions")
                assert sol_sc == 200, f"{cid}/{pid} solutions returned {sol_sc}"
                sol_data = json.loads(sol_bytes.decode("utf-8"))
                assert len(sol_data.get("python", [])) >= 1, f"{cid}/{pid} missing official Python solution"
                assert len(sol_data.get("java", [])) >= 1, f"{cid}/{pid} missing official Java solution"
                assert sol_data["python"][0]["code"].strip(), f"{cid}/{pid} empty Python solution"
                assert sol_data["java"][0]["code"].strip(), f"{cid}/{pid} empty Java solution"

                smp_sc, _, smp_bytes = _get(base_url, f"/api/problems/{cid}/{pid}/sample-tests", headers=headers)
                assert smp_sc == 200
                assert len(json.loads(smp_bytes.decode("utf-8"))) == p["sample_count"]

                print(
                    f"  [{p['short_name']}] {p['name']}"
                    f" | Samples: {p['sample_count']} | Secrets: {p['secret_count']}"
                    f" | Sol(Py/Java): {len(sol_data['python'])}/{len(sol_data['java'])}"
                    f" | Statement: {st_sc} ({content_type[:16]})"
                    f" | Code: {py_sc}/{java_sc}"
                )

        print(
            f"\nVERIFICATION TOTALS: {len(contests)} Contests, {total_problems} Problems, "
            f"{total_samples} Samples, {total_secrets} Secrets."
        )

        # Verify Step 3: Float/token comparator, isolated custom checker, and SM-2 review state persistence
        with tempfile.TemporaryDirectory(prefix="step3_cmp_tmp_") as cmp_tmp:
            cmp_dir = Path(cmp_tmp)
            f_exp = cmp_dir / "exp.txt"
            f_act = cmp_dir / "act.txt"
            f_exp.write_text("1 2\n3 4\n3.14159265\n", encoding="utf-8")
            f_act.write_text("1\n2  3\n4\n3.14159200\n", encoding="utf-8")
            ok_flt, msg_flt = compare_outputs_tokens(f_act, f_exp, abs_tol=1e-6, rel_tol=1e-6)
            assert ok_flt, f"Expected float token match, got: {msg_flt}"
            ok_strict_tok, _ = compare_outputs_tokens(f_act, f_exp)
            assert not ok_strict_tok, "Strict tokens without tolerance should reject 3.14159200 vs 3.14159265"

            f_nan = cmp_dir / "nan.txt"
            f_nan.write_text("nan\n", encoding="utf-8")
            ok_nan, _ = compare_outputs_tokens(f_nan, f_nan, abs_tol=1e-6, rel_tol=1e-6, case_sensitive=True)
            assert ok_nan, "Identical string tokens ('nan' vs 'nan') should match literally"
            f_nan_num = cmp_dir / "num.txt"
            f_nan_num.write_text("0.0\n", encoding="utf-8")
            ok_nan2, _ = compare_outputs_tokens(f_nan, f_nan_num, abs_tol=1e-6, rel_tol=1e-6)
            assert not ok_nan2, "'nan' must never float-match 0.0"

            # Custom checker TLE watchdog verification
            sleep_chk = cmp_dir / "sleep_chk.py"
            f_in_tle = cmp_dir / "t.in"
            f_in_tle.write_text("1\n", encoding="utf-8")
            sleep_chk.write_text("import time\ntime.sleep(5)\n", encoding="utf-8")
            tle_ok, tle_msg = run_custom_checker(
                [sys.executable, "-u", str(sleep_chk)],
                f_in_tle,
                f_exp,
                f_act,
                cmp_dir,
                timeout_sec=0.35,
            )
            assert not tle_ok and "Time Limit Exceeded" in tle_msg, f"Unexpected checker timeout output: {tle_msg}"

        def _run_sse(payload: dict) -> tuple[int, dict]:
            req = urllib.request.Request(
                base_url + "/api/judge/run-stream",
                data=json.dumps(payload).encode("utf-8"),
                headers={**headers, "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw_text = resp.read().decode("utf-8", errors="replace")
            summary_obj = {}
            for block in raw_text.split("\n\n"):
                lines = block.splitlines()
                ev = ""
                data_s = ""
                for ln in lines:
                    if ln.startswith("event:"):
                        ev = ln[6:].strip()
                    elif ln.startswith("data:"):
                        data_s += ln[5:].strip()
                if ev == "summary" and data_s:
                    summary_obj = json.loads(data_s)
                elif ev == "compile_error" and data_s:
                    summary_obj = {"overall_verdict": "CE", "error": json.loads(data_s).get("error", "")}
            return 200, summary_obj

        syn_cid = "_step3_verify_contest"
        syn_dir = WORKSPACES_ROOT / syn_cid
        if syn_dir.exists():
            shutil.rmtree(syn_dir, ignore_errors=True)
        try:
            prob_a = syn_dir / "A-float"
            (prob_a / "data" / "sample").mkdir(parents=True, exist_ok=True)
            (prob_a / "domjudge-problem.ini").write_text("probid = A\nname = Float Precision\ntimelimit = 5\n", encoding="utf-8")
            (prob_a / "problem.yaml").write_text("validator_flags: float_tolerance 1e-6\nlimits:\n  memory: 512\n", encoding="utf-8")
            (prob_a / "data" / "sample" / "1.in").write_text("1 2\n", encoding="utf-8")
            (prob_a / "data" / "sample" / "1.ans").write_text("1 2\n3.14159265\n", encoding="utf-8")
            parse_contest_dir(syn_dir, TEMPLATES_DIR, contest_id=syn_cid, contest_title="Step 3 Verify")

            sc_put, _ = _request_json(
                base_url,
                f"/api/problems/{syn_cid}/A-float/code",
                method="PUT",
                payload={"lang": "python", "code": 'print("1\\n2\\n3.141592")\n'},
                headers=headers,
            )
            assert sc_put == 200

            _, sum_auto = _run_sse({"contest_id": syn_cid, "problem_id": "A-float", "lang": "python", "suite": "sample", "compare_mode": "auto"})
            assert sum_auto.get("overall_verdict") == "AC", f"Expected float auto AC, got {sum_auto}"

            _, sum_exact = _run_sse({"contest_id": syn_cid, "problem_id": "A-float", "lang": "python", "suite": "sample", "compare_mode": "exact"})
            assert sum_exact.get("overall_verdict") == "WA", f"Expected exact mode WA, got {sum_exact}"

            _request_json(
                base_url,
                f"/api/problems/{syn_cid}/A-float/code",
                method="PUT",
                payload={"lang": "python", "code": 'print("1\\n2\\n3.14159265")\n'},
                headers=headers,
            )
            _, sum_tok_ac = _run_sse({"contest_id": syn_cid, "problem_id": "A-float", "lang": "python", "suite": "sample", "compare_mode": "tokens"})
            assert sum_tok_ac.get("overall_verdict") == "AC", f"Expected whitespace-insensitive tokens AC, got {sum_tok_ac}"

            # Standard custom checker test (exit 0 = AC, non-zero = WA)
            std_checker = (
                "import sys\n"
                "from pathlib import Path\n"
                "exp = Path(sys.argv[2]).read_text().split()\n"
                "act = Path(sys.argv[3]).read_text().split()\n"
                "if len(exp) == len(act) and abs(float(exp[-1]) - float(act[-1])) < 0.05:\n"
                "    sys.exit(0)\n"
                "sys.stderr.write('too far')\n"
                "sys.exit(1)\n"
            )
            chk_sc, chk_res = _request_json(
                base_url,
                f"/api/problems/{syn_cid}/A-float/checker",
                method="PUT",
                payload={"lang": "python", "convention": "standard", "enabled": True, "code": std_checker},
                headers=headers,
            )
            assert chk_sc == 200 and chk_res.get("enabled") is True
            _request_json(
                base_url,
                f"/api/problems/{syn_cid}/A-float/code",
                method="PUT",
                payload={"lang": "python", "code": 'print("1 2 3.12")\n'},
                headers=headers,
            )
            _, sum_chk_ac = _run_sse({"contest_id": syn_cid, "problem_id": "A-float", "lang": "python", "suite": "sample", "compare_mode": "custom"})
            assert sum_chk_ac.get("overall_verdict") == "AC", f"Expected custom checker AC, got {sum_chk_ac}"

            _request_json(
                base_url,
                f"/api/problems/{syn_cid}/A-float/code",
                method="PUT",
                payload={"lang": "python", "code": 'print("1 2 9.99")\n'},
                headers=headers,
            )
            _, sum_chk_wa = _run_sse({"contest_id": syn_cid, "problem_id": "A-float", "lang": "python", "suite": "sample", "compare_mode": "custom"})
            assert sum_chk_wa.get("overall_verdict") == "WA", f"Expected custom checker WA, got {sum_chk_wa}"

            # DOMjudge convention checker test (stdin=actual, exit 42=AC, 43=WA)
            dom_checker = (
                "import sys\n"
                "toks = sys.stdin.read().split()\n"
                "sys.exit(42 if toks == ['42'] else 43)\n"
            )
            dom_sc, dom_res = _request_json(
                base_url,
                f"/api/problems/{syn_cid}/A-float/checker",
                method="PUT",
                payload={"lang": "python", "convention": "domjudge", "enabled": True, "code": dom_checker},
                headers=headers,
            )
            assert dom_sc == 200 and dom_res.get("convention") == "domjudge"
            _request_json(
                base_url,
                f"/api/problems/{syn_cid}/A-float/code",
                method="PUT",
                payload={"lang": "python", "code": 'print(42)\n'},
                headers=headers,
            )
            _, sum_dom_ac = _run_sse({"contest_id": syn_cid, "problem_id": "A-float", "lang": "python", "suite": "sample", "compare_mode": "custom"})
            assert sum_dom_ac.get("overall_verdict") == "AC", f"Expected DOMjudge checker AC, got {sum_dom_ac}"

            # UserState SM-2 review queue persistence round-trip
            rev_payload = {
                "reviews": {
                    f"{syn_cid}::A-float": {
                        "key": f"{syn_cid}::A-float",
                        "contest_id": syn_cid,
                        "problem_id": "A-float",
                        "repetitions": 2,
                        "interval_days": 6,
                        "ease_factor": 2.5,
                        "due_at": int(time.time() * 1000) + 518400000,
                        "note": "Remember epsilon tolerance",
                    }
                }
            }
            st_put_sc, st_put_res = _request_json(base_url, "/api/user/state", method="PUT", payload=rev_payload, headers=headers)
            assert st_put_sc == 200 and f"{syn_cid}::A-float" in (st_put_res.get("reviews") or {})
            st_get_sc, st_get_res = _request_json(base_url, "/api/user/state", method="GET", headers=headers)
            assert st_get_sc == 200 and (st_get_res.get("reviews") or {}).get(f"{syn_cid}::A-float", {}).get("interval_days") == 6

            # Topic & SM-2 Analytics endpoint verification (skips isReference runs, computes timer median & 14d forecast)
            hist_root = USER_WORKSPACES_ROOT / sid / syn_cid / "A-float"
            hist_root.mkdir(parents=True, exist_ok=True)
            now_ms_test = int(time.time() * 1000)
            (hist_root / "submissions_history.json").write_text(
                json.dumps([
                    {"id": "t1", "timestamp": now_ms_test, "kind": "Submission", "suite": "all", "lang": "python", "verdict": "AC", "passed": 1, "total": 1, "maxTimeMs": 12.0, "maxMemoryMb": 8.0, "isReference": False},
                    {"id": "t2", "timestamp": now_ms_test, "kind": "Submission", "suite": "all", "lang": "python", "verdict": "WA", "passed": 0, "total": 1, "maxTimeMs": 10.0, "maxMemoryMb": 8.0, "isReference": False},
                    {"id": "t3", "timestamp": now_ms_test, "kind": "Submission", "suite": "all", "lang": "cpp", "verdict": "AC", "passed": 1, "total": 1, "maxTimeMs": 5.0, "maxMemoryMb": 4.0, "isReference": True},
                ]),
                encoding="utf-8",
            )
            _request_json(
                base_url,
                "/api/user/state",
                method="PUT",
                payload={
                    "timers": {
                        "mode": "practice",
                        "contests": {
                            syn_cid: {
                                "problems": {
                                    "A-float": {"elapsedSec": 420, "solved": True, "solvedAtSec": 420, "wrongAttempts": 1}
                                }
                            }
                        },
                    },
                    "reviews": {
                        f"{syn_cid}::A-float": {
                            "key": f"{syn_cid}::A-float",
                            "contest_id": syn_cid,
                            "problem_id": "A-float",
                            "repetitions": 1,
                            "interval_days": 1,
                            "ease_factor": 2.1,
                            "due_at": now_ms_test - 3600 * 1000,
                        },
                        f"{syn_cid}::B-future": {
                            "key": f"{syn_cid}::B-future",
                            "contest_id": syn_cid,
                            "problem_id": "B-future",
                            "repetitions": 2,
                            "interval_days": 6,
                            "ease_factor": 2.5,
                            "due_at": now_ms_test + 3 * 86400 * 1000,
                        },
                    },
                },
                headers=headers,
            )
            an_sc, an_data = _request_json(base_url, "/api/analytics", method="GET", headers=headers)
            assert an_sc == 200, f"GET /api/analytics failed: {an_sc} {an_data}"
            ov = an_data["overview"]
            assert ov["total_attempts"] == 2, f"Expected 2 non-ref attempts, got {ov}"
            assert ov["ac_attempts"] == 1 and ov["accuracy_pct"] == 50.0, f"Unexpected accuracy: {ov}"
            assert ov["median_solve_sec"] == 420.0, f"Unexpected median solve time: {ov}"
            assert ov["due_now_count"] == 1 and ov["scheduled_reviews"] == 2, f"Unexpected review counts: {ov}"
            assert len(an_data["review_forecast"]) == 14 and an_data["review_forecast"][0]["total"] == 1
            assert an_data["review_forecast"][3]["total"] == 1, f"Expected D+3 forecast bucket=1, got {an_data['review_forecast']}"
            assert len(an_data["activity_14d"]) == 14 and an_data["activity_14d"][-1]["total"] == 2 and an_data["activity_14d"][-1]["ac"] == 1
            assert an_data["languages"] == [{"lang": "python", "attempts": 2, "ac_attempts": 1, "accuracy_pct": 50.0}], f"Expected cpp ref excluded: {an_data['languages']}"
            assert len(an_data["topics"]) >= 1 and len(an_data["ratings"]) >= 1
            print("Verified Step 3 float/token comparator, custom checkers (Standard + DOMjudge), SM-2 state persistence & Analytics API!")
        finally:
            if syn_dir.exists():
                shutil.rmtree(syn_dir, ignore_errors=True)

        # Verify Step 4: Cross-platform POSIX launchers, toolchain resolution, desktop wrapper & release bundler
        repo_root = APP_ROOT.parent
        for sh_path in (repo_root / "run.sh", APP_ROOT / "run.sh"):
            assert sh_path.exists(), f"Missing launcher {sh_path}"
            sh_bytes = sh_path.read_bytes()
            assert b"\r" not in sh_bytes, f"Launcher {sh_path} must use LF line endings only"
            assert sh_bytes.startswith(b"#!/usr/bin/env bash\n")

        py_cmd = _resolve_python_command("python")
        assert py_cmd, "Expected resolved Python command"
        tc_report = check_toolchains()
        assert tc_report.get("python", {}).get("available") is True, f"Python toolchain unavailable: {tc_report}"

        busy_fallback = launch_desktop.select_listen_port(preferred_port=port)
        assert busy_fallback != port and busy_fallback > 0, "Expected fallback free port when active port is busy"

        desktop_proc = subprocess.Popen(
            [sys.executable, str(APP_ROOT / "launch_desktop.py"), "--headless", "--port", "0"],
            cwd=str(APP_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            ready_url = ""
            deadline = time.monotonic() + 25.0
            while time.monotonic() < deadline:
                if desktop_proc.poll() is not None:
                    break
                line = desktop_proc.stdout.readline() if desktop_proc.stdout else ""
                if line.startswith("READY "):
                    ready_url = line.split()[1].strip()
                    break
                if not line:
                    time.sleep(0.1)
            if not ready_url:
                err_out = desktop_proc.stderr.read() if desktop_proc.stderr else ""
                raise AssertionError(f"launch_desktop.py --headless failed to emit READY (rc={desktop_proc.poll()}): {err_out}")
            sc_d, _, body_d = _get(ready_url, "/api/system/status")
            assert sc_d == 200 and "workspace_root" in body_d.decode("utf-8", errors="replace")
        finally:
            kill_process_tree(desktop_proc.pid)
            try:
                desktop_proc.wait(timeout=3)
            except Exception:
                desktop_proc.kill()

        with tempfile.TemporaryDirectory(prefix="step4_rel_tmp_") as rel_tmp:
            rel_res = build_release(output_dir=Path(rel_tmp), version="test", fmt="zip", dry_run=False)
            assert rel_res["files_count"] >= 50
            zip_out = Path(rel_res["artifacts"][0])
            assert zip_out.exists()
            with zipfile.ZipFile(zip_out, "r") as zf:
                names = zf.namelist()
                assert any(n.endswith("/run.sh") for n in names), "Portable bundle missing run.sh"
                assert any(n.endswith("/local-cp-judge/run.sh") for n in names), "Portable bundle missing nested run.sh"
                assert any(n.endswith("/local-cp-judge/launch_desktop.py") for n in names), "Portable bundle missing launch_desktop.py"
                assert any(n.endswith("/local-cp-judge/static/vendor/monaco/vs/loader.js") for n in names), "Missing offline Monaco"
                sh_info = next(z for z in zf.infolist() if z.filename.endswith("/run.sh"))
                assert ((sh_info.external_attr >> 16) & 0o111) == 0o111, "run.sh missing executable permission bit in zip"
                for forbidden in (".venv/", ".local_auth/", "user_workspaces/", "linked_practice_folders.json", ".auth.db"):
                    assert not any(forbidden in n for n in names), f"Portable bundle leaked excluded path {forbidden}"
        print("Verified Step 4 run.sh (LF), desktop wrapper (--headless), and portable offline release builder!")

        # Verify v1.2 AtCoder & CodeChef importer parsers (HTML + plain text) and URL matching
        with tempfile.TemporaryDirectory(prefix="v12_imp_tmp_") as imp_tmp:
            imp_reg = PracticeRegistry(Path(imp_tmp))
            ac_html = (
                '<div id="task-statement">'
                '<span class="lang-ja"><section><h3>問題文</h3><p>日本語テスト<span>ネスト</span></p></section></span>'
                '<span class="lang-en">'
                '<section><h3>Problem Statement</h3><p>Given N. <img src="/img/diagram.png"></p></section>'
                '<section><h3>Sample Input 1<span class="btn-copy">Copy</span></h3><pre>3\n1 2 3\n</pre></section>'
                '<section><h3>Sample Output 1<span class="btn-copy">Copy</span></h3><pre>6\n</pre></section>'
                '<section><h3>Sample Input 2</h3><pre>2\n4 5\n</pre></section>'
                '<section><h3>Sample Output 2</h3><pre>9\n</pre></section>'
                '</span></div>'
            )
            assert imp_reg._detect_import_platform("https://atcoder.jp/contests/abc350/tasks/abc350_a", ac_html) == "atcoder"
            ac_samples = imp_reg._extract_atcoder_samples_from_html(ac_html)
            assert ac_samples == [
                {"input": "3\n1 2 3\n", "output": "6\n"},
                {"input": "2\n4 5\n", "output": "9\n"},
            ], f"Unexpected AtCoder HTML samples: {ac_samples}"
            ac_doc = imp_reg.normalize_cf_statement_html(ac_html, title="ABC350 A", platform="atcoder")
            assert "日本語テスト" not in ac_doc and "Problem Statement" in ac_doc
            assert "https://atcoder.jp/img/diagram.png" in ac_doc
            assert "btn-copy" not in ac_doc
            assert "https://codeforces.com/static/vendor/" not in ac_doc

            ac_text = (
                "Problem Statement\nCompute sum.\n\n"
                "Sample Input 1\nCopy\n3\n10 20 30\n\n"
                "Sample Output 1\nCopy\n60\n\n"
                "Sample Input 2\n1\n7\n\nSample Output 2\n7\n"
            )
            ac_txt_html, ac_txt_samples = imp_reg._raw_text_to_html_and_samples("ABC Sum", ac_text, platform="atcoder")
            assert ac_txt_samples == [
                {"input": "3\n10 20 30\n", "output": "60\n"},
                {"input": "1\n7\n", "output": "7\n"},
            ], f"Unexpected AtCoder text samples: {ac_txt_samples}"
            assert "Compute sum." in ac_txt_html

            cc_html = (
                '<div class="problem-statement-container">'
                '<p>Chef has N apples. <a href="/problems/TEST">Link</a></p>'
                '<div data-testid="sample-input-1"><pre>2\n1 2\n</pre></div>'
                '<div data-testid="sample-output-1"><pre>3\n</pre></div>'
                '</div>'
            )
            assert imp_reg._detect_import_platform("https://www.codechef.com/problems/APPLES", cc_html) == "codechef"
            cc_samples = imp_reg._extract_codechef_samples_from_html(cc_html)
            assert cc_samples == [{"input": "2\n1 2\n", "output": "3\n"}], f"Unexpected CodeChef HTML samples: {cc_samples}"
            cc_doc = imp_reg.normalize_cf_statement_html(cc_html, title="Apples", platform="codechef")
            assert "https://www.codechef.com/problems/TEST" in cc_doc

            cc_text = (
                "Chef Apples\nProblem Statement\nAdd two numbers.\n"
                "Sample 1:\nInput\n2\n3 4\nOutput\n7\n"
                "Explanation:\n3 + 4 = 7.\n"
            )
            _, cc_txt_samples = imp_reg._raw_text_to_html_and_samples("Apples", cc_text, platform="codechef")
            assert cc_txt_samples == [{"input": "2\n3 4\n", "output": "7\n"}], f"Unexpected CodeChef text samples: {cc_txt_samples}"
        print("Verified v1.2 AtCoder & CodeChef HTML/text statement & sample parsers!")

        # Verify v1.3 Interactive Problem Support (parser, runner AC/WA/DOMjudge/TLE/truncation, API mode isolation)
        with tempfile.TemporaryDirectory(prefix="v13_int_tmp_") as int_tmp:
            int_root = Path(int_tmp)
            py_exe = _resolve_python_command("python")

            # 1) problem.yaml validation: custom interactive parsing (read-only bundled validator)
            ic_dir = int_root / "ic-contest"
            ic_prob = ic_dir / "A-guess"
            (ic_prob / "data" / "sample").mkdir(parents=True, exist_ok=True)
            (ic_prob / "output_validators").mkdir(parents=True, exist_ok=True)
            (ic_prob / "domjudge-problem.ini").write_text("probid = A\nname = Guess\ntimelimit = 2\n", encoding="utf-8")
            (ic_prob / "problem.yaml").write_text("name: Guess\nvalidation: custom interactive\n", encoding="utf-8")
            (ic_prob / "data" / "sample" / "1.in").write_text("73\n", encoding="utf-8")
            (ic_prob / "data" / "sample" / "1.ans").write_text("73\n", encoding="utf-8")
            (ic_prob / "output_validators" / "interactor.py").write_text("print(1)\n", encoding="utf-8")
            parsed_ic = parse_contest_dir(ic_dir, TEMPLATES_DIR, contest_id="ic-contest", contest_title="IC Test")
            assert parsed_ic.problems[0].validation_mode == "interactive", parsed_ic.problems[0].validation_mode
            assert parsed_ic.problems[0].has_bundled_validator is True

            build_dir = int_root / "build"
            tc = TestCaseInfo(
                name="sample/1",
                suite="sample",
                in_path=str((ic_prob / "data" / "sample" / "1.in").resolve()),
                ans_path=str((ic_prob / "data" / "sample" / "1.ans").resolve()),
            )
            int_script = int_root / "interactor.py"
            int_script.write_text(
                "import sys\nfrom pathlib import Path\n"
                "secret = int(Path(sys.argv[1]).read_text().strip())\n"
                "print(100, flush=True)\n"
                "for _ in range(20):\n"
                "    line = sys.stdin.readline()\n"
                "    if not line: break\n"
                "    op, x = line.split()[0], int(line.split()[1])\n"
                "    if op == '!':\n"
                "        if x == secret: sys.exit(0)\n"
                "        sys.stderr.write(f'Wrong guess {x} != {secret}\\n')\n"
                "        sys.exit(1)\n"
                "    print('<' if x < secret else ('>' if x > secret else '='), flush=True)\n"
                "sys.exit(1)\n",
                encoding="utf-8",
            )
            sol_ac = int_root / "sol_ac.py"
            sol_ac.write_text(
                "import sys\n"
                "n = int(sys.stdin.readline())\n"
                "lo, hi = 1, n\n"
                "while lo <= hi:\n"
                "    mid = (lo + hi) // 2\n"
                "    print(f'? {mid}', flush=True)\n"
                "    r = sys.stdin.readline().strip()\n"
                "    if r == '=':\n"
                "        print(f'! {mid}', flush=True)\n"
                "        break\n"
                "    elif r == '<': lo = mid + 1\n"
                "    else: hi = mid - 1\n",
                encoding="utf-8",
            )
            res_ac = run_interactive_test([py_exe, "-u", str(sol_ac)], [py_exe, "-u", str(int_script)], tc, build_dir, time_limit_sec=2.0)
            assert res_ac.verdict == "AC", f"Expected interactive AC, got {res_ac.verdict}: {res_ac.diff_message}"
            assert "[I->S] 100" in res_ac.interaction_transcript and "[S->I] ! 73" in res_ac.interaction_transcript

            # 2) DOMjudge interactive AC (exit 42 + judgemessage.txt)
            dom_int = int_root / "dom_int.py"
            dom_int.write_text(
                "import sys\nfrom pathlib import Path\n"
                "print('ping', flush=True)\n"
                "msg = sys.stdin.readline().strip()\n"
                "fb = Path(sys.argv[3])\n"
                "if msg == 'pong':\n"
                "    (fb / 'judgemessage.txt').write_text('Perfect ping-pong!', encoding='utf-8')\n"
                "    sys.exit(42)\n"
                "(fb / 'judgemessage.txt').write_text('Bad reply', encoding='utf-8')\n"
                "sys.exit(43)\n",
                encoding="utf-8",
            )
            dom_sol = int_root / "dom_sol.py"
            dom_sol.write_text("import sys\nif sys.stdin.readline().strip() == 'ping': print('pong', flush=True)\n", encoding="utf-8")
            res_dom = run_interactive_test(
                [py_exe, "-u", str(dom_sol)], [py_exe, "-u", str(dom_int)], tc, build_dir, convention="domjudge", time_limit_sec=2.0
            )
            assert res_dom.verdict == "AC" and "Perfect ping-pong!" in res_dom.diff_message, f"DOMjudge interactive failed: {res_dom}"

            # 3) WA precedence over BrokenPipeError in solution
            sol_wa = int_root / "sol_wa.py"
            sol_wa.write_text(
                "import sys, time\n"
                "sys.stdin.readline()\n"
                "print('! 1', flush=True)\n"
                "time.sleep(0.15)\n"
                "print('extra', flush=True)\n",
                encoding="utf-8",
            )
            res_wa = run_interactive_test([py_exe, "-u", str(sol_wa)], [py_exe, "-u", str(int_script)], tc, build_dir, time_limit_sec=2.0)
            assert res_wa.verdict == "WA" and "Wrong guess 1 != 73" in res_wa.diff_message, f"Expected WA (not RE), got {res_wa}"

            # 4) Deadlock / idleness TLE
            sol_hang = int_root / "sol_hang.py"
            sol_hang.write_text("import sys\nsys.stdin.readline()\nsys.stdin.readline()\n", encoding="utf-8")
            res_tle = run_interactive_test([py_exe, "-u", str(sol_hang)], [py_exe, "-u", str(int_script)], tc, build_dir, time_limit_sec=0.8)
            assert res_tle.verdict == "TLE", f"Expected TLE on deadlock, got {res_tle}"

            # 5) Transcript truncation cap (> 200 turns)
            noisy_int = int_root / "noisy_int.py"
            noisy_int.write_text("for i in range(260): print(f'msg-{i}', flush=True)\n", encoding="utf-8")
            quiet_sol = int_root / "quiet_sol.py"
            quiet_sol.write_text("import sys\nfor _ in sys.stdin: pass\n", encoding="utf-8")
            res_trunc = run_interactive_test([py_exe, "-u", str(quiet_sol)], [py_exe, "-u", str(noisy_int)], tc, build_dir, time_limit_sec=3.0)
            assert res_trunc.verdict == "AC" and "truncated" in res_trunc.interaction_transcript, f"Expected truncated transcript, got len={len(res_trunc.interaction_transcript)}"

        # 6) API mode isolation: saving interactor does NOT overwrite saved checker
        api_cid, api_pid = "10sep-contest", "A-rabbit-frog-1"
        sc_pchk, _ = _request_json(
            base_url,
            f"/api/problems/{api_cid}/{api_pid}/checker",
            method="PUT",
            payload={"mode": "checker", "lang": "python", "convention": "standard", "enabled": False, "code": "# saved-checker\n"},
            headers={"X-Session-Id": sid},
        )
        assert sc_pchk == 200
        sc_pint, _ = _request_json(
            base_url,
            f"/api/problems/{api_cid}/{api_pid}/checker",
            method="PUT",
            payload={
                "mode": "interactive",
                "lang": "python",
                "convention": "standard",
                "enabled": True,
                "code": (
                    "# saved-interactor\n"
                    "import sys\n"
                    "print('hello', flush=True)\n"
                    "reply = sys.stdin.readline().strip()\n"
                    "sys.exit(0 if reply == 'world' else 1)\n"
                ),
            },
            headers={"X-Session-Id": sid},
        )
        assert sc_pint == 200
        sc_gi, _, body_gi = _get(base_url, f"/api/problems/{api_cid}/{api_pid}/checker?mode=interactive", headers={"X-Session-Id": sid})
        gi_json = json.loads(body_gi.decode("utf-8"))
        assert sc_gi == 200 and gi_json["mode"] == "interactive" and gi_json["enabled"] is True and "# saved-interactor" in gi_json["code"]
        sc_gc, _, body_gc = _get(base_url, f"/api/problems/{api_cid}/{api_pid}/checker?mode=checker", headers={"X-Session-Id": sid})
        gc_json = json.loads(body_gc.decode("utf-8"))
        assert sc_gc == 200 and gc_json["mode"] == "checker" and gc_json["enabled"] is False and "# saved-checker" in gc_json["code"]

        # 7) End-to-end SSE /api/judge/run-stream interactive run emits transcript + AC
        sc_code, _ = _request_json(
            base_url,
            f"/api/problems/{api_cid}/{api_pid}/code",
            method="PUT",
            payload={"lang": "python", "code": "import sys\nif sys.stdin.readline().strip() == 'hello': print('world', flush=True)\n"},
            headers={"X-Session-Id": sid},
        )
        assert sc_code == 200
        sse_req = urllib.request.Request(
            base_url + "/api/judge/run-stream",
            data=json.dumps({
                "contest_id": api_cid,
                "problem_id": api_pid,
                "lang": "python",
                "suite": "sample",
                "compare_mode": "interactive",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Session-Id": sid},
            method="POST",
        )
        with urllib.request.urlopen(sse_req, timeout=30) as sse_resp:
            sse_body = sse_resp.read().decode("utf-8", errors="replace")
        assert '"overall_verdict": "AC"' in sse_body or '"overall_verdict":"AC"' in sse_body, sse_body[:600]
        assert "[I->S] hello" in sse_body and "[S->I] world" in sse_body, sse_body[:600]
        print("Verified v1.3 Interactive Problem Support (parser, AC/DOMjudge/WA/TLE/truncation, API mode isolation, SSE)!")

        # Verify v1.3 Stress Testing UI Upgrades (seeded custom generator, full-file diff >500B, custom checker & interactive stress without reference, generator CE)
        st_cid, st_pid = "10sep-contest", "A-rabbit-frog-1"
        # 1) Generator GET/PUT round-trip
        gen_code = (
            "import sys\n"
            "seed = int(sys.argv[1])\n"
            "print(seed)\n"
        )
        sc_gp, gp_data = _request_json(
            base_url,
            f"/api/problems/{st_cid}/{st_pid}/generator",
            method="PUT",
            payload={"lang": "python", "enabled": True, "code": gen_code},
            headers={"X-Session-Id": sid},
        )
        assert sc_gp == 200 and gp_data["enabled"] is True and gp_data["lang"] == "python"
        sc_gg, _, body_gg = _get(base_url, f"/api/problems/{st_cid}/{st_pid}/generator", headers={"X-Session-Id": sid})
        gg_data = json.loads(body_gg.decode("utf-8"))
        assert sc_gg == 200 and gg_data["enabled"] is True and "seed = int(sys.argv[1])" in gg_data["code"]

        # 2) Full-file mismatch detection BEYOND 500 bytes (preview truncation regression fix!)
        long_ref_code = (
            "import sys\n"
            "s = sys.stdin.read().strip()\n"
            "print('A' * 650 + '_' + s)\n"
        )
        long_sol_code = (
            "import sys\n"
            "s = sys.stdin.read().strip()\n"
            "print('A' * 650 + '_WRONG_' + s)\n"
        )
        sc_rc, _ = _request_json(
            base_url, f"/api/problems/{st_cid}/{st_pid}/code",
            method="PUT", payload={"lang": "python", "code": long_sol_code},
            headers={"X-Session-Id": sid},
        )
        assert sc_rc == 200
        # Save brute.py into user's isolated workspace
        st_ws_dir = USER_WORKSPACES_ROOT / sid / st_cid / st_pid / "workspace"
        st_ws_dir.mkdir(parents=True, exist_ok=True)
        (st_ws_dir / "brute.py").write_text(long_ref_code, encoding="utf-8")
        sc_st_long, st_long = _request_json(
            base_url,
            f"/api/problems/{st_cid}/{st_pid}/stress-test",
            method="POST",
            payload={
                "contest_id": st_cid,
                "problem_id": st_pid,
                "lang": "python",
                "brute_ref": "brute.py",
                "max_iterations": 2,
                "compare_mode": "exact",
                "use_generator": True,
                "seed": 4242,
            },
            headers={"X-Session-Id": sid},
            timeout=30,
        )
        assert sc_st_long == 200 and st_long["status"] == "mismatch", f"Expected >500B mismatch, got {st_long}"
        assert st_long["seed"] == 4242 and st_long["generator_used"] == "custom (python)" and st_long["input_text"].strip() == "4242"

        # 3) Custom checker stress test WITHOUT reference solution
        sc_chk_put, _ = _request_json(
            base_url, f"/api/problems/{st_cid}/{st_pid}/checker",
            method="PUT",
            payload={
                "mode": "checker", "lang": "python", "convention": "standard", "enabled": True,
                "code": (
                    "import sys\nfrom pathlib import Path\n"
                    "inp = int(Path(sys.argv[1]).read_text().strip())\n"
                    "out = int(Path(sys.argv[3]).read_text().strip())\n"
                    "if out == inp * 2: sys.exit(0)\n"
                    "sys.stderr.write(f'Expected {inp*2}, got {out}\\n'); sys.exit(1)\n"
                ),
            },
            headers={"X-Session-Id": sid},
        )
        assert sc_chk_put == 200
        _request_json(
            base_url, f"/api/problems/{st_cid}/{st_pid}/code",
            method="PUT", payload={"lang": "python", "code": "import sys\nprint(int(sys.stdin.read()) * 3)\n"},
            headers={"X-Session-Id": sid},
        )
        sc_st_chk, st_chk = _request_json(
            base_url, f"/api/problems/{st_cid}/{st_pid}/stress-test",
            method="POST",
            payload={
                "contest_id": st_cid, "problem_id": st_pid, "lang": "python",
                "brute_ref": None, "max_iterations": 2, "compare_mode": "custom", "use_generator": True, "seed": 7,
            },
            headers={"X-Session-Id": sid},
            timeout=30,
        )
        assert sc_st_chk == 200 and st_chk["status"] == "mismatch" and "Expected 14, got 21" in (st_chk.get("diff_message") or ""), f"Custom checker stress failed: {st_chk}"

        # 4) Interactive stress test WITHOUT reference solution (returns transcript + seed!)
        sc_int_put, _ = _request_json(
            base_url, f"/api/problems/{st_cid}/{st_pid}/checker",
            method="PUT",
            payload={
                "mode": "interactive", "lang": "python", "convention": "standard", "enabled": True,
                "code": (
                    "import sys\nfrom pathlib import Path\n"
                    "secret = int(Path(sys.argv[1]).read_text().strip())\n"
                    "print('GUESS', flush=True)\n"
                    "ans = int(sys.stdin.readline().strip())\n"
                    "if ans == secret: sys.exit(0)\n"
                    "sys.stderr.write(f'bad guess {ans} != {secret}\\n'); sys.exit(1)\n"
                ),
            },
            headers={"X-Session-Id": sid},
        )
        assert sc_int_put == 200
        _request_json(
            base_url, f"/api/problems/{st_cid}/{st_pid}/code",
            method="PUT", payload={"lang": "python", "code": "import sys\nsys.stdin.readline()\nprint(999, flush=True)\n"},
            headers={"X-Session-Id": sid},
        )
        sc_st_int, st_int = _request_json(
            base_url, f"/api/problems/{st_cid}/{st_pid}/stress-test",
            method="POST",
            payload={
                "contest_id": st_cid, "problem_id": st_pid, "lang": "python",
                "brute_ref": None, "max_iterations": 2, "compare_mode": "interactive", "use_generator": True, "seed": 55,
            },
            headers={"X-Session-Id": sid},
            timeout=30,
        )
        assert sc_st_int == 200 and st_int["status"] == "mismatch" and st_int["seed"] == 55, f"Interactive stress failed: {st_int}"
        assert "[I->S] GUESS" in st_int["interaction_transcript"] and "[S->I] 999" in st_int["interaction_transcript"], st_int

        # 5) Generator CE returns clean error status
        _request_json(
            base_url, f"/api/problems/{st_cid}/{st_pid}/generator",
            method="PUT", payload={"lang": "python", "enabled": True, "code": "def broken(:\n"},
            headers={"X-Session-Id": sid},
        )
        sc_st_gce, st_gce = _request_json(
            base_url, f"/api/problems/{st_cid}/{st_pid}/stress-test",
            method="POST",
            payload={
                "contest_id": st_cid, "problem_id": st_pid, "lang": "python",
                "brute_ref": None, "max_iterations": 2, "compare_mode": "interactive", "use_generator": True, "seed": 1,
            },
            headers={"X-Session-Id": sid},
            timeout=30,
        )
        assert sc_st_gce == 200 and st_gce["status"] == "error" and "Generator compilation error" in (st_gce.get("message") or ""), st_gce
        print("Verified v1.3 Stress Testing UI Upgrades (generator API, >500B diff, custom checker, interactive transcript, gen CE)!")

        # Verify Custom CP Snippet Library CRUD API
        sc_sn_c, sn_created = _request_json(
            base_url,
            "/api/snippets",
            method="POST",
            payload={"title": "Lazy SegTree", "lang": "cpp", "category": "Data Structures", "code": "struct SegTree {};\n"},
            headers={"X-Session-Id": sid},
        )
        assert sc_sn_c == 201 and sn_created["title"] == "Lazy SegTree" and sn_created["lang"] == "cpp", sn_created
        sn_id = sn_created["id"]

        sc_sn_py, _ = _request_json(
            base_url,
            "/api/snippets",
            method="POST",
            payload={"title": "Py Fast IO", "lang": "python", "category": "Template", "code": "import sys\n"},
            headers={"X-Session-Id": sid},
        )
        assert sc_sn_py == 201

        sc_sn_l, _, body_sn_l = _get(base_url, "/api/snippets?lang=cpp", headers={"X-Session-Id": sid})
        sn_list = json.loads(body_sn_l.decode("utf-8"))
        assert sc_sn_l == 200 and len(sn_list["snippets"]) == 1 and sn_list["snippets"][0]["id"] == sn_id, sn_list

        sc_sn_u, sn_upd = _request_json(
            base_url,
            f"/api/snippets/{sn_id}",
            method="PUT",
            payload={"title": "Lazy SegTree v2", "lang": "cpp", "category": "DS", "code": "struct SegTree { int n; };\n"},
            headers={"X-Session-Id": sid},
        )
        assert sc_sn_u == 200 and sn_upd["title"] == "Lazy SegTree v2", sn_upd

        sc_sn_bad, _ = _request_json(
            base_url,
            "/api/snippets",
            method="POST",
            payload={"title": "", "lang": "cpp", "category": "DS", "code": "int x;\n"},
            headers={"X-Session-Id": sid},
        )
        assert sc_sn_bad == 400

        sc_sn_d, sn_del = _request_json(
            base_url,
            f"/api/snippets/{sn_id}",
            method="DELETE",
            headers={"X-Session-Id": sid},
        )
        assert sc_sn_d == 200 and sn_del.get("deleted") is True

        sc_sn_404, _ = _request_json(
            base_url,
            f"/api/snippets/{sn_id}",
            method="DELETE",
            headers={"X-Session-Id": sid},
        )
        assert sc_sn_404 == 404
        print("Verified Custom CP Snippet Library CRUD API (POST/GET/PUT/DELETE, lang filter, 400/404)!")

        print("ALL ENDPOINTS RETURNED 200 OK CLEANLY!")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        tmp_dir = USER_WORKSPACES_ROOT / sid
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
