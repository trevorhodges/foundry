"""Scores Enrich against the hand-labelled test products (read only).

testdata/ holds 59 Costco products whose image roles, styles, colour parts,
materials and pictured variant were labelled by hand (source "hand",
reviewed). Each goes to the model with those labels removed, and the answers
are scored field by field. Model answers are cached in gold/enrich-eval/ by
input hash, so a re-score costs nothing until the prompt or model changes.
"""

from __future__ import annotations

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional

from foundry import enrich

LABELS = ("styles", "color", "materials")


def load_products(testdata: Path) -> list[dict]:
    return [
        json.loads(f.read_text())
        for f in sorted((testdata / "products").glob("*.json"))
    ]


def unlabelled(product: dict) -> dict:
    """The product as Normalize would leave it: no Enrich fields."""
    p = json.loads(json.dumps(product))
    for k in LABELS:
        p.pop(k, None)
    for im in p.get("images") or []:
        im.pop("role", None)
    for v in p.get("variants") or []:
        v.pop("pictured", None)
    return p


def to_input(product: dict, testdata: Path) -> enrich.EnrichInput:
    images = []
    for im in product.get("images") or []:
        data = (testdata / im["url"]).read_bytes()
        images.append(
            enrich.ImageIn(
                data=data, media_type="image/jpeg", sha256=im.get("sha256", "")
            )
        )
    specs = {
        k: str(v)
        for k, v in (
            (product.get("specifications") or {}).get("additional") or {}
        ).items()
    }
    return enrich.EnrichInput(product=unlabelled(product), images=images, specs=specs)


def answer_for(
    enricher, inp: enrich.EnrichInput, cache: Path
) -> tuple[Optional[dict], dict]:
    key = enricher.key(inp)
    path = cache / f"{key}.json"
    if path.exists():
        saved = json.loads(path.read_text())
        return saved["answer"], saved["usage"]
    answer, usage = enricher.ask(inp)
    cache.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"answer": answer.model_dump(mode="json"), "usage": usage})
    )
    return answer.model_dump(mode="json"), usage


# -- scoring


def _families(product: dict) -> list[str]:
    from furnish_common.colors import derive_facets

    if not (product.get("color") or {}).get("parts"):
        return []
    return derive_facets(product)["colorFamilies"]


def _primary_family(product: dict) -> Optional[str]:
    from furnish_common.colors import hex_to_lab, vocabulary

    parts = (product.get("color") or {}).get("parts") or []
    if not parts:
        return None
    top = max(parts, key=lambda p: p.get("coverage") or 0)
    return vocabulary().nearest("families", hex_to_lab(top["hex"]))[0]


def _primary_delta_e(label: dict, got: dict) -> Optional[float]:
    """CIE colour difference between the two largest parts (about 2: just
    noticeable; under 10: the same colour to a shopper)."""
    from furnish_common.colors import delta_e, hex_to_lab

    def top(p):
        parts = (p.get("color") or {}).get("parts") or []
        return (
            max(parts, key=lambda x: x.get("coverage") or 0)["hex"] if parts else None
        )

    a, b = top(label), top(got)
    return delta_e(hex_to_lab(a), hex_to_lab(b)) if a and b else None


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 1.0


def score(label: dict, got: dict) -> dict[str, Any]:
    """Per-product comparisons; aggregated by summarise()."""
    out: dict[str, Any] = {}
    # Image order may change in got (lead first): compare by sha256
    by_sha = {g.get("sha256"): g.get("role") for g in got["images"]}
    roles = [(im.get("role"), by_sha.get(im.get("sha256"))) for im in label["images"]]
    out["roles"] = roles
    ls, gs = label.get("styles") or [], got.get("styles") or []
    out["style_primary"] = bool(ls and gs and ls[0]["id"] == gs[0]["id"])
    out["style_primary_in_top3"] = bool(ls and ls[0]["id"] in {s["id"] for s in gs[:3]})
    out["style_got_primary_in_labels"] = bool(
        gs and gs[0]["id"] in {s["id"] for s in ls}
    )
    out["style_jaccard"] = _jaccard(
        {s["id"] for s in ls}, {s["id"] for s in gs if s["confidence"] >= 0.4}
    )
    out["colour_primary_family"] = _primary_family(label) == _primary_family(got)
    out["colour_delta_e"] = _primary_delta_e(label, got)
    out["colour_families_jaccard"] = _jaccard(
        set(_families(label)), set(_families(got))
    )
    lm = {m["material"] for m in label.get("materials") or []}
    gm = {m["material"] for m in got.get("materials") or []}
    out["materials_exact"] = lm == gm
    out["materials_jaccard"] = _jaccard(lm, gm)
    lp = next(
        (v["name"] for v in label.get("variants") or [] if v.get("pictured")), None
    )
    gp = next((v["name"] for v in got.get("variants") or [] if v.get("pictured")), None)
    out["pictured"] = (lp, gp)
    out["lead_is_main"] = (
        bool(got["images"]) and got["images"][0].get("role") in enrich.MAIN_ROLES
    )
    return out


def _delta_line(scores: list[dict]) -> str:
    d = sorted(s["colour_delta_e"] for s in scores if s["colour_delta_e"] is not None)
    if not d:
        return "main part colour: no pairs"
    within = sum(1 for x in d if x < 10) / len(d)
    return f"main part colour difference (delta E): median {d[len(d) // 2]:.1f}; under 10: {within:.0%}"


def summarise(scores: list[dict], usages: list[dict] | None = None) -> str:
    n = len(scores)
    lines = [f"{n} products"]
    if usages:
        costs = [enrich.cost(u) for u in usages]
        priced = [c for c in costs if c is not None]
        secs = [u.get("seconds") for u in usages if u.get("seconds")]
        if priced:
            lines.append(
                f"cost: ${sum(priced):.2f} (${sum(priced) / len(priced):.4f} a product; "
                f"951 products ~${951 * sum(priced) / len(priced):.0f})"
            )
        if secs:
            lines.append(f"time: {sum(secs) / len(secs):.1f}s a product (one call)")
    pairs = [p for s in scores for p in s["roles"]]
    right = sum(1 for a, b in pairs if a == b)
    lines.append(
        f"image roles: {right}/{len(pairs)} = {right / max(len(pairs), 1):.0%}"
    )
    confusion = Counter((a, b) for a, b in pairs if a != b)
    for (a, b), c in confusion.most_common(8):
        lines.append(f"    {c:3} labelled {a}, answered {b}")

    def rate(key):
        return sum(1 for s in scores if s[key]) / max(n, 1)

    def mean(key):
        return sum(s[key] for s in scores) / max(n, 1)

    lines += [
        f"lead image lifestyle or product: {rate('lead_is_main'):.0%}",
        f"primary style same: {rate('style_primary'):.0%}; label's primary in top 3: "
        f"{rate('style_primary_in_top3'):.0%}; answer's primary among labels: "
        f"{rate('style_got_primary_in_labels'):.0%}; style set overlap {mean('style_jaccard'):.2f}",
        f"primary colour family same: {rate('colour_primary_family'):.0%}; "
        f"colour family overlap {mean('colour_families_jaccard'):.2f}",
        _delta_line(scores),
        f"materials exactly right: {rate('materials_exact'):.0%}; overlap "
        f"{mean('materials_jaccard'):.2f}",
    ]
    pictured = [s["pictured"] for s in scores if s["pictured"][0]]
    if pictured:
        ok = sum(1 for a, b in pictured if a == b)
        lines.append(f"pictured variant: {ok}/{len(pictured)}")
    return "\n".join(lines)


def run(
    testdata: Path,
    cache: Path,
    enricher,
    limit: Optional[int] = None,
    workers: int = 4,
    progress: Callable[[str], None] = print,
) -> tuple[list[dict], list[dict], dict]:
    products = load_products(testdata)[:limit]
    usage_total: Counter = Counter()
    details_usage: list[dict] = []

    def one(product):
        inp = to_input(product, testdata)
        try:
            answer, usage = answer_for(enricher, inp, cache)
        except Exception as exc:  # one product's failure doesn't stop the eval
            progress(f"{product['id']}: {exc}")
            return product, None, None, {}
        fields, dropped = enrich.resolve(
            enrich.Answer.model_validate(answer),
            inp.product,
            len(inp.images),
            inp.text(),
        )
        got, notes = enrich.merge(inp.product, fields, inp.images, enricher.model)
        if dropped or notes:
            progress(f"{product['id']}: dropped {dropped} {notes}")
        return product, got, answer, usage

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, products))
    scores, details = [], []
    for product, got, answer, usage in results:
        usage_total.update({k: v for k, v in usage.items() if isinstance(v, int)})
        if got is None:
            continue
        details_usage.append(usage)
        s = score(product, got)
        s["id"] = product["id"]
        scores.append(s)
        details.append(
            {
                "id": product["id"],
                "answer": answer,
                "label": {k: product.get(k) for k in LABELS},
            }
        )
    return scores, details, {"total": dict(usage_total), "calls": details_usage}
