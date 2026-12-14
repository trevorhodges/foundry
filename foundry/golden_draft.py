"""Draft golden answers with independent models, then compare them.

Each model reads the same labelled text of a pinned page (built from its vendor
record) and proposes every round-one field with the quote it relied on. Each quote
is looked up in that text and the result is kept as a flag for the review page
(an advisory check: agreement between models from two companies is what settles
a field as ``agreed``; a disagreement is ``disputed`` and goes to review).

Raw model answers are cached under ``golden/<vendor>/drafts/`` by prompt
version, so a re-run doesn't pay twice and the evidence stays inspectable.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional, Protocol

from pydantic import BaseModel, Field, create_model

from foundry.golden_answers import (
    Answer,
    AnswerStore,
    GoldenProduct,
    Proposal,
    settle_product,
)
from foundry.records import VendorRecord

VOCABULARY = (
    Path(__file__).resolve().parents[2]
    / "backend/furnish-common/furnish_common/colors/vocabulary.json"
)

# Fields whose value should be quoted from the page; the rest are judgements.
# A quote that isn't found is a flag for review, not a veto: agreement settles.
QUOTED = {
    "name",
    "brand",
    "collection",
    "price",
    "original_price",
    "width_in",
    "depth_in",
    "height_in",
    "weight_lb",
}


@lru_cache(maxsize=1)
def vocabulary() -> dict:
    return json.loads(VOCABULARY.read_text(encoding="utf-8"))


def _ids(section: str) -> tuple[str, ...]:
    return tuple(e["id"] for e in vocabulary()[section])


@lru_cache(maxsize=1)
def draft_model() -> type[BaseModel]:
    """The structured answer a model returns: every field, value plus evidence."""
    rooms = Literal[_ids("rooms")]  # type: ignore[valid-type]
    families = Literal[_ids("families")]  # type: ignore[valid-type]

    class ColourVariant(BaseModel):
        name: str
        family: families  # type: ignore[valid-type]

    spec = {
        "in_scope": bool,
        "name": str,
        "brand": Optional[str],
        "collection": Optional[str],
        # A plain string: a 50-value enum makes Anthropic's output grammar too
        # large. The allowed ids are in the prompt; merge() checks the answer.
        "furniture_type": Optional[str],
        "rooms": list[rooms],
        "price": Optional[float],
        "original_price": Optional[float],
        "width_in": Optional[float],
        "depth_in": Optional[float],
        "height_in": Optional[float],
        "measured_piece": Optional[str],
        "weight_lb": Optional[float],
        "colour_variants": list[ColourVariant],
    }
    quoted = Literal[tuple(sorted(QUOTED))]  # type: ignore[valid-type]

    class Quote(BaseModel):
        field: quoted  # type: ignore[valid-type]
        quote: str = Field(..., description="Exact words copied from the record")

    # Flat on purpose: one nested object per field made Anthropic's compiled
    # output grammar too large.
    return create_model(
        "GoldenDraft",
        notes=(str, Field(..., description="Anything uncertain, in a sentence or two")),
        **{k: (v, ...) for k, v in spec.items()},
        evidence=(list[Quote], Field(..., description="A quote for each quoted field")),
    )


SYSTEM = """You are building the answer key for a furniture catalogue's data pipeline.
You read one retailer product page, given as a labelled text record, and state
the correct value of each field below. Your answers are compared with another
model's; disagreements go to a person, so be exact rather than helpful.

Give each field's value. Then, in `evidence`, give for every one of name,
brand, collection, price, original_price, width_in, depth_in, height_in and
weight_lb that has a value an exact, short quote copied from the record (a few
words, character for character) that the value rests on. Never invent a value
the record doesn't support: use null (or an empty list).

Scope (`in_scope`): Furnish lists furniture people tell apart by looking at it:
indoor and outdoor furniture, including gaming chairs, game tables (foosball,
air hockey, pool), kitchen islands and carts, garage storage cabinets, bathroom cabinets and vanities,
picnic tables, outdoor fire tables and deck boxes. Out of scope: mattresses
(air beds included), bedding, cushions, umbrellas, camping and beach chairs,
camping and tailgate tables, folding chairs and folding tables, decor, hardware (knobs, pulls), step stools and
ladders, and anything that isn't furniture. The retailer's department is
evidence, not the answer: furniture is sometimes filed elsewhere.

Fields:
- name: the product's name as the retailer titles it (the record's Title).
- brand: the maker, only as the retailer's Brand field or JSON-LD brand gives
  it; null if blank. Never take it from the name or the manufacturer field.
- collection: the product line or series name when the title or text names one
  ("Tablero", "Mellina"); null otherwise.
- furniture_type: the one vocabulary type that best describes what is sold; a
  set gets the set type (bedroom-set, living-room-set, dining-set,
  patio-seating-set, patio-dining-set, occasional-table-set, office-set). What is sold in the
  selected variant decides: a bed sold together with other furniture
  (nightstands, dressers, storage or shelving units) is a bedroom-set; a page
  where the selected variant is one piece gets that piece's type. Null if out
  of scope or nothing fits. A media console (tv-stand) is one the record says
  has cable cutouts, pass-through holes or cord management; a console without
  them is a sideboard, even when it is called a TV console or a TV can sit on
  it.
- rooms: the vocabulary rooms it is meant for, usually one or two; at least
  one for anything in scope (outdoor furniture is "outdoor").
- price: the current price shown for the selected variant, as a number.
- original_price: the price before a reduction, only if the page shows one.
- width_in, depth_in, height_in: overall dimensions in inches as the record
  states them (convert cm or feet). For a set or collection, measure the
  primary piece (the bed in a bedroom set, the table in a dining set, the
  largest seating piece in a seating set) and name it in measured_piece; for a
  bed, use the selected size. Width is side to side, depth front to back:
  when the record gives length and width (L x W) or two horizontal
  measurements without saying which is which, the longer one is width_in and
  the shorter depth_in. A round or square piece given by its diameter has that
  diameter as both width_in and depth_in; when a record gives a diameter and
  one other measurement without labelling it, that one is the height. Null
  when not stated; never estimate.
- measured_piece: which piece the dimensions describe ("bed", "sofa",
  "dining table"), or null for a single item.
- weight_lb: the stated weight of the measured piece in pounds; null if none.
- colour_variants: every colour the product is sold in, named as the retailer
  names it, each with its nearest colour family. Only colour choices: sizes,
  piece counts and fuels are not colours. When an option combines colour with
  something else ("Black with Bamboo Top"), list each distinct colour once by
  its colour name ("Black"). A product sold in one colour lists
  that colour, read from its title, a colour or finish spec row, or the
  description's statement of its finish. Read colours from the options,
  variant titles, colour or finish spec rows and that finish statement, never
  from unrelated text.

When in_scope is false, give null (or an empty list) for every other field.
"""

SYSTEM += "\nFurniture type ids (use exactly one of these, or null): " + ", ".join(
    _ids("furnitureTypes")
)

PROMPT_VERSION = hashlib.sha256(
    (SYSTEM + json.dumps(draft_model().model_json_schema(), sort_keys=True)).encode()
).hexdigest()[:12]


def _type_id(value: str) -> str:
    """A furniture type id, resolving a name or alias; unknown values pass through
    (golden-check reports them, since the Product model refuses them)."""
    from furnish_common.colors import vocabulary as vocab

    return vocab().resolve("furnitureTypes", value) or value


def page_text(record: VendorRecord) -> str:
    """The labelled record every model reads, and the haystack for quotes."""
    r = record
    lines = [
        f"Retailer: {r.vendor}",
        f"URL: {r.url}",
        f"Title: {r.title}",
        f"Brand field: {r.brand or '(blank)'}",
        f"Manufacturer field: {r.manufacturer or '(blank)'}",
        "Breadcrumbs: " + " > ".join(c.name for c in r.breadcrumbs),
        "Categories: " + "; ".join(r.categories),
    ]
    if r.offer:
        o = r.offer
        lines.append(
            f"Price: {o.price} {o.currency or ''}"
            + (f" (was {o.regular_price}; {o.sale_text})" if o.regular_price else "")
        )
    lines.append("Specifications:")
    lines += [f"  {s.name}: {s.value}" for s in r.specs]
    if r.hidden_specs:
        lines.append("Attributes not displayed on the page:")
        lines += [f"  {s.name}: {s.value}" for s in r.hidden_specs]
    if r.options:
        lines.append("Options:")
        lines += [f"  {g.name}: {', '.join(g.values)}" for g in r.options]
    lines.append("Variants:")
    for v in r.variants:
        opts = ", ".join(f"{o.name}={o.value}" for o in v.options)
        mark = " (selected)" if v.selected else ""
        lines.append(
            f"  {v.sku}{mark}: {v.title or ''}" + (f" [{opts}]" if opts else "")
        )
        lines += [f"    {s.name}: {s.value}" for s in v.specs]
    if r.features:
        lines.append("Features:")
        lines += [f"  - {f}" for f in r.features]
    lines.append("Description:")
    lines.append(r.description_text or "(none shown)")
    if r.hidden_description_text:
        lines.append("Description text hidden in the page's markup:")
        lines.append(r.hidden_description_text)
    return "\n".join(lines)


def _squash(text: str) -> str:
    text = text.translate(
        str.maketrans({"“": '"', "”": '"', "’": "'", "‘": "'", "″": '"'})
    )
    return re.sub(r"\s+", " ", text).strip().casefold()


def quote_found(quote: Optional[str], haystack: str) -> Optional[bool]:
    if not quote:
        return None
    return _squash(quote) in _squash(haystack)


class Drafter(Protocol):
    name: str

    def draft(
        self, system: str, text: str, schema: type[BaseModel]
    ) -> tuple[dict, dict]:
        """(parsed answer as a dict, usage) for one page."""
        ...


class AnthropicDrafter:
    """A Claude model through the Messages API with structured outputs."""

    def __init__(self, model: str, effort: str = "high"):
        import anthropic

        self.name = model
        self.effort = effort
        self.client = anthropic.Anthropic()

    def draft(
        self, system: str, text: str, schema: type[BaseModel]
    ) -> tuple[dict, dict]:
        response = self.client.beta.messages.parse(
            model=self.name,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": self.effort},
            system=[
                {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
            ],
            messages=[{"role": "user", "content": text}],
            output_format=schema,
        )
        if response.stop_reason == "refusal":
            raise RuntimeError(f"{self.name} declined: {response.stop_details}")
        if response.parsed_output is None:
            raise RuntimeError(
                f"{self.name} gave no parsable answer ({response.stop_reason})"
            )
        usage = response.usage
        return response.parsed_output.model_dump(mode="json"), {
            "model": response.model,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read_input_tokens": usage.cache_read_input_tokens,
        }


class OpenAIDrafter:
    """An OpenAI model through the Responses API with structured outputs."""

    def __init__(self, model: str, effort: str = "high"):
        import openai

        self.name = model
        self.effort = effort
        self.client = openai.OpenAI()

    def draft(
        self, system: str, text: str, schema: type[BaseModel]
    ) -> tuple[dict, dict]:
        response = self.client.responses.parse(
            model=self.name,
            instructions=system,
            input=text,
            text_format=schema,
            reasoning={"effort": self.effort},
            max_output_tokens=16000,
            prompt_cache_key="foundry-golden-draft",
        )
        parsed = response.output_parsed
        if parsed is None:
            raise RuntimeError(
                f"{self.name} gave no parsable answer ({response.status})"
            )
        usage = response.usage
        return parsed.model_dump(mode="json"), {
            "model": response.model,
            "input_tokens": usage.input_tokens if usage else None,
            "output_tokens": usage.output_tokens if usage else None,
        }


def drafter_for(spec: str) -> Drafter:
    provider, _, model = spec.partition(":")
    if provider == "anthropic" and model:
        return AnthropicDrafter(model)
    if provider == "openai" and model:
        return OpenAIDrafter(model)
    raise SystemExit(
        f"unknown drafter {spec!r}: use anthropic:<model> or openai:<model>"
    )


def _cached_draft(drafts: Path, url_key: str, drafter: Drafter, text: str) -> dict:
    path = drafts / f"{url_key}.{drafter.name}.{PROMPT_VERSION}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    answer, usage = drafter.draft(SYSTEM, text, draft_model())
    body = {
        "model": drafter.name,
        "prompt_version": PROMPT_VERSION,
        "usage": usage,
        "answer": answer,
    }
    drafts.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(body, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return body


def merge(product: GoldenProduct, drafts: list[dict], text: str) -> GoldenProduct:
    """Replace each field's model proposals with these drafts and settle it."""
    for field in draft_model().model_fields:
        if field in ("notes", "evidence"):
            continue
        answer = product.answers.setdefault(field, Answer())
        answer.proposals = [p for p in answer.proposals if p.source in ("extract",)]
        for d in drafts:
            value = d["answer"][field]
            if field == "furniture_type" and value:
                value = _type_id(value)
            dims = ("width_in", "depth_in", "height_in", "weight_lb")
            if field == "measured_piece" and all(d["answer"][k] is None for k in dims):
                value = None  # nothing was measured, so which piece is moot
            if field != "in_scope" and d["answer"]["in_scope"] is False:
                value = [] if isinstance(value, list) else None  # moot out of scope
            quote = next(
                (
                    q["quote"]
                    for q in d["answer"].get("evidence") or []
                    if q["field"] == field
                ),
                None,
            )
            answer.proposals.append(
                Proposal(
                    source=d["model"],
                    value=value,
                    evidence=quote,
                    evidence_found=quote_found(quote, text)
                    if field in QUOTED
                    else None,
                    reasoning=d["answer"].get("notes") or None,
                )
            )
    return settle_product(product)


def draft_products(
    selection: dict,
    records: dict[str, VendorRecord],
    drafters: list[Drafter],
    store: AnswerStore,
    drafts_dir: Path,
    workers: int = 4,
    progress: Callable[[str], None] | None = None,
) -> list[GoldenProduct]:
    """Draft every selected product with every drafter, then settle the answers."""

    def one(entry: dict) -> GoldenProduct:
        key = entry["url_key"]
        record = records[key]
        text = page_text(record)
        drafts = [_cached_draft(drafts_dir, key, d, text) for d in drafters]
        product = store.get(key) or GoldenProduct(
            vendor=selection["vendor"],
            url_key=key,
            content_sha256=entry["content_sha256"],
            url=record.url,
        )
        product.title, product.group, product.reason = (
            record.title,
            entry["group"],
            entry["reason"],
        )
        product = merge(product, drafts, text)
        store.put(product)
        if progress:
            progress(f"{key} {record.title}")
        return product

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, selection["products"]))
