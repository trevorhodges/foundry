"""Vendor records: what one stored page says, in the vendor's own words.

Extract writes these (silver); Normalize maps them to ``Product``. Nothing here
is mapped to the vocabulary or reinterpreted: values are kept as the page gives
them, prices included, so a Normalize change never needs a re-extract.
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field

VENDOR_RECORD_SCHEMA = 1


class Crumb(BaseModel):
    name: str
    url: Optional[str] = None


class Spec(BaseModel):
    """One row of the vendor's spec table, labelled exactly as on the page."""

    name: str
    value: str


class Option(BaseModel):
    """One choice a variant makes, such as ("Color", "Dark Gray")."""

    name: str
    value: str


class Offer(BaseModel):
    """Price and stock as the page showed them, at the place it was fetched from.

    Prices are the vendor's strings. ``regular_price`` is set only when the page
    shows a reduction from it.
    """

    price: Optional[str] = None
    regular_price: Optional[str] = None
    currency: Optional[str] = None
    sale_text: Optional[str] = None
    sale_ends: Optional[str] = None
    availability: Optional[str] = None


class Image(BaseModel):
    """An image URL, in page order. Roles are Enrich's job, not Extract's."""

    url: str
    position: int
    width: Optional[int] = None
    height: Optional[int] = None
    # The variant the page shows this image for, when it says
    variant_sku: Optional[str] = None
    # The vendor's own label for the image's swatch or set, as given
    swatch: Optional[str] = None


class Variant(BaseModel):
    sku: str
    options: list[Option] = Field(default_factory=list)
    title: Optional[str] = None
    # True for the variant the page was showing when fetched
    selected: bool = False
    # Price and stock, when the page gives them for this variant
    offer: Optional[Offer] = None
    # Images the page lists for this variant only, in order
    images: list[Image] = Field(default_factory=list)
    specs: list[Spec] = Field(default_factory=list)
    identifiers: dict[str, str] = Field(default_factory=dict)


class OptionGroup(BaseModel):
    """An option name and its values, in the order the page lists them."""

    name: str
    values: list[str]


class VendorRecord(BaseModel):
    schema_version: int = VENDOR_RECORD_SCHEMA
    vendor: str
    url: str
    # The vendor's own number for the product page (Costco: the item number
    # in the URL). Normalize derives the product id from it.
    item_number: Optional[str] = None
    title: Optional[str] = None
    brand: Optional[str] = None
    manufacturer: Optional[str] = None
    # Other vendor identifiers, by the vendor's name for them (sku, upc, ...)
    identifiers: dict[str, str] = Field(default_factory=dict)
    breadcrumbs: list[Crumb] = Field(default_factory=list)
    # The vendor's category paths, "A|B|C", primary first
    categories: list[str] = Field(default_factory=list)
    offer: Optional[Offer] = None
    rating: Optional[str] = None
    rating_count: Optional[int] = None
    description_html: Optional[str] = None
    description_text: Optional[str] = None
    # Description text the vendor's markup carries inside HTML comments
    hidden_description_text: Optional[str] = None
    features: list[str] = Field(default_factory=list)
    specs: list[Spec] = Field(default_factory=list)
    # Attributes in the vendor's product data that the page doesn't display
    hidden_specs: list[Spec] = Field(default_factory=list)
    options: list[OptionGroup] = Field(default_factory=list)
    variants: list[Variant] = Field(default_factory=list)
    # The page's main gallery, in display order
    images: list[Image] = Field(default_factory=list)
    # Anything expected that wasn't found, or that the parser had to skip
    warnings: list[str] = Field(default_factory=list)


class SourceRef(BaseModel):
    """The bronze fetch a record was extracted from (copied from its record)."""

    fetch_id: Optional[str] = None
    url_key: str
    content_sha256: str
    object_key: Optional[str] = None
    fetcher: Optional[str] = None
    started_at: Optional[str] = None
    final_url: Optional[str] = None


class Extracted(BaseModel):
    """One silver extract: a page's record, or why it couldn't be parsed."""

    vendor: str
    parser: str
    parser_version: str
    source: SourceRef
    record: Optional[VendorRecord] = None
    error: Optional[str] = None


class NormalizedRecord(BaseModel):
    """One silver Normalize result for one extracted page.

    ``in_scope`` is True (``product`` holds a validated schema 3 Product),
    False (rejected, ``why`` says what decided it) or None (the page's structure
    can't tell; Enrich decides). ``fields`` holds what Normalize read with
    certainty, in the golden set's field names; missing values are Enrich's.
    """

    vendor: str
    step_version: str
    parser_version: str
    source: SourceRef
    in_scope: Optional[bool] = None
    why: str = ""
    fields: dict[str, Any] = Field(default_factory=dict)
    product: Optional[dict[str, Any]] = None
    problems: list[str] = Field(default_factory=list)
    # What the validation gate's "normalized" stage still finds (Enrich's work)
    gate: list[str] = Field(default_factory=list)
    error: Optional[str] = None
