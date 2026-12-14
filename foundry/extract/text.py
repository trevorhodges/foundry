"""Plain text from vendor HTML fragments, such as long descriptions."""

from __future__ import annotations

import re
from html.parser import HTMLParser

_BLOCK = {"p", "div", "br", "li", "ul", "ol", "tr", "h1", "h2", "h3", "h4", "h5"}


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(fragment: str | None) -> str | None:
    """Tags dropped, block elements as line breaks, whitespace tidied."""
    if not fragment:
        return None
    parser = _Text()
    parser.feed(fragment)
    parser.close()
    lines = (
        re.sub(r"[ \t ]+", " ", ln).strip() for ln in "".join(parser.parts).split("\n")
    )
    text = "\n".join(ln for ln in lines if ln)
    return text or None


def comments_text(fragment: str | None) -> str | None:
    """Text inside the fragment's HTML comments, which the page doesn't show."""
    if not fragment:
        return None
    hidden = [html_to_text(c) for c in re.findall(r"<!--(.*?)-->", fragment, re.S)]
    text = "\n".join(t for t in hidden if t)
    return text or None


def clean(value: object) -> str | None:
    """A trimmed string, or None for empty and missing values."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None
