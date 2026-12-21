from __future__ import annotations

from pathlib import Path

from app.parser import is_ignored_path, natural_sort_key, parse_contest_dir


def test_ignored_macos_metadata() -> None:
    assert is_ignored_path(Path("__MACOSX/foo/1.in"))
    assert is_ignored_path(Path("contest/._domjudge-problem.ini"))
    assert is_ignored_path(Path("contest/.DS_Store"))
    assert not is_ignored_path(Path("contest/data/sample/1.in"))


def test_natural_sort_order() -> None:
    items = ["10-max", "2-small", "1-tiny", "03-mid"]
    assert sorted(items, key=natural_sort_key) == ["1-tiny", "2-small", "03-mid", "10-max"]


def test_parse_contest_dir_validation_modes(tmp_path: Path) -> None:
    tpl_dir = tmp_path / "templates"
    tpl_dir.mkdir()
    (tpl_dir / "python_template.py").write_text("print(1)\n", encoding="utf-8")

    cdir = tmp_path / "sample-contest"
    p_float = cdir / "A-float"
    (p_float / "data" / "sample").mkdir(parents=True)
    (p_float / "domjudge-problem.ini").write_text("probid = A\nname = Float\ntimelimit = 1.5\n", encoding="utf-8")
    (p_float / "problem.yaml").write_text("name: Float\nvalidator_flags: float_tolerance 1e-6 case_insensitive\n", encoding="utf-8")
    (p_float / "data" / "sample" / "1.in").write_text("1\n", encoding="utf-8")
    (p_float / "data" / "sample" / "1.ans").write_text("1.0\n", encoding="utf-8")

    p_int = cdir / "B-interactive"
    (p_int / "data" / "sample").mkdir(parents=True)
    (p_int / "output_validators").mkdir(parents=True)
    (p_int / "domjudge-problem.ini").write_text("probid = B\nname = Guess\ntimelimit = 2\n", encoding="utf-8")
    (p_int / "problem.yaml").write_text("name: Guess\nvalidation: custom interactive\n", encoding="utf-8")
    (p_int / "data" / "sample" / "1.in").write_text("42\n", encoding="utf-8")
    (p_int / "data" / "sample" / "1.ans").write_text("42\n", encoding="utf-8")
    (p_int / "output_validators" / "interactor.py").write_text("pass\n", encoding="utf-8")

    meta = parse_contest_dir(cdir, tpl_dir, contest_id="sample-contest", contest_title="Sample")
    assert len(meta.problems) == 2
    assert meta.problems[0].validation_mode == "float"
    assert meta.problems[0].float_abs_tol == 1e-6
    assert meta.problems[0].case_sensitive is False
    assert meta.problems[1].validation_mode == "interactive"
    assert meta.problems[1].has_bundled_validator is True
