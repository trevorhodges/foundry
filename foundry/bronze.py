"""Read-only access to Furnace's bronze pages (local filesystem layout).

Furnace may be writing while we read. A page is two files::

    pages/<vendor>/<url_key>/<fetched_at>.<fetcher>.html.gz
    pages/<vendor>/<url_key>/<fetched_at>.<fetcher>.json     written last

so the ``.json`` record is the signal that a page is complete. A snapshot whose
record is missing or doesn't parse yet is skipped and picked up on a later run.
Nothing here opens a file for writing or touches Furnace's catalog.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from foundry.records import SourceRef


@dataclass(frozen=True)
class Snapshot:
    """One stored fetch of one page."""

    vendor: str
    url_key: str
    record: dict
    page_path: Path

    @property
    def url(self) -> str:
        return self.record.get("url") or ""

    @property
    def content_sha256(self) -> str:
        return self.record["content_sha256"]

    def read(self) -> bytes:
        with gzip.open(self.page_path, "rb") as f:
            return f.read()

    def source(self) -> SourceRef:
        r = self.record
        return SourceRef(
            fetch_id=r.get("fetch_id"),
            url_key=self.url_key,
            content_sha256=r["content_sha256"],
            object_key=r.get("object_key"),
            fetcher=r.get("fetcher"),
            started_at=r.get("started_at"),
            final_url=r.get("final_url"),
        )


@dataclass
class ScanStats:
    snapshots: int = 0
    incomplete: int = 0  # record missing or unreadable: still being written
    not_ok: int = 0
    no_page: int = 0


def iter_pages(
    root: Path,
    vendor: str,
    url_keys: set[str] | None = None,
    stats: ScanStats | None = None,
) -> Iterator[Snapshot]:
    """Every complete, successful page snapshot of a vendor, oldest first per URL."""
    stats = stats if stats is not None else ScanStats()
    vendor_dir = root / "pages" / vendor
    if not vendor_dir.is_dir():
        return
    for url_dir in sorted(p for p in vendor_dir.iterdir() if p.is_dir()):
        if url_keys is not None and url_dir.name not in url_keys:
            continue
        for page in sorted(url_dir.glob("*.html.gz")):
            record = _read_record(
                page.with_name(page.name[: -len(".html.gz")] + ".json")
            )
            if record is None or "content_sha256" not in record:
                stats.incomplete += 1
                continue
            if record.get("outcome") != "ok":
                stats.not_ok += 1
                continue
            stats.snapshots += 1
            yield Snapshot(vendor, url_dir.name, record, page)
        # Records of failed fetches have no page file: count them for the report
        for rec_path in url_dir.glob("*.json"):
            if not rec_path.with_name(
                rec_path.name[: -len(".json")] + ".html.gz"
            ).exists():
                stats.no_page += 1


def _read_record(path: Path) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None
