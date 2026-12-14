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

    nm = sub.add_parser("normalize", help="silver vendor records -> silver products")
    nm.add_argument("--vendor", required=True)
    nm.add_argument("--force", action="store_true", help="redo pages already done")
    nm.add_argument("--unsure", action="store_true", help="list pages it can't decide")

    en = sub.add_parser("enrich", help="silver products + bronze images -> gold")
    en.add_argument("--vendor", required=True)
    en.add_argument("--limit", type=int, help="at most this many model calls")
    en.add_argument("--only", action="append", help="product id or url_key")
    en.add_argument("--workers", type=int, default=4)
    en.add_argument("--model", default=None, help="provider:model; default Opus 5.5")
    en.add_argument("--prompt", default=None, help="a prompt in enrich.PROMPTS")
    en.add_argument("--effort", default="high")
    en.add_argument(
        "--batch", action="store_true", help="Message Batches API: half price, slower"
    )

    pb = sub.add_parser(
        "publish", help="gold -> a publish-ready set in testdata's layout (no services)"
    )
    pb.add_argument("--vendor", required=True)
    pb.add_argument("--model", default=None, help="whose Enrich answers; default Opus")
    pb.add_argument("--prompt", default=None)
    pb.add_argument("--effort", default="high")

    ee = sub.add_parser(
        "enrich-eval", help="score Enrich against the hand-labelled test products"
    )
    ee.add_argument("--limit", type=int)
    ee.add_argument("--workers", type=int, default=4)
    ee.add_argument("--model", default=None, help="provider:model; default Opus 5.5")
    ee.add_argument("--prompt", default=None, help="a prompt in enrich.PROMPTS")
    ee.add_argument("--effort", default="high")
    ee.add_argument("--show", action="store_true", help="per product: answer vs label")

    iu = sub.add_parser(
        "image-urls",
        help="image URLs of current in-scope products, for Furnace's image fetch",
    )
    iu.add_argument("--vendor", required=True)

    rp = sub.add_parser("report", help="field coverage and warnings over silver")
    rp.add_argument("--vendor", required=True)

    gs = sub.add_parser("golden-select", help="draw the golden set from silver")
    gs.add_argument("--vendor", required=True)
    gs.add_argument("--seed", type=int, default=20261213)
    gs.add_argument(
        "--force", action="store_true", help="redraw even though answers exist"
    )

    gp = sub.add_parser("golden-pin", help="copy the selected pages out of bronze")
    gp.add_argument("--vendor", required=True)

    gd = sub.add_parser("golden-draft", help="draft golden answers with models")
    gd.add_argument("--vendor", required=True)
    gd.add_argument(
        "--models",
        required=True,
        help="comma-separated drafters, e.g. anthropic:claude-opus-5-5,anthropic:<other>",
    )
    gd.add_argument("--only", action="append", help="only these url_keys")
    gd.add_argument("--workers", type=int, default=4)

    gt = sub.add_parser("golden-status", help="how many answers are settled")
    gt.add_argument("--vendor", required=True)

    gc = sub.add_parser("golden-check", help="unsettled answers; valid Products")
    gc.add_argument("--vendor", required=True)

    ev = sub.add_parser("eval", help="score a step against the golden set")
    ev.add_argument("--vendor", required=True)
    ev.add_argument("--step", default="extract")
    ev.add_argument("--misses", action="store_true", help="list every miss")
    ev.add_argument(
        "--save-baseline", action="store_true", help="record this run as the baseline"
    )

    gr = sub.add_parser("golden-review", help="review page on localhost")
    gr.add_argument("--vendor", required=True)
    gr.add_argument("--port", type=int, default=8765)

    args = ap.parse_args(argv)
    config.load_env_file()
    if args.command == "enrich-eval":
        return _enrich_eval(args)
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

    if args.command == "normalize":
        return _normalize(args, store, parser.version)

    if args.command == "enrich":
        return _enrich(args, store, parser.version)

    if args.command == "publish":
        return _publish(args, store, parser.version)

    if args.command == "image-urls":
        from foundry.config import bronze_root
        from foundry.images import BronzeImages
        from foundry.normalize import step_version
        from foundry.run import image_urls

        urls = image_urls(
            store,
            args.vendor,
            parser.version,
            step_version(args.vendor),
            BronzeImages(bronze_root(), args.vendor),
        )
        print("\n".join(urls))
        print(f"{len(urls)} image URLs", file=sys.stderr)
        return 0

    if args.command.startswith("golden") or args.command == "eval":
        return _golden(args, store, parser.version)

    extracts = list(store.iter_extracted(parser.vendor, parser.version))
    print(f"{parser.version} over {store.root / 'extracted' / parser.vendor}\n")
    print(coverage(extracts))
    return 0


def _enrich(args, store: SilverStore, parser_version: str) -> int:
    from foundry import enrich
    from foundry.enrich_run import GoldStore, enrich_vendor
    from foundry.images import BronzeImages
    from foundry.normalize import step_version

    enricher = enrich.enricher_for(
        args.model or enrich.DEFAULT_MODEL,
        args.prompt or enrich.PROMPT_VERSION,
        args.effort,
    )
    run = enrich_vendor(
        store,
        GoldStore(config.gold_root()),
        BronzeImages(config.bronze_root(), args.vendor),
        args.vendor,
        parser_version,
        step_version(args.vendor),
        enricher,
        limit=args.limit,
        only=set(args.only) if args.only else None,
        workers=args.workers,
        batch=args.batch,
        progress=lambda m: print(m, file=sys.stderr),
    )
    total = run.enriched + run.cached
    print(
        f"{enricher.label}: enriched {run.enriched}, "
        f"cached {run.cached}, failed {run.failed}, without images {run.no_images}"
    )
    print(f"publish gate: {run.passed} of {total} pass")
    for message, count in run.gate.most_common(12):
        print(f"  {count:5}  {message}")
    print(f"tokens (all gold records): {dict(run.usage)}")
    return 1 if run.failed else 0


def _publish(args, store: SilverStore, parser_version: str) -> int:
    from foundry import enrich
    from foundry.enrich_run import GoldStore
    from foundry.images import BronzeImages
    from foundry.normalize import step_version
    from foundry.publish import current_records, publish_vendor

    enricher = enrich.enricher_for(
        args.model or enrich.DEFAULT_MODEL,
        args.prompt or enrich.PROMPT_VERSION,
        args.effort,
    )
    bronze = BronzeImages(config.bronze_root(), args.vendor)
    records = current_records(
        store,
        GoldStore(config.gold_root()),
        bronze,
        args.vendor,
        parser_version,
        step_version(args.vendor),
        enricher,
    )
    out = config.published_root() / args.vendor
    run = publish_vendor(records, bronze, out)
    print(f"{enricher.label}: published {run.published} products, {run.images} images")
    print(f"refused {len(run.refused)} (each listed in {out / 'refused.json'}):")
    for reason, count in run.reasons().most_common(15):
        print(f"  {count:5}  {reason}")
    print(f"load into Concierge: scripts/testdata.py load --root {out}")
    return 0


def _enrich_eval(args) -> int:
    from foundry import enrich, enrich_eval

    enricher = enrich.enricher_for(
        args.model or enrich.DEFAULT_MODEL,
        args.prompt or enrich.PROMPT_VERSION,
        args.effort,
    )
    scores, details, usage = enrich_eval.run(
        config.testdata_root(),
        config.gold_root() / "enrich-eval",
        enricher,
        limit=args.limit,
        workers=args.workers,
        progress=lambda m: print(m, file=sys.stderr),
    )
    if args.show:
        for d, s in zip(details, scores, strict=True):
            got = d["answer"]
            print(f"\n{d['id']}")
            print(
                "  styles  label",
                [(x["id"], x["confidence"]) for x in d["label"]["styles"]],
            )
            print(
                "          got  ", [(x["id"], x["confidence"]) for x in got["styles"]]
            )
            print(
                "  colour  label",
                [(p["part"], p["hex"]) for p in d["label"]["color"]["parts"]],
            )
            print(
                "          got  ", [(p["part"], p["hex"]) for p in got["colour_parts"]]
            )
            print(
                "  materials label",
                [m["material"] for m in d["label"]["materials"]],
                "got",
                [m["material"] for m in got["material_parts"]],
            )
            wrong = [(a, b) for a, b in s["roles"] if a != b]
            if wrong:
                print("  roles wrong (label, got):", wrong)
    print(enricher.label)
    print(enrich_eval.summarise(scores, usage["calls"]))
    return 0


def _normalize(args, store: SilverStore, parser_version: str) -> int:
    from foundry.normalize import step_version
    from foundry.run import current_products, normalize_vendor

    version = step_version(args.vendor)
    run = normalize_vendor(
        store,
        args.vendor,
        parser_version,
        force=args.force,
        progress=lambda m: print(m, file=sys.stderr),
    )
    print(
        f"{version} over {parser_version}: products {run.products}, rejected "
        f"{run.rejected}, unsure {run.unsure}, invalid {run.invalid}, failed "
        f"{run.failed}; already done {run.skipped}; pages Extract failed {run.no_record}"
    )
    latest, shared = current_products(store, args.vendor, parser_version, version)
    print(
        f"current products: {len(latest)} pages; ids on more than one page: {len(shared)}"
    )
    for pid, keys in sorted(shared.items()):
        print(f"  {pid}: {', '.join(keys)}")
    records = list(store.iter_normalized(args.vendor, parser_version, version))
    for rec in records:
        if rec.error or (rec.in_scope and rec.product is None):
            print(f"  {rec.source.url_key} {rec.error or '; '.join(rec.problems)}")
        elif args.unsure and rec.in_scope is None:
            title = rec.fields.get("name") or ""
            print(f"  unsure {rec.source.url_key} {title[:60]} | {rec.why}")
    _gate_summary(latest.values())
    print(f"silver: {store.root / 'normalized' / args.vendor}")
    return 1 if run.failed or run.invalid else 0


def _gate_summary(records) -> None:
    """What the validation gate finds in the current products, by stage."""
    import re
    from collections import Counter

    from furnish_common.validation import product_problems

    def kind(message: str) -> str:
        return re.sub(r"\b\d+\b", "N", message)

    records = list(records)
    normalized = Counter(kind(m) for r in records for m in r.gate)
    passed = sum(1 for r in records if not r.gate)
    print(f"gate, normalized stage: {passed} of {len(records)} pass")
    for message, count in normalized.most_common():
        print(f"  {count:5}  {message}")
    publish: Counter = Counter()
    for r in records:
        errors, _ = product_problems(r.product, "publish")
        publish.update({kind(m) for m in errors})
    print("gate, publish stage (what Enrich and the image fetch still owe), products:")
    for message, count in publish.most_common(12):
        print(f"  {count:5}  {message}")


def _golden(args, store: SilverStore, parser_version: str) -> int:
    from foundry import golden

    folder = config.golden_root() / args.vendor
    selection = folder / "selection.json"
    if args.command == "golden-select":
        answers = folder / "products"
        if not args.force and answers.is_dir() and any(answers.glob("*.json")):
            raise SystemExit(
                "golden answers exist: a redraw would replace products (new bronze pages "
                "change the pool). Use --force only if that's what you want."
            )
        select = golden.SELECTORS.get(args.vendor)
        if select is None:
            raise SystemExit(f"no golden-set selection for {args.vendor!r}")
        extracts = list(store.iter_extracted(args.vendor, parser_version))
        picks = select(extracts, args.seed)
        golden.write_selection(selection, args.vendor, args.seed, picks)
        for p in picks:
            r = p.extracted.record
            print(
                f"{p.group:7} {p.reason[:40]:40} {p.extracted.source.url_key}  {r.title}"
            )
        print(f"\n{len(picks)} products -> {selection}")
        return 0
    if args.command == "golden-draft":
        return _golden_draft(args, folder, selection)
    if args.command == "eval":
        return _eval(args, folder)
    if args.command == "golden-check":
        return _golden_check(args.vendor, folder)
    if args.command == "golden-status":
        return _golden_status(folder)
    if args.command == "golden-review":
        from foundry.golden_review import serve

        serve(args.vendor, folder, port=args.port)
        return 0
    copied, missing = golden.pin(selection, config.bronze_root(), folder / "pages")
    print(f"pinned {copied} pages into {folder / 'pages'}")
    if missing:
        print("not found in bronze (re-run golden-select):", ", ".join(missing))
    return 1 if missing else 0


def _golden_draft(args, folder, selection_path) -> int:
    import json

    from foundry import golden
    from foundry.golden_answers import AnswerStore
    from foundry.golden_draft import draft_products, drafter_for

    selection = json.loads(selection_path.read_text())
    if args.only:
        selection["products"] = [
            p for p in selection["products"] if p["url_key"] in args.only
        ]
    drafters = [drafter_for(s.strip()) for s in args.models.split(",") if s.strip()]
    records = golden.pinned_records(args.vendor, folder / "pages")
    products = draft_products(
        selection,
        records,
        drafters,
        AnswerStore(folder / "products"),
        folder / "drafts",
        workers=args.workers,
        progress=lambda m: print("drafted", m, file=sys.stderr),
    )
    print(f"drafted {len(products)} products")
    return _golden_status(folder)


def _eval(args, folder) -> int:
    import json

    from foundry import golden, harness
    from foundry.golden_answers import AnswerStore

    records = golden.pinned_records(args.vendor, folder / "pages")
    fetched = {
        p.name.split(".")[0]: json.loads(p.read_text())["started_at"]
        for p in (folder / "pages").glob("*.json")
    }
    score = harness.evaluate(
        args.step, AnswerStore(folder / "products").all(), records, fetched
    )
    print(score.table())
    if args.misses:
        for m in sorted(score.misses, key=lambda m: (m.field, m.outcome, m.title)):
            print(
                f"  {m.field:15} {m.outcome:8} {m.title[:45]:45} "
                f"expected={json.dumps(m.expected)[:60]} got={json.dumps(m.got)[:60]}"
            )
    path = harness.baseline_path(folder, args.step)
    if args.save_baseline:
        harness.save_baseline(score, path)
        print(f"baseline saved: {path}")
        return 0
    if path.exists():
        base = json.loads(path.read_text())
        for line in score.unscored(base):
            print("  no longer settled in the golden set:", line)
        lost = score.regressions(base)
        print(f"regressions against the baseline: {len(lost)}")
        for line in lost:
            print("  lost", line)
        return 1 if lost else 0
    return 0


def _golden_check(vendor: str, folder) -> int:
    import json

    from foundry import golden
    from foundry.golden_answers import AnswerStore
    from foundry.golden_product import check

    records = golden.pinned_records(vendor, folder / "pages")
    fetched = {
        p.name.split(".")[0]: json.loads(p.read_text())["started_at"]
        for p in (folder / "pages").glob("*.json")
    }
    bad = 0
    for product in AnswerStore(folder / "products").all():
        result = check(product, records[product.url_key], fetched[product.url_key])
        if result.unsettled or result.problems:
            bad += 1
            print(f"{result.url_key}  {result.title}")
            if result.unsettled:
                print("   unsettled:", ", ".join(result.unsettled))
            for problem in result.problems:
                print("   problem:", problem)
    print(f"{bad} products need attention")
    return 1 if bad else 0


def _golden_status(folder) -> int:
    from collections import Counter

    from foundry.golden_answers import AnswerStore

    products = AnswerStore(folder / "products").all()
    by_status = Counter(a.status for p in products for a in p.answers.values())
    by_field: dict[str, Counter] = {}
    for p in products:
        for field, a in p.answers.items():
            by_field.setdefault(field, Counter())[a.status] += 1
    flagged = sum(
        1
        for p in products
        for a in p.answers.values()
        if a.status == "agreed" and any(x.evidence_found is False for x in a.proposals)
    )
    print(f"{len(products)} products; answers: {dict(by_status)}")
    print(f"agreed answers with a quote not found in the page: {flagged}")
    for field, counts in by_field.items():
        line = "  ".join(f"{k} {v}" for k, v in sorted(counts.items()))
        print(f"  {field:16} {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
