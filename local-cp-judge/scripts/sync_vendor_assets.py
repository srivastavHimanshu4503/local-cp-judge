"""Download, verify, and manifest pinned offline frontend vendor assets under static/vendor/."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import tarfile
import urllib.request
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
VENDOR_DIR = APP_ROOT / "static" / "vendor"
MANIFEST_PATH = VENDOR_DIR / "vendor_manifest.json"

PINNED_VERSIONS = {
    "lucide": "1.94.0",
    "monaco-editor": "0.45.0",
    "katex": "0.16.9",
    "fontsource-inter": "5.3.2",
    "fontsource-jetbrains-mono": "5.3.1",
}

LUCIDE_URL = f"https://unpkg.com/lucide@{PINNED_VERSIONS['lucide']}/dist/umd/lucide.min.js"
MONACO_TGZ_URL = f"https://registry.npmjs.org/monaco-editor/-/monaco-editor-{PINNED_VERSIONS['monaco-editor']}.tgz"
KATEX_BASE_URL = f"https://cdnjs.cloudflare.com/ajax/libs/KaTeX/{PINNED_VERSIONS['katex']}"
INTER_TGZ_URL = f"https://registry.npmjs.org/@fontsource/inter/-/inter-{PINNED_VERSIONS['fontsource-inter']}.tgz"
JBMONO_TGZ_URL = (
    f"https://registry.npmjs.org/@fontsource/jetbrains-mono/-/"
    f"jetbrains-mono-{PINNED_VERSIONS['fontsource-jetbrains-mono']}.tgz"
)

MONACO_KEEP_SUFFIXES = frozenset({
    "loader.js",
    "editor/editor.main.js",
    "editor/editor.main.css",
    "editor/editor.main.nls.js",
    "base/worker/workerMain.js",
    "base/common/worker/simpleWorker.nls.js",
    "base/browser/ui/codicons/codicon/codicon.ttf",
    "basic-languages/python/python.js",
    "basic-languages/cpp/cpp.js",
    "basic-languages/java/java.js",
})

REQUIRED_VENDOR_FILES = (
    "lucide/lucide.min.js",
    "monaco/vs/loader.js",
    "monaco/vs/editor/editor.main.js",
    "monaco/vs/editor/editor.main.css",
    "monaco/vs/editor/editor.main.nls.js",
    "monaco/vs/base/worker/workerMain.js",
    "monaco/vs/basic-languages/python/python.js",
    "monaco/vs/basic-languages/cpp/cpp.js",
    "monaco/vs/basic-languages/java/java.js",
    "katex/katex.min.css",
    "katex/katex.min.js",
    "katex/contrib/auto-render.min.js",
    "fonts/fonts.css",
    "fonts/inter-latin-400-normal.woff2",
    "fonts/jetbrains-mono-latin-400-normal.woff2",
)


def _fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "LocalCPJudge-AssetSync/1.0"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        return resp.read()


def _digests(data: bytes) -> dict[str, object]:
    return {
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "sri": "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode("ascii"),
    }


def _safe_write_under(base_dir: Path, rel_path: str, data: bytes) -> Path:
    root = base_dir.resolve()
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Unsafe vendor target path: {rel_path}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def sync_all() -> dict[str, object]:
    """Downloads pinned frontend vendor libraries & fonts and writes vendor_manifest.json."""
    VENDOR_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Lucide UMD
    _safe_write_under(VENDOR_DIR, "lucide/lucide.min.js", _fetch_bytes(LUCIDE_URL))

    # 2. KaTeX CSS, JS, auto-render, and 20 .woff2 math fonts
    katex_css_bytes = _fetch_bytes(f"{KATEX_BASE_URL}/katex.min.css")
    _safe_write_under(VENDOR_DIR, "katex/katex.min.css", katex_css_bytes)
    _safe_write_under(VENDOR_DIR, "katex/katex.min.js", _fetch_bytes(f"{KATEX_BASE_URL}/katex.min.js"))
    _safe_write_under(
        VENDOR_DIR,
        "katex/contrib/auto-render.min.js",
        _fetch_bytes(f"{KATEX_BASE_URL}/contrib/auto-render.min.js"),
    )
    katex_css_text = katex_css_bytes.decode("utf-8")
    for font_rel in sorted(set(re.findall(r"url\((fonts/[^)]+\.woff2)\)", katex_css_text))):
        _safe_write_under(VENDOR_DIR, f"katex/{font_rel}", _fetch_bytes(f"{KATEX_BASE_URL}/{font_rel}"))

    # 3. Monaco Editor AMD runtime (core + Python/C++/Java grammars + codicon)
    monaco_tgz = _fetch_bytes(MONACO_TGZ_URL)
    extracted_monaco: set[str] = set()
    with tarfile.open(fileobj=io.BytesIO(monaco_tgz), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile() or not member.name.startswith("package/min/vs/"):
                continue
            rel = member.name[len("package/min/vs/"):]
            if rel in MONACO_KEEP_SUFFIXES:
                fobj = tf.extractfile(member)
                if fobj is None:
                    continue
                _safe_write_under(VENDOR_DIR, f"monaco/vs/{rel}", fobj.read())
                extracted_monaco.add(rel)
    missing_monaco = MONACO_KEEP_SUFFIXES - extracted_monaco
    if missing_monaco:
        raise RuntimeError(f"Missing expected Monaco files in npm archive: {sorted(missing_monaco)}")

    # 4. Local Inter & JetBrains Mono web fonts (.woff2 + @font-face CSS)
    font_weights = {
        "inter": (INTER_TGZ_URL, (400, 500, 600, 700), "Inter"),
        "jetbrains-mono": (JBMONO_TGZ_URL, (400, 500, 600), "JetBrains Mono"),
    }
    css_rules: list[str] = ["/* Local self-hosted Inter & JetBrains Mono fonts */"]
    for slug, (tgz_url, weights, family) in font_weights.items():
        raw_tgz = _fetch_bytes(tgz_url)
        needed = {f"package/files/{slug}-latin-{w}-normal.woff2": w for w in weights}
        with tarfile.open(fileobj=io.BytesIO(raw_tgz), mode="r:gz") as tf:
            for member in tf.getmembers():
                if member.isfile() and member.name in needed:
                    fobj = tf.extractfile(member)
                    if fobj is None:
                        continue
                    fname = Path(member.name).name
                    _safe_write_under(VENDOR_DIR, f"fonts/{fname}", fobj.read())
        for w in weights:
            fname = f"{slug}-latin-{w}-normal.woff2"
            css_rules.append(
                f"@font-face {{\n"
                f"  font-family: '{family}';\n"
                f"  font-style: normal;\n"
                f"  font-weight: {w};\n"
                f"  font-display: swap;\n"
                f"  src: url('/static/vendor/fonts/{fname}') format('woff2');\n"
                f"}}"
            )
    _safe_write_under(VENDOR_DIR, "fonts/fonts.css", ("\n".join(css_rules) + "\n").encode("utf-8"))

    # 5. Build deterministic manifest sorted by relative path
    files_meta: dict[str, dict[str, object]] = {}
    for p in sorted(VENDOR_DIR.rglob("*")):
        if not p.is_file() or p.resolve() == MANIFEST_PATH.resolve():
            continue
        rel_posix = p.relative_to(VENDOR_DIR).as_posix()
        files_meta[rel_posix] = _digests(p.read_bytes())

    manifest = {
        "versions": PINNED_VERSIONS,
        "files": files_meta,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def verify_manifest() -> tuple[int, int]:
    """Verifies every local vendor file offline against vendor_manifest.json SHA-256 & SRI hashes."""
    if not MANIFEST_PATH.exists():
        raise FileNotFoundError(f"Missing vendor manifest: {MANIFEST_PATH}")
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    files_meta = manifest.get("files") or {}
    if not isinstance(files_meta, dict) or not files_meta:
        raise ValueError("Vendor manifest contains no file entries.")

    for req in REQUIRED_VENDOR_FILES:
        if req not in files_meta:
            raise ValueError(f"Missing required vendor entry '{req}' in manifest.")

    total_bytes = 0
    for rel_posix, expected in files_meta.items():
        target = (VENDOR_DIR / rel_posix).resolve()
        if not target.is_relative_to(VENDOR_DIR.resolve()) or not target.is_file():
            raise FileNotFoundError(f"Missing vendored file on disk: {rel_posix}")
        actual = _digests(target.read_bytes())
        if actual["bytes"] != expected["bytes"]:
            raise ValueError(f"Size mismatch on {rel_posix}: {actual['bytes']} != {expected['bytes']}")
        if actual["sha256"] != expected["sha256"]:
            raise ValueError(f"SHA-256 mismatch on {rel_posix}")
        if actual["sri"] != expected["sri"]:
            raise ValueError(f"SRI mismatch on {rel_posix}")
        total_bytes += int(actual["bytes"])

    return len(files_meta), total_bytes


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync or verify offline vendor assets.")
    parser.add_argument("--verify", action="store_true", help="Verify offline vendor manifest without network calls.")
    args = parser.parse_args()

    if args.verify:
        cnt, total_bytes = verify_manifest()
        print(f"VENDOR_VERIFY_OK files={cnt} mb={total_bytes / (1024 * 1024):.2f}")
        return 0

    manifest = sync_all()
    cnt, total_bytes = verify_manifest()
    files = manifest["files"]
    print(f"VENDOR_SYNC_OK files={cnt} mb={total_bytes / (1024 * 1024):.2f}")
    for key in (
        "lucide/lucide.min.js",
        "monaco/vs/loader.js",
        "katex/katex.min.css",
        "katex/katex.min.js",
        "katex/contrib/auto-render.min.js",
        "fonts/fonts.css",
    ):
        print(f"  {key}: sri={files[key]['sri']} bytes={files[key]['bytes']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
