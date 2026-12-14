import gzip
import json
from pathlib import Path

import pytest

from tests.test_enrich import stores  # noqa: F401  (shared with test_publish)

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(vendor: str, name: str) -> tuple[bytes, dict]:
    """A stored page and its fetch record, as Furnace wrote them to bronze."""
    base = FIXTURES / vendor / name
    record = json.loads(base.with_suffix(".json").read_text())
    with gzip.open(base.with_suffix(".html.gz"), "rb") as f:
        return f.read(), record


@pytest.fixture
def costco_page():
    from foundry.extract import costco

    def parse(name: str):
        page, record = load_fixture("costco", name)
        return costco.parse(page, record["url"])

    return parse
