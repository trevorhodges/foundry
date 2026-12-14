"""Silver, local mode: extracted vendor records as JSON files.

An extract is keyed by the page's content hash and the parser version (Rule 4),
so a re-run skips pages already extracted by the same parser, and a parser
change re-extracts everything without touching older outputs::

    silver/extracted/<vendor>/<content_sha256>.<parser_version>.json
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

from foundry.records import Extracted


class SilverStore:
    def __init__(self, root: Path):
        self.root = root

    def _path(self, vendor: str, content_sha256: str, parser_version: str) -> Path:
        return (
            self.root / "extracted" / vendor / f"{content_sha256}.{parser_version}.json"
        )

    def has(self, vendor: str, content_sha256: str, parser_version: str) -> bool:
        return self._path(vendor, content_sha256, parser_version).exists()

    def put(self, extracted: Extracted) -> Path:
        path = self._path(
            extracted.vendor, extracted.source.content_sha256, extracted.parser_version
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(extracted.model_dump_json(indent=1, exclude_none=True))
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return path

    def iter_extracted(self, vendor: str, parser_version: str) -> Iterator[Extracted]:
        folder = self.root / "extracted" / vendor
        for path in sorted(folder.glob(f"*.{parser_version}.json")):
            yield Extracted.model_validate_json(path.read_text(encoding="utf-8"))
