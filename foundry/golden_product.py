"""Golden answers as a schema 3 ``Product``: proof the format carries enough.

``to_product`` builds the product a golden entry describes, from its settled
answers plus the facts Extract copies verbatim (URL, sku, description, image
URLs in order). ``check`` reports, per product, the answers still unsettled
and whether the product validates with furnish-common's own model, the same
one Concierge loads. Images keep their source URLs until Furnace's image fetch
(ING-019) stores them; ``url`` is the key they will be stored under.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from foundry.golden_answers import FIELDS, SCORED, GoldenProduct
from foundry.records import VendorRecord


def to_product(golden: GoldenProduct, record: VendorRecord, fetched_at: str) -> dict:
    from foundry.normalize import build_product

    values = {k: v.value for k, v in golden.answers.items()}
    return build_product(golden.vendor, record, values, fetched_at, "foundry-golden")


@dataclass
class Check:
    url_key: str
    title: str
    in_scope: Any
    unsettled: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def check(golden: GoldenProduct, record: VendorRecord, fetched_at: str) -> Check:
    """What still stands between this entry and a usable answer key."""
    scope = golden.answers.get("in_scope")
    result = Check(golden.url_key, golden.title or "", scope.value if scope else None)
    for name in FIELDS:
        answer = golden.answers.get(name)
        if answer is None or answer.status not in SCORED:
            result.unsettled.append(name)
    if result.in_scope:
        a = golden.answers
        if not (a.get("price") and a["price"].value):
            result.problems.append("in scope but no price")
        if not (a.get("furniture_type") and a["furniture_type"].value):
            result.problems.append("in scope but no furniture type")
        if not record.images:
            result.problems.append("in scope but no images")
        try:
            to_product(golden, record, fetched_at)
        except Exception as exc:  # report every way it fails, keep going
            result.problems.append(f"not a valid Product: {exc}".splitlines()[0][:200])
    return result
