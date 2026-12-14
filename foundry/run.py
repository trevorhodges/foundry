"""The Extract step: bronze pages of one vendor -> silver vendor records."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from foundry.bronze import ScanStats, iter_pages
from foundry.extract import Parser
from foundry.records import Extracted, NormalizedRecord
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


@dataclass
class NormalizeRun:
    products: int = 0
    rejected: int = 0
    unsure: int = 0
    invalid: int = 0  # in scope, but not a valid Product: quarantined
    failed: int = 0  # Normalize raised
    skipped: int = 0  # already normalized by this version
    no_record: int = 0  # Extract failed on the page


def normalize_vendor(
    store: SilverStore,
    vendor: str,
    parser_version: str,
    force: bool = False,
    progress: Callable[[str], None] | None = None,
) -> NormalizeRun:
    """Silver vendor records -> silver normalized records, one per page."""
    from foundry.normalize import normalize, step_version

    version = step_version(vendor)
    run = NormalizeRun()
    for extracted in store.iter_extracted(vendor, parser_version):
        sha = extracted.source.content_sha256
        if extracted.record is None:
            run.no_record += 1
            continue
        if not force and store.has_normalized(vendor, sha, parser_version, version):
            run.skipped += 1
            continue
        out = NormalizedRecord(
            vendor=vendor,
            step_version=version,
            parser_version=parser_version,
            source=extracted.source,
        )
        try:
            result = normalize(
                vendor, extracted.record, extracted.source.started_at or ""
            )
            out.in_scope, out.why = result.in_scope, result.why
            out.fields, out.product, out.problems, out.gate = (
                result.fields,
                result.product,
                result.problems,
                result.gate,
            )
            if result.in_scope is False:
                run.rejected += 1
            elif result.in_scope is None:
                run.unsure += 1
            elif result.product is None:
                run.invalid += 1
            else:
                run.products += 1
        except Exception as exc:  # one bad page never stops a run
            out.error = f"{type(exc).__name__}: {exc}"
            run.failed += 1
        store.put_normalized(out)
        done = run.products + run.rejected + run.unsure + run.invalid + run.failed
        if progress and done % 200 == 0:
            progress(f"{done} pages normalized")
    return run


def current_products(
    store: SilverStore, vendor: str, parser_version: str, step_version: str
) -> tuple[dict[str, NormalizedRecord], dict[str, list[str]]]:
    """The latest normalized product per page (url_key), and product ids that
    more than one page claims (id -> url_keys): those need a look before
    Publish, since one product id must be one card."""
    latest: dict[str, NormalizedRecord] = {}
    for rec in store.iter_normalized(vendor, parser_version, step_version):
        if not rec.in_scope or rec.product is None:
            continue
        key = rec.source.url_key
        when = rec.source.started_at or ""
        if key not in latest or when > (latest[key].source.started_at or ""):
            latest[key] = rec
    by_id: dict[str, list[str]] = {}
    for key, rec in latest.items():
        by_id.setdefault(rec.product["id"], []).append(key)
    return latest, {pid: keys for pid, keys in by_id.items() if len(keys) > 1}


def image_urls(
    store: SilverStore,
    vendor: str,
    parser_version: str,
    step_version: str,
    bronze=None,
) -> list[str]:
    """Every image URL the current in-scope products' pages list, each once:
    page by page, the gallery in order, then each variant's own images. Input
    for Furnace's image fetch (ING-019); the records keep order and variant."""
    latest, _ = current_products(store, vendor, parser_version, step_version)
    wanted = {(r.source.url_key, r.source.content_sha256) for r in latest.values()}
    urls: dict[str, None] = {}
    for ex in store.iter_extracted(vendor, parser_version):
        if ex.record is None:
            continue
        if (ex.source.url_key, ex.source.content_sha256) not in wanted:
            continue
        for image in ex.record.images:
            urls.setdefault(image.url)
        for variant in ex.record.variants:
            for image in variant.images:
                urls.setdefault(image.url)
    if bronze is None:
        return list(urls)
    # The rendition each image still needs (a larger one first; the page's own
    # once that is gone), each once; images already final are left out.
    due = (bronze.due(u) for u in urls)
    return list(dict.fromkeys(u for u in due if u))
