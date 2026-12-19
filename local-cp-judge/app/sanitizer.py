from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import urlparse

VOID_TAGS = frozenset({
    "area", "basefont", "br", "col", "hr", "img", "link", "meta", "param", "source", "track", "wbr",
})

DROP_WITH_CONTENT_TAGS = frozenset({
    "script", "iframe", "frame", "frameset", "object", "embed", "applet", "foreignobject",
})

STRIP_TAG_ONLY = frozenset({
    "base", "form", "input", "textarea", "select", "option", "datalist", "keygen",
})

ALLOWED_TAGS = frozenset({
    "html", "head", "body", "title", "meta", "link", "style",
    "main", "header", "footer", "section", "article", "aside", "nav", "div", "span",
    "p", "br", "hr", "blockquote", "pre", "code", "kbd", "samp", "var",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "strong", "b", "em", "i", "u", "s", "del", "ins", "mark", "small", "sub", "sup",
    "ul", "ol", "li", "dl", "dt", "dd",
    "table", "caption", "thead", "tbody", "tfoot", "tr", "th", "td", "colgroup", "col",
    "a", "img", "figure", "figcaption", "details", "summary", "button",
    "svg", "g", "defs", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "annotation", "semantics",
})

ALLOWED_GLOBAL_ATTRS = frozenset({
    "id", "class", "style", "title", "dir", "lang", "role",
    "data-action", "data-contest-id", "data-problem-id", "data-math",
})

TAG_SPECIFIC_ATTRS: dict[str, frozenset[str]] = {
    "meta": frozenset({"charset", "name", "content"}),
    "link": frozenset({"rel", "href", "crossorigin", "integrity"}),
    "a": frozenset({"href", "target", "rel"}),
    "img": frozenset({"src", "alt", "width", "height", "loading"}),
    "td": frozenset({"colspan", "rowspan", "align"}),
    "th": frozenset({"colspan", "rowspan", "align", "scope"}),
    "col": frozenset({"span"}),
    "ol": frozenset({"start", "type"}),
    "button": frozenset({"type", "disabled"}),
    "svg": frozenset({"width", "height", "viewbox", "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "xmlns"}),
    "path": frozenset({"d", "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin"}),
    "rect": frozenset({"x", "y", "width", "height", "rx", "ry", "fill", "stroke", "stroke-width"}),
    "circle": frozenset({"cx", "cy", "r", "fill", "stroke", "stroke-width"}),
    "ellipse": frozenset({"cx", "cy", "rx", "ry", "fill", "stroke", "stroke-width"}),
    "line": frozenset({"x1", "y1", "x2", "y2", "stroke", "stroke-width"}),
    "polyline": frozenset({"points", "fill", "stroke", "stroke-width"}),
    "polygon": frozenset({"points", "fill", "stroke", "stroke-width"}),
    "g": frozenset({"fill", "stroke", "transform"}),
}

# All statement stylesheets/fonts are self-hosted under /static/vendor/ for offline execution.
TRUSTED_LINK_HOSTS: frozenset[str] = frozenset()

SVG_CASE_ATTRS = {
    "viewbox": "viewBox",
}

KATEX_CSS_URL = "/static/vendor/katex/katex.min.css"
KATEX_CSS_SRI = "sha384-n8MVd4RsNIU0tAv4ct0nTaAbDJwPJzDEaqSD1odI+WdtXRGWt2kTvGFasHpSy3SV"
KATEX_JS_URL = "/static/vendor/katex/katex.min.js"
KATEX_JS_SRI = "sha384-XjKyOOlGwcjNTAIQHIpgOno0Hl1YQqzUOEleOLALmuqehneUG+vnGctmUb0ZY0l8"
KATEX_AUTORENDER_URL = "/static/vendor/katex/contrib/auto-render.min.js"
KATEX_AUTORENDER_SRI = "sha384-+VBxd3r6XgURycqtZ117nYw44OOcIax56Z4dCRWbxyPt0Koah1uHoK0o4+/RRE05"
LOCAL_FONTS_CSS_URL = "/static/vendor/fonts/fonts.css"
LOCAL_FONTS_CSS_SRI = "sha384-NGkqi99RUECb3H4FOZK9iVSyQNlp10Uv08CFShoTtIbjU231gMW89W4fD+9pT9Ln"

LEGACY_LINK_REWRITES = {
    "https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.16.9/katex.min.css": KATEX_CSS_URL,
}

_PINNED_LINK_SRI = {
    KATEX_CSS_URL: KATEX_CSS_SRI,
    LOCAL_FONTS_CSS_URL: LOCAL_FONTS_CSS_SRI,
}


def build_katex_head_tags(
    csp_nonce: str | None = None,
    *,
    include_autorender: bool = True,
    indent: str = "",
) -> str:
    """Builds self-hosted KaTeX stylesheet/script tags with verified Subresource Integrity hashes."""
    nonce_attr = f' nonce="{html.escape(csp_nonce, quote=True)}"' if csp_nonce else ""
    lines = [
        f'{indent}<link rel="stylesheet" href="{KATEX_CSS_URL}" integrity="{KATEX_CSS_SRI}" crossorigin="anonymous">',
        f'{indent}<script defer src="{KATEX_JS_URL}" integrity="{KATEX_JS_SRI}" crossorigin="anonymous"{nonce_attr}></script>',
    ]
    if include_autorender:
        lines.append(
            f'{indent}<script defer src="{KATEX_AUTORENDER_URL}" integrity="{KATEX_AUTORENDER_SRI}" crossorigin="anonymous"{nonce_attr}></script>'
        )
    return "\n".join(lines)


def is_safe_url(raw_url: str, *, allow_data_image: bool = False) -> bool:
    """Validates URL schemes against XSS/script protocols (`javascript:`, `vbscript:`, SVG data URIs)."""
    if not raw_url:
        return True
    normalized = re.sub(r"[\x00-\x20\x7f]+", "", html.unescape(raw_url)).strip().lower()
    if not normalized or normalized.startswith("#"):
        return True
    if allow_data_image and re.match(r"^data:image/(png|jpeg|jpg|gif|webp);base64,[a-z0-9+/=]+$", normalized, re.IGNORECASE):
        return True
    if normalized.startswith(("javascript:", "vbscript:", "data:", "file:")):
        return False
    parsed = urlparse(normalized)
    if parsed.scheme and parsed.scheme not in ("http", "https"):
        return False
    return True


def _sanitize_css_text(css_text: str) -> str:
    """Strips legacy CSS script vectors (`expression()`, `javascript:`, remote `@import`)."""
    cleaned = re.sub(r"@import\b[^;]*(?:;|$)", "", css_text, flags=re.IGNORECASE)
    cleaned = re.sub(r"expression\s*\(", "blocked(", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"javascript\s*:", "blocked:", cleaned, flags=re.IGNORECASE)
    return cleaned


class _StatementHTMLSanitizer(HTMLParser):
    """Allowlist HTML sanitizer preserving competitive programming statement formatting safely."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._out: list[str] = []
        self._drop_depth = 0
        self._in_style = False
        self._style_buf: list[str] = []

    def get_html(self) -> str:
        return "".join(self._out)

    def handle_decl(self, decl: str) -> None:
        if decl.strip().lower().startswith("doctype"):
            self._out.append("<!DOCTYPE html>\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self._drop_depth > 0:
            if t in DROP_WITH_CONTENT_TAGS and t not in VOID_TAGS:
                self._drop_depth += 1
            return
        if t in DROP_WITH_CONTENT_TAGS:
            if t not in VOID_TAGS:
                self._drop_depth = 1
            return
        if t in STRIP_TAG_ONLY or t not in ALLOWED_TAGS:
            return

        attr_map = {k.lower(): (v or "") for k, v in attrs if k}

        # Filter <link> strictly to local vendored assets or stylesheets on trusted CDN hosts
        eff_link_href = ""
        if t == "link":
            rel = attr_map.get("rel", "").lower().strip()
            raw_href = attr_map.get("href", "").strip()
            eff_link_href = LEGACY_LINK_REWRITES.get(raw_href, raw_href)
            if rel not in ("stylesheet", "preconnect"):
                return
            parsed_href = urlparse(eff_link_href)
            is_local_vendor = (
                not parsed_href.scheme
                and not parsed_href.netloc
                and eff_link_href.startswith("/static/vendor/")
                and ".." not in eff_link_href
            )
            host = (parsed_href.hostname or "").lower()
            if not is_local_vendor and host not in TRUSTED_LINK_HOSTS:
                return

        # Filter <meta> strictly to charset/viewport
        if t == "meta":
            if "http-equiv" in attr_map:
                return
            if "charset" not in attr_map and attr_map.get("name", "").lower() not in ("viewport",):
                return

        allowed_for_tag = ALLOWED_GLOBAL_ATTRS | TAG_SPECIFIC_ATTRS.get(t, frozenset())
        rendered_attrs: list[str] = []
        for k_raw, v_raw in attrs:
            if not k_raw:
                continue
            k = k_raw.lower()
            if k.startswith("on") or k in ("srcdoc", "formaction"):
                continue
            if k not in allowed_for_tag and not k.startswith("aria-"):
                continue
            val = v_raw or ""
            if t == "link" and k == "href" and eff_link_href:
                val = eff_link_href
            if k == "href" and not is_safe_url(val, allow_data_image=False):
                continue
            if k == "src" and not is_safe_url(val, allow_data_image=(t == "img")):
                continue
            if k == "style":
                val = _sanitize_css_text(val)
            out_attr_name = SVG_CASE_ATTRS.get(k, k)
            rendered_attrs.append(f'{out_attr_name}="{html.escape(val, quote=True)}"')

        if t == "a" and "target" in attr_map and "rel" not in attr_map:
            rendered_attrs.append('rel="noopener noreferrer"')

        if t == "link":
            pinned_sri = _PINNED_LINK_SRI.get(eff_link_href)
            if pinned_sri:
                present_names = {k_raw.lower() for k_raw, _ in attrs if k_raw}
                if "integrity" not in present_names:
                    rendered_attrs.append(f'integrity="{pinned_sri}"')
                if "crossorigin" not in present_names:
                    rendered_attrs.append('crossorigin="anonymous"')

        attr_str = (" " + " ".join(rendered_attrs)) if rendered_attrs else ""
        self._out.append(f"<{t}{attr_str}>")
        if t == "style":
            self._in_style = True
            self._style_buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._drop_depth > 0:
            if t in DROP_WITH_CONTENT_TAGS and t not in VOID_TAGS:
                self._drop_depth -= 1
            return
        if t in STRIP_TAG_ONLY or t not in ALLOWED_TAGS or t in VOID_TAGS:
            return
        if t == "style" and self._in_style:
            self._out.append(_sanitize_css_text("".join(self._style_buf)))
            self._style_buf = []
            self._in_style = False
        self._out.append(f"</{t}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self._drop_depth > 0:
            return
        if t in VOID_TAGS:
            self.handle_starttag(t, attrs)
        else:
            self.handle_starttag(t, attrs)
            self.handle_endtag(t)

    def handle_data(self, data: str) -> None:
        if self._drop_depth > 0:
            return
        if self._in_style:
            self._style_buf.append(data)
        else:
            self._out.append(html.escape(data, quote=False))

    def handle_entityref(self, name: str) -> None:
        if self._drop_depth > 0 or self._in_style:
            return
        self._out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._drop_depth > 0 or self._in_style:
            return
        self._out.append(f"&#{name};")


def sanitize_statement_html(raw_html: str) -> str:
    """Strips scripts, inline event handlers, unsafe tags, and dangerous URLs from HTML statements."""
    if not raw_html:
        return ""
    parser = _StatementHTMLSanitizer()
    parser.feed(raw_html)
    parser.close()
    return parser.get_html()
