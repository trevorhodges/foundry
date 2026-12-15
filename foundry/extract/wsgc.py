"""West Elm and Pottery Barn product pages (the Williams-Sonoma platform).

Where each field comes from:

- JSON-LD ``Product`` or ``ProductGroup``: name, description, gallery
  (``image``), category path, ``productID`` (the page's slug: item_number),
  and SKUs with price and stock: ``offers`` (a list, or an ``AggregateOffer``
  with ``lowPrice``/``highPrice``) or ``hasVariant`` (variants with their own
  offer, images and colour; the page lists at most 10).
- JSON-LD ``BreadcrumbList``: breadcrumbs.
- HTML, by ``data-test-id``: the dimensions table (``product-dimensions-data``,
  label/value rows) and the Details accordion (features), first occurrence only;
  later ones belong to recommended products.

Not read (ING-034): the size and fabric pickers. Their markup differs between
simple pages, multi-buy sets and the guided configurator; only JSON-LD's
variants are kept. Prices beyond the 10 listed SKUs are missed.
"""

from __future__ import annotations

import html as htmllib
import re
from html.parser import HTMLParser

from foundry.extract.structured import json_ld, ld_of_type
from foundry.extract.text import without_prop65
from foundry.records import (
    Crumb,
    Image,
    Offer,
    Option,
    OptionGroup,
    Spec,
    Variant,
    VendorRecord,
)

PARSER_VERSION = "wsgc-4"

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
         "meta", "source", "track", "wbr"}  # fmt: skip
_BLOCK = {"p", "div", "br", "li", "ul", "ol", "tr", "h1", "h2", "h3", "h4", "h5",
          "section", "dt", "dd", "table", "label"}  # fmt: skip


class WsgcParseError(ValueError):
    pass


class _Sections(HTMLParser):
    """Text, one line per block, of every element with a wanted data-test-id,
    in page order (an element nested in one with the same id isn't repeated)."""

    def __init__(self, wanted: set[str]):
        super().__init__(convert_charrefs=True)
        self.wanted = set(wanted)
        self.open: list[list] = []  # [test id, parts, depth]
        self.found: dict[str, list[str]] = {}

    def handle_starttag(self, tag, attrs):
        if tag in _VOID:
            if tag == "br":
                for s in self.open:
                    s[1].append("\n")
            return
        for s in self.open:
            s[2] += 1
            if tag in _BLOCK:
                s[1].append("\n")
        tid = dict(attrs).get("data-test-id")
        if tid in self.wanted:
            if not any(s[0] == tid for s in self.open):
                self.open.append([tid, [], 1])

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        for s in list(self.open):
            if tag in _BLOCK:
                s[1].append("\n")
            s[2] -= 1
            if s[2] == 0:
                self.open.remove(s)
                self.found.setdefault(s[0], []).append(_tidy("".join(s[1])))

    def handle_data(self, data):
        for s in self.open:
            s[1].append(data)


def _tidy(text: str) -> str:
    lines = (re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n"))
    return "\n".join(ln for ln in lines if ln)


def _sections(html: str, wanted: set[str]) -> dict[str, list[str]]:
    p = _Sections(wanted)
    p.feed(html)
    p.close()
    return p.found


def _clean(value) -> str | None:
    if value is None:
        return None
    text = htmllib.unescape(str(value)).strip()
    return re.sub(r"\s+", " ", text) or None


def _money(value) -> str | None:
    if value is None or value == "":
        return None
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return _clean(value)


def _availability(value) -> str | None:
    """schema.org/InStock -> InStock, in the vendor's (schema.org's) words."""
    text = _clean(value)
    return text.rsplit("/", 1)[-1] if text else None


def _images(value) -> list[str]:
    urls = value if isinstance(value, list) else [value] if value else []
    out: list[str] = []
    for u in urls:
        u = u.get("url") if isinstance(u, dict) else u
        if isinstance(u, str) and u.startswith("http") and u not in out:
            out.append(u)
    return out


def _offer_of(o: dict) -> Offer:
    return Offer(
        price=_money(o.get("price")),
        currency=_clean(o.get("priceCurrency")),
        availability=_availability(o.get("availability")),
    )


# Link text inside the dimensions table, not part of a value
_LINKS = {"how to measure for delivery", "how to measure"}


def _dimension_rows(text: str | None) -> list[Spec]:
    """'Overall:\\n24"diam. x 13"h\\nProduct weight:\\n46 lbs.' -> rows. A label
    is a line ending in ':'; its value is the lines up to the next label."""
    rows: list[Spec] = []
    label, values = None, []
    for line in (text or "").split("\n"):
        if line.endswith(":") and len(line) < 60:
            if label and values:
                rows.append(Spec(name=label, value=" ".join(values)))
            label, values = line[:-1].strip(), []
        elif label and line.casefold() not in _LINKS:
            values.append(line)
    if label and values:
        rows.append(Spec(name=label, value=" ".join(values)))
    return rows


def _details(accordions: list[str]) -> list[str]:
    """The lines of the accordion headed "Details" (the first one: later ones
    belong to other products on the page)."""
    for text in accordions:
        lines = text.split("\n")
        if lines and lines[0].lower() == "details":
            return [
                ln for ln in lines[1:] if ln.lower() not in ("see more.", "see more")
            ]
    return []


def _without_prop65_lines(lines: list[str]) -> list[str]:
    """Feature lines with the Prop 65 warning taken out (a line that was only
    the warning goes)."""
    return [t for t in (without_prop65(ln) for ln in lines) if t]


def parse(page: bytes, url: str) -> VendorRecord:
    """A West Elm or Pottery Barn product page's facts. Pure: no I/O, no clock."""
    html = page.decode("utf-8", errors="replace")
    ld = json_ld(html)
    product = next(
        iter(ld_of_type(ld, "ProductGroup") + ld_of_type(ld, "Product")), None
    )
    if product is None:
        raise WsgcParseError("no JSON-LD Product or ProductGroup")
    vendor = "potterybarn" if "potterybarn.com" in url else "westelm"
    warnings: list[str] = []

    variants: list[Variant] = []
    for v in product.get("hasVariant") or []:
        if not isinstance(v, dict) or not v.get("sku"):
            continue
        offer = v.get("offers") if isinstance(v.get("offers"), dict) else {}
        options = (
            [Option(name="Color", value=_clean(v["color"]))] if v.get("color") else []
        )
        variants.append(
            Variant(
                sku=str(v["sku"]),
                title=_clean(v.get("name")),
                options=options,
                offer=_offer_of(offer) if offer else None,
                images=[
                    Image(url=u, position=i, variant_sku=str(v["sku"]))
                    for i, u in enumerate(_images(v.get("image")))
                ],
            )
        )
    offers = product.get("offers")
    listed = []
    low = high = None
    if isinstance(offers, dict) and offers.get("@type") == "AggregateOffer":
        listed = offers.get("offers") or []
        low, high = offers.get("lowPrice"), offers.get("highPrice")
    elif isinstance(offers, dict):
        listed = [offers]
    elif isinstance(offers, list):
        listed = offers
    if not variants:
        for o in listed:
            if isinstance(o, dict) and o.get("sku"):
                variants.append(Variant(sku=str(o["sku"]), offer=_offer_of(o)))

    prices = [
        float(v.offer.price)
        for v in variants
        if v.offer and v.offer.price and re.fullmatch(r"\d+(\.\d+)?", v.offer.price)
    ]
    low = low if low is not None else (min(prices) if prices else None)
    high = high if high is not None else (max(prices) if prices else None)
    stock = [v.offer.availability for v in variants if v.offer and v.offer.availability]
    if not stock:
        stock = [
            _availability(o.get("availability")) for o in listed if isinstance(o, dict)
        ]
    availability = "InStock" if "InStock" in stock else (stock[0] if stock else None)
    currency = next(
        (v.offer.currency for v in variants if v.offer and v.offer.currency), None
    )
    if low is None:
        warnings.append("no price")
    offer = Offer(
        price=_money(low), currency=currency or "USD", availability=availability
    )

    colours = []
    for v in variants:
        for o in v.options:
            if o.value and o.value not in colours:
                colours.append(o.value)
    options = [OptionGroup(name="Color", values=colours)] if colours else []

    crumbs = []
    for bc in ld_of_type(ld, "BreadcrumbList")[:1]:
        for item in bc.get("itemListElement") or []:
            target = item.get("item")
            name = item.get("name") or (
                target.get("name") if isinstance(target, dict) else None
            )
            link = target.get("@id") if isinstance(target, dict) else target
            if _clean(name):
                crumbs.append(
                    Crumb(
                        name=_clean(name), url=link if isinstance(link, str) else None
                    )
                )

    found = _sections(
        html,
        {
            "product-dimensions-data",
            "accordion-item-0",
            "productDetails-component-dream",
        },
    )
    specs = _dimension_rows(
        next(iter(found.get("product-dimensions-data") or []), None)
    )
    if not specs:
        warnings.append("no dimensions table")
    # No price range row: each variant has its price, and spec rows feed
    # Enrich's cache key, which must not change with prices.
    hidden: list[Spec] = []

    images = [
        Image(url=u, position=i) for i, u in enumerate(_images(product.get("image")))
    ]
    if not images:
        warnings.append("no images")
    item = _clean(product.get("productID"))
    if not item:
        raise WsgcParseError("no productID")
    category = _clean(product.get("category"))
    return VendorRecord(
        vendor=vendor,
        url=_clean(product.get("url")) or url,
        item_number=item,
        title=_clean(product.get("name")),
        identifiers={"productID": item},
        breadcrumbs=crumbs,
        categories=[category.replace(" > ", "|")] if category else [],
        offer=offer,
        description_text=without_prop65(_clean(product.get("description"))),
        features=_without_prop65_lines(
            _details(found.get("accordion-item-0") or [])
            or [
                ln
                for ln in next(
                    iter(found.get("productDetails-component-dream") or []), ""
                ).split("\n")
                if ln
            ][:60]
        ),
        specs=specs,
        hidden_specs=hidden,
        options=options,
        variants=variants,
        images=images,
        warnings=warnings,
    )
