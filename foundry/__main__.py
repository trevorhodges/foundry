"""Foundry's CLI: python -m foundry <step> --vendor <vendor>."""

from __future__ import annotations

import argparse
import sys

from foundry import config
from foundry.extract import parser_for
from foundry.report import coverage
from foundry.run import extract_vendor
from foundry.silver import SilverStore


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="foundry")
    sub = ap.add_subparsers(dest="command", required=True)

    ex = sub.add_parser("extract", help="bronze pages -> silver vendor records")
    ex.add_argument("--vendor", required=True)
    ex.add_argument("--url-key", action="append", help="only these pages (repeatable)")
    ex.add_argument(
        "--force", action="store_true", help="re-extract pages already done"
    )
    ex.add_argument("--limit", type=int)

    rp = sub.add_parser("report", help="field coverage and warnings over silver")
    rp.add_argument("--vendor", required=True)

    args = ap.parse_args(argv)
    parser = parser_for(args.vendor)
    store = SilverStore(config.silver_root())

    if args.command == "extract":
        bronze = config.bronze_root()
        run = extract_vendor(
            bronze,
            store,
            parser,
            url_keys=set(args.url_key) if args.url_key else None,
            force=args.force,
            limit=args.limit,
            progress=lambda m: print(m, file=sys.stderr),
        )
        s = run.scan
        print(
            f"{parser.version}: extracted {run.extracted}, failed {run.failed}, "
            f"already done {run.skipped}; bronze: {s.snapshots} ok pages, "
            f"{s.incomplete} still being written, {s.not_ok + s.no_page} failed fetches"
        )
        print(f"silver: {store.root / 'extracted' / parser.vendor}")
        return 1 if run.failed else 0

    extracts = list(store.iter_extracted(parser.vendor, parser.version))
    print(f"{parser.version} over {store.root / 'extracted' / parser.vendor}\n")
    print(coverage(extracts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
