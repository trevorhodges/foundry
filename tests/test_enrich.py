"""Enrich without a model: checking answers, merging them, and the step's run."""

import hashlib
import io
import json

import pytest
from foundry.enrich import Answer, ColourPart, ImageRole, MaterialPart, StyleRating

from foundry import enrich


def _jpeg(colour=(120, 90, 60), size=(1600, 1200)) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "WEBP")
    return out.getvalue()


def _product(**over):
    p = {
        "id": "costco-1",
        "vendorSku": "1",
        "stock": {"inStock": True},
        "name": "Walnut Sideboard",
        "description": "Finished in Dark Walnut over rubberwood.",
        "images": [
            {
                "url": "images/costco/costco-1/image_0.jpg",
                "sourceUrl": f"https://cdn/x{i}.jpg",
            }
            for i in range(3)
        ],
        "variants": [
            {"name": "Dark Walnut", "family": "brown"},
            {"name": "White", "family": "white"},
        ],
        "furnitureType": "sideboard",
        "rooms": ["living-room"],
        "price": {"amount": 500, "currency": "USD"},
        "url": "https://www.costco.com/p/-/x/1",
        "schemaVersion": 3,
        "source": {"vendorName": "costco"},
        "metadata": {"scrapedAt": "2026-12-13T00:00:00+00:00"},
    }
    p.update(over)
    return p


def _answer(**over):
    a = {
        "notes": "",
        "image_roles": [
            ImageRole(index=0, role="detail"),
            ImageRole(index=1, role="lifestyle"),
            ImageRole(index=2, role="product"),
        ],
        "styles": [
            StyleRating(id="Modern", confidence=0.4),
            StyleRating(id="Mid-Century", confidence=0.8),
            StyleRating(id="steampunk", confidence=0.9),
        ],
        "colour_parts": [
            ColourPart(
                part="Case", hex="#4a3426", coverage=0.9, finish_name="Dark Walnut"
            ),
            ColourPart(
                part="legs", hex="#111111", coverage=0.3, finish_name="ebony noir"
            ),
        ],
        "material_parts": [
            MaterialPart(part="case", material="MDF", species="walnut"),
            MaterialPart(
                part="legs", material="steel", species="oak", construction="solid"
            ),
            MaterialPart(part="drawer pulls", material="brass"),
        ],
        "pictured_variant": "dark walnut",
    }
    a.update(over)
    return Answer(**a)


def test_resolve_keeps_only_what_checks_out():
    p = _product()
    text = enrich.EnrichInput(p, []).text()
    fields, dropped = enrich.resolve(_answer(), p, 3, text)
    # Unknown styles dropped (never fuzzy-matched); names resolved; best first
    assert fields["styles"] == [
        {"id": "mid-century-modern", "confidence": 0.8},
        {"id": "modern", "confidence": 0.4},
    ]
    assert "unknown style 'steampunk'" in dropped
    # Coverages that add past 1 are scaled down; part names lowercased
    parts = fields["color"]["parts"]
    assert [x["part"] for x in parts] == ["case", "legs"]
    assert sum(x["coverage"] for x in parts) <= 1.0
    # Finish names only when the vendor's text uses them
    assert parts[0]["finishName"] == "Dark Walnut" and "finishName" not in parts[1]
    # A species needs a construction; species and construction are wood's only
    mats = {m["part"]: m for m in fields["materials"]}
    assert mats["case"] == {"part": "case", "material": "wood"}
    assert mats["legs"] == {"part": "legs", "material": "metal"}
    assert "drawer pulls" not in mats  # no colour part for it
    assert fields["pictured"] == "Dark Walnut"
    assert fields["roles"] == ["detail", "lifestyle", "product"]
    assert "furnitureType" not in fields  # Normalize knew it


def test_type_and_rooms_only_fill_gaps():
    p = _product(furnitureType=None, rooms=[])
    fields, _ = enrich.resolve(
        _answer(furniture_type="Sideboard", rooms=["Living Room", "moon"]), p, 3
    )
    assert fields["furnitureType"] == "sideboard"
    assert fields["rooms"] == ["living-room"]


def test_merge_leads_with_a_lifestyle_shot_and_names_files_by_format():
    p = _product()
    images = [
        enrich.ImageIn(data=b"", media_type="image/webp", sha256=f"s{i}")
        for i in range(3)
    ]
    fields, _ = enrich.resolve(_answer(), p, 3, enrich.EnrichInput(p, []).text())
    got, notes = enrich.merge(p, fields, images, "claude-opus-5-5")
    assert [i["role"] for i in got["images"]] == ["lifestyle", "detail", "product"]
    assert [i["sha256"] for i in got["images"]] == ["s1", "s0", "s2"]
    assert got["images"][0]["url"] == "images/costco/costco-1/image_0.webp"
    assert [v.get("pictured") for v in got["variants"]] == [True, False]
    assert got["color"]["source"] == "model" and not got["color"]["reviewed"]


def test_a_pictured_variant_must_match_the_measured_colour():
    p = _product()
    fields, _ = enrich.resolve(_answer(pictured_variant="White"), p, 3)
    images = [enrich.ImageIn(data=b"", media_type="image/jpeg") for _ in range(3)]
    got, notes = enrich.merge(p, fields, images, "m")
    assert not any(v.get("pictured") for v in got["variants"])
    assert notes and "pictured variant" in notes[0]


def test_images_are_downscaled_to_jpeg():
    from PIL import Image

    small = enrich.downscale(_jpeg(size=(2400, 1200)))
    with Image.open(io.BytesIO(small)) as im:
        assert im.format == "JPEG" and max(im.size) == enrich.MAX_SIDE


def test_the_input_key_follows_what_the_model_sees():
    p = _product()
    a = enrich.EnrichInput(p, [enrich.ImageIn(b"x", "image/jpeg", sha256="s")])
    b = enrich.EnrichInput(p, [enrich.ImageIn(b"x", "image/jpeg", sha256="t")])
    assert a.key("m") == a.key("m") != b.key("m")
    assert a.key("m") != a.key("other-model")


# -- the run over silver and bronze


class FakeEnricher(enrich.Enricher):
    provider = "fake"

    def __init__(self, fail_first=False):
        super().__init__("fake-model")
        self.calls = 0
        self.fail_first = fail_first

    def ask(self, inp):
        self.calls += 1
        if self.fail_first and self.calls == 1:
            raise RuntimeError("overloaded")
        assert all(i.data for i in inp.images)  # images were read from bronze
        n = len(inp.images)
        return (
            Answer(
                notes="",
                image_roles=[ImageRole(index=i, role="product") for i in range(n)],
                styles=[StyleRating(id="modern", confidence=0.7)],
                colour_parts=[ColourPart(part="whole", hex="#7A7A7A", coverage=1)],
                material_parts=[MaterialPart(part="whole", material="wood")],
            ),
            {"input_tokens": 100, "output_tokens": 10},
        )


@pytest.fixture
def stores(tmp_path):
    from foundry.extract import costco as costco_extract
    from foundry.run import normalize_vendor

    from foundry.silver import SilverStore
    from tests.test_normalize_run import _extract

    silver = SilverStore(tmp_path / "silver")
    _extract(silver, "single_cabinet", "aaaa", "s1")
    normalize_vendor(silver, "costco", costco_extract.PARSER_VERSION)
    product = next(
        silver.iter_normalized(
            "costco",
            costco_extract.PARSER_VERSION,
            __import__("foundry.normalize", fromlist=["x"]).step_version("costco"),
        )
    ).product
    # Bronze holds every image but the last (gone at the vendor)
    bronze = tmp_path / "bronze"
    lines = []
    for im in product["images"][:-1]:
        data = _jpeg()
        sha = hashlib.sha256(data).hexdigest()
        key = f"images/sha256/{sha[:2]}/{sha}.webp"
        (bronze / key).parent.mkdir(parents=True, exist_ok=True)
        (bronze / key).write_bytes(data)
        lines.append(
            json.dumps(
                {
                    "url": im["sourceUrl"],
                    "outcome": "ok",
                    "object_key": key,
                    "content_sha256": sha,
                    "content_type": "image/webp",
                    "bytes": len(data),
                }
            )
        )
    index = bronze / "_catalog" / "costco" / "images.jsonl"
    index.parent.mkdir(parents=True)
    index.write_text("\n".join(lines) + '\n{"half a line')
    return silver, bronze, tmp_path / "gold", product


def _run(silver, bronze, gold, enricher):
    from foundry.enrich_run import GoldStore, enrich_vendor
    from foundry.extract import costco as costco_extract
    from foundry.images import BronzeImages
    from foundry.normalize import step_version

    return enrich_vendor(
        silver,
        GoldStore(gold),
        BronzeImages(bronze, "costco"),
        "costco",
        costco_extract.PARSER_VERSION,
        step_version("costco"),
        enricher,
        progress=lambda m: None,
    )


def test_enrich_reads_bronze_images_caches_and_retries_failures(stores):
    from foundry.enrich_run import GoldStore

    silver, bronze, gold, product = stores
    flaky = FakeEnricher(fail_first=True)
    first = _run(silver, bronze, gold, flaky)
    assert (first.enriched, first.failed) == (0, 1)
    second = _run(silver, bronze, gold, flaky)  # the failure is tried again
    assert (second.enriched, second.cached, second.passed) == (1, 0, 1)
    again = FakeEnricher()
    third = _run(silver, bronze, gold, again)
    assert (third.cached, again.calls) == (1, 0)  # nothing changed: no model call

    rec = next(r for r in GoldStore(gold).iter("costco") if r.error is None)
    assert rec.missing_images == [product["images"][-1]["sourceUrl"]]
    assert len(rec.product["images"]) == len(product["images"]) - 1
    assert rec.gate == []  # passes the publish stage


def test_cost_from_usage():
    usage = {
        "model": "claude-opus-5-5",
        "input_tokens": 1_000_000,
        "output_tokens": 100_000,
        "cached_input_tokens": 1_000_000,
    }
    assert enrich.cost(usage) == pytest.approx(4.0 + 2.0 + 0.2)
    assert (
        enrich.cost({"model": "gpt-6.3-astra-2026-12-11", "output_tokens": 1_000_000})
        == 40.0
    )
    assert enrich.cost({"model": "mystery"}) is None


class FakeBatches:
    """messages.batches as the Batch API behaves: results only once ended."""

    def __init__(self, answer_for):
        self.answer_for, self.created, self.polls = answer_for, [], 0
        self.interrupt_first_poll = False

    def create(self, requests):
        from types import SimpleNamespace as NS

        self.created.append(requests)
        return NS(id=f"msgbatch_{len(self.created)}")

    def retrieve(self, batch_id):
        from types import SimpleNamespace as NS

        self.polls += 1
        if self.interrupt_first_poll and self.polls == 1:
            raise KeyboardInterrupt  # the run is stopped while the batch runs
        return NS(processing_status="ended")

    def results(self, batch_id):
        from types import SimpleNamespace as NS

        for req in self.created[int(batch_id.split("_")[1]) - 1]:
            text = self.answer_for(req["params"]).model_dump_json()
            message = NS(
                stop_reason="end_turn",
                model="fake-model",
                content=[NS(type="text", text=text)],
                usage=NS(
                    input_tokens=100,
                    output_tokens=10,
                    cache_read_input_tokens=0,
                    cache_creation_input_tokens=0,
                ),
            )
            yield NS(
                custom_id=req["custom_id"], result=NS(type="succeeded", message=message)
            )


class FakeBatchEnricher(FakeEnricher):
    def __init__(self):
        from types import SimpleNamespace as NS

        super().__init__()
        self.batches = FakeBatches(self._answer)
        self.client = NS(messages=NS(batches=self.batches))

    def _answer(self, params):
        images = [b for b in params["messages"][0]["content"] if b["type"] == "image"]
        return Answer(
            notes="",
            image_roles=[
                ImageRole(index=i, role="product") for i in range(len(images))
            ],
            styles=[StyleRating(id="modern", confidence=0.7)],
            colour_parts=[ColourPart(part="whole", hex="#7A7A7A", coverage=1)],
            material_parts=[MaterialPart(part="whole", material="wood")],
        )

    _content = staticmethod(enrich.ClaudeEnricher._content)
    batch_params = enrich.ClaudeEnricher.batch_params
    read_batch_message = staticmethod(enrich.ClaudeEnricher.read_batch_message)


def test_batches_resume_without_paying_twice(stores):
    from foundry.enrich_run import GoldStore, enrich_vendor
    from foundry.extract import costco as costco_extract
    from foundry.images import BronzeImages
    from foundry.normalize import step_version

    silver, bronze, gold, _ = stores
    fake = FakeBatchEnricher()
    fake.batches.interrupt_first_poll = True

    def run():
        return enrich_vendor(
            silver,
            GoldStore(gold),
            BronzeImages(bronze, "costco"),
            "costco",
            costco_extract.PARSER_VERSION,
            step_version("costco"),
            fake,
            progress=lambda m: None,
            batch=True,
        )

    with pytest.raises(KeyboardInterrupt):
        run()
    assert len(fake.batches.created) == 1
    again = run()  # collects the batch it submitted; submits nothing new
    assert len(fake.batches.created) == 1
    assert (again.cached, again.passed, fake.calls) == (1, 1, 0)
    rec = next(GoldStore(gold).iter("costco"))
    assert rec.usage["batch"] is True
    assert list((gold / "batches" / "costco").glob("*.done.json"))
    usage = {"model": "claude-opus-5-5", "input_tokens": 1_000_000, "batch": True}
    assert enrich.cost(usage) == pytest.approx(2.0)  # half of $4
