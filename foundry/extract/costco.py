"""Costco product pages (www.costco.com/p/-/<slug>/<item>, Next.js App Router).

Sources, in order of trust:

- The flight data's ``productDetailsData``: the product (``productData``), its
  variants (``childCatalogData``, whose ``defining`` attributes are the
  options), the spec table (``descriptive`` attributes), category paths, and
  the price of the selected variant (``priceInfo``).
- The flight data's ``brandfolderAsset`` list: the gallery, as 2400 px JPEGs,
  shown in ``Priority`` order. It covers only the variant the page selected;
  every other variant has one hero image (its ``imageName``).
- JSON-LD ``Product`` (name, brand, sku, rating, stock) and ``BreadcrumbList``.

Colour is read only from variant options and spec rows, never by searching the
page's text (ING-003). The HTML has no gallery ``<img>`` tags at all.
"""

from __future__ import annotations

import re
from typing import Any

from foundry.extract.structured import Flight, find_key, json_ld, ld_of_type
from foundry.extract.text import clean, comments_text, html_to_text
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

VENDOR = "costco"
PARSER_VERSION = "costco-5"

_URL_ITEM = (
    re.compile(r"/p/-/[^/]+/(\d+)"),
    re.compile(r"\.product\.(\d+)\.html"),
)


class CostcoParseError(ValueError):
    pass


def item_number_from_url(url: str) -> str | None:
    for pattern in _URL_ITEM:
        match = pattern.search(url or "")
        if match:
            return match.group(1)
    return None


def parse(page: bytes, url: str) -> VendorRecord:
    """A Costco product page's facts, in Costco's words. Pure: no I/O, no clock."""
    html = page.decode("utf-8", errors="replace")
    flight = Flight.from_html(html)
    details = _product_details(flight)
    if details is None:
        raise CostcoParseError("no productDetailsData in the page's flight data")
    return _Page(html, url, flight, details).record()


def _product_details(flight: Flight) -> dict | None:
    for row in flight.json_rows('"productDetailsData"'):
        for value in find_key(row, "productDetailsData"):
            value = flight.deref(value)
            if isinstance(value, dict) and isinstance(value.get("productData"), dict):
                return value
    return None


def _first_object(localized: Any) -> Any:
    """Costco wraps text in [{"languageKey": "en-US", "object": ...}]."""
    if isinstance(localized, list):
        for entry in localized:
            if (
                isinstance(entry, dict)
                and entry.get("languageKey", "").lower() == "en-us"
            ):
                return entry.get("object")
        if localized and isinstance(localized[0], dict):
            return localized[0].get("object")
    return None


# Costco's own lines in a description: a link to the label PDF, and California's
# Proposition 65 warning. Neither describes the product (owner, 2026-12-14:
# better no description than the warning).
_BOILERPLATE = re.compile(
    r"^(?:product label|prop\.? ?65 warning:?"
    r"|\W*warning:.*(?:state of california|p65warnings).*"
    r"|.*www\.p65warnings\.ca\.gov\W*)$",
    re.I,
)


# A state chemical-disclosure table closes some descriptions; it runs to the end.
_DISCLOSURE = re.compile(
    r"(?:designated chemical disclosure|certain states require the disclosure of"
    r" designated chemicals).*",
    re.I | re.S,
)


def _without_boilerplate(text: str | None) -> str | None:
    if not text:
        return None
    text = _DISCLOSURE.sub("", text)
    kept = [
        ln
        for ln in text.split("\n")
        if ln.strip() and not _BOILERPLATE.match(ln.strip())
    ]
    return "\n".join(kept) or None


def _availability(offer: Any) -> str | None:
    """A schema.org availability's last part: "InStock", "OutOfStock", ..."""
    value = clean(offer.get("availability")) if isinstance(offer, dict) else None
    return value.rsplit("/", 1)[-1] if value else None


def _money(value: Any) -> str | None:
    if value is None or value == "":
        return None
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return clean(value)


def _jpg(url: str | None) -> str | None:
    """Costco serves every gallery asset as .jpg and .avif at the same path;
    the page names some only by their .avif. We keep the JPEG."""
    if not url:
        return None
    url = url.split("?", 1)[0]
    return re.sub(r"\.avif$", ".jpg", url)


class _Page:
    def __init__(self, html: str, url: str, flight: Flight, details: dict):
        self.url = url
        self.flight = flight
        self.details = details
        self.product = details["productData"]
        self.ld = json_ld(html)
        self.ld_product = next(iter(ld_of_type(self.ld, "Product")), {})
        self.warnings: list[str] = list(flight.warnings)
        self.selected = clean(details.get("selectedChildItemNumber"))

    def s(self, value: Any) -> str | None:
        return clean(self.flight.deref(value))

    def obj(self, value: Any) -> dict:
        """A dict, through any flight reference; {} for anything else."""
        value = self.flight.deref(value)
        return value if isinstance(value, dict) else {}

    def record(self) -> VendorRecord:
        desc = _first_object(self.product.get("descriptions")) or {}
        title = clean(self.ld_product.get("name")) or self.s(
            desc.get("shortDescription")
        )
        specs, hidden = self._attributes(self.product)
        brand = clean((self.ld_product.get("brand") or {}).get("name")) or next(
            (sp.value for sp in specs if sp.name == "Brand"), None
        )
        description_html = self.s(desc.get("longDescription"))
        variants = self._variants()
        offer = self._offer()
        for variant in variants:
            if variant.selected:
                variant.offer = offer
        images = self._gallery(len(variants))

        item_number = clean(self.product.get("id"))
        url_item = item_number_from_url(self.url)
        if url_item and item_number and url_item != item_number:
            self.warnings.append(
                f"URL item {url_item} differs from product id {item_number}"
            )

        identifiers = {
            k: v
            for k, v in {
                "sku": clean(self.ld_product.get("sku")),
                "upc": clean(self.product.get("upc")),
                "mf_part_number": self.s(desc.get("mfPartNumber")),
                "vendor_number": clean(self.product.get("vendorNumber")),
            }.items()
            if v
        }
        rating, rating_count = self._rating()
        record = VendorRecord(
            vendor=VENDOR,
            url=self.url,
            item_number=item_number or url_item,
            title=title,
            brand=brand,
            manufacturer=self.s(desc.get("mfName")),
            identifiers=identifiers,
            breadcrumbs=self._breadcrumbs(),
            categories=self._categories(),
            offer=offer,
            rating=rating,
            rating_count=rating_count,
            description_html=description_html,
            description_text=_without_boilerplate(html_to_text(description_html)),
            hidden_description_text=_without_boilerplate(
                comments_text(description_html)
            ),
            features=self._features(desc.get("features")),
            specs=specs,
            hidden_specs=hidden,
            options=_option_groups(variants),
            variants=variants,
            images=images,
        )
        for field in ("title", "breadcrumbs", "images", "description_html"):
            if not getattr(record, field):
                self.warnings.append(f"no {field}")
        if not offer or not offer.price:
            self.warnings.append("no price")
        if len(record.hidden_description_text or "") > 200:
            self.warnings.append("description text is hidden in an HTML comment")
        if description_html and not record.description_text:
            self.warnings.append("description shows no text")
        if len(record.breadcrumbs) < 2:
            self.warnings.append("no breadcrumbs below Home")
        record.warnings = self.warnings
        return record

    def _attributes(self, item: dict) -> tuple[list[Spec], list[Spec]]:
        shown: list[Spec] = []
        hidden: list[Spec] = []
        for attr in _first_object(item.get("productAttributes")) or []:
            if not isinstance(attr, dict) or attr.get("type") != "descriptive":
                continue
            name, value = self.s(attr.get("key")), self.s(attr.get("value"))
            if name and value:
                spec = Spec(name=name, value=value)
                (shown if attr.get("isDisplayable") else hidden).append(spec)
        return shown, hidden

    def _variants(self) -> list[Variant]:
        variants = []
        stock = self.variant_availability()
        for child in self.product.get("childCatalogData") or []:
            sku = clean(child.get("id"))
            if not sku:
                continue
            desc = _first_object(child.get("descriptions")) or {}
            options = [
                Option(name=name, value=value)
                for attr in _first_object(child.get("productAttributes")) or []
                if isinstance(attr, dict) and attr.get("type") == "defining"
                for name, value in [
                    (self.s(attr.get("key")), self.s(attr.get("value")))
                ]
                if name and value
            ]
            specs, _ = self._attributes(child)
            hero = _jpg(self.s(desc.get("imageName")))
            variants.append(
                Variant(
                    sku=sku,
                    options=options,
                    title=self.s(desc.get("shortDescription")),
                    selected=sku == self.selected,
                    offer=Offer(availability=stock[sku]) if sku in stock else None,
                    images=[Image(url=hero, position=0, variant_sku=sku)]
                    if hero
                    else [],
                    specs=specs,
                    identifiers={
                        k: v
                        for k, v in {
                            "upc": clean(child.get("upc")),
                            "mf_part_number": self.s(desc.get("mfPartNumber")),
                        }.items()
                        if v
                    },
                )
            )
        if not variants:
            self.warnings.append("no variants (childCatalogData empty)")
        elif len(variants) > 1 and not any(v.options for v in variants):
            self.warnings.append(
                "variants have no option attributes: only their titles differ"
            )
        elif self.selected and not any(v.selected for v in variants):
            self.warnings.append(
                f"selected item {self.selected} is not among the variants"
            )
        return variants

    def variant_availability(self) -> dict[str, str]:
        """Stock per variant sku, from the JSON-LD hasVariant offers."""
        out = {}
        for v in self.ld_product.get("hasVariant") or []:
            if not isinstance(v, dict):
                continue
            offers = v.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            sku, status = clean(v.get("sku")), _availability(offers)
            if sku and status:
                out[sku] = status
        return out

    def _variants_availability(self) -> str | None:
        """A page with colour variants puts stock on each variant's offer and
        none on the product's: in stock if any variant is, else out of stock."""
        statuses = set(self.variant_availability().values())
        if not statuses:
            return None
        if statuses <= {"OutOfStock", "SoldOut", "Discontinued"}:
            return "OutOfStock"
        return "InStock" if "InStock" in statuses else sorted(statuses)[0]

    def _offer(self) -> Offer | None:
        info = self.obj(self.details.get("priceInfo"))
        shown = self.obj(info.get("displayPrice"))
        ld_offer = self.ld_product.get("offers") or {}
        if isinstance(ld_offer, list):
            ld_offer = ld_offer[0] if ld_offer else {}
        availability = _availability(ld_offer) or self._variants_availability()
        offer = Offer(
            price=_money(shown.get("deliveredPrice") or shown.get("onlinePrice")),
            currency=clean(shown.get("currency")),
            availability=availability,
        )
        reductions = (
            self.obj(info.get("discounts")).get("temporaryPriceReductions") or []
        )
        if reductions:
            cut = reductions[0]
            offer.price = _money(cut.get("reducedPrice")) or offer.price
            offer.regular_price = _money(cut.get("originalPrice"))
            short = ((cut.get("text") or {}).get("shortText") or {}).get("en-US") or {}
            offer.sale_text = self.s(short.get("text"))
            offer.sale_ends = clean(cut.get("reductionEndDate"))
        elif shown.get("aggregatedDiscountAmt"):
            offer.regular_price = _money(shown.get("onlinePrice"))
        if offer.regular_price == offer.price:
            offer.regular_price = None
        if not offer.price:
            offer.price = _money(ld_offer.get("price"))
            offer.currency = offer.currency or clean(ld_offer.get("priceCurrency"))
        if offer.availability is None:
            self.warnings.append("no stock status")
        if not any(offer.model_dump().values()):
            return None
        return offer

    def _gallery(self, n_variants: int) -> list[Image]:
        assets: list = []
        for row in self.flight.json_rows('"brandfolderAsset"'):
            for value in find_key(row, "brandfolderAsset"):
                value = self.flight.deref(value)
                if isinstance(value, list) and value:
                    assets = value
                    break
            if assets:
                break
        found = []
        for index, asset in enumerate(assets):
            if not isinstance(asset, dict):
                continue
            data = ((asset.get("attachments") or {}).get("data")) or []
            attrs = (data[0].get("attributes") if data else None) or {}
            if not str(attrs.get("mimetype", "")).startswith("image/"):
                continue  # videos and documents share the list
            url = _jpg(clean(attrs.get("url")) or clean(attrs.get("cdn_url")))
            if not url:
                continue
            fields = asset.get("customFields") or {}
            try:
                priority = int(fields.get("Priority"))
            except (TypeError, ValueError):
                priority = 10_000
            found.append((priority, index, url, attrs, fields))
        found.sort(key=lambda f: (f[0], f[1]))
        images: list[Image] = []
        seen: set[str] = set()
        for _priority, _, url, attrs, fields in found:
            if url in seen:
                continue
            seen.add(url)
            images.append(
                Image(
                    url=url,
                    position=len(images),
                    width=attrs.get("width"),
                    height=attrs.get("height"),
                    variant_sku=self.selected,
                    swatch=clean(fields.get("Swatch")),
                )
            )
        names = [i.url.rsplit("/", 1)[-1].split("__")[-1] for i in images]
        if len(names) != len(set(names)):
            self.warnings.append("gallery repeats an image file name")
        if n_variants > 1 and images:
            self.warnings.append(
                f"gallery covers only the selected variant; {n_variants - 1} other "
                "variant(s) have one image each"
            )
        return images

    def _breadcrumbs(self) -> list[Crumb]:
        lists = ld_of_type(self.ld, "BreadcrumbList")
        if lists:
            items = [
                i for i in lists[0].get("itemListElement") or [] if isinstance(i, dict)
            ]
            items.sort(key=lambda i: i.get("position", 0))
            crumbs = []
            for item in items:
                target = item.get("item")
                if isinstance(target, dict):
                    name = clean(item.get("name") or target.get("name"))
                    link = clean(target.get("@id") or target.get("url"))
                else:
                    name, link = clean(item.get("name")), clean(target)
                if name:
                    crumbs.append(Crumb(name=name, url=link))
            if crumbs:
                return crumbs
        primary = next(iter(self._categories()), None)
        if primary:
            self.warnings.append(
                "no BreadcrumbList: breadcrumbs from the category path"
            )
            return [Crumb(name=n) for n in ["Home", *primary.split("|")]]
        return []

    def _categories(self) -> list[str]:
        entries = [
            c
            for c in _first_object(self.product.get("categories")) or []
            if isinstance(c, dict)
        ]
        entries.sort(key=lambda c: not c.get("isPrimary"))
        return [n for n in (self.s(c.get("name")) for c in entries) if n]

    def _features(self, raw: Any) -> list[str]:
        text = self.s(raw)
        if not text:
            return []
        return [
            f
            for f in (p.strip().rstrip(";").strip() for p in re.split(r"[;\n]", text))
            if f
        ]

    def _rating(self) -> tuple[str | None, int | None]:
        agg = self.ld_product.get("aggregateRating") or {}
        value, count = agg.get("ratingValue"), agg.get("ratingCount")
        if value is None and self.product.get("ratingCount"):
            value, count = (
                self.product.get("ratingScore"),
                self.product.get("ratingCount"),
            )
        try:
            count = int(count) if count is not None else None
        except (TypeError, ValueError):
            count = None
        return (clean(value) if value is not None else None), count


def _option_groups(variants: list[Variant]) -> list[OptionGroup]:
    groups: dict[str, list[str]] = {}
    for variant in variants:
        for option in variant.options:
            values = groups.setdefault(option.name, [])
            if option.value not in values:
                values.append(option.value)
    return [OptionGroup(name=n, values=v) for n, v in groups.items()]
