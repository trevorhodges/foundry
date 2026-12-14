"""Structured data embedded in pages: JSON-LD and Next.js App Router flight data.

Parsers read these before falling back to HTML selectors.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

_LD_JSON = re.compile(
    r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.S | re.I,
)
# Each chunk is a JSON array: [1, "<flight text>"] carries the payload
_FLIGHT_PUSH = re.compile(r"self\.__next_f\.push\((\[.*?\])\)</script>", re.S)
_ROW_REF = re.compile(r"^\$([0-9a-f]+)(?::(.+))?$")


def json_ld(html: str) -> list[dict]:
    """Every JSON-LD object on the page, with @graph and top-level lists flattened.

    A block that doesn't parse is skipped: vendors occasionally ship broken ones.
    """
    out: list[dict] = []
    for block in _LD_JSON.findall(html):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("@graph"), list):
                out.extend(x for x in item["@graph"] if isinstance(x, dict))
            elif isinstance(item, dict):
                out.append(item)
    return out


def ld_of_type(objects: list[dict], type_name: str) -> list[dict]:
    def matches(t: Any) -> bool:
        return t == type_name or (isinstance(t, list) and type_name in t)

    return [o for o in objects if matches(o.get("@type"))]


class Flight:
    """The React Server Components ("flight") payload a Next.js page streams in.

    The page pushes it in chunks; joined, it is a sequence of rows
    ``<hex id>:<payload>\\n``. A payload is JSON, or ``T<hex length>,<text>`` for
    a text row whose length is in UTF-8 bytes (it may contain newlines), or a
    module/hint row (``I[...]``, ``HL[...]``), kept as raw text.
    """

    def __init__(self, rows: dict[str, tuple[str, str]], warnings: list[str]):
        self.rows = rows
        self.warnings = warnings
        self._json: dict[str, Any] = {}

    @classmethod
    def from_html(cls, html: str) -> "Flight":
        parts: list[str] = []
        for chunk in _FLIGHT_PUSH.findall(html):
            try:
                arr = json.loads(chunk)
            except json.JSONDecodeError:
                continue
            if len(arr) == 2 and arr[0] == 1 and isinstance(arr[1], str):
                parts.append(arr[1])
        return cls.from_text("".join(parts))

    @classmethod
    def from_text(cls, text: str) -> "Flight":
        data = text.encode("utf-8")
        rows: dict[str, tuple[str, str]] = {}
        warnings: list[str] = []
        pos, end = 0, len(data)
        while pos < end:
            colon = data.find(b":", pos)
            row_id = data[pos:colon].decode("ascii", "replace") if colon > 0 else ""
            # Hint rows (":HL[...]") have an empty id; they are stored under ""
            if colon < 0 or not re.fullmatch(r"[0-9a-f]*", row_id):
                warnings.append(f"flight data unreadable at byte {pos}")
                break
            pos = colon + 1
            if data[pos : pos + 1] == b"T":
                comma = data.find(b",", pos)
                length = int(data[pos + 1 : comma], 16)
                start = comma + 1
                rows[row_id] = ("T", data[start : start + length].decode("utf-8"))
                pos = start + length
            else:
                nl = data.find(b"\n", pos)
                nl = end if nl < 0 else nl
                rows[row_id] = ("R", data[pos:nl].decode("utf-8"))
                pos = nl + 1
        return cls(rows, warnings)

    def row(self, row_id: str) -> Any:
        """A row's value: text for a text row, parsed JSON for a JSON row."""
        if row_id not in self.rows:
            return None
        kind, raw = self.rows[row_id]
        if kind == "T":
            return raw
        if row_id not in self._json:
            try:
                self._json[row_id] = json.loads(raw)
            except json.JSONDecodeError:
                self._json[row_id] = None
        return self._json[row_id]

    def json_rows(self, containing: str) -> Iterator[Any]:
        """Parsed JSON rows whose raw text contains a string (a cheap prefilter)."""
        for row_id, (kind, raw) in self.rows.items():
            if kind == "R" and containing in raw:
                value = self.row(row_id)
                if value is not None:
                    yield value

    def deref(self, value: Any, _depth: int = 0) -> Any:
        """Resolve a flight string reference to the value it stands for.

        ``$<id>`` is another row, ``$<id>:a:b`` a path inside it, ``$$x`` the
        literal ``$x`` and ``$undefined`` nothing. Other values pass through.
        """
        if not isinstance(value, str) or not value.startswith("$"):
            return value
        if value == "$undefined":
            return None
        if value.startswith("$$"):
            return value[1:]
        match = _ROW_REF.match(value)
        if not match or _depth > 8:
            return value
        node = self.row(match.group(1))
        for segment in (match.group(2) or "").split(":") if match.group(2) else []:
            node = _step(self.deref(node, _depth + 1), segment)
            if node is None:
                return None
        return self.deref(node, _depth + 1)


def _step(node: Any, segment: str) -> Any:
    # A React element is ["$", type, key, props]
    if isinstance(node, list) and len(node) == 4 and node[0] == "$":
        index = {"type": 1, "key": 2, "props": 3}.get(segment)
        if index is not None:
            return node[index]
    if isinstance(node, dict):
        return node.get(segment)
    if isinstance(node, list) and segment.isdigit() and int(segment) < len(node):
        return node[int(segment)]
    return None


def find_key(node: Any, key: str) -> Iterator[Any]:
    """Every value stored under ``key`` anywhere in a JSON tree, depth first."""
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k == key:
                    yield v
            stack.extend(reversed(list(cur.values())))
        elif isinstance(cur, list):
            stack.extend(reversed(cur))
