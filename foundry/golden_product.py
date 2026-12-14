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

SITE_NAMES = {"costco": "Costco", "westelm": "West Elm", "potterybarn": "Pottery Barn"}


def to_product(golden: GoldenProduct, record: VendorRecord, fetched_at: str) -> dict:
    from furnish_common.ids import product_id
    from furnish_common.product_models import Product

    a = {k: v.value for k, v in golden.answers.items()}
    pid = product_id(golden.vendor, record.item_number or "")
    images: list[dict[str, Any]] = []
    for image in record.images:
        images.append(
            {
                "url": f"images/{golden.vendor}/{pid}/image_{len(images)}.jpg",
                "sourceUrl": image.url,
                "position": image.position,
                "width": image.width,
                "height": image.height,
            }
        )
    dims = {k: a.get(f"{k}_in") for k in ("width", "depth", "height")}
    offer = record.offer
    product = {
        "id": pid,
        "vendorSku": record.item_number,
        "name": a.get("name") or record.title,
        "description": record.description_text or record.hidden_description_text or "",
        "url": record.url,
        "brand": a.get("brand"),
        "collection": a.get("collection"),
        "price": {
            "amount": a.get("price") or 0,
            "currency": (offer.currency if offer else None) or "USD",
            "originalAmount": a.get("original_price"),
        },
        # Stock is a fact about the fetch's location; unknown counts as in stock
        "stock": {"inStock": (offer.availability if offer else None) != "OutOfStock"},
        "images": images,
        "variants": [
            {"name": v["name"], "family": v["family"]}
            for v in a.get("colour_variants") or []
        ],
        "furnitureType": a.get("furniture_type"),
        "rooms": a.get("rooms") or [],
        "specifications": {
            "dimensions": dims if any(v is not None for v in dims.values()) else None,
            "weight": a.get("weight_lb"),
        },
        "reviews": (
            {
                "averageRating": float(record.rating),
                "reviewCount": record.rating_count or 0,
            }
            if record.rating
            else None
        ),
        "source": {
            "vendorName": golden.vendor,
            "siteName": SITE_NAMES.get(golden.vendor),
        },
        "metadata": {"scrapedAt": fetched_at, "scraperVersion": "foundry-golden"},
    }
    return Product.model_validate(product).model_dump(mode="json", exclude_none=True)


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
