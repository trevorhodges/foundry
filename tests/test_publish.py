import json

from foundry.enrich_run import GoldStore
from foundry.extract import costco as costco_extract
from foundry.images import BronzeImages
from foundry.normalize import step_version
from foundry.publish import current_records, object_id, publish_vendor

from tests.test_enrich import FakeEnricher, _run, stores  # noqa: F401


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


def test_publish_writes_testdata_layout_and_refuses_bad_bytes(stores, tmp_path):  # noqa: F811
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
