# CLAUDE.md

Foundry is the second half of the ingestion pipeline: **Extract**, **Normalize**,
**Enrich** and **Publish**. It reads the raw pages Furnace stored in **bronze**
and writes **silver** (vendor records, then canonical products) and **gold**
(model judgements); only Publish writes to Concierge.

Design and binding rules:
[docs/design/ingestion-pipeline.md](../docs/design/ingestion-pipeline.md) in the
root repo. Starting guide: [docs/development/foundry-agent-guide.md](../docs/development/foundry-agent-guide.md).
Open work: the `ingestion` initiative in [docs/backlog.toml](../docs/backlog.toml).

Status: Extract and Normalize work for Costco (local mode): bronze pages to
silver vendor records to silver products, both scored against the golden set.
West Elm and Pottery Barn share one parser and one set of Normalize rules
(`wsgc`); they have no golden set yet, and their category map is a draft
awaiting review (ING-048).
Enrich works (one Claude call per product: image roles, styles, colour and
material parts, pictured variant), scored against the hand-labelled test
products; full runs go through the Message Batches API at half price. Publish's
local half writes a publish-ready set in testdata's layout; loading it into
Concierge is a separate, explicit step.

## Commands

```bash
make build                       # .venv (python3.11), foundry installed editable
make test | lint | format        # tests need no network, services or bronze
make extract VENDOR=costco       # bronze pages -> silver/extracted/costco/
make report VENDOR=costco        # empty fields, warnings, breadcrumbs, options
make normalize VENDOR=costco     # silver records -> silver/normalized/costco/ (ARGS=--unsure lists undecided pages)
make eval VENDOR=costco STEP=extract   # score a step against the golden set (or STEP=normalize)
.venv/bin/python -m foundry image-urls --vendor costco > urls.txt   # for Furnace's image fetch
.venv/bin/python -m foundry enrich --vendor costco [--limit N] [--only ID]   # silver + bronze images -> gold/enriched/
.venv/bin/python -m foundry enrich --vendor costco --batch   # same, Message Batches API: half price, within 24 h; resumable
.venv/bin/python -m foundry publish --vendor costco   # gold -> published/costco/ (testdata layout; refused.json says why)
../scripts/.venv/bin/python ../scripts/testdata.py check --root published/costco   # the loader's own rules
.venv/bin/python -m foundry enrich-eval [--show]   # score Enrich on testdata's hand labels (answers cached in gold/)
.venv/bin/python -m foundry extract --vendor costco --url-key 0025f6b4f032028e --force
.venv/bin/python -m foundry golden-select --vendor costco [--seed N]   # draw from silver
.venv/bin/python -m foundry golden-pin --vendor costco                 # copy pages out of bronze
.venv/bin/python -m foundry golden-draft --vendor costco --models anthropic:claude-opus-5-5,openai:gpt-6.3-astra
.venv/bin/python -m foundry golden-status --vendor costco   # settled answers per field
.venv/bin/python -m foundry golden-check --vendor costco    # unsettled answers; valid Products
.venv/bin/python -m foundry golden-review --vendor costco   # review page on 127.0.0.1:8765
.venv/bin/python -m foundry eval --vendor costco --step extract --misses [--save-baseline]
```

Golden drafting calls the Anthropic and OpenAI APIs (`ANTHROPIC_API_KEY`,
`OPENAI_API_KEY` in the gitignored `foundry/.env`); model answers are cached in `golden/<vendor>/drafts/` by prompt
version, so re-runs cost nothing until the prompt or schema changes.

`FOUNDRY_BRONZE` (default `../furnace/bronze`) and `FOUNDRY_SILVER` (default
`./silver`, gitignored) move the stores.

## Layout

| Path | Purpose |
|------|---------|
| `foundry/records.py` | `VendorRecord` (a page's facts in the vendor's words), `Extracted` (one silver extract with its `SourceRef`) |
| `foundry/bronze.py` | Read-only bronze reader: complete, `ok` page snapshots only |
| `foundry/extract/structured.py` | JSON-LD and Next.js flight data (`Flight`: rows, `$ref` resolution) |
| `foundry/extract/text.py` | Text from HTML fragments |
| `foundry/extract/costco.py` | Costco's parser (its docstring says where each field comes from) |
| `foundry/extract/wsgc.py` | West Elm and Pottery Barn (the Williams-Sonoma platform): JSON-LD, the first dimensions table, the Details section |
| `foundry/extract/__init__.py` | `PARSERS`: vendor -> parser and its version |
| `foundry/silver.py` | Local silver store: extracts keyed by content hash and parser version; Normalize results by content hash, parser version and Normalize's version (rules plus vocabulary) |
| `foundry/run.py`, `foundry/report.py`, `foundry/__main__.py` | The Extract and Normalize steps (`current_products`: the latest fetch per page, ids claimed by two pages), the coverage report, the CLI |
| `foundry/golden.py`, `golden/<vendor>/` | Golden set: seeded selection (`selection.json`, groups say why a page was chosen), pinned `pages/`, answers in `products/`, cached model `drafts/` (all committed) |
| `foundry/golden_answers.py` | Golden answer format: per field a value, status (`draft`, `agreed`, `disputed`, `verified`, `unknown`) and every proposal with its quote |
| `foundry/golden_draft.py` | Model drafting: two models from different companies propose each field; agreement settles, a disagreement goes to review. Quotes are looked up in the page as an advisory flag |
| `foundry/golden_review.py`, `foundry/golden_product.py` | The review page; golden answers as a validated schema 3 `Product` |
| `foundry/normalize/__init__.py` | `normalize()`: scope decision, the fields read with certainty, a validated Product; `build_product` (also used for golden products) |
| `foundry/normalize/costco.py` | Costco's reviewed category map (scope, type, rooms; the title picks among a category's allowed types) and its spec-row measurements and colours |
| `foundry/normalize/wsgc.py` | West Elm and Pottery Barn: breadcrumb map (draft), outdoor kinds, the Overall row's dimensions, colour slugs, ids hashed from the page's productID |
| `foundry/normalize/common.py` | Measurements in inches and pounds, types named in titles, colour variants |
| `foundry/enrich.py` | Enrich's prompt (built from the vocabulary), answer schema, `resolve` (checks every answer: vocabulary ids, coverages, wood-only details, finish names found in the vendor's text) and `merge` (lead image, file names) |
| `foundry/enrich_run.py`, `foundry/images.py` | The Enrich step over current products (`gold/enriched/<vendor>/<url_key>.<input_key>.json`); a read-only reader of Furnace's image index, which picks the larger rendition where a host has one |
| `foundry/enrich_batch.py` | Enrich through the Message Batches API; submitted batches are recorded in `gold/batches/<vendor>/` so a stopped run collects them instead of paying again |
| `foundry/publish.py` | Publish's local half: the current Enrich record per product, the publish gate with ids checked across the set, image bytes checked against their sha256, products sharing an image refused (ING-006); writes `published/<vendor>/` for `scripts/testdata.py load --root` |
| `foundry/enrich_eval.py` | Enrich scored against testdata's hand labels (read only) |
| `foundry/harness.py`, `golden/<vendor>/scores/` | The evaluation harness: a step's answers (golden field names) scored as correct, wrong, missed or invented; per-step baselines of right answers, which `make test` holds |
| `tests/fixtures/<vendor>/` | Real bronze pages (gzipped) with their fetch records, headers removed |

## Rules

- **Bronze is read only.** Never write, move or delete anything under
  `furnace/bronze/`, and never open Furnace's catalog for writing (reading
  `images.jsonl` as a plain file is fine): a writer takes a
  per-vendor lock and would stop a running fetch. A page whose `.json` record
  is missing or doesn't parse is still being written; skip it.
- **Parsers are pure:** `parse(page_bytes, url) -> VendorRecord`, no network,
  no clock. Structured data first, selectors second.
- **Keep the vendor's words.** No vocabulary mapping in Extract; that is
  Normalize. Prices stay strings as shown.
- **No page-wide text searches** for things like `Color:` (ING-003). Colour
  comes from variant options and spec rows only.
- **One page is one product.** Sizes, fabrics and piece counts are options.
- **No image roles from file names.** Keep order and the variant each image
  belongs to; roles are an Enrich step (COL-054).
- **Bump the parser's version** (`PARSER_VERSION`) whenever its output can
  change: silver is keyed by it, so a bump re-extracts and a missed bump leaves
  stale records.
- Each bug fix comes with a fixture page that fails without it. Copy fixtures
  from bronze with the fetch record's `headers` removed (they carry bot-check
  tokens).
- **Human answers win.** A `verified` or `unknown` golden answer is never
  changed by a re-draft; only the review page's reset undoes it.
- **The validation gate** (`furnish_common.validation`, shared with
  `make testdata-check`): Normalize records what the "normalized" stage finds
  per product, and `make normalize` summarises what the "publish" stage still
  wants. Publish must refuse anything that fails "publish" and check its image
  files exist (the gate reads only the document).
- **Enrich's answers are checked, not trusted.** Unknown ids are dropped, never
  fuzzy-matched; a finish name must appear in the vendor's text; a pictured
  variant must match the measured colour. Bump `PROMPT_VERSION` whenever the
  prompt, schema or checks change: gold is keyed by it, and re-score with
  `enrich-eval` before a full run.
- **Normalize leaves a field empty rather than guess.** An empty field is
  "missed" and Enrich can fill it; a guess can be "invented", and the tests fail
  on any invented answer. Free-text dimensions are Enrich's.
- **Scores only go up.** `make test` fails if a step loses an answer its
  baseline had right. Save a new baseline (`eval --save-baseline`) only when a
  run is at least as good, and commit it with the change.
- **Publish never writes to a service.** It writes `published/<vendor>/`;
  loading that into Concierge (`scripts/testdata.py load --root`) replaces
  Concierge's products and images, testdata's included, so it needs the user's
  go-ahead and a chosen target.
- Don't fetch from vendor sites. If bronze lacks something, file an `ING-` item
  for Furnace.

## What Costco pages hold (2026-12-13, 1,021 pages)

- One template: everything comes from JSON-LD plus the flight data's
  `productDetailsData`. Parsed 1,021 of 1,021.
- The gallery covers **only the selected variant**; other variants have one hero
  image each (248 pages have more than one variant).
- Stock: multi-variant pages put it on each `hasVariant` offer, not the
  product's (in stock if any variant is); it describes the fetch's location.
- 137 pages keep the vendor's description inside an HTML comment (the page shows
  syndicated content instead): kept as `hidden_description_text`. Other comments
  are markers for Costco's tooling ("DO NOT REMOVE THIS", "START prop65") and are
  dropped.
- Descriptions carry Costco's boilerplate: a "Product Label" PDF link, the
  California Prop 65 warning and a chemical-disclosure table. Extract drops all
  three (the owner prefers no description to the warning); West Elm and Pottery
  Barn put the warning inline, and `text.without_prop65` takes it out.
- Measurements come from spec rows named for the piece ("Sofa Dimensions: W x L
  x H"); a page whose dimensions are only in the description gets none (Enrich
  doesn't fill them yet).
- Brand is blank on 26% of pages; `manufacturer` is usually set.
- Non-furniture gets through Furnace's URL scope (gaming chairs, soap, first-aid
  kits): Extract keeps it; Normalize rejects it from the breadcrumbs.

## What West Elm and Pottery Barn pages hold (2026-12-14, ~7,500 pages)

- JSON-LD `Product` (offers list or `AggregateOffer`) or `ProductGroup` whose
  `hasVariant` **stops at 10 SKUs**: a page at the cap may sell more colours,
  so Normalize records colour variants only below it.
- Size, fabric and configuration pickers differ by template (simple,
  multi-buy cards, guided configurator) and aren't parsed yet: options come
  from the variants' colour slugs (`white/alabaster`).
- `productID` is the URL slug; ids hash it (`<vendor>-<12 hex>`), since slugs
  are hyphenated and often longer than ids allow.
- Dimensions: the first `product-dimensions-data` block (later ones belong to
  recommended products). Details: West Elm's first "Details" accordion,
  Pottery Barn's `productDetails-component-dream`.
- Images: JSON-LD lists 710 px renditions; about three in four have a 1000 px
  one too, and about one in eleven listed images is gone (404).
- No brand on the page (marketplace items are other makers'); no ratings.
