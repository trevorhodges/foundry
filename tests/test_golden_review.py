import json
import shutil
import threading
import urllib.request

from foundry.golden_answers import AnswerStore
from foundry.golden_review import apply, make_server

from tests.conftest import FIXTURES
from tests.test_golden_draft import Fake, _answer, _run


def test_accept_unknown_and_reset(tmp_path):
    other = _answer(furniture_type={"value": "tv-stand", "evidence": None})
    _, store = _run(tmp_path, Fake("m1", _answer()), Fake("m2", other))

    apply(
        store,
        {
            "url_key": "k1",
            "field": "furniture_type",
            "action": "accept",
            "value": "cabinet",
        },
    )
    a = store.get("k1").answers["furniture_type"]
    assert (a.status, a.value, a.verified_by) == ("verified", "cabinet", "review")

    apply(store, {"url_key": "k1", "field": "weight_lb", "action": "unknown"})
    assert store.get("k1").answers["weight_lb"].status == "unknown"

    apply(store, {"url_key": "k1", "field": "furniture_type", "action": "reset"})
    a = store.get("k1").answers["furniture_type"]
    assert a.status == "disputed" and all(p.source != "review" for p in a.proposals)


def test_review_server_lists_and_updates(tmp_path):
    golden = tmp_path / "golden"
    pages = golden / "pages"
    pages.mkdir(parents=True)
    shutil.copy(FIXTURES / "costco/single_cabinet.html.gz", pages / "k1.abc.html.gz")
    shutil.copy(FIXTURES / "costco/single_cabinet.json", pages / "k1.abc.json")
    _run(golden, Fake("m1", _answer()), Fake("m2", _answer()))  # writes golden/products

    server = make_server("costco", golden, port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{port}"
        assert b"Golden review" in urllib.request.urlopen(base + "/").read()
        items = json.loads(urllib.request.urlopen(base + "/api/products").read())
        assert [i["url_key"] for i in items] == ["k1"]
        detail = json.loads(urllib.request.urlopen(base + "/api/product/k1").read())
        assert "Tablero" in detail["text"] and detail["images"]
        body = json.dumps(
            {"url_key": "k1", "field": "brand", "action": "unknown"}
        ).encode()
        urllib.request.urlopen(
            urllib.request.Request(base + "/api/answer", data=body, method="POST")
        )
        assert (
            AnswerStore(golden / "products").get("k1").answers["brand"].status
            == "unknown"
        )
    finally:
        server.shutdown()
