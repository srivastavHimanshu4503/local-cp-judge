from __future__ import annotations

from pathlib import Path

from app.practice import PracticeRegistry


def test_atcoder_html_and_text_importers(tmp_path: Path) -> None:
    reg = PracticeRegistry(tmp_path)
    html = (
        '<div id="task-statement">'
        '<span class="lang-ja"><section><h3>問題文</h3><p>日本語<span>入れ子</span></p></section></span>'
        '<span class="lang-en">'
        '<section><h3>Problem Statement</h3><p>Sum array. <img src="/img/a.png"></p></section>'
        '<section><h3>Sample Input 1<span class="btn-copy">Copy</span></h3><pre>2\n3 4\n</pre></section>'
        '<section><h3>Sample Output 1<span class="btn-copy">Copy</span></h3><pre>7\n</pre></section>'
        '</span></div>'
    )
    assert reg._detect_import_platform("https://atcoder.jp/contests/abc100/tasks/abc100_a", html) == "atcoder"
    assert reg._extract_atcoder_samples_from_html(html) == [{"input": "2\n3 4\n", "output": "7\n"}]
    doc = reg.normalize_cf_statement_html(html, title="ABC100 A", platform="atcoder")
    assert "日本語" not in doc
    assert "btn-copy" not in doc
    assert "https://atcoder.jp/img/a.png" in doc


def test_codechef_html_and_text_importers(tmp_path: Path) -> None:
    reg = PracticeRegistry(tmp_path)
    html = (
        '<div class="problem-statement">'
        '<p>Apples <a href="/problems/TEST">ref</a></p>'
        '<div data-testid="sample-input-1"><pre>1\n5\n</pre></div>'
        '<div data-testid="sample-output-1"><pre>5\n</pre></div>'
        '</div>'
    )
    assert reg._detect_import_platform("https://www.codechef.com/problems/TEST", html) == "codechef"
    assert reg._extract_codechef_samples_from_html(html) == [{"input": "1\n5\n", "output": "5\n"}]
    doc = reg.normalize_cf_statement_html(html, title="Test", platform="codechef")
    assert "https://www.codechef.com/problems/TEST" in doc

    text = "Title\nSample 1:\nInput\n2\n3 4\nOutput\n7\nExplanation:\n3+4=7\n"
    _, samples = reg._raw_text_to_html_and_samples("Title", text, platform="codechef")
    assert samples == [{"input": "2\n3 4\n", "output": "7\n"}]
