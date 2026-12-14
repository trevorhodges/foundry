"""Golden answers: the expected Normalize output for each golden product.

One file per product, ``golden/<vendor>/products/<url_key>.json``. Each field
has an answer with a status:

- ``draft``: proposed by one source, not yet confirmed
- ``agreed``: two independent models gave the same value; usable as an answer
  without a human (each proposal also records whether its quote was found in
  the page, an advisory flag shown on the review page)
- ``disputed``: the sources differ
- ``verified``: checked by a person; never overwritten by a re-draft
- ``unknown``: the page and photos can't tell; scored as "should be empty"

The harness scores ``agreed`` and ``verified`` answers only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

Status = Literal["draft", "agreed", "disputed", "verified", "unknown"]
SCORED: set[str] = {"agreed", "verified", "unknown"}

# Round one: what Normalize must get right. Name -> (kind, tolerance)
FIELDS: dict[str, tuple[str, float]] = {
    "in_scope": ("bool", 0),
    "name": ("text", 0),
    "brand": ("text", 0),
    "collection": ("label", 0),
    "furniture_type": ("id", 0),
    "rooms": ("set", 0),
    "price": ("number", 0.01),
    "original_price": ("number", 0.01),
    "width_in": ("number", 0.5),
    "depth_in": ("number", 0.5),
    "height_in": ("number", 0.5),
    "measured_piece": ("label", 0),
    "weight_lb": ("number", 1.0),
    "colour_variants": ("variants", 0),
}


class Proposal(BaseModel):
    source: str  # a model id, "extract", or a person
    value: Any = None
    evidence: Optional[str] = None
    evidence_found: Optional[bool] = None
    reasoning: Optional[str] = None


class Answer(BaseModel):
    value: Any = None
    status: Status = "draft"
    proposals: list[Proposal] = Field(default_factory=list)
    verified_by: Optional[str] = None
    verified_at: Optional[str] = None
    note: Optional[str] = None


class GoldenProduct(BaseModel):
    vendor: str
    url_key: str
    content_sha256: str
    url: str
    title: Optional[str] = None
    group: Optional[str] = None
    reason: Optional[str] = None
    answers: dict[str, Answer] = Field(default_factory=dict)

    def scored(self) -> dict[str, Any]:
        return {k: a.value for k, a in self.answers.items() if a.status in SCORED}


def _norm_text(v: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(v).casefold()).strip()


def _close(a: Any, b: Any) -> bool:
    """Labels that differ only by extra words: "Walnut" and "Rich Walnut",
    "Pro 3.0" and "Pro 3.0 Series". Models word these differently from run to
    run; product names and brands are compared exactly instead."""
    wa, wb = set(_norm_text(a).split()), set(_norm_text(b).split())
    return bool(wa and wb) and (wa <= wb or wb <= wa)


def same(field: str, a: Any, b: Any) -> bool:
    """Whether two proposed values count as the same answer for a field."""
    kind, tolerance = FIELDS[field]
    if a is None or b is None or a == [] or b == []:
        return (a in (None, [])) and (b in (None, []))
    if kind == "number":
        try:
            return abs(float(a) - float(b)) <= tolerance
        except (TypeError, ValueError):
            return False
    if kind == "text":
        return _norm_text(a) == _norm_text(b)
    if kind == "label":
        return _close(a, b)
    if kind == "set":
        return {_norm_text(x) for x in a} == {_norm_text(x) for x in b}
    if kind == "variants":
        # Same colours: pair each with one of the same family and a close name
        if len(a) != len(b):
            return False
        left = list(b)
        for v in a:
            match = next(
                (
                    w
                    for w in left
                    if w.get("family") == v.get("family")
                    and _close(v.get("name"), w.get("name"))
                ),
                None,
            )
            if match is None:
                return False
            left.remove(match)
        return True
    return a == b


def settle(field: str, answer: Answer) -> Answer:
    """Set an answer's value and status from its model proposals.

    A verified or unknown answer is a person's decision and is left alone.
    """
    if answer.status in ("verified", "unknown"):
        return answer
    models = [p for p in answer.proposals if p.source != "extract"]
    if not models:
        return answer
    first = models[0]
    answer.value = first.value
    if len(models) < 2:
        answer.status = "draft"
        return answer
    agree = all(same(field, first.value, p.value) for p in models[1:])
    answer.status = "agreed" if agree else "disputed"
    return answer


def settle_product(product: GoldenProduct) -> GoldenProduct:
    for field, answer in product.answers.items():
        settle(field, answer)
    return product


class AnswerStore:
    def __init__(self, folder: Path):
        self.folder = folder

    def path(self, url_key: str) -> Path:
        return self.folder / f"{url_key}.json"

    def get(self, url_key: str) -> Optional[GoldenProduct]:
        p = self.path(url_key)
        if not p.exists():
            return None
        return GoldenProduct.model_validate_json(p.read_text(encoding="utf-8"))

    def put(self, product: GoldenProduct) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        body = product.model_dump(mode="json", exclude_none=True)
        text = json.dumps(body, indent=1, ensure_ascii=False, sort_keys=False) + "\n"
        tmp = self.path(product.url_key).with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.path(product.url_key))

    def all(self) -> list[GoldenProduct]:
        return [
            GoldenProduct.model_validate_json(p.read_text(encoding="utf-8"))
            for p in sorted(self.folder.glob("*.json"))
        ]
