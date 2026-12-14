"""Where Foundry reads bronze and writes its layers (local mode)."""

from __future__ import annotations

import os
from pathlib import Path

FOUNDRY_ROOT = Path(__file__).resolve().parent.parent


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
