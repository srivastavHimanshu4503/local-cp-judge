from __future__ import annotations

from pathlib import Path

from app.models import TestCaseInfo
from app.runner import (
    compile_source,
    run_command_to_file,
    run_custom_input,
    run_generator_with_seed,
    run_single_test,
)


def test_compile_and_run_python_verdicts(tmp_path: Path) -> None:
    build_dir = tmp_path / "build"
    bad_src = tmp_path / "bad.py"
    bad_src.write_text("def broken(:\n", encoding="utf-8")
    ce = compile_source(bad_src, "python", build_dir)
    assert ce.success is False and ce.error

    good_src = tmp_path / "sol.py"
    good_src.write_text("import sys\nprint(int(sys.stdin.read()) * 2)\n", encoding="utf-8")
    ok = compile_source(good_src, "python", build_dir)
    assert ok.success is True

    in_p = tmp_path / "1.in"
    ans_p = tmp_path / "1.ans"
    wrong_ans = tmp_path / "2.ans"
    in_p.write_text("21\n", encoding="utf-8")
    ans_p.write_text("42\n", encoding="utf-8")
    wrong_ans.write_text("99\n", encoding="utf-8")

    res_ac = run_single_test(ok.run_cmd, TestCaseInfo(name="s/1", suite="sample", in_path=str(in_p), ans_path=str(ans_p)), build_dir)
    assert res_ac.verdict == "AC"

    res_wa = run_single_test(ok.run_cmd, TestCaseInfo(name="s/2", suite="sample", in_path=str(in_p), ans_path=str(wrong_ans)), build_dir)
    assert res_wa.verdict == "WA"

    cust = run_custom_input(ok.run_cmd, "7\n", build_dir)
    assert cust.verdict == "AC" and cust.stdout_preview.strip() == "14"

    out_disk = tmp_path / "full.out"
    v_disk, err_disk = run_command_to_file(ok.run_cmd, in_p, out_disk, build_dir)
    assert v_disk == "AC" and err_disk == "" and out_disk.read_text().strip() == "42"


def test_runner_re_and_generator_error(tmp_path: Path) -> None:
    build_dir = tmp_path / "build"
    re_src = tmp_path / "re.py"
    re_src.write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    comp = compile_source(re_src, "python", build_dir)
    assert comp.success
    in_p = tmp_path / "1.in"
    in_p.write_text("", encoding="utf-8")
    res_re = run_single_test(comp.run_cmd, TestCaseInfo(name="s/re", suite="sample", in_path=str(in_p), ans_path=""), build_dir)
    assert res_re.verdict == "RE" and "boom" in res_re.stderr_preview

    ok_g, _, err_g = run_generator_with_seed(comp.run_cmd, 1, build_dir)
    assert not ok_g and "exited with code" in err_g
