"""Coverage over a vendor's extracts: which fields come back empty, and why."""

from __future__ import annotations

import re
from collections import Counter

from foundry.records import Extracted

# Field -> how to tell it's present
FIELDS = {
    "item_number": lambda r: r.item_number,
    "title": lambda r: r.title,
    "brand": lambda r: r.brand,
    "breadcrumbs": lambda r: r.breadcrumbs,
    "categories": lambda r: r.categories,
    "price": lambda r: r.offer and r.offer.price,
    "availability": lambda r: r.offer and r.offer.availability,
    "rating": lambda r: r.rating,
    "description (shown text)": lambda r: r.description_text,
    "features": lambda r: r.features,
    "specs": lambda r: r.specs,
    "variants": lambda r: r.variants,
    "options (multi-variant pages)": lambda r: len(r.variants) < 2 or r.options,
    "manufacturer": lambda r: r.manufacturer,
    "images": lambda r: r.images,
    "every variant has an image": lambda r: (
        r.variants
        and all(
            v.images or any(i.variant_sku == v.sku for i in r.images)
            for v in r.variants
        )
    ),
}


def coverage(extracts: list[Extracted]) -> str:
    records = [e.record for e in extracts if e.record]
    errors = Counter(e.error.split(":")[0] for e in extracts if e.error)
    lines = [
        f"extracts: {len(extracts)}  parsed: {len(records)}  failed: {sum(errors.values())}"
    ]
    lines += [f"  error {name}: {n}" for name, n in errors.most_common()]
    if not records:
        return "\n".join(lines)
    n = len(records)
    lines.append("\nempty fields (share of parsed pages):")
    for name, present in FIELDS.items():
        empty = sum(1 for r in records if not present(r))
        flag = "  <-- look" if empty / n > 0.05 else ""
        lines.append(f"  {name:28} {empty:5}  {100 * empty / n:5.1f}%{flag}")
    warnings = Counter(re.sub(r"\d+", "N", w) for r in records for w in r.warnings)
    lines.append("\nwarnings (pages):")
    lines += [f"  {count:5}  {text}" for text, count in warnings.most_common()]
    lines.append("\nvariants per page: " + _histogram(len(r.variants) for r in records))
    lines.append(
        "gallery images per page: " + _histogram(len(r.images) for r in records)
    )
    tops = Counter(
        r.breadcrumbs[1].name if len(r.breadcrumbs) > 1 else "-" for r in records
    )
    lines.append("\nfirst breadcrumb below Home:")
    lines += [f"  {count:5}  {name}" for name, count in tops.most_common()]
    options = Counter(g.name for r in records for g in r.options)
    lines.append("\noption names:")
    lines += [f"  {count:5}  {name}" for name, count in options.most_common()]
    return "\n".join(lines)


def _histogram(values) -> str:
    counts = Counter(values)
    return "  ".join(f"{k}:{counts[k]}" for k in sorted(counts))
