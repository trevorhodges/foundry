"""The Enrich step over a vendor's current products: silver + bronze images -> gold.

For each current in-scope product (the latest Normalize result per page) it
reads the page's spec rows from silver and the product's images from bronze
(Furnace's image fetch), asks the model, checks the answer and writes the
enriched product with what the publish gate still finds::

    gold/enriched/<vendor>/<url_key>.<input_key>.json

The input key hashes what the model sees plus the prompt version and model
(Rule 4), so a re-run calls the model only for products whose text, images,
prompt or model changed. Images bronze doesn't hold (gone at the vendor) are
left out of the product.
"""

from __future__ import annotations

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from pydantic import BaseModel, Field

from foundry import enrich
from foundry.images import BronzeImages
from foundry.records import NormalizedRecord
from foundry.run import current_products
from foundry.silver import SilverStore, _write


class EnrichedRecord(BaseModel):
    vendor: str
    url_key: str
    product_id: str
    input_key: str
    prompt_version: str
    model: str
    answer: Optional[dict[str, Any]] = None
    usage: dict[str, Any] = Field(default_factory=dict)
    dropped: list[str] = Field(default_factory=list)  # answers that failed checks
    notes: list[str] = Field(default_factory=list)
    missing_images: list[str] = Field(default_factory=list)  # not in bronze
    product: Optional[dict[str, Any]] = None
    gate: list[str] = Field(default_factory=list)  # the publish stage's findings
    error: Optional[str] = None


class GoldStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def path(self, vendor: str, url_key: str, input_key: str) -> Path:
        return self.root / "enriched" / vendor / f"{url_key}.{input_key}.json"

    def get(
        self, vendor: str, url_key: str, input_key: str
    ) -> Optional[EnrichedRecord]:
        p = self.path(vendor, url_key, input_key)
        if not p.exists():
            return None
        return EnrichedRecord.model_validate_json(p.read_text(encoding="utf-8"))

    def put(self, record: EnrichedRecord) -> Path:
        return _write(
            self.path(record.vendor, record.url_key, record.input_key), record
        )

    def iter(self, vendor: str) -> Iterator[EnrichedRecord]:
        for p in sorted((self.root / "enriched" / vendor).glob("*.json")):
            yield EnrichedRecord.model_validate_json(p.read_text(encoding="utf-8"))


@dataclass
class Work:
    normalized: NormalizedRecord
    input: enrich.EnrichInput
    missing: list[str]


def build_inputs(
    silver: SilverStore,
    bronze: BronzeImages,
    vendor: str,
    parser_version: str,
    step_version: str,
) -> list[Work]:
    latest, _ = current_products(silver, vendor, parser_version, step_version)
    wanted = {(r.source.url_key, r.source.content_sha256): r for r in latest.values()}
    specs: dict[str, dict[str, str]] = {}
    for ex in silver.iter_extracted(vendor, parser_version):
        rec = wanted.get((ex.source.url_key, ex.source.content_sha256))
        if rec is not None and ex.record is not None:
            rows = ex.record.specs + ex.record.hidden_specs
            specs[rec.source.url_key] = {s.name: s.value for s in rows}
    work = []
    for key, rec in sorted(latest.items()):
        product = json.loads(json.dumps(rec.product))
        kept, images, missing = [], [], []
        for im in product.get("images") or []:
            stored = bronze.get(im.get("sourceUrl") or "")
            if stored is None:
                missing.append(im.get("sourceUrl") or "?")
                continue
            kept.append(im)
            images.append(
                enrich.ImageIn(
                    data=b"",  # read when needed (see load_images)
                    media_type=stored.content_type,
                    sha256=stored.sha256,
                    source_url=stored.url,
                )
            )
        product["images"] = kept
        work.append(
            Work(rec, enrich.EnrichInput(product, images, specs.get(key, {})), missing)
        )
    return work


def load_images(work: Work, bronze: BronzeImages) -> None:
    for im in work.input.images:
        if not im.data:
            stored = bronze.get(im.source_url)
            im.data = bronze.read(stored) if stored else b""


@dataclass
class EnrichRun:
    enriched: int = 0
    cached: int = 0
    failed: int = 0
    no_images: int = 0
    usage: Counter = field(default_factory=Counter)
    gate: Counter = field(default_factory=Counter)  # publish-stage findings
    passed: int = 0


def new_record(vendor: str, w: Work, key: str, enricher) -> EnrichedRecord:
    return EnrichedRecord(
        vendor=vendor,
        url_key=w.normalized.source.url_key,
        product_id=w.normalized.product["id"],
        input_key=key,
        prompt_version=enricher.prompt,
        model=enricher.model,
        missing_images=w.missing,
    )


def finish(out: EnrichedRecord, w: Work, answer, usage: dict, model: str) -> None:
    """Check the model's answer, merge it into the product and run the gate."""
    from furnish_common.validation import product_problems

    out.answer, out.usage = answer.model_dump(mode="json"), usage
    fields, out.dropped = enrich.resolve(
        answer, w.input.product, len(w.input.images), w.input.text()
    )
    out.product, out.notes = enrich.merge(
        w.input.product, fields, w.input.images, model
    )
    out.gate, _ = product_problems(out.product, "publish")


def enrich_vendor(
    silver: SilverStore,
    gold: GoldStore,
    bronze: BronzeImages,
    vendor: str,
    parser_version: str,
    step_version: str,
    enricher,
    limit: Optional[int] = None,
    only: Optional[set[str]] = None,
    workers: int = 4,
    progress: Callable[[str], None] = print,
    batch: bool = False,
) -> EnrichRun:
    run = EnrichRun()
    work = build_inputs(silver, bronze, vendor, parser_version, step_version)
    if batch:  # first collect batches an earlier run left, then submit the rest
        from foundry.enrich_batch import collect_pending

        collect_pending(gold, bronze, vendor, work, enricher, progress)
    if only:
        work = [
            w
            for w in work
            if w.normalized.source.url_key in only or w.normalized.product["id"] in only
        ]
    todo, records = [], []
    for w in work:
        key = enricher.key(w.input)
        saved = gold.get(vendor, w.normalized.source.url_key, key)
        if saved is not None and saved.error is None:
            run.cached += 1
            records.append(saved)
        elif not w.input.images:
            run.no_images += 1
        else:
            todo.append((w, key))
    if limit is not None:
        todo = todo[:limit]

    def one(item: tuple[Work, str]) -> EnrichedRecord:
        w, key = item
        out = new_record(vendor, w, key, enricher)
        try:
            load_images(w, bronze)
            answer, usage = enricher.ask(w.input)
            finish(out, w, answer, usage, enricher.model)
        except Exception as exc:  # one product's failure doesn't stop the run
            out.error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        finally:
            for im in w.input.images:
                im.data = b""  # don't hold every product's images in memory
        gold.put(out)
        return out

    if batch:
        from foundry.enrich_batch import run_batches

        for rec in run_batches(gold, bronze, vendor, todo, enricher, progress):
            records.append(rec)
            if rec.error:
                run.failed += 1
                progress(f"{rec.product_id}: {rec.error}")
            else:
                run.enriched += 1
        todo = []

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for rec in pool.map(one, todo):
            records.append(rec)
            done += 1
            if rec.error:
                run.failed += 1
                progress(f"{rec.product_id}: {rec.error}")
            else:
                run.enriched += 1
            if done % 25 == 0:
                progress(f"{done} of {len(todo)} enriched")
    for rec in records:
        run.usage.update(
            {
                k: v
                for k, v in rec.usage.items()
                if isinstance(v, int) and not isinstance(v, bool)
            }
        )
        if rec.product is not None:
            run.gate.update(set(rec.gate))
            run.passed += not rec.gate
    return run
