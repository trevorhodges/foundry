"""Where Foundry reads bronze and writes its layers (local mode)."""

from __future__ import annotations

import os
from pathlib import Path

FOUNDRY_ROOT = Path(__file__).resolve().parent.parent


def load_env_file(path: Path = FOUNDRY_ROOT / ".env") -> None:
    """KEY=VALUE lines from foundry/.env (gitignored), without overriding the shell."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def bronze_root() -> Path:
    """Furnace's local bronze store, read only. FOUNDRY_BRONZE overrides."""
    return Path(
        os.environ.get("FOUNDRY_BRONZE", FOUNDRY_ROOT.parent / "furnace" / "bronze")
    )


def golden_root() -> Path:
    """The golden set: selections, pinned pages and verified values (committed)."""
    return Path(os.environ.get("FOUNDRY_GOLDEN", FOUNDRY_ROOT / "golden"))


def silver_root() -> Path:
    return Path(os.environ.get("FOUNDRY_SILVER", FOUNDRY_ROOT / "silver"))


def gold_root() -> Path:
    """Enrich's results and model answers (local, gitignored). FOUNDRY_GOLD overrides."""
    return Path(os.environ.get("FOUNDRY_GOLD", FOUNDRY_ROOT / "gold"))


def published_root() -> Path:
    """Publish-ready sets in testdata's layout (local, gitignored). FOUNDRY_PUBLISHED
    overrides."""
    return Path(os.environ.get("FOUNDRY_PUBLISHED", FOUNDRY_ROOT / "published"))


def testdata_root() -> Path:
    """The curated test products (read only): Enrich's hand-labelled answer key."""
    return Path(os.environ.get("FOUNDRY_TESTDATA", FOUNDRY_ROOT.parent / "testdata"))
