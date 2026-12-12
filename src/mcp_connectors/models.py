"""Public MCP contracts. Missing source values remain null."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Source = Literal["cvbankas", "cvmarket", "cvonline", "autoplius", "autogidas", "ss", "otomoto", "autoscout24"]
JobSource = Literal["cvbankas", "cvmarket", "cvonline"]
CarSource = Literal["autoplius", "autogidas", "ss", "otomoto", "autoscout24"]
Status = Literal["ok", "empty", "partial", "blocked", "network_error", "layout_changed",
                 "invalid_url", "not_found", "unsupported_filter", "timeout", "unverified",
                 "disabled", "image_unavailable", "unsupported_media", "payload_too_large"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Salary(Model):
    minimum: float | None = None
    maximum: float | None = None
    currency: str | None = None
    period: str | None = None
    raw: str | None = None


class JobListing(Model):
    kind: Literal["job"] = "job"
    source: Source
    url: str
    title: str
    company: str | None = None
    location: str | None = None
    salary: Salary | None = None
    description: str | None = None
    requirements: list[str] | None = None
    date_posted: str | None = None


class CarListing(Model):
    kind: Literal["car"] = "car"
    source: Source
    url: str
    title: str
    make: str | None = None
    model: str | None = None
    year: int | None = None
    price: float | None = None
    currency: str | None = None
    price_raw: str | None = None
    mileage_km: int | None = None
    color: str | None = Field(default=None, description="Exterior color as published by the source; null when unavailable.")
    fuel: str | None = None
    transmission: str | None = None
    engine: str | None = None
    location: str | None = None
    description: str | None = None
    date_posted: str | None = None
    body_type: str | None = None
    drivetrain: str | None = None
    first_registration: str | None = None
    engine_displacement_cc: int | None = None
    engine_power_kw: float | None = None
    engine_power_hp: float | None = None
    country: str | None = None
    city: str | None = None
    seller_type: str | None = None
    equipment: list[str] | None = None
    condition_raw: str | None = None
    vin: str | None = None
    vin_masked: str | None = None
    vin_status: str = "unknown"
    published_make_model: bool = False
    image_count: int | None = None
    listing_id: str | None = None


Listing = JobListing | CarListing


class SearchOptions(Model):
    query: str = Field(default="", max_length=200)
    limit: int = Field(default=10, ge=1, le=50, strict=True)
    page: int = Field(default=1, ge=1, le=100, strict=True)
    max_pages: int = Field(default=1, ge=1, le=3, strict=True)


class JobSearch(SearchOptions):
    city: Literal["Vilnius", "Kaunas", "Klaipėda", "Šiauliai", "Panevėžys"] | None = None


class CarSearch(SearchOptions):
    price_from: int | None = Field(default=None, ge=0, le=10000000, strict=True)
    price_to: int | None = Field(default=None, ge=0, le=10000000, strict=True)
    year_from: int | None = Field(default=None, ge=1900, le=2100, strict=True)
    year_to: int | None = Field(default=None, ge=1900, le=2100, strict=True)
    make: str | None = Field(default=None, min_length=1, max_length=80)
    model: str | None = Field(default=None, min_length=1, max_length=80)
    body_types: list[str] = Field(default_factory=list, max_length=12)
    drivetrains: list[str] = Field(default_factory=list, max_length=6)
    transmissions: list[str] = Field(default_factory=list, max_length=8)
    fuel_types: list[str] = Field(default_factory=list, max_length=12)
    colors: list[str] = Field(default_factory=list, max_length=12)
    mileage_from: int | None = Field(default=None, ge=0, le=3000000, strict=True)
    mileage_to: int | None = Field(default=None, ge=0, le=3000000, strict=True)
    power_kw_from: int | None = Field(default=None, ge=0, le=5000, strict=True)
    power_kw_to: int | None = Field(default=None, ge=0, le=5000, strict=True)
    engine_cc_from: int | None = Field(default=None, ge=0, le=20000, strict=True)
    engine_cc_to: int | None = Field(default=None, ge=0, le=20000, strict=True)
    vin: str | None = Field(default=None, pattern=r"^[A-HJ-NPR-Za-hj-npr-z0-9]{17}$")
    has_images: bool | None = None
    price_currency: Literal["EUR", "PLN"] | None = None
    include_unknown: bool = False
    mode: Literal["live", "cache", "prefer_cache"] = "live"

    @model_validator(mode="after")
    def ordered_ranges(self):
        for low, high in ((self.price_from, self.price_to), (self.year_from, self.year_to),
                          (self.mileage_from, self.mileage_to), (self.power_kw_from, self.power_kw_to),
                          (self.engine_cc_from, self.engine_cc_to)):
            if low is not None and high is not None and low > high:
                raise ValueError("Range minimum must not exceed maximum")
        return self


class SourceError(Model):
    code: Status
    message: str
    url: str | None = None
    http_status: int | None = None


class SearchResult(Model):
    source: Source | Literal["auto24", "mobile"]
    status: Status
    items: list[Listing] = Field(default_factory=list)
    pages_fetched: int = 0
    has_more: bool = False
    next_page: int | None = None
    truncated: bool = False
    errors: list[SourceError] = Field(default_factory=list)
    requested_filters: list[str] = Field(default_factory=list)
    native_filters_applied: list[str] = Field(default_factory=list)
    post_filters_applied: list[str] = Field(default_factory=list)
    unsupported_filters: list[str] = Field(default_factory=list)
    unknown_field_count: int = 0
    coverage_complete: bool | None = None
    freshness: dict | None = None


class SearchResponse(Model):
    results: list[SearchResult]


class ListingResult(Model):
    source: Source
    status: Status
    item: Listing | None = None
    error: SourceError | None = None
