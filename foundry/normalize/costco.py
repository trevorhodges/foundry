"""Costco Normalize: a vendor record as a schema 3 Product, or a rejection.

Scope, type and rooms come from ``CATEGORIES``, a reviewed map of Costco's
category names (the breadcrumb's deepest mapped name wins). Where a category
holds more than one kind of thing, the title picks among the types it allows;
a title that names none of them leaves the type, or for ``title_decides``
categories the scope, unknown. Categories the map doesn't know are out of
scope in non-furniture departments and unknown elsewhere.

Dimensions and weight come only from spec rows that name the measured piece;
free text (most Costco pages) is left to Enrich.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from foundry.normalize.common import (
    colour_variants,
    dimensions_from,
    has_cable_cutouts,
    pounds,
    spec,
    types_in,
)
from foundry.records import VendorRecord

VERSION = "costco-normalize-6"


@dataclass(frozen=True)
class Category:
    type: Optional[str]  # the usual type; None: the title must name one
    rooms: tuple[str, ...]
    also: tuple[str, ...] = ()  # other types the title may name
    title_decides: bool = False  # in scope only if the title names an allowed type
    # Words that mean a type in this category only ("console" among fireplaces)
    words: tuple[tuple[str, str], ...] = ()


def _c(type_, rooms, also=(), title_decides=False, words=None) -> Category:
    rooms = (rooms,) if isinstance(rooms, str) else tuple(rooms)
    return Category(
        type_, rooms, tuple(also), title_decides, tuple((words or {}).items())
    )


BEDROOM_SET = _c("bedroom-set", "bedroom", also=("bed", "dresser", "nightstand"))
DINING_SET = _c("dining-set", "dining", also=("dining-table", "dining-chair"))
DESKS = _c("desk", "home-office", also=("standing-desk", "office-set"))

# Costco category name -> what is in it. Reviewed against the golden set.
CATEGORIES: dict[str, Category] = {
    # Furniture > Bedroom Furniture
    "Bedroom Sets": BEDROOM_SET,
    "King Bedroom Sets": BEDROOM_SET,
    "California King Bedroom Sets": BEDROOM_SET,
    "Queen Bedroom Sets": BEDROOM_SET,
    "Full Bedroom Sets": BEDROOM_SET,
    "Murphy Beds & Wall Beds": _c("bed", "bedroom", also=("bedroom-set",)),
    "Beds & Bed Frames": _c("bed", "bedroom", also=("daybed", "bedroom-set")),
    "Dressers & Chest of Drawers": _c("dresser", "bedroom"),
    "Nightstands & Bedside Tables": _c("nightstand", "bedroom"),
    "Makeup Vanities & Tables": _c("vanity-table", "bedroom"),
    # Furniture > Kids' & Baby Furniture
    "Bunk & Loft Beds": _c("bunk-bed", ("kids-room", "bedroom"), also=("bedroom-set",)),
    "Kids Beds": _c("bed", ("kids-room", "bedroom"), also=("bunk-bed", "daybed")),
    "Kids' Bedroom Sets": _c("bedroom-set", "kids-room"),
    "Nursery & Baby Furniture": _c(None, "kids-room", also=("bedroom-set", "dresser")),
    # Furniture > Living Room Furniture
    "Sectional Sofas": _c("sectional", "living-room"),
    "Sofas & Couches": _c(
        "sofa", "living-room", also=("reclining-sofa", "sleeper-sofa")
    ),
    "Futons & Sleeper Sofas": _c("sleeper-sofa", "living-room", also=("sectional",)),
    "Loveseats": _c("loveseat", "living-room"),
    "Recliners": _c("recliner", "living-room"),
    "Accent & Living Room Chairs": _c(
        "accent-chair", "living-room", also=("recliner",)
    ),
    "Ottomans & Benches": _c("ottoman", "living-room", also=("bench",)),
    "Accent & Coffee Tables": _c(
        "coffee-table",
        "living-room",
        also=("side-table", "console-table", "occasional-table-set"),
    ),
    "Console & Entryway Tables": _c("console-table", ("living-room", "entryway")),
    "Accent Cabinets & Chests": _c(
        "cabinet", "living-room", also=("tv-stand", "sideboard", "bookcase")
    ),
    "TV Stands & Entertainment Centers": _c(
        "tv-stand", "living-room", also=("sideboard", "cabinet")
    ),
    "Living Room Sets": _c("living-room-set", "living-room"),
    "Fireplaces and Stoves": _c(
        None,
        "living-room",
        also=("tv-stand", "sideboard"),
        title_decides=True,
        words={"console": "tv-stand", "media": "tv-stand", "tv": "tv-stand"},
    ),
    # Furniture > Kitchen & Dining Room Furniture
    "Kitchen & Dining Room Sets": DINING_SET,
    "Kitchen & Dining Room Tables": _c("dining-table", "dining"),
    "Kitchen & Dining Chairs": _c("dining-chair", "dining"),
    "Bar Stools & Counter Stools": _c("bar-stool", "dining"),
    "Kitchen Islands & Carts": _c("kitchen-island", "dining"),
    "Bar & Wine Cabinets": _c(
        "cabinet", ("dining", "living-room"), also=("sideboard",)
    ),
    # Furniture > Office & Home Office Furniture
    "Desks & Workstations": DESKS,
    "Computer Desks": DESKS,
    "Executive Desks": DESKS,
    "Credenza Desks": DESKS,
    "Standing & Height Adjustable Desks": _c("standing-desk", "home-office"),
    "Office Furniture Sets": _c("office-set", "home-office"),
    "Office & Desk Chairs": _c("office-chair", "home-office", also=("gaming-chair",)),
    "Computer Chairs": _c("office-chair", "home-office", also=("gaming-chair",)),
    "Bookcases & Bookshelves": _c("bookcase", ("home-office", "living-room")),
    "Filing & Office Storage Cabinets": _c("file-cabinet", "home-office"),
    # Patio, Lawn & Garden > Patio & Outdoor Furniture
    "Outdoor Patio Conversation Sets": _c("patio-seating-set", "outdoor"),
    "Outdoor Patio Dining Sets": _c("patio-dining-set", "outdoor"),
    "Outdoor Patio Fire Pit Sets": _c(
        "fire-pit-table", "outdoor", also=("patio-seating-set",)
    ),
    "Outdoor Patio Chaise Lounges & Daybeds": _c("chaise-lounge", "outdoor"),
    "Adirondacks, Patio Chairs, & Garden Benches": _c(
        None,
        "outdoor",
        also=(
            "adirondack-chair",
            "outdoor-lounge-chair",
            "outdoor-dining-chair",
            "outdoor-bench",
        ),
        words={"bench": "outdoor-bench"},
    ),
    "Commercial Outdoor Patio Furniture": _c(
        None,
        "outdoor",
        also=(
            "adirondack-chair",
            "outdoor-lounge-chair",
            "outdoor-dining-chair",
            "outdoor-dining-table",
            "outdoor-bench",
            "bar-stool",
        ),
        words={"rocking chair": "outdoor-lounge-chair", "bench": "outdoor-bench"},
    ),
    "Deck Boxes & Outdoor Storage Boxes": _c("deck-box", "outdoor"),
    "Outdoor Bar Stools & Small Space Sets": _c(
        "bar-stool", "outdoor", also=("patio-seating-set",)
    ),
    "Fire Pits & Fire Pit Tables": _c(
        None, "outdoor", also=("fire-pit-table",), title_decides=True
    ),
    # Elsewhere
    "Gaming Chairs": _c("gaming-chair", ("game-room", "home-office")),
    "Air Hockey & Foosball Tables": _c("game-table", "game-room"),
    "Arcade Games & Dartboards": _c(
        None, "game-room", also=("game-table",), title_decides=True
    ),
    "Storage & Garage Cabinets": _c("cabinet", "garage"),
    "Bathroom Hardware": _c(
        None, "bathroom", also=("bathroom-cabinet", "bench"), title_decides=True
    ),
    "Bathroom Mirrors & Medicine Cabinets": _c(
        None, "bathroom", also=("bathroom-cabinet",), title_decides=True
    ),
    "Bathroom Accessories & Scales": _c(
        None, "bathroom", also=("bathroom-cabinet", "bench"), title_decides=True
    ),
}

# Departments that hold no furniture except in the categories mapped above
OUTSIDE = {
    "Appliances",
    "Baby",
    "Clothing, Luggage & Handbags",
    "Computers",
    "Electronics",
    "Floral & Gift Baskets",
    "Gift Cards & Tickets",
    "Grocery & Household Essentials",
    "Health & Personal Care",
    "Holiday & Seasonal",
    "Home & Kitchen",
    "Home Improvement",
    "Jewelry & Watches",
    "Sports & Fitness",
    "Toys",
}
# ...and parts of a furniture department that hold none
OUTSIDE_PATHS = {
    ("Furniture", "Kitchen & Dining Room Furniture", "Folding Tables & Chairs"),
    ("Patio, Lawn & Garden", "Lawn Care & Gardening Supplies"),
    ("Patio, Lawn & Garden", "Plants, Bulbs & Seeds"),
    ("Patio, Lawn & Garden", "Landscaping"),
    ("Patio, Lawn & Garden", "Outdoor Storage Sheds"),
    ("Patio, Lawn & Garden", "Playground & Playsets"),
    ("Patio, Lawn & Garden", "Outdoor Heating & Cooling"),
    (
        "Patio, Lawn & Garden",
        "Patio & Outdoor Furniture",
        "Outdoor Patio Umbrellas & Sun Shade Sails",
    ),
}

SET_TYPES = {
    "bedroom-set",
    "living-room-set",
    "dining-set",
    "patio-seating-set",
    "patio-dining-set",
    "occasional-table-set",
    "office-set",
}
# The piece a set's dimensions describe, as Costco names it in spec rows
PRIMARY_PIECE = {
    "bedroom-set": ("Bed",),
    "dining-set": ("Table", "Dining Table"),
    "patio-dining-set": ("Table", "Dining Table"),
    "office-set": ("Desk",),
    "living-room-set": ("Sofa",),
    "occasional-table-set": ("Coffee Table", "End Table", "Table"),
}
# A single item's spec-row piece names, by type
PIECE_NAMES = {
    "sofa": ("Sofa",),
    "reclining-sofa": ("Sofa",),
    "sleeper-sofa": ("Sofa", "Overall Sectional", "Sectional"),
    "sectional": ("Overall Sectional", "Sectional", "Sofa"),
    "loveseat": ("Loveseat",),
    "recliner": ("Chair", "Recliner"),
    "accent-chair": ("Chair",),
    "office-chair": ("Chair",),
    "gaming-chair": ("Chair",),
    "dining-chair": ("Chair",),
    "ottoman": ("Ottoman",),
    "bed": ("Bed",),
    "dresser": ("Dresser", "Chest"),
    "nightstand": ("Nightstand",),
    "coffee-table": ("Coffee Table", "Table"),
    "side-table": ("End Table", "Table"),
    "dining-table": ("Table", "Dining Table"),
    "desk": ("Desk",),
    "standing-desk": ("Desk",),
    "tv-stand": (
        "Media Console",
        "TV Stand",
        "Console",
        "Console/Entry Table",
        "Server",
    ),
    "sideboard": ("Console/Entry Table", "Server", "Sideboard", "Buffet", "Console"),
    "cabinet": ("Cabinet", "Console/Entry Table"),
    "chaise-lounge": ("Chaise",),
    "adirondack-chair": ("Chair",),
    "outdoor-dining-chair": ("Chair",),
    "outdoor-lounge-chair": ("Chair",),
    "outdoor-bench": ("Bench",),
    "kitchen-island": ("Island", "Kitchen Island", "Cart"),
}


@dataclass
class Decision:
    """What Normalize concluded about one page."""

    in_scope: Optional[bool]  # None: can't tell from the page's structure
    furniture_type: Optional[str] = None
    rooms: list[str] = field(default_factory=list)
    why: str = ""


def _path(record: VendorRecord) -> list[str]:
    return [c.name for c in record.breadcrumbs if c.name and c.name != "Home"]


def _selected_title(record: VendorRecord) -> str:
    chosen = next((v for v in record.variants if v.selected), None)
    return (chosen.title if chosen and chosen.title else None) or record.title


def _one_piece(record: VendorRecord) -> bool:
    """Whether the selected variant is a single piece ("Bed Only", "1 Piece(s)")."""
    chosen = next((v for v in record.variants if v.selected), None)
    for option in chosen.options if chosen else []:
        if re.search(r"pieces?", option.name, re.I):
            return bool(re.search(r"\bonly\b|^\s*1\s+piece", option.value, re.I))
    pieces = spec(record.specs, "Number of Pieces") or ""
    m = re.match(r"\s*(\d+)", pieces)
    return bool(m) and int(m.group(1)) == 1


def classify(record: VendorRecord) -> Decision:
    path = _path(record)
    category = None
    for name in reversed(path):
        if name in CATEGORIES:
            category = CATEGORIES[name]
            break
    if category is None:
        if path and path[0] in OUTSIDE:
            return Decision(False, why=f"department {path[0]}")
        if any(tuple(path[: len(p)]) == p for p in OUTSIDE_PATHS):
            return Decision(False, why=" > ".join(path[:3]))
        return Decision(None, why="category not mapped: " + " > ".join(path))

    allowed = ([category.type] if category.type else []) + list(category.also)
    named = _named(_selected_title(record), category, allowed) or _named(
        record.title, category, allowed
    )
    if category.title_decides and not named:
        return Decision(
            None, rooms=list(category.rooms), why="title names no allowed type"
        )

    ftype = named[0] if named else category.type
    set_type = next((t for t in allowed if t in SET_TYPES), None)
    if _one_piece(record):
        # A set category's single-piece variant is that piece
        single = [t for t in named if t not in SET_TYPES]
        if single:
            ftype = single[0]
    elif set_type and ftype not in SET_TYPES and _names_a_set(_selected_title(record)):
        ftype = set_type  # "2-piece End Table Set", "Bedroom Collection"
    if ftype in ("bed", "bunk-bed") and "bedroom-set" in allowed:
        if _bed_with_pieces(record.title):
            ftype = "bedroom-set"
    if ftype in ("tv-stand", "sideboard"):
        ftype = _console_type(record, ftype, named)
    return Decision(True, ftype, list(category.rooms), why=" > ".join(path))


def _console_type(record: VendorRecord, ftype: str, named: list[str]) -> str:
    """A media console (tv-stand) has cable cutouts or cord management, whatever
    it is called; a console a TV merely sits on is a sideboard (owner,
    2026-12-13). The title can still say it is a cabinet."""
    texts = [record.description_text, record.hidden_description_text, *record.features]
    if has_cable_cutouts(texts):
        return "tv-stand"
    other = [t for t in named if t not in ("tv-stand", "sideboard")]
    return other[0] if other else "sideboard"


def _named(title: str, category: Category, allowed: list[str]) -> list[str]:
    named = [t for t in types_in(title) if t in allowed]
    for word, type_id in category.words:
        if type_id not in named and re.search(r"\b" + word + r"\b", title, re.I):
            named.append(type_id)
    return named


def _names_a_set(title: str) -> bool:
    return bool(re.search(r"\b(\d+[- ]piece|set|collection)\b", title, re.I))


def _bed_with_pieces(title: str) -> bool:
    """A bed sold with other furniture ("Wall Bed with Two Storage Units")."""
    return bool(
        re.search(
            r"\b(?:with|and|&)\b.*\b(units?|shelv(?:es|ing)|storage|nightstands?|desk|"
            r"cabinets?|dresser|chest)\b",
            title,
            re.I,
        )
    )


def _piece_rows(
    record: VendorRecord, pieces: tuple[str, ...], kind: str
) -> list[tuple[str, str]]:
    """Spec rows about one of these pieces: ("Sofa Dimensions: W x L x H", value)."""
    out = []
    for s in record.specs:
        label = re.sub(r"\s*-\s*", " ", s.name).strip()
        for piece in pieces:
            # "(Closed)" is how a wall bed stands; an "(Open)" row is left out
            pattern = (
                re.escape(piece)
                + r"\b(?:\s+overall)?\s+"
                + kind
                + r"(?:\s*\(closed\))?\s*(?::|$)"
            )
            if re.match(pattern, label, re.I):
                out.append((s.name, s.value))
                break
    return out


def measurements(
    record: VendorRecord, ftype: Optional[str]
) -> tuple[dict, Optional[float]]:
    """(dimensions, weight) from spec rows that clearly describe the measured piece."""
    if ftype is None:
        return {}, None
    pieces = (
        PRIMARY_PIECE.get(ftype) if ftype in SET_TYPES else PIECE_NAMES.get(ftype, ())
    )
    rows = _piece_rows(record, pieces or (), "dimensions")
    generic = ftype not in SET_TYPES
    if not rows and generic:
        rows = [
            (s.name, s.value)
            for s in record.specs
            if re.match(r"(?:overall |assembled )?dimensions:", s.name, re.I)
        ]
    if not rows and generic:
        rows = _own_type_row(record, ftype, "dimensions")
    dims: dict = {}
    if len(rows) == 1:
        name, value = rows[0]
        labels = name.split(":", 1)[1] if ":" in name else ""
        found = dimensions_from(value, labels)
        if found:
            dims = {"width": found.width, "depth": found.depth, "height": found.height}
    if not dims and generic:
        parts = {
            k: spec(record.specs, f"Dimensions - {k.title()}")
            for k in ("width", "depth", "height")
        }
        values = {k: _one_inch(v) for k, v in parts.items()}
        if all(v is not None for v in values.values()):
            w, d = (
                max(values["width"], values["depth"]),
                min(values["width"], values["depth"]),
            )
            dims = {"width": w, "depth": d, "height": values["height"]}

    weights = _piece_rows(record, pieces or (), "weight")
    if not weights and generic:
        weights = [
            (s.name, s.value)
            for s in record.specs
            if s.name in ("Weight", "Product Weight")
        ]
    if not weights and generic:
        weights = _own_type_row(record, ftype, "weight")
    weight = pounds(weights[0][1]) if len(weights) == 1 else None
    return dims, weight


def _own_type_row(record: VendorRecord, ftype: str, kind: str) -> list[tuple[str, str]]:
    """The one "<piece> Dimensions: W x L x H" (or "<piece> - Weight") row whose
    piece the vocabulary reads as the product's own type ("Counter Stool" on a
    bar stool's page, "Console/Entry Table" on a console table's), for types
    PIECE_NAMES doesn't list. A row about another piece gives nothing."""
    from foundry.normalize.common import types_in

    pattern = r"^(.+?)\s*-?\s*(?:overall\s+)?" + kind + r"\s*(?::|$)"
    found = []
    for s in record.specs:
        m = re.match(pattern, s.name.strip(), re.I)
        if m and not re.search(r"capacity|limit|max", s.name, re.I):
            if ftype in types_in(m.group(1)):
                found.append((s.name, s.value))
    return found if len(found) == 1 else []


def _one_inch(value: Optional[str]) -> Optional[float]:
    from foundry.normalize.common import inches

    found = inches(value or "")
    return found[0] if len(found) == 1 else None


def colours(record: VendorRecord) -> Optional[list[dict]]:
    """Colour variants: the colour option's values; else, when variants differ
    only by title (", Brown" / ", Black"), those title endings; else the Color
    row, which then holds for every variant (they differ by size or pieces)."""
    for group in record.options:
        if re.search(r"colou?r", group.name, re.I):
            return colour_variants(group.values)
    titled = [v for v in record.variants if not v.options]
    if len(record.variants) > 1 and len(titled) == len(record.variants):
        endings = [re.split(r",\s*", v.title or "")[-1] for v in titled]
        if all(endings) and len(set(endings)) == len(endings):
            return colour_variants(endings)
        return None
    colour = spec(record.specs, "Color", "Colour", "Finish")
    return colour_variants([colour]) if colour else None
