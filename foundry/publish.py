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


def trim_unseen(product: dict) -> dict:
    """Drop the photos past what Enrich shows the model (enrich.MAX_IMAGES): they
    have no role, and a gallery's first dozen are plenty."""
    from foundry.enrich import MAX_IMAGES

    images = product.get("images") or []
    if len(images) <= MAX_IMAGES or any(im.get("role") for im in images[MAX_IMAGES:]):
        return product
    return {**product, "images": images[:MAX_IMAGES]}


def photo_groups(products: list[dict]) -> list[list[dict]]:
    """Products linked by any identical photo (directly or through another)."""
    parent = {p["id"]: p["id"] for p in products}

    def root(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    first_owner: dict[str, str] = {}
    for p in products:
        for im in p["images"]:
            other = first_owner.setdefault(im["sha256"], p["id"])
            parent[root(p["id"])] = root(other)
    groups: dict[str, list[dict]] = {}
    for p in products:
        groups.setdefault(root(p["id"]), []).append(p)
    return list(groups.values())


def current_records(
    silver: SilverStore,
    gold: GoldStore,
    bronze: BronzeImages,
    vendor: str,
    parser_version: str,
    step_version: str,
    enricher,
) -> list[tuple[str, str, Optional[EnrichedRecord]]]:
    """(product id, url_key, its current Enrich record or None) per current product.

    The record's product is rebuilt from today's Normalize result and the stored
    answer (no model call): price, stock and other facts outside Enrich's key can
    change on a re-fetch without a new answer, and must not go out stale."""
    out = []
    for w in build_inputs(silver, bronze, vendor, parser_version, step_version):
        key = enricher.key(w.input)
        url_key = w.normalized.source.url_key
        rec = gold.get(vendor, url_key, key)
        if rec is not None and rec.answer is not None and rec.error is None:
            rec = rec.model_copy(update={"product": remerge(rec, w)})
        out.append((w.normalized.product["id"], url_key, rec))
    return out


def remerge(rec: EnrichedRecord, w) -> dict:
    """The stored answer, checked and merged into the current product."""
    from foundry import enrich

    answer = enrich.Answer.model_validate(rec.answer)
    fields, _ = enrich.resolve(
        answer, w.input.product, len(w.input.images), w.input.text()
    )
    product, _ = enrich.merge(w.input.product, fields, w.input.images, rec.model)
    return product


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
    candidates = [(pid, key, trim_unseen(p)) for pid, key, p in candidates]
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

    # Testdata's rule R4: no two products share an identical image. Products that
    # do are mostly sizes of one design (ING-006), sometimes a piece and its set.
    # Until ING-006 groups them, publish one card per group of products linked
    # by shared photos: the one with the most photos.
    keys = {pid: url_key for pid, url_key, _ in candidates}
    kept = []
    for group in photo_groups(passed):
        if len(group) == 1:
            kept.append(group[0])
            continue
        lead = max(group, key=lambda p: (len(p["images"]), p["id"]))
        kept.append(lead)
        for p in group:
            if p is not lead:
                reason = f"same photos as {lead['id']}: one card per design (ING-006)"
                run.refused.append(Refused(p["id"], keys[p["id"]], [reason]))
    kept.sort(key=lambda p: p["id"])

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
