from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from app.main import USER_WORKSPACES_ROOT  # noqa: E402


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _get(base_url: str, path: str, headers: dict[str, str] | None = None, timeout: int = 20) -> tuple[int, str, bytes]:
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
        print("System status:", sc, sys_data["os_name"], "C++ ready:", sys_data["compilers"].get("cpp", {}).get("available"))
        assert sys_data["compilers"].get("cpp", {}).get("available") is True

        # Linked Practice Folders verification (E:\CP Practice)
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

            # Run SSE sample judging with C++ (g++)
            run_sc, _, run_sse = _get(
                base_url,
                f"/api/judge/run-stream?contest_id={bs_sheet['contest_id']}&problem_id={eq_prob['problem_id']}&lang=cpp&suite=sample",
                headers=headers,
            )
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
            py_run_sc, _, py_sse = _get(
                base_url,
                f"/api/judge/run-stream?contest_id={tle900['contest_id']}&problem_id=A_1904&lang=python&suite=sample",
                headers=headers,
            )
            assert py_run_sc == 200
            py_sse_text = py_sse.decode("utf-8", errors="replace")
            assert '"overall_verdict":"AC"' in py_sse_text or '"overall_verdict": "AC"' in py_sse_text
            print("Verified TLE-900/A_1904 CF URL & Python AC sample run!")

        # Verify CF API enrichment (contest+index AND title-named problems like Eating Queries -> 1676E)
        if practice_sheets:
            enr_sc, enr_data = _request_json(base_url, "/api/practice/enrich-cf", method="POST", timeout=35)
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
                cf_sc, cf_sync = _request_json(base_url, "/api/practice/sync-cf-verdicts?handle=tourist", method="POST", timeout=35)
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
