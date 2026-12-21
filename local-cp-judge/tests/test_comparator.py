from __future__ import annotations

from pathlib import Path

from app.comparator import compare_outputs, compare_outputs_tokens, read_file_preview


def test_compare_outputs_crlf_and_trailing_whitespace(tmp_path: Path) -> None:
    act = tmp_path / "act.out"
    exp = tmp_path / "exp.ans"
    act.write_bytes(b"1 2 3  \r\n4 5\t\r\n\r\n")
    exp.write_bytes(b"1 2 3\n4 5\n")
    ok, msg = compare_outputs(act, exp)
    assert ok and "Matched 2 line(s)" in msg


def test_compare_outputs_mismatch_reports_line(tmp_path: Path) -> None:
    act = tmp_path / "act.out"
    exp = tmp_path / "exp.ans"
    act.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    exp.write_text("alpha\nBETA\ngamma\n", encoding="utf-8")
    ok, msg = compare_outputs(act, exp)
    assert not ok and "line 2" in msg


def test_compare_outputs_tokens_float_tolerance(tmp_path: Path) -> None:
    act = tmp_path / "act.out"
    exp = tmp_path / "exp.ans"
    act.write_text("1.0000005  YES\n", encoding="utf-8")
    exp.write_text("1.0\nyes\n", encoding="utf-8")
    ok, _ = compare_outputs_tokens(act, exp, abs_tol=1e-6, rel_tol=1e-6, case_sensitive=False)
    assert ok
    ok_fail, msg = compare_outputs_tokens(act, exp, abs_tol=1e-9, rel_tol=1e-9, case_sensitive=False)
    assert not ok_fail and "diff=" in msg


def test_compare_outputs_tokens_rejects_nan_and_inf(tmp_path: Path) -> None:
    act = tmp_path / "act.out"
    exp = tmp_path / "exp.ans"
    act.write_text("nan\n", encoding="utf-8")
    exp.write_text("1.0\n", encoding="utf-8")
    ok, _ = compare_outputs_tokens(act, exp, abs_tol=1e-3, rel_tol=1e-3)
    assert not ok


def test_read_file_preview_truncates(tmp_path: Path) -> None:
    f = tmp_path / "big.txt"
    f.write_text("A" * 1200, encoding="utf-8")
    preview = read_file_preview(f, max_bytes=200)
    assert preview.startswith("A" * 200)
    assert "truncated" in preview
