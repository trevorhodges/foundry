"""Normalize helpers and Costco rules, on small cases and fixture pages."""

from foundry.extract import costco as costco_extract
from foundry.normalize import costco, normalize
from foundry.normalize.common import (
    colour_variants,
    dimensions_from,
    inches,
    pounds,
    types_in,
)
from foundry.records import Crumb, OptionGroup, Spec, Variant, VendorRecord

from tests.conftest import load_fixture


def test_measurements():
    assert inches("27.5 in. x 31 in. x 35”") == [27.5, 31.0, 35.0]
    assert inches("100 cm") == [39.37]
    assert pounds("119 lb.") == 119.0 and pounds("43 lb / 50 lb") is None
    d = dimensions_from("40.9 in. x 91.3 in. x 42.1 in.", "W x L x H")
    assert (d.width, d.depth, d.height) == (91.3, 40.9, 42.1)  # the longer is width
    assert dimensions_from("40 in. x 91 in.", "W x L x H") is None


def test_types_in_titles():
    assert types_in("Ashlyn 3-in 1 TV Console") == ["tv-stand"]
    assert types_in("Woodston Power Reclining Sectional") == ["sectional"]
    assert types_in("Chest Freezer") == ["dresser"]  # why categories restrict types


def test_colour_variants_need_a_family_for_every_colour():
    assert colour_variants(
        ["Black with Bamboo Top", "Black with Steel Top", "Gray"]
    ) == [
        {"name": "Black", "family": "black"},
        {"name": "Gray", "family": "gray"},
    ]
    assert colour_variants(["Black", "Zorblax"]) is None


def _record(path, title="T", specs=(), options=(), variants=()):
    return VendorRecord(
        vendor="costco",
        url="https://www.costco.com/x.product.100.html",
        item_number="100",
        title=title,
        breadcrumbs=[Crumb(name=n) for n in ["Home", *path]],
        specs=[Spec(name=k, value=v) for k, v in specs],
        options=list(options),
        variants=list(variants),
    )


def test_scope_from_departments_and_categories():
    assert (
        costco.classify(_record(["Grocery & Household Essentials", "Snacks"])).in_scope
        is False
    )
    unknown = costco.classify(_record(["Furniture", "Something New"]))
    assert unknown.in_scope is None and "not mapped" in unknown.why
    knob = _record(
        ["Home Improvement", "Bathroom Remodel & Renovations", "Bathroom Hardware"],
        title="Satin Nickel Knob",
    )
    assert costco.classify(knob).in_scope is None  # the title names no allowed type
    cabinet = _record(
        ["Home Improvement", "Bathroom Hardware"], title="Carlow Medicine Cabinet"
    )
    d = costco.classify(cabinet)
    assert (d.in_scope, d.furniture_type, d.rooms) == (
        True,
        "bathroom-cabinet",
        ["bathroom"],
    )


def test_sets_and_single_pieces():
    beds = ["Furniture", "Bedroom Furniture", "Bedroom Sets", "King Bedroom Sets"]
    bed_only = Variant(
        sku="1",
        title="Parkside Queen Bed",
        selected=True,
        options=[{"name": "Number of Pieces Included", "value": "Bed Only"}],
    )
    assert (
        costco.classify(
            _record(beds, "Parkside Bedroom Collection", variants=[bed_only])
        ).furniture_type
        == "bed"
    )
    assert costco.classify(
        _record(beds, "Camden 5-Piece Bedroom Set")
    ).furniture_type == ("bedroom-set")
    wall = ["Furniture", "Bedroom Furniture", "Murphy Beds & Wall Beds"]
    assert costco.classify(_record(wall, "Orion Wall Bed")).furniture_type == "bed"
    assert costco.classify(
        _record(wall, "Orion Wall Bed with 2 Shelving Units")
    ).furniture_type == ("bedroom-set")


def test_measurements_come_from_the_measured_piece_only():
    beds = ["Furniture", "Bedroom Furniture", "Murphy Beds & Wall Beds"]
    rec = _record(
        beds,
        "Boutique Wall Bed with Storage Units",
        specs=[
            ("Bed Dimensions (Open): W x L x H", "64.6 in. x 101 in. x 89.1 in."),
            ("Bed Dimensions (Closed): W x L x H", "64.6 in. x 20.3 in. x 89.1 in."),
            ("Chair Weight Capacity", "300 lb"),
        ],
    )
    dims, weight = costco.measurements(rec, "bedroom-set")
    assert dims == {"width": 64.6, "depth": 20.3, "height": 89.1} and weight is None
    sofa = _record(
        [],
        specs=[
            ("Sofa Dimensions: W x L x H", "1 in. x 2 in. x 3 in."),
            ("Chair Weight Capacity", "250 lb"),
        ],
    )
    assert costco.measurements(sofa, "recliner") == ({}, None)


def test_colours_from_options_title_endings_and_the_color_row():
    opts = _record(
        [], options=[OptionGroup(name="Color", values=["Dark Gray", "Navy"])]
    )
    assert [c["family"] for c in costco.colours(opts)] == ["gray", "navy"]
    titled = _record(
        [],
        variants=[
            Variant(sku="1", title="Jordie Recliner, Brown", selected=True),
            Variant(sku="2", title="Jordie Recliner, Black"),
        ],
    )
    assert [c["name"] for c in costco.colours(titled)] == ["Brown", "Black"]
    sized = _record(
        [],
        specs=[("Color", "White")],
        variants=[
            Variant(
                sku="1", title="Queen", options=[{"name": "Bed Size", "value": "Queen"}]
            ),
            Variant(
                sku="2", title="King", options=[{"name": "Bed Size", "value": "King"}]
            ),
        ],
    )
    assert costco.colours(sized) == [{"name": "White", "family": "white"}]


def test_a_fixture_page_becomes_a_valid_product():
    page, rec = load_fixture("costco", "single_cabinet")
    record = costco_extract.parse(page, rec["url"])
    result = normalize("costco", record, rec["started_at"])
    assert result.in_scope and result.problems == []
    assert result.product["furnitureType"] == "cabinet"
    assert result.product["id"] == "costco-100655537"


def test_a_piece_row_named_for_the_products_type_measures_it():
    """The Fairway barstool's rows say "Counter Stool Dimensions: W x L x H" and
    "Counter Stool Weight"; bar stools had no piece names, so both were left out."""
    page, rec = load_fixture("costco", "barstool_piece_rows")
    record = costco_extract.parse(page, rec["url"])
    result = normalize("costco", record, rec["started_at"])
    assert result.product["furnitureType"] == "bar-stool"
    specs = result.product["specifications"]
    assert specs["dimensions"] == {"width": 20.5, "depth": 17.5, "height": 33.25}
    assert specs["weight"] == 20


def test_a_piece_row_for_another_type_still_gives_nothing():
    stool = _record(
        [],
        specs=[
            ("Counter Stool Dimensions: W x L x H", "17.5 in. x 20.5 in. x 33.25 in."),
            ("Counter Stool Weight", "20 lb"),
        ],
    )
    assert costco.measurements(stool, "dining-table") == ({}, None)
    chaise = _record(
        [], specs=[("Chaise Dimensions: W x L x H", "29.5 in. x 81.3 in. x 16.9 in.")]
    )
    dims, _ = costco.measurements(chaise, "chaise-lounge")
    assert dims == {"width": 81.3, "depth": 29.5, "height": 16.9}
