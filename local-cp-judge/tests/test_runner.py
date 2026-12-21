from __future__ import annotations

from pathlib import Path

from app.models import TestCaseInfo
from app.runner import (
    _resolve_python_command,
    run_custom_checker,
    run_generator_with_seed,
    run_interactive_test,
)


def test_custom_checker_standard_and_domjudge(tmp_path: Path) -> None:
    py = _resolve_python_command("python")
    in_p = tmp_path / "1.in"
    ans_p = tmp_path / "1.ans"
    out_p = tmp_path / "1.out"
    in_p.write_text("5\n", encoding="utf-8")
    ans_p.write_text("10\n", encoding="utf-8")
    out_p.write_text("10\n", encoding="utf-8")

    std_chk = tmp_path / "std.py"
    std_chk.write_text(
        "import sys\nfrom pathlib import Path\n"
        "sys.exit(0 if Path(sys.argv[2]).read_text().strip() == Path(sys.argv[3]).read_text().strip() else 1)\n",
        encoding="utf-8",
    )
    ok, _ = run_custom_checker([py, "-u", str(std_chk)], in_p, ans_p, out_p, tmp_path / "b1", convention="standard")
    assert ok

    dom_chk = tmp_path / "dom.py"
    dom_chk.write_text(
        "import sys\nfrom pathlib import Path\n"
        "fb = Path(sys.argv[3])\n"
        "(fb / 'judgemessage.txt').write_text('ok-msg', encoding='utf-8')\n"
        "sys.exit(42)\n",
        encoding="utf-8",
    )
    ok_d, msg_d = run_custom_checker([py, "-u", str(dom_chk)], in_p, ans_p, out_p, tmp_path / "b2", convention="domjudge")
    assert ok_d and "ok-msg" in msg_d


def test_interactive_ac_wa_precedence_and_deadlock(tmp_path: Path) -> None:
    py = _resolve_python_command("python")
    in_p = tmp_path / "1.in"
    ans_p = tmp_path / "1.ans"
    in_p.write_text("17\n", encoding="utf-8")
    ans_p.write_text("17\n", encoding="utf-8")
    tc = TestCaseInfo(name="sample/1", suite="sample", in_path=str(in_p), ans_path=str(ans_p))

    inter = tmp_path / "int.py"
    inter.write_text(
        "import sys\nfrom pathlib import Path\n"
        "s = int(Path(sys.argv[1]).read_text().strip())\n"
        "print('GO', flush=True)\n"
        "g = int(sys.stdin.readline().strip())\n"
        "if g == s: sys.exit(0)\n"
        "sys.stderr.write(f'bad {g}\\n'); sys.exit(1)\n",
        encoding="utf-8",
    )

    sol_ac = tmp_path / "ac.py"
    sol_ac.write_text("import sys\nsys.stdin.readline()\nprint(17, flush=True)\n", encoding="utf-8")
    r_ac = run_interactive_test([py, "-u", str(sol_ac)], [py, "-u", str(inter)], tc, tmp_path / "bi1", time_limit_sec=2.0)
    assert r_ac.verdict == "AC" and "[I->S] GO" in r_ac.interaction_transcript and "[S->I] 17" in r_ac.interaction_transcript

    sol_wa = tmp_path / "wa.py"
    sol_wa.write_text("import sys, time\nsys.stdin.readline()\nprint(9, flush=True)\ntime.sleep(0.1)\nprint('x', flush=True)\n", encoding="utf-8")
    r_wa = run_interactive_test([py, "-u", str(sol_wa)], [py, "-u", str(inter)], tc, tmp_path / "bi2", time_limit_sec=2.0)
    assert r_wa.verdict == "WA" and "bad 9" in r_wa.diff_message

    sol_hang = tmp_path / "hang.py"
    sol_hang.write_text("import sys\nsys.stdin.readline()\nsys.stdin.readline()\n", encoding="utf-8")
    r_tle = run_interactive_test([py, "-u", str(sol_hang)], [py, "-u", str(inter)], tc, tmp_path / "bi3", time_limit_sec=0.6)
    assert r_tle.verdict == "TLE"


def test_generator_with_seed_is_deterministic(tmp_path: Path) -> None:
    py = _resolve_python_command("python")
    gen = tmp_path / "gen.py"
    gen.write_text("import random, sys\nr = random.Random(int(sys.argv[1]))\nprint(r.randint(1, 10**6))\n", encoding="utf-8")
    ok1, out1, _ = run_generator_with_seed([py, "-u", str(gen)], 12345, tmp_path / "gb")
    ok2, out2, _ = run_generator_with_seed([py, "-u", str(gen)], 12345, tmp_path / "gb")
    assert ok1 and ok2 and out1 == out2
