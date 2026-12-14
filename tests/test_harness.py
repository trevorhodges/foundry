"""The evaluation harness: outcomes, scope, baselines; and Extract's score on the
pinned golden pages, which must not lose an answer the baseline had right."""

import json

import pytest
from foundry.config import golden_root
from foundry.golden_answers import Answer, AnswerStore, GoldenProduct

from foundry import golden, harness


def _golden(key="k1", **values):
    return GoldenProduct(
        vendor="costco",
        url_key=key,
        content_sha256="x",
        url="u",
        title="T",
        group="common",
        reason="r",
        answers={k: Answer(value=v, status="agreed") for k, v in values.items()},
    )


def test_outcomes():
    assert harness.outcome("price", 10.0, 10.0) == "correct"
    assert harness.outcome("brand", None, None) == "correct"
    assert harness.outcome("price", 10.0, 12.0) == "wrong"
    assert harness.outcome("brand", "Sirio", None) == "missed"
    assert harness.outcome("brand", None, "Sirio") == "invented"
    assert harness.outcome("rooms", [], ["bedroom"]) == "invented"


def test_fields_a_step_leaves_out_are_not_scored():
    score = harness.Score("s")
    score.add(_golden(in_scope=True, name="A", price=5.0, brand=None), {"name": "A"})
    assert set(score.by_field) == {"name"}


def test_out_of_scope_products_score_scope_only_and_rejection_counts():
    score = harness.Score("s")
    out = _golden("out", in_scope=False, name="Knob", price=9.0)
    score.add(out, None)  # the step dropped it: right
    score.add(_golden("in", in_scope=True, name="Sofa"), None)  # dropped a sofa: wrong
    assert dict(score.by_field["in_scope"]) == {"correct": 1, "wrong": 1}
    assert "name" not in score.by_field
    assert [(m.url_key, m.outcome) for m in score.misses] == [("in", "wrong")]


def test_unscored_statuses_are_skipped():
    g = _golden(in_scope=True, name="A")
    g.answers["price"] = Answer(value=5.0, status="disputed")
    score = harness.Score("s")
    score.add(g, {"name": "A", "price": 7.0})
    assert "price" not in score.by_field


def test_regressions_name_lost_answers():
    score = harness.Score("s")
    score.add(_golden(in_scope=True, name="A", price=5.0), {"name": "A", "price": 6.0})
    base = {"correct": {"name": ["k1"], "price": ["k1"], "brand": ["k1"]}}
    assert score.regressions(base) == ["price k1"]
    assert score.unscored(base) == ["brand k1"]  # no golden brand: not a regression


def test_product_answers_read_a_schema_3_product():
    product = {
        "name": "Sofa",
        "brand": None,
        "price": {"amount": 999.0, "originalAmount": None},
        "furnitureType": "sofa",
        "rooms": ["living-room"],
        "specifications": {"dimensions": {"width": 84, "depth": 38, "height": 34}},
        "variants": [{"name": "Gray", "family": "gray", "hex": "#888"}],
    }
    got = harness.product_answers(product)
    assert got["in_scope"] and got["width_in"] == 84 and got["weight_lb"] is None
    assert got["colour_variants"] == [{"name": "Gray", "family": "gray"}]
    assert harness.product_answers(None) is None


@pytest.fixture(scope="module")
def costco_golden():
    folder = golden_root() / "costco"
    records = golden.pinned_records("costco", folder / "pages")
    return folder, records, AnswerStore(folder / "products").all()


@pytest.mark.parametrize("step", sorted(harness.STEPS))
def test_steps_keep_their_golden_scores(costco_golden, step):
    folder, records, goldens = costco_golden
    score = harness.evaluate(step, goldens, records)
    baseline = json.loads(harness.baseline_path(folder, step).read_text())
    assert score.regressions(baseline) == []
    assert score.problems == {}


def test_normalize_invents_nothing_on_the_golden_set(costco_golden):
    """The pipeline's rule: leave a field empty rather than guess."""
    _, records, goldens = costco_golden
    score = harness.evaluate("normalize", goldens, records)
    assert [m for m in score.misses if m.outcome == "invented"] == []
