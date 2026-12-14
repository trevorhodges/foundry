"""West Elm and Pottery Barn: category map, measurements, colours and ids."""

from foundry.normalize import normalize, wsgc
from foundry.records import Crumb, Option, OptionGroup, Spec, Variant, VendorRecord


def record(path, title="Thing", **over):
    base = dict(
        vendor="westelm",
        url="https://www.westelm.com/products/x-h1/",
        item_number="x-h1",
        title=title,
        breadcrumbs=[Crumb(name=n) for n in path],
    )
    base.update(over)
    return VendorRecord(**base)


def test_the_last_breadcrumb_decides_type_and_rooms():
    d = wsgc.classify(record(["Furniture", "Sofas & Loveseats"], "Harmony Loveseat"))
    assert (d.in_scope, d.furniture_type, d.rooms) == (
        True,
        "loveseat",
        ["living-room"],
    )
    d = wsgc.classify(record(["Furniture", "Nightstands"], "Mid-Century Nightstand"))
    assert (d.furniture_type, d.rooms) == ("nightstand", ["bedroom"])


def test_the_same_leaf_in_another_department_can_mean_another_type():
    assert (
        wsgc.classify(record(["Bath", "Vanities"])).furniture_type == "bathroom-vanity"
    )
    kids = wsgc.classify(record(["Kids Furniture", "Vanities"]))
    assert (kids.furniture_type, kids.rooms) == ("vanity-table", ["kids-room"])


def test_departments_outside_furniture_are_rejected_and_unknown_ones_undecided():
    assert (
        wsgc.classify(record(["Pillows & Decor", "Throw Blankets"])).in_scope is False
    )
    assert wsgc.classify(record(["Outdoor", "Furniture Covers"])).in_scope is False
    assert wsgc.classify(record(["Something New", "Odd Things"])).in_scope is None


def test_mixed_listings_take_the_type_the_title_names():
    d = wsgc.classify(record(["Sale", "Clearance"], "Andes Sectional"))
    assert (d.in_scope, d.furniture_type) == (True, "sectional")
    assert (
        wsgc.classify(record(["Sale", "Clearance"], "Hazel Play Table")).in_scope
        is None
    )


def test_outdoor_types_are_outdoor_rooms():
    d = wsgc.classify(
        record(["Outdoor", "Outdoor Dining Tables"], "Porto Dining Table")
    )
    assert (d.furniture_type, d.rooms) == ("outdoor-dining-table", ["outdoor"])


def test_outdoor_titles_name_the_outdoor_kind_and_sets_stay_sets():
    def kind(path, title):
        return wsgc.classify(record(path, title)).furniture_type

    dining = ["Outdoor", "Outdoor Dining Chairs & Benches"]
    assert kind(dining, 'Collings Outdoor Dining Bench (71")') == "outdoor-bench"
    tables = ["Outdoor", "Outdoor Coffee Tables"]
    assert kind(tables, "Emmerson Outdoor Coffee Table") == "outdoor-side-table"
    sets = ["Outdoor", "Patio Dining Sets"]
    assert kind(sets, "Portside Dining Table & Porto Chairs Set") == "patio-dining-set"
    chairs = ["Outdoor", "Outdoor Chairs & Chaises"]
    assert kind(chairs, "Kostas Wicker Outdoor Single Chaise") == "chaise-lounge"
    assert kind(chairs, "Kostas Wicker Outdoor Lounge Chair") == "outdoor-lounge-chair"
    sofas = ["Outdoor", "Outdoor Sectional Sofas"]
    assert kind(sofas, "Kostas 3-Piece Chaise Sectional") == "outdoor-sofa"
    byo = ["Outdoor", "Build Your Own Sectionals"]
    assert kind(byo, "Huntington Outdoor Sectional Components") == "outdoor-sofa"


def test_measurements_from_the_overall_row():
    def dims(value):
        return wsgc.measurements(record([], specs=[Spec(name="Overall", value=value)]))[
            0
        ]

    assert dims('22.75"w x 21.25"d x 29"–31.4"h') == {
        "width": 22.75,
        "depth": 21.25,
        "height": 29.0,
    }
    assert dims('105" w x 46.5" d x 38" h') == {
        "width": 105.0,
        "depth": 46.5,
        "height": 38.0,
    }
    assert dims('24"diam. x 13"h') == {"width": 24.0, "depth": 24.0, "height": 13.0}
    sizes = record([], specs=[Spec(name="Queen", value='66"w x 3"d x 42"h')])
    assert wsgc.measurements(sizes)[0] == {}  # one size can't stand for the product
    weighed = record([], specs=[Spec(name="Product weight", value="46 lbs.")])
    assert wsgc.measurements(weighed)[1] == 46.0


def test_colour_slugs_become_names():
    assert wsgc.colour_label("white/alabaster") == "Alabaster"
    assert wsgc.colour_label("beige/oatmeal-b") == "Oatmeal"
    assert wsgc.colour_label("whites-ivories-new/ivory-color-iw") == "Ivory"
    assert wsgc.colour_label("gray/frost-gray") == "Frost Gray"


def test_a_capped_variant_list_gives_no_colours():
    def with_variants(n):
        values = ["white/white", "black/black"]
        return record(
            [],
            options=[OptionGroup(name="Color", values=values)],
            variants=[
                Variant(sku=str(i), options=[Option(name="Color", value=values[i % 2])])
                for i in range(n)
            ],
        )

    assert wsgc.colours(with_variants(2)) == [
        {"name": "White", "family": "white"},
        {"name": "Black", "family": "black"},
    ]
    assert wsgc.colours(with_variants(wsgc.LISTED_VARIANTS)) is None


def test_ids_hash_the_pages_product_id():
    r = record(
        ["Furniture", "Coffee Tables"],
        "Elwell Coffee Table",
        item_number="elwell-mix-match-nesting-coffee-tables-24-32-f1190",
    )
    from foundry.records import Offer

    r.offer = Offer(price="399.00", currency="USD", availability="InStock")
    r.images = []
    out = normalize("westelm", r, "2026-12-14T00:00:00Z")
    assert out.product["id"] == "westelm-" + wsgc.item_sku(r)
    assert len(wsgc.item_sku(r)) == 12
    assert out.product["vendorSku"] == wsgc.item_sku(r)
