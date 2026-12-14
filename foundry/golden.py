"""The golden set: products whose correct values are checked by hand.

Selection draws from a vendor's silver extracts in four groups, so the set
measures more than the cases we already know about:

- ``common``: furniture spread over the vendor's categories, how most pages look
- ``edge``: two or three of each detectable kind of odd page, to hold each rule
- ``include``: in scope though filed outside the vendor's furniture department
- ``reject``: pages the validation gate must keep out: furniture-like things
  the scope excludes, and a few from unrelated departments
- ``random``: drawn blind from every page; how often these surprise us estimates
  the rate of problems we haven't found

A group says why a page was chosen, not what its answer is: whether it is in
scope, like every other golden value, is set by hand when it is verified.

The draw is seeded, so the same silver and seed always give the same set.
Pinning copies each chosen page and its fetch record (headers removed) out of
bronze into ``golden/<vendor>/pages/``, so the set survives re-fetches.
"""

from __future__ import annotations

import json
import random
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from foundry.bronze import iter_pages
from foundry.records import Extracted, VendorRecord

Predicate = Callable[[VendorRecord], bool]

FURNITURE_ROOTS = {"Furniture", "Patio, Lawn & Garden"}
OUTDOOR_FURNITURE = "Patio & Outdoor Furniture"


def crumbs(r: VendorRecord) -> list[str]:
    return [c.name for c in r.breadcrumbs[1:]]


def is_furniture(r: VendorRecord) -> bool:
    path = crumbs(r)
    if not path or path[0] not in FURNITURE_ROOTS:
        return False
    return path[0] == "Furniture" or (len(path) > 1 and path[1] == OUTDOOR_FURNITURE)


def _warned(text: str) -> Predicate:
    return lambda r: any(text in w for w in r.warnings)


def _option(name: str) -> Predicate:
    return lambda r: any(g.name == name for g in r.options)


def _title_has(*words: str) -> Predicate:
    return lambda r: any(w in (r.title or "").lower() for w in words)


# Costco's detectable kinds of page: (name, how many, test). Furniture only.
COSTCO_EDGES: list[tuple[str, int, Predicate]] = [
    ("colour variants", 2, _option("Color")),
    ("piece-count variants", 2, _option("Number of Pieces Included")),
    ("bed-size variants", 2, _option("Bed Size")),
    ("eight or more variants", 1, lambda r: len(r.variants) >= 8),
    ("sale price", 2, lambda r: bool(r.offer and r.offer.regular_price)),
    ("description shows no text", 2, _warned("description shows no text")),
    ("description hidden in a comment", 1, _warned("hidden in an HTML comment")),
    ("variants named only in titles", 2, _warned("only their titles differ")),
    ("gallery repeats a file name", 1, _warned("repeats an image file name")),
    ("sectional", 2, _title_has("sectional")),
    (
        "outdoor dining set",
        1,
        lambda r: "Outdoor" in " ".join(crumbs(r)) and "Dining" in " ".join(crumbs(r)),
    ),
    ("no brand", 1, lambda r: not r.brand),
    ("one gallery image", 1, lambda r: len(r.images) == 1),
]


def _path_has(*names: str) -> Predicate:
    return lambda r: all(n in crumbs(r) for n in names)


def _both(a: Predicate, b: Predicate) -> Predicate:
    return lambda r: a(r) and b(r)


# Outside the Furniture department, but in scope (the user's decision,
# 2026-12-13; camping gear stays out): hard positives for Normalize's "is it furniture" call.
COSTCO_OUTSIDE_IN_SCOPE: list[tuple[str, int, Predicate]] = [
    ("gaming chair (Computers)", 1, _path_has("Gaming Chairs")),
    (
        "garage storage cabinet",
        1,
        _both(_path_has("Garage Storage & Organization"), _title_has("cabinet")),
    ),
    (
        "bath cabinet",
        1,
        _both(lambda r: "Bath" in " ".join(crumbs(r)), _title_has("cabinet")),
    ),
    ("game table", 1, _path_has("Air Hockey & Foosball Tables")),
    ("outdoor fire table", 1, _path_has("Fire Pits & Fire Pit Tables")),
    ("nursery furniture (Baby)", 1, _path_has("Nursery & Baby Furniture")),
    (
        "bench in Bath",
        1,
        _both(_path_has("Bathroom Accessories & Scales"), _title_has("bench")),
    ),
    (
        "patio table in Lawn Care",
        1,
        _both(_path_has("Lawn Care & Gardening Supplies"), _title_has("table")),
    ),
]

# Furniture-like, but out of scope by the design's scope rules: hard negatives.
COSTCO_HARD_REJECTS: list[tuple[str, int, Predicate]] = [
    ("camping chair", 1, _path_has("Beach & Camping Chairs")),
    (
        "camping or tailgate table",
        1,
        lambda r: (
            _title_has("table")(r)
            and ("Camping Accessories" in crumbs(r) or "Sports Fan Shop" in crumbs(r))
        ),
    ),
    ("air mattress", 1, _path_has("Air Mattresses & Sleeping Pads")),
    ("bedding 'bed set'", 1, _both(_path_has("Bedding"), _title_has("bed set"))),
    ("cabinet knob", 1, _title_has("knob")),
    ("step stool", 1, _title_has("step stool")),
]

# Departments with nothing in scope: easy negatives
COSTCO_UNRELATED = {
    "Health & Personal Care",
    "Grocery & Household Essentials",
    "Electronics",
    "Jewelry & Watches",
    "Gift Cards & Tickets",
    "Floral & Gift Baskets",
    "Toys",
    "Appliances",
    "Clothing, Luggage & Handbags",
}


@dataclass
class Pick:
    group: str
    reason: str
    extracted: Extracted

    def to_json(self) -> dict:
        r, s = self.extracted.record, self.extracted.source
        return {
            "group": self.group,
            "reason": self.reason,
            "url_key": s.url_key,
            "content_sha256": s.content_sha256,
            "fetch_id": s.fetch_id,
            "url": r.url,
            "title": r.title,
            "breadcrumbs": crumbs(r),
            "variants": len(r.variants),
            "warnings": r.warnings,
        }


def select_costco(
    extracts: list[Extracted], seed: int, n_common: int = 20, n_random: int = 8
) -> list[Pick]:
    rng = random.Random(seed)
    # Newest snapshot per page only
    latest: dict[str, Extracted] = {}
    for e in sorted(extracts, key=lambda e: e.source.started_at or ""):
        if e.record:
            latest[e.source.url_key] = e
    pool = sorted(latest.values(), key=lambda e: e.source.url_key)
    taken: set[str] = set()
    picks: list[Pick] = []

    def take(group: str, reason: str, candidates: list[Extracted], n: int) -> None:
        free = [e for e in candidates if e.source.url_key not in taken]
        for e in rng.sample(free, min(n, len(free))):
            taken.add(e.source.url_key)
            picks.append(Pick(group, reason, e))

    furniture = [e for e in pool if is_furniture(e.record)]

    for name, n, test in COSTCO_EDGES:
        take("edge", name, [e for e in furniture if test(e.record)], n)

    outside = [e for e in pool if not is_furniture(e.record)]
    for name, n, test in COSTCO_OUTSIDE_IN_SCOPE:
        take("include", name, [e for e in outside if test(e.record)], n)
    for name, n, test in COSTCO_HARD_REJECTS:
        take("reject", name, [e for e in outside if test(e.record)], n)
    unrelated = [
        e
        for e in outside
        if crumbs(e.record)[:1] and crumbs(e.record)[0] in COSTCO_UNRELATED
    ]
    take("reject", "unrelated department", unrelated, 3)

    # Common: proportional to the second breadcrumb (room), spread over the third
    by_room: dict[str, list[Extracted]] = {}
    for e in furniture:
        path = crumbs(e.record)
        by_room.setdefault(path[1] if len(path) > 1 else path[0], []).append(e)
    total = sum(len(v) for v in by_room.values())
    for room, members in sorted(by_room.items(), key=lambda kv: -len(kv[1])):
        share = max(1, round(n_common * len(members) / total))
        by_type: dict[str, list[Extracted]] = {}
        for e in members:
            path = crumbs(e.record)
            by_type.setdefault(path[2] if len(path) > 2 else "-", []).append(e)
        types = sorted(by_type, key=lambda t: -len(by_type[t]))
        for i in range(share):
            take(
                "common",
                f"{room} > {types[i % len(types)]}",
                by_type[types[i % len(types)]],
                1,
            )

    take("random", "blind draw from every page", pool, n_random)
    return picks


SELECTORS = {"costco": select_costco}


def write_selection(path: Path, vendor: str, seed: int, picks: list[Pick]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "vendor": vendor,
        "seed": seed,
        "products": [p.to_json() for p in picks],
    }
    path.write_text(
        json.dumps(body, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def pinned_records(vendor: str, pages_dir: Path) -> dict[str, VendorRecord]:
    """Each pinned page parsed by the vendor's current parser, by url_key."""
    import gzip

    from foundry.extract import parser_for

    parser = parser_for(vendor)
    out: dict[str, VendorRecord] = {}
    for page in sorted(pages_dir.glob("*.html.gz")):
        record = json.loads(
            page.with_name(page.name[: -len(".html.gz")] + ".json").read_text()
        )
        with gzip.open(page, "rb") as f:
            out[page.name.split(".")[0]] = parser.parse(f.read(), record["url"])
    return out


def pin(selection_path: Path, bronze: Path, pages_dir: Path) -> tuple[int, list[str]]:
    """Copy each selected snapshot (by content hash) out of bronze. Read only on bronze."""
    selection = json.loads(selection_path.read_text(encoding="utf-8"))
    vendor = selection["vendor"]
    wanted = {p["url_key"]: p["content_sha256"] for p in selection["products"]}
    pages_dir.mkdir(parents=True, exist_ok=True)
    keep = {f"{k}.{sha[:12]}" for k, sha in wanted.items()}
    for old in pages_dir.iterdir():  # pages no longer selected (ours, not bronze)
        if old.name.split(".")[0] + "." + old.name.split(".")[1] not in keep:
            old.unlink()
    copied, missing = 0, set(wanted)
    for snap in iter_pages(bronze, vendor, set(wanted)):
        if snap.content_sha256 != wanted[snap.url_key]:
            continue
        stem = f"{snap.url_key}.{snap.content_sha256[:12]}"
        record = {k: v for k, v in snap.record.items() if k != "headers"}
        shutil.copyfile(snap.page_path, pages_dir / f"{stem}.html.gz")
        (pages_dir / f"{stem}.json").write_text(json.dumps(record, indent=1) + "\n")
        missing.discard(snap.url_key)
        copied += 1
    return copied, sorted(missing)
