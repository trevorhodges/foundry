"""West Elm and Pottery Barn: category map, measurements and colours.

The breadcrumb's last name decides type and rooms (``CATEGORIES``); a
department outside furniture rejects the page (``OUTSIDE``); listings that mix
types (Sale, Contract, Office) take the type the title names. Drafted
2026-12-14 from every breadcrumb in bronze; not yet reviewed (ING-048).
"""

from __future__ import annotations

import hashlib
import re
from typing import Optional

from foundry.normalize.common import colour_variants, pounds, types_in
from foundry.normalize.costco import Category, Decision, _c
from foundry.records import VendorRecord

VERSION = "wsgc-normalize-3"

ANY = "*"  # the title names the type, any furniture type
LIVING, BED, DINING, OFFICE = "living-room", "bedroom", "dining", "home-office"
KIDS, OUT, BATH, ENTRY = "kids-room", "outdoor", "bathroom", "entryway"

CATEGORIES: dict[str, Category] = {
    # Living
    "Accent Chairs": _c("accent-chair", LIVING, also=("recliner", "ottoman")),
    "Chairs": _c("accent-chair", LIVING, also=("recliner", "ottoman", "dining-chair")),
    "Chair & Ottoman Sets": _c("accent-chair", LIVING),
    "Sofas & Loveseats": _c(
        "sofa", LIVING, also=("loveseat", "sleeper-sofa", "reclining-sofa")
    ),
    "Sofas": _c("sofa", LIVING, also=("loveseat", "sleeper-sofa", "reclining-sofa")),
    "Sectionals": _c("sectional", LIVING),
    "Sectional Sofas": _c("sectional", LIVING),
    "Build Your Own Sectionals": _c("sectional", LIVING),
    "Coffee Tables": _c("coffee-table", LIVING),
    "End & Side Tables": _c("side-table", LIVING),
    "Console & Sofa Tables": _c("console-table", LIVING, also=("sideboard",)),
    "Console Tables": _c("console-table", LIVING, also=("sideboard",)),
    "Ottomans & Stools": _c("ottoman", LIVING, also=("bench",)),
    "Ottomans": _c("ottoman", LIVING),
    "Ottomans, Stools & Poufs": _c("ottoman", LIVING),
    "Poufs & Floor Pillows": _c(None, LIVING, also=("ottoman",), title_decides=True),
    "Poufs": _c("ottoman", LIVING),
    "Stools": _c("ottoman", LIVING, also=("bar-stool",)),
    "TV Stands & Media Consoles": _c("tv-stand", LIVING, also=("sideboard",)),
    "Bookcases": _c("bookcase", LIVING),
    "Bookcases & Shelves": _c("bookcase", LIVING),
    "Shelving Sets": _c("bookcase", LIVING),
    "Cabinets": _c("cabinet", LIVING),
    "Storage Cabinets": _c("cabinet", LIVING),
    "Storage Cabinets & Shelves": _c("cabinet", LIVING, also=("bookcase",)),
    "Daybeds": _c("daybed", LIVING),
    "Game Tables": _c("game-table", "game-room"),
    # Dining
    "Dining Chairs": _c("dining-chair", DINING),
    "Upholstered Dining Chairs": _c("dining-chair", DINING),
    "Dining Tables": _c("dining-table", DINING, also=("bar-table",)),
    "Dining Benches & Banquettes": _c("bench", DINING),
    "Bar & Counter Stools": _c("bar-stool", DINING),
    "Bar & Kitchen Furniture": _c(None, DINING, also=(ANY,), title_decides=True),
    "Bar Carts & Bar Cabinets": _c("cabinet", DINING),
    "Buffet Tables & Sideboards": _c("sideboard", DINING),
    "Buffets, Sideboards & Cabinets": _c("sideboard", DINING, also=("cabinet",)),
    "Kitchen Islands": _c("kitchen-island", DINING),
    # Bedroom
    "Beds": _c("bed", BED, also=("daybed", "bunk-bed")),
    "Beds & Headboards": _c("bed", BED, also=("daybed", "bunk-bed")),
    "Headboards": _c("bed", BED),
    "Dressers": _c("dresser", BED),
    "Dressers & Armoires": _c("dresser", BED, also=("wardrobe",)),
    "Armoires & Wardrobes": _c("wardrobe", BED),
    "Nightstands": _c("nightstand", BED),
    "Bedroom Benches": _c("bench", BED),
    "Benches": _c("bench", ENTRY),
    "Box Springs & Bed Bases": _c(None, BED, title_decides=True),
    # Office
    "Desks": _c("desk", OFFICE, also=("standing-desk",)),
    "Desk Chairs": _c("office-chair", OFFICE),
    "Filing Cabinets": _c("file-cabinet", OFFICE),
    "File Cabinets": _c("file-cabinet", OFFICE),
    "Office Storage Cabinets": _c("cabinet", OFFICE, also=("file-cabinet", "bookcase")),
    "Conference Tables": _c("desk", OFFICE),
    "Home Office Furniture": _c(None, OFFICE, also=(ANY,), title_decides=True),
    "All Office": _c(None, OFFICE, also=(ANY,), title_decides=True),
    "Filing Cabinets & Storage": _c(None, OFFICE, also=(ANY,), title_decides=True),
    # Entryway
    "Entryway Furniture": _c(None, ENTRY, also=(ANY,), title_decides=True),
    "All Entryway Furniture": _c(None, ENTRY, also=(ANY,), title_decides=True),
    "Entryway Consoles": _c("console-table", ENTRY),
    "Shoe Benches & Racks": _c(None, ENTRY, also=("bench",), title_decides=True),
    # Kids
    "Bedroom Furniture Sets": _c("bedroom-set", KIDS),
    "Kids Beds": _c("bed", KIDS, also=("bunk-bed", "daybed")),
    "Kids Headboards": _c("bed", KIDS),
    "Bunk Beds & Lofts": _c("bunk-bed", KIDS),
    "Trundles": _c("bed", KIDS, also=("daybed",)),
    "Kids Bookcases": _c("bookcase", KIDS, also=("cabinet",)),
    "Kids Desks & Desk Chairs": _c("desk", KIDS, also=("office-chair",)),
    "Kids Dressers": _c("dresser", KIDS, also=("wardrobe",)),
    "Changing Tables": _c("dresser", KIDS),
    "Kids Nightstands": _c("nightstand", KIDS),
    "Nursery Chairs & Ottomans": _c("accent-chair", KIDS, also=("ottoman", "recliner")),
    "Kids Lounge Chairs & Beanbags": _c("accent-chair", KIDS),
    "Benches & Ottomans": _c("bench", KIDS, also=("ottoman",)),
    "Playroom Sofas": _c("sofa", KIDS),
    "Play Tables & Chairs": _c(None, KIDS, also=(ANY,), title_decides=True),
    "Toy Storage": _c("cabinet", KIDS, also=("bookcase", "bench")),
    "Vanities": _c("bathroom-vanity", BATH),
    # Bath
    "Bath Vanities": _c("bathroom-vanity", BATH),
    "Bath Cabinets": _c("bathroom-cabinet", BATH),
    "Bath Storage & Shelving": _c("bathroom-cabinet", BATH, also=("bookcase",)),
    # Outdoor
    "Outdoor Sofas": _c("outdoor-sofa", OUT),
    "Outdoor Sectionals": _c("outdoor-sofa", OUT),
    "Outdoor Sectional Sofas": _c("outdoor-sofa", OUT),
    "Outdoor Build Your Own Sectionals": _c("outdoor-sofa", OUT),
    "Outdoor Chairs & Chaise Lounges": _c(
        "outdoor-lounge-chair",
        OUT,
        also=("chaise-lounge", "adirondack-chair", "ottoman", "outdoor-sofa"),
    ),
    "Outdoor Chairs & Chaises": _c(
        "outdoor-lounge-chair",
        OUT,
        also=("chaise-lounge", "adirondack-chair", "ottoman", "outdoor-sofa"),
    ),
    "Outdoor Coffee Tables": _c("outdoor-side-table", OUT),
    "Outdoor Coffee & Console Tables": _c("outdoor-side-table", OUT),
    "Outdoor Side Tables": _c("outdoor-side-table", OUT),
    "Outdoor Dining Chairs & Benches": _c(
        "outdoor-dining-chair", OUT, also=("outdoor-bench",)
    ),
    "Outdoor Dining Tables": _c("outdoor-dining-table", OUT),
    "Outdoor Bar Stools & Tables": _c(
        "outdoor-dining-chair", OUT, also=("outdoor-dining-table",)
    ),
    "Outdoor Bars & Bar Stools": _c(
        "outdoor-dining-chair", OUT, also=("outdoor-dining-table", "cabinet")
    ),
    "Patio Dining Sets": _c("patio-dining-set", OUT),
    "Get The Look: Outdoor Dining Sets": _c("patio-dining-set", OUT),
    "Patio Lounge Sets": _c("patio-seating-set", OUT),
    "Get The Look: Outdoor Lounge Sets": _c("patio-seating-set", OUT),
    "Fire Pits & Tables": _c(None, OUT, also=("fire-pit-table",), title_decides=True),
    "Fire Pits & Patio Heaters": _c(
        None, OUT, also=("fire-pit-table",), title_decides=True
    ),
    "Outdoor Storage Solutions": _c("deck-box", OUT),
    # Mixed listings: the title names the type
    "Clearance": _c(None, LIVING, also=(ANY,), title_decides=True),
    "Open Box Outlet Deals": _c(None, LIVING, also=(ANY,), title_decides=True),
    "All Contract Grade Furniture": _c(None, LIVING, also=(ANY,), title_decides=True),
    "Bedroom": _c(None, BED, also=(ANY,), title_decides=True),
    "Case Goods": _c(None, BED, also=(ANY,), title_decides=True),
    "Dining": _c(None, DINING, also=(ANY,), title_decides=True),
    "Occasional Tables": _c(None, LIVING, also=(ANY,), title_decides=True),
    "Office & Workspace": _c(None, OFFICE, also=(ANY,), title_decides=True),
    "Seating": _c(None, LIVING, also=(ANY,), title_decides=True),
}

# Where the same leaf name means something else in another department
PATHS: dict[tuple[str, str], Category] = {
    ("Kids Furniture", "Vanities"): _c("vanity-table", KIDS),
    ("Outdoor", "Build Your Own Sectionals"): _c("outdoor-sofa", OUT),
}

# Departments that are never furniture (unless a mapped leaf says otherwise)
OUTSIDE = {
    "Bedding", "Gifts", "Holiday Decor & Accessories", "Kids Decor",
    "Kitchen & Dining", "Lighting", "Pillows & Decor", "Storage", "Tabletop & Bar",
    "Toys & Playroom", "Bath", "Outdoor", "Offices",
}  # fmt: skip

# In the Outdoor department a title's indoor type is its outdoor kind, as the
# vocabulary's aliases have it ("Outdoor Coffee Table" is an outdoor-side-table)
OUTDOOR_KIND = {
    "sofa": "outdoor-sofa", "sectional": "outdoor-sofa", "loveseat": "outdoor-sofa",
    "daybed": "outdoor-sofa", "accent-chair": "outdoor-lounge-chair",
    "recliner": "outdoor-lounge-chair", "dining-chair": "outdoor-dining-chair",
    "bar-stool": "outdoor-dining-chair", "dining-table": "outdoor-dining-table",
    "bar-table": "outdoor-dining-table", "coffee-table": "outdoor-side-table",
    "side-table": "outdoor-side-table", "bench": "outdoor-bench",
    "dining-set": "patio-dining-set", "living-room-set": "patio-seating-set",
}  # fmt: skip
SET_TYPES = {"patio-dining-set", "patio-seating-set", "bedroom-set", "dining-set"}


def item_sku(record: VendorRecord) -> str:
    """The page's ``productID`` (its slug) as an id-safe sku: 12 hex characters
    of its hash. Slugs are hyphenated and often longer than ids allow."""
    return hashlib.sha256((record.item_number or "").encode()).hexdigest()[:12]


def _path(record: VendorRecord) -> list[str]:
    return [c.name for c in record.breadcrumbs if c.name and c.name != "Home"]


def classify(record: VendorRecord) -> Decision:
    path = _path(record)
    if not path:
        return Decision(None, why="no breadcrumbs")
    category = PATHS.get((path[0], path[-1])) or CATEGORIES.get(path[-1])
    if category is None:
        if path[0] in OUTSIDE:
            return Decision(False, why=" > ".join(path))
        return Decision(None, why="category not mapped: " + " > ".join(path))
    allowed = ([category.type] if category.type else []) + [
        t for t in category.also if t != ANY
    ]
    named = types_in(record.title or "")
    if path[0] == "Outdoor" or category.rooms == (OUT,):
        named = list(dict.fromkeys(OUTDOOR_KIND.get(t, t) for t in named))
        # "Single Chaise", "Chaise with Wheels": a chaise lounge, unless it is
        # a sectional's or sofa's chaise end
        if re.search(r"\bchaises?\b", record.title or "", re.I) and not (
            {"outdoor-sofa", "patio-seating-set"} & set(named)
        ):
            named = ["chaise-lounge", *named]
    if category.type in SET_TYPES:
        named = []  # "Table & Chairs Set": the set, whatever pieces it names
    if ANY not in category.also:
        named = [t for t in named if t in allowed]
    if category.title_decides and not named:
        return Decision(
            None, rooms=list(category.rooms), why="title names no allowed type"
        )
    ftype = named[0] if named else category.type
    rooms = list(category.rooms)
    if (
        ftype
        and ftype.startswith(("outdoor-", "patio-"))
        or ftype
        in (
            "adirondack-chair",
            "chaise-lounge",
            "fire-pit-table",
            "deck-box",
            "porch-swing",
        )
    ):
        rooms = [OUT]
    return Decision(True, ftype, rooms, why=" > ".join(path))


_LABELLED = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:\"|”|″|in\.?)?\s*(?:[–-]\s*\d+(?:\.\d+)?\s*(?:\"|”|″)?\s*)?"
    r"(w|d|h|diam\.?|dia\.?)\b",
    re.I,
)


def measurements(record: VendorRecord) -> tuple[dict, Optional[float]]:
    """(dimensions, weight) from the "Overall" row: '22.75"w x 21.25"d x 29"h',
    '105" w x 46.5" d x 38" h' or '24"diam. x 13"h' (a range keeps its low end).
    Weight from "Product weight". Pages listing sizes without an Overall row
    (Twin, Full, ...) give no dimensions: one size can't stand for the product."""
    overall = next(
        (s.value for s in record.specs if s.name.casefold() == "overall"), None
    )
    dims: dict = {}
    if overall:
        found: dict[str, float] = {}
        for number, label in _LABELLED.findall(overall):
            key = label.lower().rstrip(".")[0]  # w, d, h or d(iam)
            key = "diam" if label.lower().startswith("dia") else key
            found.setdefault(key, float(number))
        if "diam" in found and "h" in found:
            dims = {
                "width": found["diam"],
                "depth": found["diam"],
                "height": found["h"],
            }
        elif all(k in found for k in "wdh"):
            w, d = max(found["w"], found["d"]), min(found["w"], found["d"])
            dims = {"width": w, "depth": d, "height": found["h"]}
    weight_row = next(
        (s.value for s in record.specs if s.name.casefold() == "product weight"), None
    )
    return dims, pounds(weight_row) if weight_row else None


_CODE = re.compile(r"(?:-color)?(?:-[a-z]{1,2})?$")


def colour_label(value: str) -> str:
    """'white/alabaster' -> 'Alabaster'; 'beige/oatmeal-b' -> 'Oatmeal';
    'whites-ivories-new/ivory-color-iw' -> 'Ivory'. The vendor's colour slug:
    a family, then the colour's name with a short code."""
    name = value.split("/", 1)[-1]
    name = _CODE.sub("", name)
    return " ".join(w.capitalize() for w in name.split("-") if w)


LISTED_VARIANTS = 10  # JSON-LD stops here: a page at the cap may sell more colours


def colours(record: VendorRecord) -> Optional[list[dict]]:
    """Colour variants from the variants' colours, only when the page lists all
    its variants (a partial list would say it comes in fewer colours)."""
    if len(record.variants) >= LISTED_VARIANTS:
        return None
    for group in record.options:
        if re.search(r"colou?r", group.name, re.I):
            labels = []
            for value in group.values:
                label = colour_label(value)
                if label and label not in labels:
                    labels.append(label)
            return colour_variants(labels) if len(labels) > 1 else None
    return None
