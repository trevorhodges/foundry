"""The Publish step, local half: gold products -> a publish-ready set on disk.

It writes testdata's layout, so the loader that rebuilds Concierge from
``testdata/`` loads it too (``scripts/testdata.py load --root ...``)::

    published/<vendor>/products/<id>.json      the product document, with a stable _id
    published/<vendor>/embeddings/<id>.json    [] until embeddings exist (ING-009)
    published/<vendor>/images/<vendor>/<id>/image_<n>.<ext>   the bronze bytes
    published/<vendor>/refused.json            what wasn't published, and why

A product is published only if its current Enrich record (the one Enrich's cache
key names for the chosen model and prompt) passes the validation gate's publish
stage, with ids checked across the whole set, and every image's bytes in bronze
match its sha256. Writing to Concierge stays a separate, explicit load: this
step never touches a service.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from foundry.enrich_run import EnrichedRecord, GoldStore, build_inputs
from foundry.images import BronzeImages
from foundry.silver import SilverStore


def object_id(product_id: str) -> str:
    """A stable Mongo _id for a product id, so reloads keep Welcome's references."""
    return hashlib.sha256(f"furnish-product:{product_id}".encode()).hexdigest()[:24]


@dataclass
class Refused:
    product_id: str
    url_key: str
    reasons: list[str]


@dataclass
class PublishRun:
    published: int = 0
    images: int = 0
    refused: list[Refused] = field(default_factory=list)

    def reasons(self) -> Counter:
        c: Counter = Counter()
        for r in self.refused:
            for reason in r.reasons:
                c[_reason_kind(reason)] += 1
        return c


def _reason_kind(reason: str) -> str:
    """'image 3 has no role' -> 'image N has no role', ids -> ID: for counting."""
    words = []
    for w in reason.split():
        bare = w.rstrip(":,")
        if bare.isdigit():
            words.append("N")
        elif any(c.isdigit() for c in bare) and "-" in bare:
            words.append("ID")
        else:
            words.append(w)
    return " ".join(words)


def current_records(
    silver: SilverStore,
    gold: GoldStore,
    bronze: BronzeImages,
    vendor: str,
    parser_version: str,
    step_version: str,
    enricher,
) -> list[tuple[str, str, Optional[EnrichedRecord]]]:
    """(product id, url_key, its current Enrich record or None) per current product."""
    out = []
    for w in build_inputs(silver, bronze, vendor, parser_version, step_version):
        key = enricher.key(w.input)
        url_key = w.normalized.source.url_key
        out.append(
            (w.normalized.product["id"], url_key, gold.get(vendor, url_key, key))
        )
    return out


def publish_vendor(
    records: list[tuple[str, str, Optional[EnrichedRecord]]],
    bronze: BronzeImages,
    out: Path,
    progress: Callable[[str], None] = print,
) -> PublishRun:
    from furnish_common.validation import product_problems

    run = PublishRun()
    candidates: list[tuple[str, str, dict]] = []
    for pid, url_key, rec in records:
        if rec is None:
            run.refused.append(Refused(pid, url_key, ["not enriched"]))
        elif rec.error or rec.product is None:
            run.refused.append(
                Refused(pid, url_key, [f"enrich failed: {(rec.error or '')[:120]}"])
            )
        else:
            candidates.append((pid, url_key, rec.product))

    counts = Counter(p["id"] for _, _, p in candidates)
    known = set(counts)
    files: dict[str, list[tuple[str, Path]]] = {}
    passed: list[dict] = []
    for pid, url_key, product in candidates:
        reasons = [f"id {pid} is claimed by two pages"] if counts[pid] > 1 else []
        errors, _ = product_problems(product, "publish", known_ids=known)
        reasons += errors
        wanted = []
        for i, im in enumerate(product.get("images") or []):
            stored = bronze.get(im.get("sourceUrl") or "")
            if stored is None:
                reasons.append(f"image {i} is not in bronze")
                continue
            path = bronze.path(stored)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest != im.get("sha256") or digest != stored.sha256:
                reasons.append(f"image {i} bytes don't match its sha256")
                continue
            wanted.append((im["url"], path))
        if reasons:
            run.refused.append(Refused(pid, url_key, sorted(set(reasons))))
        else:
            files[pid] = wanted
            passed.append(product)

    # Testdata's rule R4: two products may not share an identical image (they are
    # variants of one design, ING-006). Refuse every product in such a group.
    owners: dict[str, set[str]] = {}
    for p in passed:
        for im in p["images"]:
            owners.setdefault(im["sha256"], set()).add(p["id"])
    shared = {
        pid: sorted(group - {pid})
        for group in owners.values()
        if len(group) > 1
        for pid in group
    }
    keys = {pid: url_key for pid, url_key, _ in candidates}
    kept = []
    for p in passed:
        if p["id"] in shared:
            others = ", ".join(shared[p["id"]][:3])
            run.refused.append(
                Refused(p["id"], keys[p["id"]], [f"shares an image with {others}"])
            )
        else:
            kept.append(p)

    _write_set(out, kept, files)
    run.published = len(kept)
    run.images = sum(len(files[p["id"]]) for p in kept)
    run.refused.sort(key=lambda r: r.product_id)
    _write_json(
        out / "refused.json",
        [
            {"id": r.product_id, "url_key": r.url_key, "reasons": r.reasons}
            for r in run.refused
        ],
    )
    return run


def _write_set(out: Path, products: list[dict], files) -> None:
    """Replace ``out`` with the set: built beside it, then swapped in."""
    out = Path(out)
    tmp = out.with_name(out.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    for p in products:
        doc = {"_id": object_id(p["id"]), **p}
        _write_json(tmp / "products" / f"{p['id']}.json", doc)
        _write_json(tmp / "embeddings" / f"{p['id']}.json", [])
        for url, src in files[p["id"]]:
            target = tmp / url
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
    old = out.with_name(out.name + ".old")
    if out.exists():
        out.rename(old)
    tmp.mkdir(parents=True, exist_ok=True)
    tmp.rename(out)
    if old.exists():
        shutil.rmtree(old)


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
