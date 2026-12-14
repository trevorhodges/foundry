"""The bronze image reader: renditions, and when an image is final."""

import json

from foundry.images import BronzeImages, renditions

PAGE = "https://assets.weimgs.com/weimgs/ab/images/wcm/products/1/2/sofa-o.jpg"
LARGE = PAGE[: -len("-o.jpg")] + "-z.jpg"


def index(tmp_path, *attempts):
    path = tmp_path / "_catalog" / "westelm" / "images.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for url, outcome in attempts:
            ok = outcome == "ok"
            f.write(
                json.dumps(
                    {
                        "url": url,
                        "outcome": outcome,
                        "content_sha256": ("a" if url == LARGE else "b") * 64
                        if ok
                        else None,
                        "object_key": f"images/{url[-5]}.jpg" if ok else None,
                        "content_type": "image/jpeg",
                    }
                )
                + "\n"
            )
    return BronzeImages(tmp_path, "westelm")


def test_the_larger_rendition_comes_first_only_where_hosts_serve_one():
    assert renditions(PAGE) == [LARGE, PAGE]
    numbered = "https://assets.pbimgs.com/pbimgs/rk/images/dp/wcm/1/2/img16o.jpg"
    assert renditions(numbered) == [numbered[: -len("o.jpg")] + "z.jpg", numbered]
    other = "https://assets.weimgs.com/weimgs/rk/images/wcm/products/1/2/img5xl.jpg"
    assert renditions(other) == [other]
    costco = "https://bfasset.costco-static.com/x/y.jpg"
    assert renditions(costco) == [costco]


def test_nothing_until_the_larger_rendition_is_settled(tmp_path):
    images = index(tmp_path, (PAGE, "ok"))  # -z not tried yet
    assert images.get(PAGE) is None and not images.settled(PAGE)
    assert images.due(PAGE) == LARGE


def test_the_larger_rendition_wins(tmp_path):
    images = index(tmp_path, (PAGE, "ok"), (LARGE, "ok"))
    assert images.get(PAGE).url == LARGE and images.settled(PAGE)
    assert images.due(PAGE) is None


def test_the_pages_own_rendition_once_the_larger_is_gone(tmp_path):
    gone = index(tmp_path, (LARGE, "not_found"))
    assert gone.due(PAGE) == PAGE and not gone.settled(PAGE)
    images = index(tmp_path, (LARGE, "not_found"), (PAGE, "ok"))
    assert images.get(PAGE).url == PAGE and images.settled(PAGE)
    both_gone = index(tmp_path, (LARGE, "not_found"), (PAGE, "not_found"))
    assert both_gone.settled(PAGE) and both_gone.get(PAGE) is None
    assert both_gone.due(PAGE) is None


def test_a_failed_attempt_is_tried_again(tmp_path):
    images = index(tmp_path, (LARGE, "error"))
    assert images.due(PAGE) == LARGE and not images.settled(PAGE)
