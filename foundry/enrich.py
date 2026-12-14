"""Enrich: what only looking at the product can tell (ING-025, ING-008, COL-054).

One multimodal model call per product reads its text and its photos and
answers, as structured output in vocabulary ids:

- each image's role (lifestyle, product, detail, swatch, dimensions, other);
- a confidence for every style the product shows;
- the colour of each visible part (hex, share of the surface, finish name) and
  what each part is made of;
- which colour variant the photos show;
- furniture type and rooms, used only where Normalize left them empty.

The answer is checked before it touches the product: unknown ids are dropped
(never fuzzy-matched), coverages are capped, wood-only details stay on wood,
and a pictured variant must match the measured colour. Results are cached by
input hash (product facts, image hashes, prompt version and model).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

PROMPT_VERSION = "enrich-3"
DEFAULT_MODEL = "claude-opus-5-5"
ROLES = ("lifestyle", "product", "detail", "swatch", "dimensions", "other")
MAIN_ROLES = ("lifestyle", "product")
MAX_SIDE = 768  # pixels: enough for roles, styles and colours, a quarter of the cost
MAX_IMAGES = 12  # images past this get no role from the model (rare)


# -- the answer the model gives (flat: nested per-field schemas grow the grammar)


class ImageRole(BaseModel):
    index: int = Field(description="the image's number, as given")
    role: Literal["lifestyle", "product", "detail", "swatch", "dimensions", "other"]


class StyleRating(BaseModel):
    id: str = Field(description="a style id from the list")
    confidence: float = Field(description="0 to 1: how strongly it shows this style")


class ColourPart(BaseModel):
    part: str = Field(description="whole, upholstery, frame, legs, top, base, ...")
    hex: str = Field(description="#RRGGBB: the part's colour under neutral light")
    coverage: float = Field(description="share of the visible surface, 0 to 1")
    finish_name: Optional[str] = Field(
        default=None, description="the vendor's name for this colour or finish"
    )


class MaterialPart(BaseModel):
    part: str = Field(description="the same part name as in colour_parts")
    material: str = Field(description="a material id from the list")
    detail: Optional[str] = Field(
        default=None, description="finer words: boucle, top-grain, steel, MDF"
    )
    species: Optional[str] = Field(
        default=None, description="wood only: a species id the vendor names"
    )
    construction: Optional[Literal["solid", "veneer", "engineered", "finish-only"]] = (
        None
    )
    finish_name: Optional[str] = None


class Answer(BaseModel):
    notes: str = Field(description="brief reasoning about anything unclear")
    image_roles: list[ImageRole]
    styles: list[StyleRating]
    colour_parts: list[ColourPart]
    material_parts: list[MaterialPart]
    pictured_variant: Optional[str] = Field(
        default=None, description="the listed colour variant the photos show"
    )
    furniture_type: Optional[str] = Field(
        default=None, description="only if asked: a furniture type id"
    )
    rooms: list[str] = Field(
        default_factory=list, description="only if asked: room ids"
    )


# -- the prompt, built from the vocabulary


def system_prompt() -> str:
    from furnish_common.colors import vocabulary

    v = vocabulary()
    styles = "\n".join(
        f"- {e.id}: {e.description or ''} Cues: " + "; ".join(e.rules.get("cues") or [])
        for e in v.entries("styles")
    )
    materials = ", ".join(v.ids("materials"))
    species = ", ".join(v.ids("species"))
    types = ", ".join(v.ids("furnitureTypes"))
    rooms = ", ".join(v.ids("rooms"))
    return f"""You describe furniture for a catalog from the vendor's text and photos.
Answer only from what the photos and text show. Use the ids given below, exactly.

Image roles, one per numbered image:
- lifestyle: the piece in a furnished room or outdoor setting.
- product: the whole piece on a plain or studio background (cut-out shots).
- detail: a close-up of part of the piece (a joint, fabric, drawer, mechanism).
- swatch: a sample of a material or colour on its own.
- dimensions: a drawing or photo with measurements marked.
- other: anything else (logos, certificates, text panels, packaging).

Styles: rate every style the piece clearly shows, 0 to 1, best first; usually 1 to 3.
A confidence of 0.5 or more means a shopper looking for that style would accept it.
Leave out styles it doesn't show.
{styles}

Colour: split the piece into its visible parts as a shopper sees them (often one
"whole" part, or upholstery plus legs, or top plus base). A part covers at least
about 5% of the visible surface; hardware (pulls, knobs, hinges, casters, glides,
brackets, lift or swivel mechanisms) is never a part. For each, the colour of
the material itself under neutral light, as #RRGGBB, ignoring shadows, highlights
and the room's lighting; coverage is the part's share of the visible surface (they
add up to at most 1). Describe the variant the photos show. finish_name is the
vendor's own name for that colour or finish, copied exactly from the text; null
if the text doesn't name it (never your own description).

Materials: for each colour part, what it is made of, as a material id:
{materials}.
Wood species ({species}) only when the vendor names the species, with how it's
used: solid, veneer, engineered (MDF, particleboard, plywood) or finish-only (a
wood-look finish or a stain named after a species on another wood). A "walnut
finish" on rubberwood is species rubberwood, or no species, never walnut.
Materials name the look a shopper filters on: a woven wicker or rattan look is
rattan and open cane webbing is cane, natural or synthetic (say "synthetic" in
detail); PU, vegan or bonded leather is faux-leather.

pictured_variant: if colour variants are listed, the one the photos show, by its
name exactly as listed; otherwise null.

Furniture type and rooms only when the request says they are unknown:
types: {types}
rooms: {rooms}
"""


# -- input


@dataclass
class ImageIn:
    data: bytes  # as stored
    media_type: str
    sha256: str = ""
    source_url: str = ""


@dataclass
class EnrichInput:
    product: dict[str, Any]  # a Normalize (silver) product
    images: list[ImageIn]  # in the product's image order
    specs: dict[str, str] = field(default_factory=dict)

    def text(self) -> str:
        """Everything the vendor wrote that the model sees, for grounding checks."""
        p = self.product
        parts = [p.get("name") or "", p.get("description") or ""]
        parts += [v.get("name") or "" for v in p.get("variants") or []]
        parts += [f"{k} {v}" for k, v in self.specs.items()]
        return " ".join(parts)

    def key(self, model: str) -> str:
        """The input hash: what the model sees, plus prompt version and model."""
        p = self.product
        facts = {
            "name": p.get("name"),
            "brand": p.get("brand"),
            "description": p.get("description"),
            "variants": [v.get("name") for v in p.get("variants") or []],
            "furnitureType": p.get("furnitureType"),
            "rooms": p.get("rooms"),
            "specs": self.specs,
            "images": [
                i.sha256 or hashlib.sha256(i.data).hexdigest() for i in self.images
            ],
            "prompt": PROMPT_VERSION,
            "model": model,
        }
        blob = json.dumps(facts, sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()[:24]


def downscale(data: bytes, max_side: int = MAX_SIDE) -> bytes:
    """A JPEG no larger than max_side on its long side (alpha on white)."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        im.load()
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=85)
        return out.getvalue()


def user_content(inp: EnrichInput) -> list[dict]:
    p = inp.product
    lines = [f"Product: {p.get('name')}"]
    if p.get("brand"):
        lines.append(f"Brand: {p['brand']}")
    if p.get("furnitureType"):
        lines.append(f"Furniture type (known): {p['furnitureType']}")
    else:
        lines.append("Furniture type: unknown (answer furniture_type)")
    if p.get("rooms"):
        lines.append(f"Rooms (known): {', '.join(p['rooms'])}")
    else:
        lines.append("Rooms: unknown (answer rooms)")
    variants = [v.get("name") for v in p.get("variants") or []]
    if variants:
        lines.append(f"Colour variants listed: {'; '.join(variants)}")
    for k, val in list(inp.specs.items())[:40]:
        lines.append(f"Spec: {k}: {val}")
    description = (p.get("description") or "").strip()
    if description:
        lines.append(f"Description: {description[:4000]}")
    shown = inp.images[:MAX_IMAGES]
    lines.append(f"\n{len(shown)} images follow, numbered from 0.")
    content: list[dict] = [{"type": "text", "text": "\n".join(lines)}]
    for i, image in enumerate(shown):
        content.append({"type": "text", "text": f"Image {i}:"})
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": base64.b64encode(downscale(image.data)).decode(),
                },
            }
        )
    return content


# -- the model


class ClaudeEnricher:
    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "high"):
        import anthropic

        self.model = model
        self.effort = effort
        self.client = anthropic.Anthropic()
        self._system = system_prompt()

    def ask(self, inp: EnrichInput) -> tuple[Answer, dict]:
        response = self.client.beta.messages.parse(
            model=self.model,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": self.effort},
            system=[
                {
                    "type": "text",
                    "text": self._system,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=[{"role": "user", "content": user_content(inp)}],
            output_format=Answer,
        )
        if response.stop_reason == "refusal":
            raise RuntimeError(f"{self.model} declined: {response.stop_details}")
        if response.parsed_output is None:
            raise RuntimeError(f"no parsable answer ({response.stop_reason})")
        u = response.usage
        return response.parsed_output, {
            "model": response.model,
            "input_tokens": u.input_tokens,
            "output_tokens": u.output_tokens,
            "cache_read_input_tokens": u.cache_read_input_tokens,
        }


# -- checking the answer and merging it


def _grounded(name: Optional[str], text: str) -> Optional[str]:
    """A finish name only if the vendor's text uses it."""
    if not name or not name.strip():
        return None
    return name.strip() if name.strip().lower() in text.lower() else None


def resolve(
    answer: Answer, product: dict, n_images: int, text: Optional[str] = None
) -> tuple[dict, list[str]]:
    """The answer as product fields, in vocabulary ids, and what was dropped.
    ``text`` is the vendor's text: finish names it doesn't contain are dropped."""
    from furnish_common.colors import is_hex, normalize_hex, vocabulary

    v = vocabulary()
    dropped: list[str] = []

    roles: list[Optional[str]] = [None] * n_images
    for r in answer.image_roles:
        if 0 <= r.index < n_images:
            roles[r.index] = r.role
        else:
            dropped.append(f"role for image {r.index}, which doesn't exist")

    styles: dict[str, float] = {}
    for s in answer.styles:
        sid = v.resolve("styles", s.id)
        if not sid:
            dropped.append(f"unknown style {s.id!r}")
            continue
        conf = round(min(max(float(s.confidence), 0.0), 1.0), 2)
        if conf > 0:
            styles[sid] = max(conf, styles.get(sid, 0))
    styles_out = [
        {"id": k, "confidence": c}
        for k, c in sorted(styles.items(), key=lambda kv: -kv[1])
    ]

    parts, seen = [], set()
    for c in answer.colour_parts:
        name = (c.part or "").strip().lower()
        if not name or name in seen or not is_hex(c.hex) or not c.coverage > 0:
            dropped.append(f"colour part {c.part!r} ({c.hex}, {c.coverage})")
            continue
        seen.add(name)
        part = {
            "part": name,
            "hex": normalize_hex(c.hex),
            "coverage": min(c.coverage, 1),
        }
        finish = c.finish_name if text is None else _grounded(c.finish_name, text)
        if c.finish_name and not finish:
            dropped.append(f"finish name {c.finish_name!r} isn't in the vendor's text")
        if finish:
            part["finishName"] = finish
        parts.append(part)
    total = sum(p["coverage"] for p in parts)
    if total > 1:
        for p in parts:
            p["coverage"] = p["coverage"] / total
    for p in parts:
        p["coverage"] = max(round(p["coverage"], 3), 0.001)

    materials = []
    for m in answer.material_parts:
        name = (m.part or "").strip().lower()
        mid = v.resolve("materials", m.material)
        if name not in seen or not mid:
            dropped.append(f"material {m.material!r} for part {m.part!r}")
            continue
        out: dict[str, Any] = {"part": name, "material": mid}
        if m.detail:
            out["detail"] = m.detail
        finish = m.finish_name if text is None else _grounded(m.finish_name, text)
        if finish:
            out["finishName"] = finish
        if mid == "wood":
            species = v.resolve("species", m.species) if m.species else None
            if m.species and not species:
                dropped.append(f"unknown species {m.species!r}")
            if m.construction:
                out["construction"] = m.construction
            if species and m.construction:
                out["species"] = species
            elif species:
                dropped.append(f"species {species!r} without a construction")
        materials.append(out)

    fields: dict[str, Any] = {
        "roles": roles,
        "styles": styles_out,
        "color": {"parts": parts, "source": "model", "reviewed": False}
        if parts
        else None,
        "materials": materials,
    }

    if not product.get("furnitureType") and answer.furniture_type:
        ftype = v.resolve("furnitureTypes", answer.furniture_type)
        if ftype:
            fields["furnitureType"] = ftype
        else:
            dropped.append(f"unknown furniture type {answer.furniture_type!r}")
    if not product.get("rooms") and answer.rooms:
        rooms = [r for r in (v.resolve("rooms", x) for x in answer.rooms) if r]
        if rooms:
            fields["rooms"] = list(dict.fromkeys(rooms))
        if len(rooms) < len(answer.rooms):
            dropped.append(f"unknown rooms in {answer.rooms}")

    fields["pictured"] = None
    if answer.pictured_variant:
        names = {x["name"].lower(): x["name"] for x in product.get("variants") or []}
        name = names.get(answer.pictured_variant.strip().lower())
        if name:
            fields["pictured"] = name
        else:
            dropped.append(f"pictured variant {answer.pictured_variant!r} isn't listed")
    return fields, dropped


def merge(
    product: dict, fields: dict, images: list[ImageIn], model: str
) -> tuple[dict, list[str]]:
    """The product with Enrich's fields; image order puts a lifestyle (else
    product) shot first. Returns it with any notes about what was left out."""
    from furnish_common.colors import problems as colour_problems
    from furnish_common.product_models import Product

    notes: list[str] = []
    p = json.loads(json.dumps(product))
    vendor, pid = p["source"]["vendorName"], p["id"]
    ext = {"image/webp": "webp", "image/png": "png", "image/gif": "gif"}

    entries = []
    for i, (im, role) in enumerate(
        zip(p.get("images") or [], fields["roles"], strict=False)
    ):
        entry = dict(im)
        if role:
            entry["role"] = role
        if i < len(images):
            entry["sha256"] = images[i].sha256 or None
            entry["_ext"] = ext.get(images[i].media_type, "jpg")
        entries.append(entry)
    lead = next(
        (
            i
            for role in MAIN_ROLES
            for i, e in enumerate(entries)
            if e.get("role") == role
        ),
        None,
    )
    if lead:
        entries.insert(0, entries.pop(lead))
    for n, e in enumerate(entries):
        e["url"] = f"images/{vendor}/{pid}/image_{n}.{e.pop('_ext', 'jpg')}"
    p["images"] = entries

    p["styles"] = fields["styles"]
    if fields.get("color"):
        p["color"] = fields["color"]
    p["materials"] = fields["materials"]
    for k in ("furnitureType", "rooms"):
        if fields.get(k):
            p[k] = fields[k]
    for variant in p.get("variants") or []:
        variant.pop("pictured", None)
        if variant["name"] == fields.get("pictured"):
            variant["pictured"] = True
    if any("pictured variant" in x for x in colour_problems(p)):
        notes.append("pictured variant doesn't match the measured colours: unset")
        for variant in p.get("variants") or []:
            variant.pop("pictured", None)
    p.setdefault("ml", {})
    p["ml"]["modelVersion"] = model  # the prompt version is in the gold record
    return Product.model_validate(p).model_dump(mode="json", exclude_none=True), notes
