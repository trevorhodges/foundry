import json

from foundry.enrich_run import GoldStore
from foundry.extract import costco as costco_extract
from foundry.images import BronzeImages
from foundry.normalize import step_version
from foundry.publish import current_records, object_id, publish_vendor

from tests.test_enrich import FakeEnricher, _run


def _publish(silver, bronze, gold, out, enricher):
    images = BronzeImages(bronze, "costco")
    records = current_records(
        silver,
        GoldStore(gold),
        images,
        "costco",
        costco_extract.PARSER_VERSION,
        step_version("costco"),
        enricher,
    )
    return publish_vendor(records, images, out)


def test_publish_writes_testdata_layout_and_refuses_bad_bytes(stores, tmp_path):
    silver, bronze, gold, product = stores
    out = tmp_path / "published" / "costco"
    fake = FakeEnricher()

    nothing = _publish(silver, bronze, gold, out, fake)
    assert nothing.published == 0
    assert nothing.refused[0].reasons == ["not enriched"]

    _run(silver, bronze, gold, fake)
    run = _publish(silver, bronze, gold, out, fake)
    assert (run.published, run.refused) == (1, [])
    pid = product["id"]
    doc = json.loads((out / "products" / f"{pid}.json").read_text())
    assert doc["_id"] == object_id(pid) and len(doc["_id"]) == 24
    assert json.loads((out / "embeddings" / f"{pid}.json").read_text()) == []
    first = doc["images"][0]
    stored = BronzeImages(bronze, "costco").get(first["sourceUrl"])
    assert (out / first["url"]).read_bytes() == BronzeImages(bronze, "costco").read(
        stored
    )

    # A bronze file whose bytes no longer match its hash is never published,
    # and the previous set is replaced, not merged into.
    path = BronzeImages(bronze, "costco").path(stored)
    path.write_bytes(path.read_bytes() + b"x")
    bad = _publish(silver, bronze, gold, out, fake)
    assert bad.published == 0
    assert "image 0 bytes don't match its sha256" in bad.refused[0].reasons
    assert not list((out / "products").glob("*.json"))


def test_photos_the_model_never_saw_are_trimmed():
    from foundry.enrich import MAX_IMAGES
    from foundry.publish import trim_unseen

    images = [{"role": "product"}] * MAX_IMAGES + [{"role": None}] * 3
    assert len(trim_unseen({"images": images})["images"]) == MAX_IMAGES
    short = {"images": [{"role": "product"}]}
    assert trim_unseen(short) is short


def test_photo_groups_follow_shared_photos_transitively():
    from foundry.publish import photo_groups

    def p(pid, *shas):
        return {"id": pid, "images": [{"sha256": s} for s in shas]}

    groups = photo_groups(
        [p("a", "1", "2"), p("b", "2"), p("c", "3", "1"), p("d", "4")]
    )
    assert sorted(sorted(x["id"] for x in g) for g in groups) == [
        ["a", "b", "c"],
        ["d"],
    ]


def test_published_facts_come_from_todays_normalize_not_the_gold_record(
    stores,
    tmp_path,
):
    silver, bronze, gold, product = stores
    fake = FakeEnricher()
    _run(silver, bronze, gold, fake)
    store = GoldStore(gold)
    rec = next(store.iter("costco"))
    stale = dict(rec.product, price={"amount": 1.0, "currency": "USD"})
    store.put(rec.model_copy(update={"product": stale}))  # as if enriched long ago

    out = tmp_path / "published" / "costco"
    assert _publish(silver, bronze, gold, out, fake).published == 1
    doc = json.loads((out / "products" / f"{product['id']}.json").read_text())
    assert doc["price"] == product["price"]
