"""Normalize: a vendor record as a canonical schema 3 Product, or a rejection.

``normalize(vendor, record, fetched_at)`` returns a ``Normalized``: the scope
decision (``True``, ``False`` or ``None`` when the page's structure can't tell),
the fields Normalize could read with certainty (golden field names; missing
ones are left for Enrich), and the Product built from them when in scope.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from foundry.normalize import costco, wsgc
from foundry.records import VendorRecord

SITE_NAMES = {"costco": "Costco", "westelm": "West Elm", "potterybarn": "Pottery Barn"}


def _money(v: Optional[str]) -> Optional[float]:
    import re

    if v is None:
        return None
    m = re.search(r"\d[\d,]*(?:\.\d+)?", v)
    return float(m.group().replace(",", "")) if m else None


@dataclass
class Normalized:
    in_scope: Optional[bool]
    fields: dict[str, Any] = field(default_factory=dict)
    product: Optional[dict] = None
    why: str = ""
    problems: list[str] = field(default_factory=list)  # not a valid Product
    gate: list[str] = field(default_factory=list)  # fails the "normalized" stage


def build_product(
    vendor: str, record: VendorRecord, a: dict[str, Any], fetched_at: str, version: str
) -> dict:
    """A validated schema 3 Product from field values in golden field names plus
    the facts Extract copies verbatim (URL, sku, description, images in order).
    Images keep their source URLs until Furnace's image fetch (ING-019) stores
    them; ``url`` is the key they will be stored under."""
    from furnish_common.ids import product_id
    from furnish_common.product_models import Product

    pid = product_id(vendor, record.item_number or "")
    images: list[dict[str, Any]] = []
    for image in record.images:
        images.append(
            {
                "url": f"images/{vendor}/{pid}/image_{len(images)}.jpg",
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
            "dimensions": dims if all(v is not None for v in dims.values()) else None,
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
        "source": {"vendorName": vendor, "siteName": SITE_NAMES.get(vendor)},
        "metadata": {"scrapedAt": fetched_at, "scraperVersion": version},
    }
    return Product.model_validate(product).model_dump(mode="json", exclude_none=True)


def step_version(vendor: str) -> str:
    """Normalize's version for a vendor: its rules' version plus the vocabulary's,
    since a vocabulary change (a new type, a renamed alias) changes the output."""
    from furnish_common.colors import vocabulary

    rules = RULES.get(vendor)
    if rules is None:
        raise ValueError(f"no Normalize for {vendor!r}")
    return f"{rules.VERSION}-vocab{vocabulary().version}"


RULES = {"costco": costco, "westelm": wsgc, "potterybarn": wsgc}


def normalize(vendor: str, record: VendorRecord, fetched_at: str) -> Normalized:
    if vendor in ("westelm", "potterybarn"):
        return _normalize_wsgc(vendor, record, fetched_at)
    if vendor != "costco":
        raise ValueError(f"no Normalize for {vendor!r}")
    decision = costco.classify(record)
    result = Normalized(decision.in_scope, why=decision.why)
    result.fields["in_scope"] = decision.in_scope
    if decision.in_scope is False:
        return result
    offer = record.offer
    dims, weight = costco.measurements(record, decision.furniture_type)
    result.fields.update(
        {
            "name": record.title,
            "brand": record.brand or None,
            "collection": costco.spec(record.specs, "Collection Name"),
            "furniture_type": decision.furniture_type,
            "rooms": decision.rooms,
            "price": _money(offer.price) if offer else None,
            "original_price": _money(offer.regular_price) if offer else None,
            "width_in": dims.get("width"),
            "depth_in": dims.get("depth"),
            "height_in": dims.get("height"),
            "weight_lb": weight,
            "colour_variants": costco.colours(record),
        }
    )
    if decision.in_scope:
        try:
            result.product = build_product(
                vendor, record, result.fields, fetched_at, costco.VERSION
            )
        except Exception as exc:  # a page that can't be a Product is quarantined
            result.problems.append(str(exc).splitlines()[0][:200])
        else:
            from furnish_common.validation import product_problems

            result.gate, _ = product_problems(result.product, "normalized")
    return result


def _normalize_wsgc(vendor: str, record: VendorRecord, fetched_at: str) -> Normalized:
    decision = wsgc.classify(record)
    result = Normalized(decision.in_scope, why=decision.why)
    result.fields["in_scope"] = decision.in_scope
    if decision.in_scope is False:
        return result
    offer = record.offer
    dims, weight = wsgc.measurements(record)
    result.fields.update(
        {
            "name": record.title,
            "brand": record.brand or None,
            "furniture_type": decision.furniture_type,
            "rooms": decision.rooms,
            "price": _money(offer.price) if offer else None,
            "width_in": dims.get("width"),
            "depth_in": dims.get("depth"),
            "height_in": dims.get("height"),
            "weight_lb": weight,
            "colour_variants": wsgc.colours(record),
        }
    )
    if decision.in_scope:
        # Ids come from the page's productID (its slug), hashed: see wsgc.item_sku
        keyed = record.model_copy(update={"item_number": wsgc.item_sku(record)})
        try:
            result.product = build_product(
                vendor, keyed, result.fields, fetched_at, wsgc.VERSION
            )
        except Exception as exc:
            result.problems.append(str(exc).splitlines()[0][:200])
        else:
            from furnish_common.validation import product_problems

            result.gate, _ = product_problems(result.product, "normalized")
    return result
