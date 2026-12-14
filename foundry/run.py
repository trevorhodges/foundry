"""The Extract step: bronze pages of one vendor -> silver vendor records."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from foundry.bronze import ScanStats, iter_pages
from foundry.extract import Parser
from foundry.records import Extracted
from foundry.silver import SilverStore


@dataclass
class ExtractRun:
    scan: ScanStats = field(default_factory=ScanStats)
    extracted: int = 0
    skipped: int = 0  # already extracted by this parser version
    failed: int = 0


def extract_vendor(
    bronze: Path,
    store: SilverStore,
    parser: Parser,
    url_keys: set[str] | None = None,
    force: bool = False,
    limit: int | None = None,
    progress: Callable[[str], None] | None = None,
) -> ExtractRun:
    run = ExtractRun()
    for snap in iter_pages(bronze, parser.vendor, url_keys, run.scan):
        if limit is not None and run.extracted + run.failed >= limit:
            break
        if not force and store.has(parser.vendor, snap.content_sha256, parser.version):
            run.skipped += 1
            continue
        out = Extracted(
            vendor=parser.vendor,
            parser=parser.vendor,
            parser_version=parser.version,
            source=snap.source(),
        )
        try:
            out.record = parser.parse(snap.read(), snap.url)
            run.extracted += 1
        except Exception as exc:  # one bad page never stops a run
            out.error = f"{type(exc).__name__}: {exc}"
            run.failed += 1
        store.put(out)
        if progress and (run.extracted + run.failed) % 100 == 0:
            progress(f"{run.extracted + run.failed} pages extracted")
    return run
