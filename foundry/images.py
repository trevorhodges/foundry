"""Read-only access to the images Furnace's image fetch stored in bronze.

Furnace records each attempt in ``<bronze>/_catalog/<vendor>/images.jsonl``
(ING-019); the latest ``ok`` record for an image URL names the stored object,
``images/sha256/<ab>/<sha256>.<ext>``. This reads that file without taking
Furnace's lock (it is append-only; a half-written last line is skipped) and
never writes anything under bronze.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit, urlunsplit


def canonical_url(url: str) -> str:
    """Furnace's key for a URL: scheme and host lowercased, no fragment."""
    parts = urlsplit(url.strip())
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, "")
    )


# Image hosts that serve a larger rendition beside the page's: West Elm and
# Pottery Barn pages list "...-o.jpg" or "imgNNo.jpg" (710 px); most also have
# "...-z.jpg" or "imgNNz.jpg" (1000 px).
_RENDITION_HOSTS = {"assets.weimgs.com", "assets.pbimgs.com"}
_SMALL = re.compile(r"(?:-|/img\d+)o\.jpg$")


def renditions(url: str) -> list[str]:
    """The URLs to use for a page's image, best first."""
    parts = urlsplit(url)
    if parts.netloc.lower() in _RENDITION_HOSTS and _SMALL.search(parts.path):
        return [url[: -len("o.jpg")] + "z.jpg", url]
    return [url]


@dataclass(frozen=True)
class StoredImage:
    url: str
    sha256: str
    object_key: str
    content_type: str
    bytes: int


class BronzeImages:
    def __init__(self, bronze: Path, vendor: str):
        self.bronze = Path(bronze)
        self.vendor = vendor
        self._by_url: Optional[dict[str, StoredImage]] = None
        self._outcome: dict[str, str] = {}  # latest attempt per URL

    def _load(self) -> dict[str, StoredImage]:
        if self._by_url is None:
            self._by_url = {}
            index = self.bronze / "_catalog" / self.vendor / "images.jsonl"
            if index.exists():
                with open(index) as f:
                    for line in f:
                        try:
                            r = json.loads(line)
                        except ValueError:
                            continue  # being written
                        key = canonical_url(r["url"])
                        self._outcome[key] = r.get("outcome") or ""
                        if r.get("outcome") == "ok" and r.get("object_key"):
                            self._by_url[key] = StoredImage(
                                url=r["url"],
                                sha256=r["content_sha256"],
                                object_key=r["object_key"],
                                content_type=(r.get("content_type") or "")
                                .split(";")[0]
                                .strip(),
                                bytes=r.get("bytes") or 0,
                            )
                        else:
                            self._by_url.pop(key, None)  # latest attempt failed
        return self._by_url

    def get(self, url: str) -> Optional[StoredImage]:
        """The best stored rendition of a page's image. None while a better
        rendition is still to be fetched, so what Enrich sees (and keys its
        answers on) doesn't change when it lands."""
        stored = self._load()
        for candidate in renditions(url):
            key = canonical_url(candidate)
            if key in stored:
                return stored[key]
            if self._outcome.get(key) != "not_found":
                return None
        return None

    def settled(self, url: str) -> bool:
        """Whether a page's image is final: a rendition stored, or all gone."""
        stored = self._load()
        for candidate in renditions(url):
            key = canonical_url(candidate)
            if key in stored:
                return True
            if self._outcome.get(key) != "not_found":
                return False
        return True

    def due(self, url: str) -> Optional[str]:
        """The rendition to fetch next for a page's image, if any: the best one
        not yet known to be gone."""
        stored = self._load()
        for candidate in renditions(url):
            key = canonical_url(candidate)
            if key in stored:
                return None
            if self._outcome.get(key) != "not_found":
                return candidate
        return None

    def read(self, image: StoredImage) -> bytes:
        return (self.bronze / image.object_key).read_bytes()

    def path(self, image: StoredImage) -> Path:
        return self.bronze / image.object_key
