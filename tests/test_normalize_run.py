"""The Normalize step over silver: what it writes, skips and reports."""

from foundry.extract import costco as costco_extract
from foundry.normalize import step_version
from foundry.records import Extracted, SourceRef
from foundry.run import current_products, image_urls, normalize_vendor

from foundry.silver import SilverStore
from tests.conftest import load_fixture

PARSER = costco_extract.PARSER_VERSION


def _extract(store, name, url_key, sha, started_at="2026-12-13T00:00:00+00:00"):
    page, rec = load_fixture("costco", name)
    store.put(
        Extracted(
            vendor="costco",
            parser="costco",
            parser_version=PARSER,
            source=SourceRef(
                url_key=url_key, content_sha256=sha, started_at=started_at
            ),
            record=costco_extract.parse(page, rec["url"]),
        )
    )


def test_normalize_writes_one_result_per_page_and_skips_on_rerun(tmp_path):
    store = SilverStore(tmp_path)
    _extract(store, "single_cabinet", "aaaa", "s1")
    _extract(store, "gaming_chair", "bbbb", "s2")
    store.put(
        Extracted(
            vendor="costco",
            parser="costco",
            parser_version=PARSER,
            source=SourceRef(url_key="cccc", content_sha256="s3"),
            error="ValueError: no productDetailsData",
        )
    )
    run = normalize_vendor(store, "costco", PARSER)
    assert (run.products, run.no_record, run.failed, run.invalid) == (2, 1, 0, 0)

    version = step_version("costco")
    results = {
        r.source.url_key: r for r in store.iter_normalized("costco", PARSER, version)
    }
    assert set(results) == {"aaaa", "bbbb"}
    cabinet = results["aaaa"]
    assert cabinet.in_scope and cabinet.product["furnitureType"] == "cabinet"
    assert cabinet.fields["price"] == 399.97 and cabinet.step_version == version
    assert cabinet.gate == []  # passes the validation gate's "normalized" stage

    again = normalize_vendor(store, "costco", PARSER)
    assert (again.products, again.skipped) == (0, 2)


def test_step_version_carries_the_vocabulary_version():
    from furnish_common.colors import vocabulary

    assert step_version("costco").endswith(f"-vocab{vocabulary().version}")


def test_current_products_take_the_latest_fetch_and_flag_shared_ids(tmp_path):
    store = SilverStore(tmp_path)
    _extract(store, "single_cabinet", "aaaa", "old", "2026-12-01T00:00:00+00:00")
    _extract(store, "single_cabinet", "aaaa", "new", "2026-12-10T00:00:00+00:00")
    _extract(store, "single_cabinet", "zzzz", "other")  # same item, another URL
    normalize_vendor(store, "costco", PARSER)
    latest, shared = current_products(store, "costco", PARSER, step_version("costco"))
    assert latest["aaaa"].source.content_sha256 == "new"
    assert shared == {"costco-100655537": ["aaaa", "zzzz"]}


def test_image_urls_lists_current_in_scope_pages_only(tmp_path):
    store = SilverStore(tmp_path)
    _extract(
        store, "single_cabinet", "aaaa", "old", started_at="2026-12-01T00:00:00+00:00"
    )
    _extract(store, "single_cabinet", "aaaa", "new")
    _extract(store, "gaming_chair", "bbbb", "s2")  # in scope too
    normalize_vendor(store, "costco", PARSER)
    urls = image_urls(store, "costco", PARSER, step_version("costco"))
    page, rec = load_fixture("costco", "single_cabinet")
    cabinet = costco_extract.parse(page, rec["url"])
    gallery = [i.url for i in cabinet.images]
    assert gallery and [u for u in urls if u in set(gallery)] == gallery  # in order
    assert len(urls) == len(set(urls))  # each once, though two snapshots list them
