"""Costco Extract against stored pages (tests/fixtures/costco, from bronze)."""

import pytest
from foundry.extract.costco import item_number_from_url


def test_single_item_page(costco_page):
    r = costco_page("single_cabinet")
    assert r.item_number == "100655537"
    assert r.title == 'Tablero 70" Accent Cabinet'
    assert r.brand is None  # Costco leaves it blank; the maker is kept
    assert r.manufacturer == "FOREMOST GROUPS INC"
    assert r.identifiers["sku"] == "1356728"
    assert [c.name for c in r.breadcrumbs] == [
        "Home",
        "Furniture",
        "Living Room Furniture",
        "Accent Cabinets & Chests",
    ]
    assert r.categories == ["Furniture|Living Room Furniture|Accent Cabinets & Chests"]
    assert r.offer.price == "399.97" and r.offer.regular_price is None
    assert r.offer.currency == "USD" and r.offer.availability == "OutOfStock"
    assert r.rating == "4.75" and r.rating_count == 126
    assert r.features[:2] == ["Poplar Solid Woods", "Birch Wood Veneers"]
    assert "English dovetail joints" in r.description_text
    assert "70”W X 19.5”D X 36”H" in r.description_text
    assert [(s.name, s.value) for s in r.specs] == [
        ("Maximum TV Screen Size", "80 Inch")
    ]
    assert len(r.variants) == 1 and r.variants[0].selected and not r.options
    assert r.warnings == []


def test_gallery_is_jpeg_in_priority_order(costco_page):
    r = costco_page("single_cabinet")
    names = [i.url.rsplit("/", 1)[-1] for i in r.images]
    assert names == [f"1356728-847__{n}.jpg" for n in (1, 2, 3, 4, 5, 6, 8)]
    assert [i.position for i in r.images] == list(range(7))
    assert all(i.url.startswith("https://gdx-assets.costco.com/") for i in r.images)
    assert all(i.width == 2400 and "?" not in i.url for i in r.images)
    assert {i.variant_sku for i in r.images} == {"1356728"}


def test_colour_variants_and_their_images(costco_page):
    r = costco_page("outdoor_colours")
    assert [(g.name, g.values) for g in r.options] == [
        ("Color", ["Gray", "Brown", "White", "Black"])
    ]
    selected = [v for v in r.variants if v.selected]
    assert [v.sku for v in selected] == ["1195417"]
    assert selected[0].offer.price == "629.99"
    # The gallery shows the selected colour; the others have a hero image each
    assert {i.swatch for i in r.images} == {"gray"}
    assert {i.variant_sku for i in r.images} == {"1195417"}
    brown = next(v for v in r.variants if v.sku == "1195421")
    assert [i.url.rsplit("/", 1)[-1] for i in brown.images] == [
        "q66hhcbkbw8ffgg9vrcpcvwt__100381923-847_brown_1.jpg"
    ]
    assert any("only the selected variant" in w for w in r.warnings)
    assert r.breadcrumbs[1].name == "Patio, Lawn & Garden"


def test_piece_set_variants(costco_page):
    r = costco_page("bedroom_piece_sets")
    assert [(g.name, g.values) for g in r.options] == [
        ("Number of Pieces Included", ["5 Piece Set", "6 Piece Set"])
    ]
    assert [v.title for v in r.variants] == [
        "Mellina 5-piece Queen Set in Graphite",
        "Mellina 6-piece Queen Set, Graphite (Gray)",
    ]
    assert r.images[0].url.endswith("100119627-847_fivepieceset_1.jpg")
    assert r.variants[1].images[0].url.endswith("100119627-847_sixpieceset_1.jpg")


def test_sale_price_and_stock(costco_page):
    r = costco_page("outdoor_sale_instock")
    assert r.offer.price == "2899.99"
    assert r.offer.regular_price == "3999.99"
    assert r.offer.sale_text == "$1100 OFF"  # flight escapes a leading $ as $$
    assert r.offer.sale_ends == "2026-12-21T07:59:00Z"
    assert r.offer.availability == "InStock"


def test_gallery_skips_videos(costco_page):
    r = costco_page("gallery_with_video")
    assert len(r.images) == 6
    assert all(i.url.endswith(".jpg") for i in r.images)


def test_non_furniture_is_extracted_with_its_breadcrumbs(costco_page):
    # Extract records everything; Normalize rejects it from the breadcrumbs
    r = costco_page("gaming_chair")
    assert [c.name for c in r.breadcrumbs] == [
        "Home",
        "Computers",
        "PC Gaming",
        "Gaming Chairs",
    ]
    assert r.offer.price == "199.99"


def test_missing_price_info_is_a_warning_not_a_failure(costco_page):
    r = costco_page("no_price")
    assert r.offer.price is None
    assert "no price" in r.warnings


def test_colour_never_comes_from_page_text(costco_page):
    """ING-003: legacy searched the page for "Color:" and took reviews' words.

    This page's description says "Color: Ivory" while the selected variant is
    the blue one, and its variants carry no option attributes at all.
    """
    r = costco_page("title_only_variants")
    # The vendor's own description sits in an HTML comment, kept apart
    assert "Color: Ivory" in r.hidden_description_text
    assert "Color: Ivory" not in r.description_text
    assert "description text is hidden in an HTML comment" in r.warnings
    assert r.options == []
    assert all(v.options == [] for v in r.variants)
    assert not any(s.name == "Color" for s in r.specs)
    assert r.variants[0].title == "Clarence Fabric Euro Lounger, Blue"
    assert "variants have no option attributes: only their titles differ" in r.warnings


@pytest.mark.parametrize(
    ("url", "item"),
    [
        ("https://www.costco.com/p/-/tablero-70-accent-cabinet/100655537", "100655537"),
        (
            "https://www.costco.com/tablero-accent-cabinet.product.100655537.html",
            "100655537",
        ),
        ("https://www.costco.com/furniture.html", None),
    ],
)
def test_item_number_from_url(url, item):
    assert item_number_from_url(url) == item
