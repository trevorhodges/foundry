"""West Elm and Pottery Barn pages (the Williams-Sonoma platform), from bronze."""

import pytest
from foundry.extract import wsgc

from tests.conftest import load_fixture


def parse(vendor, name):
    page, record = load_fixture(vendor, name)
    return wsgc.parse(page, record["url"])


def test_a_product_with_an_offers_list():
    r = parse("westelm", "product_offers")
    assert r.vendor == "westelm"
    assert r.item_number == "emma-chamberlain-marble-bistro-table-f834"
    assert r.title == 'Emma Chamberlain Marble Bistro Table (36")'
    assert [c.name for c in r.breadcrumbs] == ["Furniture", "Dining Tables"]
    assert r.categories == ["furniture|dining-tables"]
    assert (r.offer.price, r.offer.availability) == ("1099.00", "InStock")
    assert ("Overall", '36"diam. x 29.5"h') in [(s.name, s.value) for s in r.specs]
    assert "Solid marble top over engineered wood." in r.features
    assert r.brand is None  # the page doesn't say; marketplace items aren't West Elm's
    assert r.warnings == []


def test_a_product_group_keeps_its_variants_colours_and_images():
    r = parse("westelm", "product_group")
    assert len(r.variants) == 10
    first = r.variants[0]
    assert (first.sku, first.offer.price) == ("7885233", "449.00")
    assert [o.value for o in first.options] == ["white/alabaster"]
    assert len(first.images) == 2 and first.images[0].variant_sku == "7885233"
    assert r.options[0].name == "Color" and "gray/frost-gray" in r.options[0].values
    assert r.offer.price == "449.00"


def test_an_aggregate_offer_gives_the_low_price_and_no_price_rows():
    r = parse("westelm", "aggregate_offer")
    assert r.offer.price == "399.00"
    assert r.hidden_specs == []  # spec rows key Enrich's cache; prices mustn't
    assert len(r.variants) == 15


def test_link_text_stays_out_of_dimension_values():
    r = parse("westelm", "product_offers")
    assert ("Weight capacity", "200 lbs.") in [(s.name, s.value) for s in r.specs]


def test_only_the_first_dimensions_table_and_details_are_the_products():
    # Recommended products further down the page have their own tables
    r = parse("westelm", "guided_sofa")
    assert [s.name for s in r.specs][:4] == ["Twin", "Full", "Queen", "King"]
    assert r.features[0].startswith("Thickly padded")


def test_pottery_barn_details_come_from_its_own_section():
    r = parse("potterybarn", "build_your_own")
    assert r.vendor == "potterybarn"
    assert "Roll arm." in r.features
    assert ("Seat Height", '21"') in [(s.name, s.value) for s in r.specs]
    assert r.offer.price == "1999.00"


def test_a_page_without_product_data_is_an_error():
    with pytest.raises(wsgc.WsgcParseError):
        wsgc.parse(b"<html><body>Restricted Access</body></html>", "https://x")


@pytest.mark.parametrize(
    "vendor, kept",
    [
        ("potterybarn", "no two pieces are exactly alike. Imported."),
        ("westelm", "Only meant to be used outdoors. Imported."),
    ],
)
def test_prop65_warning_is_taken_out_of_text(vendor, kept):
    """The warning sat mid-paragraph in descriptions ("[California Prop. 65]
    WARNING: ..." on Pottery Barn, "Prop 65 warning: ..." on West Elm) and as a
    feature line of its own; it never describes the product."""
    r = parse(vendor, "prop65_inline")
    texts = [r.description_text or "", *r.features]
    assert not any(
        "P65Warnings" in t or "Prop 65" in t or "Prop. 65" in t for t in texts
    )
    assert kept in (r.description_text or "")


def test_prop65_warning_without_its_heading_or_address():
    from foundry.extract.text import without_prop65

    text = (
        "Comfortably seats 2. This product can expose you to brass and lead, which"
        " are known to the State of California to cause cancer and birth defects or"
        " other reproductive harm. For more information, go to Prop 65 warning ."
        " Imported."
    )
    assert without_prop65(text) == "Comfortably seats 2. Imported."
