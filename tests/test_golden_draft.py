"""Drafting golden answers: comparison, quote checks and human answers kept."""

import json

from foundry.extract import costco
from foundry.golden_answers import AnswerStore, same
from foundry.golden_draft import (
    PROMPT_VERSION,
    draft_model,
    draft_products,
    page_text,
    quote_found,
)

from tests.conftest import load_fixture


def _record():
    page, rec = load_fixture("costco", "single_cabinet")
    return costco.parse(page, rec["url"]), rec


def _answer(**overrides):
    """A complete, plausible answer for the Tablero cabinet."""
    base = {
        "notes": "",
        "in_scope": {"value": True, "evidence": None},
        "name": {
            "value": 'Tablero 70" Accent Cabinet',
            "evidence": 'Tablero 70" Accent Cabinet',
        },
        "brand": {"value": None, "evidence": None},
        "collection": {"value": "Tablero", "evidence": "Tablero"},
        "furniture_type": {"value": "cabinet", "evidence": None},
        "rooms": {"value": ["living-room"], "evidence": None},
        "price": {"value": 399.97, "evidence": "399.97"},
        "original_price": {"value": None, "evidence": None},
        "width_in": {"value": 70, "evidence": "70”W X 19.5”D X 36”H"},
        "depth_in": {"value": 19.5, "evidence": "70”W X 19.5”D X 36”H"},
        "height_in": {"value": 36, "evidence": "70”W X 19.5”D X 36”H"},
        "measured_piece": {"value": None, "evidence": None},
        "weight_lb": {"value": 216, "evidence": "216 Lbs"},
        "colour_variants": {"value": [], "evidence": None},
    }
    base["name"]["evidence"] = 'Tablero 70" Accent Cabinet'
    base.update(overrides)
    return draft_model().model_validate(base).model_dump(mode="json")


class Fake:
    def __init__(self, name, answer):
        self.name, self.answer, self.calls = name, answer, 0

    def draft(self, system, text, schema):
        self.calls += 1
        return self.answer, {"model": self.name}


def _run(tmp_path, *drafters):
    record, rec = _record()
    selection = {
        "vendor": "costco",
        "products": [
            {
                "url_key": "k1",
                "content_sha256": rec["content_sha256"],
                "group": "common",
                "reason": "r",
            }
        ],
    }
    store = AnswerStore(tmp_path / "products")
    draft_products(
        selection, {"k1": record}, list(drafters), store, tmp_path / "drafts", workers=1
    )
    return store.get("k1"), store


def test_two_models_agreeing_with_found_quotes_settle_as_agreed(tmp_path):
    product, _ = _run(tmp_path, Fake("m1", _answer()), Fake("m2", _answer()))
    assert product.answers["width_in"].status == "agreed"
    assert product.answers["width_in"].value == 70
    assert all(p.evidence_found for p in product.answers["width_in"].proposals)
    assert product.answers["brand"].status == "agreed"  # both null


def test_a_disagreement_is_disputed(tmp_path):
    other = _answer(furniture_type={"value": "tv-stand", "evidence": None})
    product, _ = _run(tmp_path, Fake("m1", _answer()), Fake("m2", other))
    assert product.answers["furniture_type"].status == "disputed"
    assert product.answers["name"].status == "agreed"


def test_an_invented_quote_disputes_even_when_models_agree(tmp_path):
    made_up = _answer(weight_lb={"value": 216, "evidence": "Weight: 216 pounds"})
    product, _ = _run(tmp_path, Fake("m1", made_up), Fake("m2", made_up))
    weight = product.answers["weight_lb"]
    assert weight.status == "disputed"
    assert [p.evidence_found for p in weight.proposals] == [False, False]


def test_one_model_gives_drafts_only(tmp_path):
    product, _ = _run(tmp_path, Fake("m1", _answer()))
    assert {a.status for a in product.answers.values()} == {"draft"}


def test_verified_answers_survive_a_redraft_and_drafts_are_cached(tmp_path):
    m1, m2 = Fake("m1", _answer()), Fake("m2", _answer())
    product, store = _run(tmp_path, m1, m2)
    product.answers["furniture_type"].value = "tv-stand"
    product.answers["furniture_type"].status = "verified"
    store.put(product)

    again, _ = _run(tmp_path, m1, m2)
    assert again.answers["furniture_type"].status == "verified"
    assert again.answers["furniture_type"].value == "tv-stand"
    assert (m1.calls, m2.calls) == (1, 1)  # second run read the cache
    cached = json.loads(
        next((tmp_path / "drafts").glob(f"k1.m1.{PROMPT_VERSION}.json")).read_text()
    )
    assert cached["answer"]["price"]["value"] == 399.97


def test_comparison_rules():
    assert same("width_in", 70, 70.4) and not same("width_in", 70, 71)
    assert same("name", 'Tablero 70" Cabinet', "tablero 70 cabinet")
    assert same("rooms", ["bedroom", "living-room"], ["living-room", "bedroom"])
    assert same(
        "colour_variants",
        [{"name": "Dark Gray", "family": "gray"}],
        [{"name": "dark gray", "family": "gray"}],
    )
    assert not same("colour_variants", [{"name": "Gray", "family": "gray"}], [])
    assert same("brand", None, None) and not same("brand", "Sirio", None)


def test_page_text_holds_what_the_models_must_quote():
    record, _ = _record()
    text = page_text(record)
    assert 'Title: Tablero 70" Accent Cabinet' in text
    assert quote_found("70”W X 19.5”D X 36”H", text)
    assert quote_found('70"W x 19.5"D', text)  # quote marks and case don't matter
    assert quote_found("not on the page", text) is False
    assert quote_found(None, text) is None


def test_settled_answers_make_a_valid_product(tmp_path):
    from foundry.golden_product import check, to_product

    record, rec = _record()
    product, _ = _run(tmp_path, Fake("m1", _answer()), Fake("m2", _answer()))
    doc = to_product(product, record, rec["started_at"])
    assert doc["id"] == "costco-100655537"
    assert doc["furnitureType"] == "cabinet" and doc["rooms"] == ["living-room"]
    assert doc["price"]["amount"] == 399.97
    assert doc["specifications"]["dimensions"] == {
        "width": 70.0,
        "depth": 19.5,
        "height": 36.0,
    }
    assert doc["images"][0]["sourceUrl"].endswith("1356728-847__1.jpg")
    result = check(product, record, rec["started_at"])
    assert result.unsettled == [] and result.problems == []


def test_check_reports_unsettled_and_invalid_answers(tmp_path):
    from foundry.golden_product import check

    record, rec = _record()
    other = _answer(furniture_type={"value": None, "evidence": None})
    product, _ = _run(tmp_path, Fake("m1", other), Fake("m2", other))
    result = check(product, record, rec["started_at"])
    assert "in scope but no furniture type" in result.problems
