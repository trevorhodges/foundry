"""Normalize helpers shared by vendors: reading measurements, colours and types.

Each helper answers only when the source is unambiguous and returns ``None``
otherwise: Normalize leaves a field empty rather than guess (an empty field is
"missed", which Enrich can fill; a guess can be "invented").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable, Optional

from foundry.records import Spec
from furnish_common.colors import vocabulary
from furnish_common.colors.variants import family_for_name

NUMBER = r"(\d+(?:\.\d+)?)"
_INCH = re.compile(NUMBER + r"\s*(?:in\b|in\.|inch(?:es)?|\"|”|″)", re.I)
_CM = re.compile(NUMBER + r"\s*cm\b", re.I)
_LB = re.compile(NUMBER + r"\s*(?:lb|lbs|pounds?)\b", re.I)


def inches(text: str) -> list[float]:
    """Every measurement in a value, in inches ("27.5 in. x 31 in. x 35 in.")."""
    found = [float(m) for m in _INCH.findall(text)]
    if not found:
        found = [round(float(m) / 2.54, 2) for m in _CM.findall(text)]
    return found


def pounds(text: str) -> Optional[float]:
    found = _LB.findall(text)
    return float(found[0]) if len(found) == 1 else None


@dataclass
class Dimensions:
    width: float
    depth: float
    height: float


def dimensions_from(text: str, labels: str) -> Optional[Dimensions]:
    """Three measurements as ``W x D x H``-style labels give them. The vendor's
    width and length labels can't be trusted (Costco's "W x L x H" rows often
    give depth first), so the longer horizontal measurement is the width."""
    values = inches(text)
    if len(values) != 3:
        return None
    order = [p.strip().upper() for p in re.split(r"\s*x\s*", labels, flags=re.I)]
    if len(order) != 3 or "H" not in order:
        return None
    height = values[order.index("H")]
    flat = [v for i, v in enumerate(values) if i != order.index("H")]
    return Dimensions(width=max(flat), depth=min(flat), height=height)


# --- Furniture types from titles ---------------------------------------------------


@lru_cache(maxsize=1)
def _type_phrases() -> list[tuple[str, str]]:
    """(phrase, type id) for every type name and alias, longest first."""
    vocab = vocabulary()
    out = []
    for entry in vocab.entries("furnitureTypes"):
        for phrase in (entry.name, *entry.aliases):
            out.append((phrase.casefold(), entry.id))
            if not phrase.endswith("s"):
                out.append((phrase.casefold() + "s", entry.id))
    return sorted(out, key=lambda p: -len(p[0]))


def types_in(text: str) -> list[str]:
    """Furniture types a text names, as whole phrases, longest phrase first."""
    low = text.casefold()
    found: list[str] = []
    for phrase, type_id in _type_phrases():
        if re.search(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])", low):
            if type_id not in found:
                found.append(type_id)
            low = re.sub(re.escape(phrase), " ", low)
    return found


# --- Media consoles ------------------------------------------------------------

_CUTOUTS = re.compile(
    r"\b(?:cord|cable|wire|wiring)s?\s+management\b"
    r"|\bpass[- ]?through\s+(?:holes?|cutouts?)"
    r"|\b(?:cord|cable|wire|wiring)s?\s+(?:holes?|cutouts?|ports?)\b"
    r"|\bholes?\s+for\s+(?:wiring|wires|cords|cables)\b",
    re.I,
)


def has_cable_cutouts(texts: Iterable[str]) -> bool:
    """Whether the page says the piece has cable cutouts or cord management: what
    makes a console a media console. Decorative cutouts don't count."""
    return any(_CUTOUTS.search(t or "") for t in texts)


# --- Colours ----------------------------------------------------------------------


def colour_name(option_value: str) -> str:
    """The colour part of an option that names more ("Black with Bamboo Top")."""
    return re.split(r"\s+with\s+", option_value.strip(), maxsplit=1, flags=re.I)[0]


def colour_variants(names: Iterable[str]) -> Optional[list[dict]]:
    """Variants for colour names, each with its family; ``None`` if any colour has
    no family (a partial list would say the product comes in fewer colours)."""
    out: list[dict] = []
    seen: set[str] = set()
    for raw in names:
        name = colour_name(raw)
        if not name or name.casefold() in seen:
            continue
        family = family_for_name(name)
        if family is None:
            return None
        seen.add(name.casefold())
        out.append({"name": name, "family": family})
    return out


def spec(specs: list[Spec], *names: str) -> Optional[str]:
    wanted = {n.casefold() for n in names}
    return next((s.value for s in specs if s.name.casefold() in wanted), None)
