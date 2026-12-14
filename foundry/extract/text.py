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


# Labels a web team puts before copy it has commented out: "old contentThe ...".
_COPY_LABEL = re.compile(r"^(?:old content|old text|standard content)\s*:?\s*", re.I)
# Shorter than this and with no sentence in it, a comment is a marker for the
# page's own tooling ("DO NOT REMOVE THIS", "START prop65", "End Product Label").
_MARKER_LENGTH = 80


def _is_marker(text: str) -> bool:
    return len(text) < _MARKER_LENGTH and not re.search(r"\w[.!?](?:\s|$)", text)


def comments_text(fragment: str | None) -> str | None:
    """Copy inside the fragment's HTML comments, which the page doesn't show:
    often an older description. Markers and the labels before copy are left out."""
    if not fragment:
        return None
    kept = []
    for comment in re.findall(r"<!--(.*?)-->", fragment, re.S):
        text = _COPY_LABEL.sub("", html_to_text(comment) or "").strip()
        if text and not _is_marker(text):
            kept.append(text)
    return "\n".join(kept) or None


def clean(value: object) -> str | None:
    """A trimmed string, or None for empty and missing values."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None
