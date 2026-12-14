"""Extract: one pure parser per vendor, ``parse(page_bytes, url) -> VendorRecord``."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from foundry.extract import costco, wsgc
from foundry.records import VendorRecord


@dataclass(frozen=True)
class Parser:
    vendor: str
    version: str
    parse: Callable[[bytes, str], VendorRecord]


PARSERS: dict[str, Parser] = {
    "costco": Parser("costco", costco.PARSER_VERSION, costco.parse),
    "westelm": Parser("westelm", wsgc.PARSER_VERSION, wsgc.parse),
    "potterybarn": Parser("potterybarn", wsgc.PARSER_VERSION, wsgc.parse),
}


def parser_for(vendor: str) -> Parser:
    try:
        return PARSERS[vendor]
    except KeyError:
        known = ", ".join(sorted(PARSERS))
        raise SystemExit(f"no Extract parser for {vendor!r} (have: {known})") from None
