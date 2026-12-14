"""Read-only access to the images Furnace's image fetch stored in bronze.

Furnace records each attempt in ``<bronze>/_catalog/<vendor>/images.jsonl``
(ING-019); the latest ``ok`` record for an image URL names the stored object,
``images/sha256/<ab>/<sha256>.<ext>``. This reads that file without taking
Furnace's lock (it is append-only; a half-written last line is skipped) and
never writes anything under bronze.
"""

from __future__ import annotations

import json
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
        return self._load().get(canonical_url(url))

    def read(self, image: StoredImage) -> bytes:
        return (self.bronze / image.object_key).read_bytes()

    def path(self, image: StoredImage) -> Path:
        return self.bronze / image.object_key
