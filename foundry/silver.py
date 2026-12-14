"""Silver, local mode: each step's output as JSON files.

Every output is keyed by its input's hash and the step's version (Rule 4), so a
re-run skips work already done, and a new version redoes everything without
touching older outputs::

    silver/extracted/<vendor>/<content_sha256>.<parser_version>.json
    silver/normalized/<vendor>/<content_sha256>.<parser_version>.<step_version>.json
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel

from foundry.records import Extracted, NormalizedRecord


def _write(path: Path, model: BaseModel) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(model.model_dump_json(indent=1, exclude_none=True))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


class SilverStore:
    def __init__(self, root: Path):
        self.root = root

    # --- Extract ---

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
        return _write(path, extracted)

    def iter_extracted(self, vendor: str, parser_version: str) -> Iterator[Extracted]:
        folder = self.root / "extracted" / vendor
        for path in sorted(folder.glob(f"*.{parser_version}.json")):
            yield Extracted.model_validate_json(path.read_text(encoding="utf-8"))

    # --- Normalize ---

    def _normalized_path(
        self, vendor: str, content_sha256: str, parser_version: str, step_version: str
    ) -> Path:
        name = f"{content_sha256}.{parser_version}.{step_version}.json"
        return self.root / "normalized" / vendor / name

    def has_normalized(
        self, vendor: str, content_sha256: str, parser_version: str, step_version: str
    ) -> bool:
        return self._normalized_path(
            vendor, content_sha256, parser_version, step_version
        ).exists()

    def put_normalized(self, record: NormalizedRecord) -> Path:
        path = self._normalized_path(
            record.vendor,
            record.source.content_sha256,
            record.parser_version,
            record.step_version,
        )
        return _write(path, record)

    def iter_normalized(
        self, vendor: str, parser_version: str, step_version: str
    ) -> Iterator[NormalizedRecord]:
        folder = self.root / "normalized" / vendor
        for path in sorted(folder.glob(f"*.{parser_version}.{step_version}.json")):
            yield NormalizedRecord.model_validate_json(path.read_text(encoding="utf-8"))
