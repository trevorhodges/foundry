import json

from foundry.extract import costco
from foundry.records import Extracted, SourceRef

from foundry import golden
from tests.conftest import FIXTURES, load_fixture
from tests.test_extract_run import _bronze

NAMES = [
    p.name[: -len(".html.gz")] for p in sorted((FIXTURES / "costco").glob("*.html.gz"))
]


def _extracts() -> list[Extracted]:
    out = []
    for name in NAMES:
        page, rec = load_fixture("costco", name)
        out.append(
            Extracted(
                vendor="costco",
                parser="costco",
                parser_version=costco.PARSER_VERSION,
                source=SourceRef(url_key=name, content_sha256=rec["content_sha256"]),
                record=costco.parse(page, rec["url"]),
            )
        )
    return out


def test_selection_is_repeatable_and_never_picks_a_page_twice():
    first = golden.select_costco(_extracts(), seed=7, n_common=3, n_random=2)
    again = golden.select_costco(_extracts(), seed=7, n_common=3, n_random=2)
    keys = [p.extracted.source.url_key for p in first]
    assert keys == [p.extracted.source.url_key for p in again]
    assert len(keys) == len(set(keys))
    groups = {p.extracted.source.url_key: (p.group, p.reason) for p in first}
    assert groups["outdoor_colours"][0] == "edge"
    assert groups["gaming_chair"] == ("include", "gaming chair (Computers)")


def test_pin_copies_the_chosen_snapshot_without_headers(tmp_path):
    bronze = _bronze(tmp_path)  # aaaa = single_cabinet, bbbb = gaming_chair
    _, rec = load_fixture("costco", "single_cabinet")
    selection = tmp_path / "golden" / "selection.json"
    selection.parent.mkdir()
    products = [{"url_key": "aaaa", "content_sha256": rec["content_sha256"]}]
    selection.write_text(json.dumps({"vendor": "costco", "products": products}))
    pages = tmp_path / "golden" / "pages"
    pages.mkdir()
    (pages / "zzzz.0123456789ab.html.gz").write_bytes(b"no longer selected")

    copied, missing = golden.pin(selection, bronze, pages)
    assert (copied, missing) == (1, [])
    stem = f"aaaa.{rec['content_sha256'][:12]}"
    assert sorted(p.name for p in pages.iterdir()) == [
        f"{stem}.html.gz",
        f"{stem}.json",
    ]
    assert "headers" not in json.loads((pages / f"{stem}.json").read_text())
