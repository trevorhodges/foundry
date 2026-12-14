"""Enrich through Anthropic's Message Batches API: the same requests at half price.

Batches finish within 24 hours (usually under one). Each submitted batch is
recorded in ``gold/batches/<vendor>/<batch_id>.json`` with the products it holds,
so a run that is stopped can be started again: it collects those batches
before submitting anything new, and never pays for a product twice.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Iterator

from foundry.enrich_run import (
    EnrichedRecord,
    GoldStore,
    Work,
    finish,
    load_images,
    new_record,
)
from foundry.images import BronzeImages

MAX_BATCH_BYTES = 150 * 1024 * 1024  # the API's limit is 256 MB
POLL_SECONDS = 60


def _state_dir(gold: GoldStore, vendor: str) -> Path:
    return gold.root / "batches" / vendor


def run_batches(
    gold: GoldStore,
    bronze: BronzeImages,
    vendor: str,
    todo: list[tuple[Work, str]],
    enricher,
    progress: Callable[[str], None] = print,
) -> list[EnrichedRecord]:
    if not hasattr(enricher, "batch_params"):
        raise ValueError(f"{enricher.label}: no batch API here; run without --batch")
    ids = []
    chunk: list[tuple[Work, str, dict]] = []
    size = 0
    for w, key in todo:
        load_images(w, bronze)
        params = enricher.batch_params(w.input)
        for im in w.input.images:
            im.data = b""
        n = len(json.dumps(params))
        if chunk and size + n > MAX_BATCH_BYTES:
            ids.append(_submit(gold, vendor, chunk, enricher, progress))
            chunk, size = [], 0
        chunk.append((w, key, params))
        size += n
    if chunk:
        ids.append(_submit(gold, vendor, chunk, enricher, progress))
    by_key = {w.normalized.source.url_key: (w, key) for w, key in todo}
    records = []
    for batch_id in ids:
        records += list(_collect(gold, vendor, batch_id, by_key, enricher, progress))
    return records


def collect_pending(gold, bronze, vendor, work: list[Work], enricher, progress):
    """Finish batches an earlier run submitted (their answers become gold)."""
    by_key = {w.normalized.source.url_key: (w, enricher.key(w.input)) for w in work}
    for state in sorted(_state_dir(gold, vendor).glob("*.json")):
        if state.name.endswith(".done.json"):
            continue
        progress(f"collecting batch {state.stem} from an earlier run")
        for rec in _collect(gold, vendor, state.stem, by_key, enricher, progress):
            if rec.error:
                progress(f"{rec.product_id}: {rec.error}")


def _submit(gold, vendor, chunk, enricher, progress) -> str:
    from anthropic.types.messages.batch_create_params import Request

    batch = enricher.client.messages.batches.create(
        requests=[
            Request(custom_id=w.normalized.source.url_key, params=params)
            for w, _, params in chunk
        ]
    )
    state = _state_dir(gold, vendor) / f"{batch.id}.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(
        json.dumps(
            {
                "id": batch.id,
                "model": enricher.model,
                "prompt": enricher.prompt,
                "items": {w.normalized.source.url_key: key for w, key, _ in chunk},
            },
            indent=2,
        )
    )
    progress(f"submitted batch {batch.id}: {len(chunk)} products")
    return batch.id


def _collect(
    gold, vendor, batch_id, by_key, enricher, progress
) -> Iterator[EnrichedRecord]:
    state_path = _state_dir(gold, vendor) / f"{batch_id}.json"
    state = json.loads(state_path.read_text())
    client = enricher.client
    while True:
        batch = client.messages.batches.retrieve(batch_id)
        if batch.processing_status == "ended":
            break
        c = batch.request_counts
        progress(f"batch {batch_id}: {c.succeeded} done, {c.processing} processing")
        time.sleep(POLL_SECONDS)
    for result in client.messages.batches.results(batch_id):
        url_key = result.custom_id
        if url_key not in by_key or by_key[url_key][1] != state["items"].get(url_key):
            progress(f"{url_key}: its input changed since the batch; skipped")
            continue
        w, key = by_key[url_key]
        out = new_record(vendor, w, key, enricher)
        try:
            if result.result.type != "succeeded":
                detail = getattr(result.result, "error", None)
                raise RuntimeError(f"batch request {result.result.type}: {detail}")
            answer, usage = enricher.read_batch_message(result.result.message)
            finish(out, w, answer, usage, enricher.model)
        except Exception as exc:
            out.error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        gold.put(out)
        yield out
    state_path.rename(state_path.with_name(f"{batch_id}.done.json"))
