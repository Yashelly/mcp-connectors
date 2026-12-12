"""Observed asking prices and bounded vehicle filtering and comparisons."""
import asyncio
from collections import Counter
import os
import re
import statistics
from urllib.parse import urlsplit

from pydantic import Field

from .errors import ConnectorError
from .models import CarListing, CarSearch, Model, SearchResult, SourceError
from .rates import convert
from .storage import since, stable_id

SOURCE_STATUS = {
    "auto24": ("blocked", "Public car search returned a security challenge"),
    "mobile": ("blocked", "Public car search returned HTTP 403"),
}
DETAIL_FIELDS = {
    "autoplius": {"body_types", "drivetrains", "colors", "vin", "has_images"},
    "autogidas": set(),
    "ss": {"body_types", "colors", "vin", "has_images"},
    "otomoto": {"body_types", "drivetrains", "colors", "vin", "has_images"},
    "autoscout24": {"body_types", "drivetrains", "colors", "has_images"},
}
DETAIL_RANGES = {"power_kw_from", "power_kw_to", "engine_cc_from", "engine_cc_to"}
ALIASES = {
    "body_type": {"hečbekas": "hatchback", "universalas": "wagon", "universāls": "wagon", "kombi": "wagon",
                  "sedanas": "sedan", "kupė": "coupe", "coupé": "coupe", "visureigis / krosoveris": "suv",
                  "vienatūris": "minivan"},
    "drivetrain": {"priekiniai": "fwd", "galiniai": "rwd", "visi varantys (4x4)": "awd",
                   "przedni": "fwd", "tylny": "rwd", "4x4 (stały)": "awd", "4x4": "awd"},
    "fuel": {"dyzelinas": "diesel", "dīzelis": "diesel", "benzinas": "petrol", "benzīns": "petrol", "gasoline": "petrol",
             "benzyna": "petrol", "elektra": "electric", "elektryczny": "electric"},
    "transmission": {"automatinė": "automatic", "mechaninė": "manual", "automatyczna": "automatic",
                     "manualna": "manual", "automāts": "automatic", "manuāla": "manual"},
    "color": {"juoda": "black", "melna": "black", "czarny": "black", "pilka": "grey", "szary": "grey",
              "mėlyna / žydra": "blue", "niebieski": "blue", "balta": "white", "biały": "white"},
}
MULTI = {"body_types": "body_type", "drivetrains": "drivetrain", "transmissions": "transmission",
         "fuel_types": "fuel", "colors": "color"}
RANGES = {"price": "price", "year": "year", "mileage": "mileage_km", "power_kw": "engine_power_kw",
          "engine_cc": "engine_displacement_cc"}


def canonical(field, value):
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip().casefold()
    if field in {"transmission", "color"}:
        value = re.sub(r" (?:\d+ ātrumi|metālika)$", "", value)
    return ALIASES.get(field, {}).get(value, value)


def listing_id(car: CarListing) -> tuple[str, str]:
    path = urlsplit(car.url).path
    pattern = {"autoplius": r"-(\d+)\.html$", "autogidas": r"-(\d+)\.html$",
               "ss": r"/([a-z]+)\.html$", "otomoto": r"-ID([A-Za-z0-9]+)\.html$",
               "autoscout24": r"-([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$"}[car.source]
    match = re.search(pattern, path)
    return stable_id(car.source, match[1] if match else path), match[1] if match else path


def record(car, detail=False):
    key, original = listing_id(car)
    provenance = {name: "published" for name in ("price", "fuel", "mileage_km", "vin", "engine",
                                               "color", "body_type", "drivetrain", "transmission")
                  if getattr(car, name) is not None}
    if car.make and car.model:
        provenance["make_model"] = "published" if car.published_make_model else "title_or_category"
    return {**car.model_dump(), "listing_id": key, "source_listing_id": original, "canonical_url": car.url,
            "detail_level": "detail" if detail else "summary", "listing_status": "active",
            "price_original": car.price, "currency_original": car.currency,
            "price_eur": car.price if car.currency == "EUR" else None,
            "exchange_rate": None, "exchange_rate_date": None, "exchange_rate_provider": None,
            "exterior_color": car.color, "color_normalized": canonical("color", car.color),
            "engine_description": car.engine, "fuel_type": canonical("fuel", car.fuel),
            "published_at": car.date_posted, "updated_at": None, "cover_image_id": None,
            "generation": None, "city": car.city, "seller_type": car.seller_type,
            "equipment": car.equipment, "condition_raw": car.condition_raw,
            "field_provenance": provenance}


def requested(options):
    return [k for k, v in options.model_dump().items() if k not in
            {"limit", "page", "max_pages", "include_unknown", "mode"} and v not in (None, "", [])]


def evaluate(car, options, filters):
    unknown = False
    for field in filters:
        value = getattr(options, field)
        if field in MULTI:
            attribute = MULTI[field]
            actual = canonical(attribute, getattr(car, attribute))
            ok = actual in {canonical(attribute, item) for item in value} if actual else None
        elif field in {"make", "model", "price_currency", "vin"}:
            attribute = "currency" if field == "price_currency" else field
            actual = getattr(car, attribute)
            ok = actual.casefold() == value.casefold() if actual else None
        elif field == "query":
            ok = value.casefold() in car.title.casefold()
        elif field == "has_images":
            ok = (car.image_count > 0) == value if car.image_count is not None else None
        else:
            name, bound = field.rsplit("_", 1)
            n = getattr(car, RANGES[name])
            if name == "price" and car.currency != (options.price_currency or "EUR"):
                ok = False if car.currency else None
            else:
                ok = (n >= value if bound == "from" else n <= value) if n is not None else None
        if ok is False:
            return False, unknown
        if ok is None:
            unknown = True
    return options.include_unknown or not unknown, unknown


class Comparison(Model):
    same_make: bool = True
    same_model: bool = True
    same_body_type: bool = True
    same_fuel_type: bool = True
    same_drivetrain: bool = True
    same_transmission: bool = True
    year_tolerance: int = Field(default=2, ge=0, le=10)
    mileage_tolerance_km: int = Field(default=40000, ge=0, le=250000)
    countries: list[str] = Field(default_factory=lambda: ["LT", "LV", "EE", "PL"], max_length=10)
    max_snapshot_age_hours: int = Field(default=72, ge=1, le=720)
    engine_tolerance_cc: int = Field(default=300, ge=0, le=5000)
    power_tolerance_kw: int = Field(default=30, ge=0, le=500)
    currency: str | None = Field(default=None, pattern=r"^EUR$")


def sample_stats(prices):
    ordered = sorted(prices)
    if not ordered:
        return {}
    quartiles = statistics.quantiles(ordered, n=4, method="inclusive") if len(ordered) > 1 else [ordered[0]] * 3
    return {"minimum_price": ordered[0], "maximum_price": ordered[-1], "median_price": statistics.median(ordered),
            "mean_price": round(statistics.mean(ordered), 2), "percentile_25": quartiles[0], "percentile_75": quartiles[2]}


def compare(store, key, settings):
    row = store.get(key)
    if not row or row["kind"] != "car":
        return {"status": "not_found"}
    fields = {f for enabled, f in ((settings.same_make, "make"), (settings.same_model, "model"),
                                    (settings.same_body_type, "body_type"), (settings.same_fuel_type, "fuel"),
                                    (settings.same_drivetrain, "drivetrain"),
                                    (settings.same_transmission, "transmission")) if enabled}
    cut = since(settings.max_snapshot_age_hours * 3600)
    if row.get("detail_fetched_at", "") < cut:
        return {"status": "unverified", "assessment": "target_detail_is_stale_or_missing", "sample_size": 0,
                "comparison_filters": settings.model_dump(), "data_freshness": {"cutoff": cut,
                "target_last_seen_at": row["last_seen_at"]}, "comparable_listings": []}
    excluded = Counter()
    accepted = []
    seen_vins = {row["vin"]} if row["vin"] else set()
    candidates = store.listings("car", limit=5001)
    target_currency = settings.currency or row["currency"]
    price_field = "price_eur" if settings.currency == "EUR" else "price"
    for car in candidates[:5000]:
        if car["listing_id"] == key:
            continue
        if car["last_seen_at"] < cut or car.get("detail_fetched_at", "") < cut:
            excluded["stale_or_summary"] += 1
            continue
        if (settings.currency is None and car["currency"] != target_currency) or not car.get(price_field) or not target_currency:
            excluded["price_or_currency"] += 1
            continue
        if car["country"] not in settings.countries or car.get("listing_status") != "active":
            excluded["scope_or_status"] += 1
            continue
        if row.get("condition_raw") and car.get("condition_raw") != row["condition_raw"]:
            excluded["known_condition"] += 1
            continue
        tolerances = [("year", settings.year_tolerance), ("mileage_km", settings.mileage_tolerance_km)]
        tolerances.extend((field, tolerance) for field, tolerance in
                          [("engine_displacement_cc", settings.engine_tolerance_cc),
                           ("engine_power_kw", settings.power_tolerance_kw)] if row.get(field) is not None)
        if any(not row.get(f) or canonical(f, row[f]) != canonical(f, car.get(f)) for f in fields) or any(
                car.get(f) is None or row.get(f) is None or abs(car[f] - row[f]) > tolerance for f, tolerance in tolerances):
            excluded["specifications"] += 1
            continue
        if car["vin"] and car["vin"] in seen_vins:
            excluded["duplicate_vin"] += 1
            continue
        if car["vin"]:
            seen_vins.add(car["vin"])
        accepted.append(car)
    stats = sample_stats([car[price_field] for car in accepted])
    n = len(accepted)
    target_price = row.get(price_field)
    delta = target_price - stats["median_price"] if n and target_price is not None else None
    country = {k: {"sample_size": sum(car["country"] == k for car in accepted),
                   **sample_stats([car[price_field] for car in accepted if car["country"] == k])}
               for k in sorted({car["country"] for car in accepted})}
    return {"status": "ok", "target_price": target_price, "comparison_currency": target_currency,
            "sample_size": n, **stats, "difference_from_median": round(delta, 2) if delta is not None else None,
            "difference_from_median_percent": round(100 * delta / stats["median_price"], 2) if delta is not None else None,
            "assessment": "insufficient_market_evidence" if n < 5 else "limited_comparison" if n < 10 else "descriptive_comparison",
            "comparison_filters": settings.model_dump(), "excluded_records": dict(excluded), "countries": country,
            "source_coverage": dict(Counter(car["source"] for car in accepted)),
            "data_freshness": {"cutoff": cut, "target_last_seen_at": row["last_seen_at"]},
            "comparable_listings": accepted[:30],
            "limitations": ["Published asking prices. Sample is limited to locally observed listings.",
                            "Condition and duplicates without an exposed VIN may be unknown.",
                            "EUR conversion uses the recorded ECB reference rate for each observation."],
            "truncated": len(candidates) > 5000 or n > 30}


class Automotive:
    def __init__(self, store, adapters, media, rates):
        self.store, self.adapters, self.media, self.rates = store, adapters, media, rates
        self.ttl = max(60, min(86400, int(os.getenv("MCP_CAR_TTL_SECONDS", "1800"))))
        self.details_ttl = max(60, min(30 * 86400, int(os.getenv("MCP_CAR_DETAIL_TTL_SECONDS", "21600"))))

    async def detail(self, adapter, url, *, photos=False, mode="live"):
        cache_key = None
        try:
            url = adapter.listing_url(url)
            cache_key = f"detail:{adapter.info.id}:{stable_id(url, photos)}"
            freshness, cached = await asyncio.to_thread(self.store.source, cache_key, self.details_ttl)
            if cached is not None and (mode == "cache" or (mode == "prefer_cache" and not freshness["stale"]
                                                          and freshness["status"] == "ok")):
                return {"status": "partial" if freshness["newer_attempt_failed"] else "ok",
                        **cached, "freshness": {"mode": "cache", **freshness}}
            if mode == "cache":
                return {"status": "unverified", "freshness": {"mode": "cache", **freshness}}
            snap = await adapter.browser.fetch(url, adapter.hosts)
            car = adapter.parse_listing(snap.html, adapter.listing_url(snap.url))
            item = record(car, detail=True)
            if car.currency == "PLN" and car.price is not None:
                item = convert(item, await self.rates.current())
            rows, _ = await asyncio.to_thread(self.store.observe, [item])
            row = rows[0]
            if photos and hasattr(adapter, "image_urls"):
                refs = await asyncio.to_thread(self.media.register, row["listing_id"], car.source, adapter.image_urls(snap.html))
            else:
                refs = []
            result = {"item": row, "images": refs}
            if photos:
                await asyncio.to_thread(self.store.save_source, cache_key, "ok", result)
            return {"status": "ok", **result}
        except ConnectorError as error:
            if cache_key and photos:
                await asyncio.to_thread(self.store.save_source, cache_key, error.detail.code, None)
            return {"status": error.detail.code, "error": error.detail.model_dump(exclude_none=True)}
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            if cache_key and photos:
                await asyncio.to_thread(self.store.save_source, cache_key, "layout_changed", None)
            return {"status": "layout_changed", "error": {"message": "Unexpected vehicle detail structure"}}

    async def search(self, source, options):
        adapter = self.adapters.get(source)
        fields = requested(options)
        if not adapter:
            return SearchResult(source=source, status=SOURCE_STATUS[source][0], requested_filters=fields,
                unsupported_filters=fields, coverage_complete=False, errors=[SourceError(code=SOURCE_STATUS[source][0],
                message=SOURCE_STATUS[source][1])])
        known = DETAIL_FIELDS[source] | (set(MULTI) - {"body_types", "drivetrains", "colors"}) | {
            "make", "model", "query", "price_currency", *(f"{name}_{bound}" for name in RANGES for bound in ("from", "to"))}
        if source == "autogidas":
            known -= {"power_kw_from", "power_kw_to"}
        unsupported = [field for field in fields if field not in known]
        native = [field for field in fields if field in adapter.filters and
                  (not field.startswith("price_") or options.price_currency in (None, "EUR"))]
        if source == "ss" and (options.make or "").casefold() in adapter.make_paths:
            native.append("make")
        post = [field for field in fields if field not in native and field not in unsupported]
        config = options.model_dump(exclude={"mode"})
        cache_key = f"car:{source}:" + stable_id(config)
        fresh, cached = await asyncio.to_thread(self.store.source, cache_key, self.ttl)
        if options.mode == "cache" or (options.mode == "prefer_cache" and cached is not None and not fresh["stale"]
                                       and fresh["status"] in {"ok", "empty"}):
            report = SearchResult.model_validate(cached) if cached is not None else SearchResult(source=source, status="unverified")
            if fresh.get("newer_attempt_failed"):
                report.status = "partial"
            return report.model_copy(update={"freshness": {"mode": "cache", **fresh}})
        scan = options.model_copy(update={"limit": 50 if post else options.limit,
                                          **({f: None for f in ("price_from", "price_to")}
                                             if options.price_currency == "PLN" else {})})
        report = await adapter.search(scan)
        observed = report.items[:]
        chosen = []
        if post and report.items:
            for idx, item in enumerate(report.items):
                if idx < 6 and (source == "otomoto" or any(f in DETAIL_FIELDS[source] | DETAIL_RANGES for f in post)):
                    detail = await self.detail(adapter, item.url)
                    if detail["status"] == "ok":
                        item = CarListing.model_validate({k: detail["item"][k] for k in CarListing.model_fields})
                    else:
                        report.errors.append(SourceError(code=detail["status"], message="Candidate detail could not be read"))
                matched, unknown = evaluate(item, options, post)
                report.unknown_field_count += unknown
                if matched:
                    chosen.append(item)
            report.items = chosen[:options.limit]
            report.truncated = report.truncated or len(chosen) > options.limit
        if report.status in {"ok", "empty"}:
            report.status = ("partial" if report.errors or unsupported or report.unknown_field_count else
                             "ok" if report.items else "partial" if report.has_more or source in {"ss", "otomoto"} else "empty")
        report.requested_filters, report.native_filters_applied = fields, native
        report.post_filters_applied, report.unsupported_filters = post, unsupported
        report.coverage_complete = not (report.has_more or report.truncated or report.errors
                                        or unsupported or report.unknown_field_count or source in {"ss", "otomoto"})
        report.items = [item.model_copy(update={"listing_id": listing_id(item)[0]}) for item in report.items]
        await asyncio.to_thread(self.store.observe, [record(item) for item in observed])
        persist_cache = report.status in {"ok", "empty"} or (report.status == "partial" and bool(report.items))
        await asyncio.to_thread(self.store.save_source, cache_key, report.status,
                                report.model_dump() if persist_cache else None)
        fresh, _ = await asyncio.to_thread(self.store.source, cache_key, self.ttl)
        report.freshness = {"mode": "live", **fresh}
        return report
