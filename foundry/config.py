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


def silver_root() -> Path:
    return Path(os.environ.get("FOUNDRY_SILVER", FOUNDRY_ROOT / "silver"))
