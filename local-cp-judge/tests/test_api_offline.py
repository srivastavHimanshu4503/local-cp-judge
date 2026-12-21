from __future__ import annotations

import uuid

from tests.conftest import http_json


def test_system_status_and_snippets_crud(live_server: str) -> None:
    sid = f"u_pytest_{uuid.uuid4().hex[:12]}"
    hdrs = {"X-Session-Id": sid}

    sc_st, body_st, _ = http_json(live_server, "/api/system/status")
    assert sc_st == 200 and body_st["compilers"]["python"]["available"] is True

    sc_c, created, _ = http_json(
        live_server,
        "/api/snippets",
        method="POST",
        payload={"title": "Pytest SegTree", "lang": "cpp", "category": "DS", "code": "struct ST {};\n"},
        headers=hdrs,
    )
    assert sc_c == 201 and created["title"] == "Pytest SegTree"
    sn_id = created["id"]

    sc_l, listed, _ = http_json(live_server, "/api/snippets?lang=cpp", headers=hdrs)
    assert sc_l == 200 and any(s["id"] == sn_id for s in listed["snippets"])

    sc_u, updated, _ = http_json(
        live_server,
        f"/api/snippets/{sn_id}",
        method="PUT",
        payload={"title": "Pytest SegTree v2", "lang": "cpp", "category": "DS", "code": "struct ST { int n; };\n"},
        headers=hdrs,
    )
    assert sc_u == 200 and updated["title"] == "Pytest SegTree v2"

    sc_d, deleted, _ = http_json(live_server, f"/api/snippets/{sn_id}", method="DELETE", headers=hdrs)
    assert sc_d == 200 and deleted["deleted"] is True


def test_analytics_and_checker_generator_roundtrip(live_server: str) -> None:
    sid = f"u_pytest_{uuid.uuid4().hex[:12]}"
    hdrs = {"X-Session-Id": sid}

    sc_a, ana, _ = http_json(live_server, "/api/analytics", headers=hdrs)
    assert sc_a == 200 and "overview" in ana and "topics" in ana

    cid, pid = "10sep-contest", "A-rabbit-frog-1"
    sc_g, gen, _ = http_json(
        live_server,
        f"/api/problems/{cid}/{pid}/generator",
        method="PUT",
        payload={"lang": "python", "enabled": True, "code": "import sys\nprint(sys.argv[1])\n"},
        headers=hdrs,
    )
    assert sc_g == 200 and gen["enabled"] is True

    sc_chk, chk, _ = http_json(
        live_server,
        f"/api/problems/{cid}/{pid}/checker",
        method="PUT",
        payload={"mode": "interactive", "lang": "python", "convention": "standard", "enabled": True, "code": "import sys\nsys.exit(0)\n"},
        headers=hdrs,
    )
    assert sc_chk == 200 and chk["mode"] == "interactive" and chk["enabled"] is True
