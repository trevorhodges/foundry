"""The Extract step over a bronze layout: what it reads, skips and writes."""

import json
import shutil

from foundry.extract import parser_for
from foundry.run import extract_vendor

from foundry.silver import SilverStore
from tests.conftest import FIXTURES


def _bronze(tmp_path):
    """A small bronze store, laid out as Furnace writes it."""
    root = tmp_path / "bronze"
    src = FIXTURES / "costco"
    for name, key in [("single_cabinet", "aaaa"), ("gaming_chair", "bbbb")]:
        folder = root / "pages" / "costco" / key
        folder.mkdir(parents=True)
        shutil.copy(
            src / f"{name}.html.gz", folder / "20261213T000000000Z.chrome.html.gz"
        )
        shutil.copy(src / f"{name}.json", folder / "20261213T000000000Z.chrome.json")
    # A page still being written: its record isn't there yet
    busy = root / "pages" / "costco" / "cccc"
    busy.mkdir()
    shutil.copy(src / "no_price.html.gz", busy / "20261213T000000000Z.chrome.html.gz")
    # A half-written record
    shutil.copy(src / "no_price.html.gz", busy / "20261213T010000000Z.chrome.html.gz")
    (busy / "20261213T010000000Z.chrome.json").write_text('{"outcome": "ok", "con')
    # A blocked fetch: a record and no page
    blocked = root / "pages" / "costco" / "dddd"
    blocked.mkdir()
    (blocked / "20261213T000000000Z.chrome.json").write_text(
        json.dumps({"outcome": "blocked", "url": "https://www.costco.com/p/-/x/1"})
    )
    return root


def test_extract_writes_one_record_per_page_and_skips_on_rerun(tmp_path):
    bronze = _bronze(tmp_path)
    before = sorted(p.stat().st_mtime_ns for p in bronze.rglob("*") if p.is_file())
    store = SilverStore(tmp_path / "silver")
    parser = parser_for("costco")

    run = extract_vendor(bronze, store, parser)
    assert (run.extracted, run.failed, run.skipped) == (2, 0, 0)
    assert run.scan.incomplete == 2 and run.scan.no_page == 1
    out = list(store.iter_extracted("costco", parser.version))
    assert {e.source.url_key for e in out} == {"aaaa", "bbbb"}
    assert all(e.record and e.parser_version == parser.version for e in out)

    again = extract_vendor(bronze, store, parser)
    assert (again.extracted, again.skipped) == (0, 2)
    # Bronze is read only
    after = sorted(p.stat().st_mtime_ns for p in bronze.rglob("*") if p.is_file())
    assert before == after


def test_a_page_that_fails_to_parse_is_recorded_not_raised(tmp_path):
    bronze = _bronze(tmp_path)
    page = next((bronze / "pages" / "costco" / "aaaa").glob("*.html.gz"))
    import gzip

    page.write_bytes(gzip.compress(b"<html>a challenge page</html>"))
    store = SilverStore(tmp_path / "silver")
    run = extract_vendor(bronze, store, parser_for("costco"), url_keys={"aaaa"})
    assert run.failed == 1
    (out,) = store.iter_extracted("costco", parser_for("costco").version)
    assert out.record is None and "productDetailsData" in out.error
