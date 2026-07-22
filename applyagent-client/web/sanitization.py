"""Small allow-list HTML sanitizer for model-generated Markdown output.

Python-Markdown deliberately preserves raw HTML. Job postings and model output
are untrusted, so rendered documents must be reduced to the formatting elements
the ApplyAgent preview and print views actually need.
"""
from __future__ import annotations

import html
from html.parser import HTMLParser
from urllib.parse import urlsplit

_ALLOWED_TAGS = {
    "p", "br", "strong", "em", "b", "i", "ul", "ol", "li", "h1", "h2",
    "h3", "h4", "blockquote", "code", "pre", "hr", "a",
}
_VOID_TAGS = {"br", "hr"}


def _safe_href(value: str) -> bool:
    value = value.strip()
    if value.startswith(("#", "/")):
        return True
    return urlsplit(value).scheme.lower() in {"http", "https", "mailto"}


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag not in _ALLOWED_TAGS:
            return
        safe_attrs = []
        if tag == "a":
            for key, value in attrs:
                key = key.lower()
                value = value or ""
                if key == "href" and _safe_href(value):
                    safe_attrs.append(("href", value))
                elif key == "title":
                    safe_attrs.append(("title", value))
        rendered = "".join(
            f' {key}="{html.escape(value, quote=True)}"' for key, value in safe_attrs)
        self.parts.append(f"<{tag}{rendered}>")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in _ALLOWED_TAGS and tag not in _VOID_TAGS:
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        self.parts.append(html.escape(data, quote=False))

    def handle_entityref(self, name):
        self.parts.append(f"&{name};")

    def handle_charref(self, name):
        self.parts.append(f"&#{name};")


def sanitize_html(raw: str) -> str:
    parser = _Sanitizer()
    parser.feed(raw or "")
    parser.close()
    return "".join(parser.parts)
