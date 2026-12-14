"""The evaluation harness: score a Foundry step's answers against the golden set.

A step's answers for one product are a dict in the golden set's field names
(``golden_answers.FIELDS``). A field the step doesn't produce is left out and
isn't scored; ``None`` is an answer ("nothing to say"). Each scored field ends
up as one of:

- ``correct``: the same answer, by ``golden_answers.same``
- ``wrong``: both have a value and they differ
- ``missed``: the golden set has a value and the step gives none
- ``invented``: the step gives a value where the golden set has none; the
  pipeline's worst failure, a value that is silently wrong

Out-of-scope golden products are scored on ``in_scope`` only. ``baseline``
files (``golden/<vendor>/scores/<step>.json``) record which answers a step gets
right, so a change that loses one fails ``make test``.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from foundry.golden_answers import FIELDS, GoldenProduct, same
from foundry.records import VendorRecord

Answers = dict[str, Any]
OUTCOMES = ("correct", "wrong", "missed", "invented")


def _empty(v: Any) -> bool:
    return v is None or v == [] or v == ""


def outcome(name: str, expected: Any, got: Any) -> str:
    if _empty(expected) and _empty(got):
        return "correct"
    if _empty(expected):
        return "invented"
    if _empty(got):
        return "missed"
    return "correct" if same(name, expected, got) else "wrong"


@dataclass
class Miss:
    url_key: str
    title: str
    field: str
    outcome: str
    expected: Any
    got: Any


@dataclass
class Score:
    step: str
    products: int = 0
    by_field: dict[str, Counter] = field(default_factory=dict)
    misses: list[Miss] = field(default_factory=list)
    correct: dict[str, list[str]] = field(default_factory=dict)  # field -> url_keys
    problems: dict[str, list[str]] = field(default_factory=dict)  # url_key -> why
    scored: dict[str, set[str]] = field(default_factory=dict)  # field -> url_keys

    def add(self, golden: GoldenProduct, answers: Optional[Answers]) -> None:
        self.products += 1
        expected = golden.scored()
        if answers is None:  # the step dropped the product: it says "not furniture"
            answers = {"in_scope": False}
        fields = list(FIELDS)
        if expected.get("in_scope") is False:
            fields = ["in_scope"]
        for name in fields:
            if name not in expected or name not in answers:
                continue
            result = outcome(name, expected[name], answers[name])
            self.scored.setdefault(name, set()).add(golden.url_key)
            self.by_field.setdefault(name, Counter())[result] += 1
            if result == "correct":
                self.correct.setdefault(name, []).append(golden.url_key)
            else:
                self.misses.append(
                    Miss(
                        golden.url_key,
                        golden.title or "",
                        name,
                        result,
                        expected[name],
                        answers[name],
                    )
                )

    def table(self) -> str:
        lines = [
            f"{self.step}: {self.products} products",
            f"  {'field':16} {'accuracy':>8}  "
            + "  ".join(f"{o:>8}" for o in OUTCOMES),
        ]
        for name in FIELDS:
            counts = self.by_field.get(name)
            if not counts:
                continue
            total = sum(counts.values())
            row = "  ".join(f"{counts.get(o, 0):>8}" for o in OUTCOMES)
            lines.append(f"  {name:16} {counts['correct'] / total:>8.1%}  {row}")
        for key, problems in self.problems.items():
            lines.append(f"  not a valid Product: {key} {'; '.join(problems)}")
        return "\n".join(lines)

    def baseline(self) -> dict:
        return {
            "step": self.step,
            "correct": {k: sorted(v) for k, v in self.correct.items()},
        }

    def regressions(self, baseline: dict) -> list[str]:
        """Answers the baseline had right that this run scores and gets wrong.
        An answer the golden set no longer settles (disputed again) isn't one."""
        lost = []
        for name, keys in baseline.get("correct", {}).items():
            now = set(self.correct.get(name, []))
            scored = self.scored.get(name, set())
            lost += [f"{name} {k}" for k in keys if k in scored and k not in now]
        return lost

    def unscored(self, baseline: dict) -> list[str]:
        """Baseline answers the golden set no longer settles: review them."""
        return [
            f"{name} {k}"
            for name, keys in baseline.get("correct", {}).items()
            for k in keys
            if k not in self.scored.get(name, set())
        ]


# --- Steps' answers -------------------------------------------------------------


def _money(v: Optional[str]) -> Optional[float]:
    if v is None:
        return None
    m = re.search(r"\d[\d,]*(?:\.\d+)?", v)
    return float(m.group().replace(",", "")) if m else None


def extract_answers(record: VendorRecord) -> Answers:
    """What Extract alone answers: the fields the page states outright."""
    offer = record.offer
    return {
        "name": record.title,
        "brand": record.brand or None,
        "price": _money(offer.price) if offer else None,
        "original_price": _money(offer.regular_price) if offer else None,
    }


def product_answers(product: Optional[dict]) -> Optional[Answers]:
    """A schema 3 Product document in the golden set's field names; ``None``
    (no product) means the step rejected the page."""
    if product is None:
        return None
    specs = product.get("specifications") or {}
    dims = specs.get("dimensions") or {}
    price = product.get("price") or {}
    return {
        "in_scope": True,
        "name": product.get("name"),
        "brand": product.get("brand"),
        "collection": product.get("collection"),
        "furniture_type": product.get("furnitureType"),
        "rooms": product.get("rooms") or [],
        "price": price.get("amount"),
        "original_price": price.get("originalAmount"),
        "width_in": dims.get("width"),
        "depth_in": dims.get("depth"),
        "height_in": dims.get("height"),
        "weight_lb": specs.get("weight"),
        "colour_variants": [
            {"name": v.get("name"), "family": v.get("family")}
            for v in product.get("variants") or []
        ],
    }


def normalize_answers(record: VendorRecord, fetched_at: str) -> Answers:
    """Normalize's fields: what it read with certainty; empty where it can't."""
    from foundry.normalize import normalize

    result = normalize("costco", record, fetched_at)
    answers = dict(result.fields)
    if result.problems:
        answers["_problems"] = result.problems
    return answers


STEPS: dict[str, Callable[[VendorRecord, str], Optional[Answers]]] = {
    "extract": lambda record, fetched_at: extract_answers(record),
    "normalize": normalize_answers,
}


def evaluate(
    step: str,
    goldens: list[GoldenProduct],
    records: dict[str, VendorRecord],
    fetched: Optional[dict[str, str]] = None,
) -> Score:
    run = STEPS[step]
    score = Score(step)
    for golden in sorted(goldens, key=lambda g: g.url_key):
        when = (fetched or {}).get(golden.url_key, "1970-01-01T00:00:00+00:00")
        answers = run(records[golden.url_key], when)
        if answers and answers.get("_problems"):
            score.problems[golden.url_key] = answers.pop("_problems")
        score.add(golden, answers)
    return score


def baseline_path(folder: Path, step: str) -> Path:
    return folder / "scores" / f"{step}.json"


def save_baseline(score: Score, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(score.baseline(), indent=1) + "\n")
