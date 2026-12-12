"""MCP tools for locally observed vehicle details, images, and market samples."""
import asyncio
from typing import Annotated, Literal

from mcp_types import CallToolResult
from pydantic import Field

from .apps import READ, Structured, register_app
from .automotive import Comparison, compare
from .career import Identifier
from .career_tools import Count, Days, IDs, QUERY
from .models import CarSource, Model
from .storage import since

ImageIDs = Annotated[list[Identifier], Field(min_length=1, max_length=6)]


class CarLink(Model):
    source: CarSource
    url: str = Field(max_length=4096)


def register_cars(server, context):
    async def get_car_details_batch(listings: Annotated[list[CarLink], Field(min_length=1, max_length=8)], ctx,
                                    mode: Literal["live", "cache", "prefer_cache"] = "live"):
        """Read and store complete public vehicle records. A failed listing keeps its own status."""
        state = ctx.request_context.lifespan_context
        results = []
        deadline = asyncio.get_running_loop().time() + 55
        for listing in listings:
            try:
                async with asyncio.timeout_at(deadline):
                    result = await state.automotive.detail(state.connectors[listing.source], listing.url, photos=True, mode=mode)
            except TimeoutError:
                result = {"status": "timeout"}
            results.append({"source": listing.source, **result})
        return {"results": results}

    async def get_listing_images(listing_id: Identifier, ctx, refresh: bool = False):
        """Return ordered registered references for one known vehicle. Refresh optionally reads its detail page."""
        state = ctx.request_context.lifespan_context
        row = await asyncio.to_thread(state.store.get, listing_id)
        if not row or row["kind"] != "car":
            return {"status": "not_found", "images": []}
        adapter = state.connectors[row["source"]]
        if not hasattr(adapter, "image_urls"):
            return {"status": "image_unavailable", "images": []}
        images = await asyncio.to_thread(state.media.refs, listing_id)
        if refresh or not images:
            report = await state.automotive.detail(adapter, row["url"], photos=True)
            if report["status"] != "ok":
                return {"status": "partial" if images else report["status"], "images": images, "live_error": report}
            images = report["images"]
        return {"status": "ok" if images else "image_unavailable", "images": images,
                "listing_id": listing_id, "canonical_url": row["canonical_url"]}

    async def get_image(image_id: Identifier, ctx, thumbnail: bool = False):
        """Return actual raster bytes for one registered photograph."""
        return await ctx.request_context.lifespan_context.media.batch([image_id], thumbnail)

    async def get_images_batch(image_ids: ImageIDs, ctx, thumbnail: bool = False):
        """Return up to six registered photographs in order, within a shared byte budget."""
        return await ctx.request_context.lifespan_context.media.batch(image_ids, thumbnail)

    async def show_gallery(listing_id: Identifier, ctx):
        """Open an interactive gallery for a known vehicle. Results include ordered references."""
        return await get_listing_images(listing_id, ctx)

    async def get_car_price_history(listing_id: Identifier, ctx):
        """Read changes in observed asking prices, retaining their original currency."""
        store = ctx.request_context.lifespan_context.store
        row = await asyncio.to_thread(store.get, listing_id)
        if not row or row["kind"] != "car":
            return {"status": "not_found"}
        history = await asyncio.to_thread(store.history, listing_id)
        prices = []
        last = None
        for item in history:
            pair = item["price"], item["currency"]
            if pair[0] is not None and pair[1] and pair != last:
                prices.append({"observed_at": item["fetched_at"], "price_original": pair[0], "currency_original": pair[1],
                               "price_eur": item.get("price_eur"), "exchange_rate": item.get("exchange_rate"),
                               "exchange_rate_date": item.get("exchange_rate_date"), "listing_status": item["listing_status"]})
                last = pair
        current = [p["price_original"] for p in prices if p["currency_original"] == row["currency"]]
        first, final = (current[0], current[-1]) if current else (None, None)
        delta = final - first if current else None
        return {"status": "ok" if prices else "empty", "observations": prices, "observation_count": len(prices),
                "currency": row["currency"], "first_price": first, "current_price": row["price"],
                "lowest_price": min(current) if current else None, "highest_price": max(current) if current else None,
                "absolute_change": delta, "percent_change": round(100 * delta / first, 2) if first else None,
                "first_seen_at": row["first_seen_at"], "last_seen_at": row["last_seen_at"]}

    async def get_new_car_listings(ctx, days: Days = 7, limit: Count = 30):
        """Read vehicles first observed within the requested time window."""
        return {"items": await asyncio.to_thread(ctx.request_context.lifespan_context.store.listings, "car",
                                                 after=since(days * 86400), field="first_seen", limit=limit)}

    async def compare_car_market(listing_id: Identifier, comparison: Comparison, ctx):
        """Compare locally observed asking prices in the same currency using explicit comparable filters."""
        return await asyncio.to_thread(compare, ctx.request_context.lifespan_context.store, listing_id, comparison)

    async def get_similar_cars(listing_id: Identifier, comparison: Comparison, ctx):
        """Find comparable vehicles in recently observed complete records."""
        result = await compare_car_market(listing_id, comparison, ctx)
        return {key: result[key] for key in ("status", "sample_size", "comparable_listings", "comparison_filters",
                                            "excluded_records", "truncated") if key in result}

    async def show_market_comparison(listing_id: Identifier, comparison: Comparison, ctx):
        """Display a comparable asking-price sample in an MCP App."""
        return await compare_car_market(listing_id, comparison, ctx)

    async def get_car_listing_sources(listing_id: Identifier, ctx):
        """Return verified full-VIN matches and possible duplicates with their evidence."""
        store = ctx.request_context.lifespan_context.store
        target = await asyncio.to_thread(store.get, listing_id)
        if not target or target["kind"] != "car":
            return {"status": "not_found"}
        rows = await asyncio.to_thread(store.listings, "car", limit=2000)
        related = []
        fields = ("make", "model", "year", "mileage_km", "engine_displacement_cc", "color_normalized")
        for row in rows:
            if row["listing_id"] == listing_id or row["source"] == target["source"]:
                continue
            if target["vin"] and row["vin"]:
                if target["vin"] == row["vin"]:
                    related.append({"item": row, "match": "full_vin", "evidence": ["vin"]})
                continue
            if all(row.get(field) is not None and str(row[field]).casefold() == str(target[field]).casefold() for field in fields):
                related.append({"item": row, "match": "possible_duplicate", "evidence": list(fields)})
        return {"status": "ok", "listing": target, "related": related[:30], "truncated": len(related) > 30 or len(rows) == 2000}

    async def show_car_cards(listing_ids: IDs, ctx,
                             sort_by: Literal["price", "year", "mileage", "observation"] = "observation"):
        """Display stored car cards with official listing links and observation times."""
        state = ctx.request_context.lifespan_context
        items = []
        for key in dict.fromkeys(listing_ids):
            row = await asyncio.to_thread(state.store.get, key)
            if row and row["kind"] == "car":
                images = await asyncio.to_thread(state.media.refs, key)
                items.append({**row, "cover_image_id": images[0]["image_id"] if images else None})
        field = {"price": "price", "year": "year", "mileage": "mileage_km", "observation": "last_seen_at"}[sort_by]
        if sort_by == "price":
            items.sort(key=lambda row: (row["price"] is None, row["currency"] or "", row["price"] or 0))
        else:
            items.sort(key=lambda row: (row[field] is not None, row[field]), reverse=True)
        return {"items": items}

    ui = {show_gallery: "car-gallery", show_car_cards: "car-explorer", show_market_comparison: "market-comparison"}
    writes = {get_car_details_batch, get_listing_images, get_image, get_images_batch, show_gallery}
    for fn in (get_car_details_batch, get_listing_images, get_image, get_images_batch, show_gallery, get_car_price_history,
               get_new_car_listings, compare_car_market, get_similar_cars, show_market_comparison,
               get_car_listing_sources, show_car_cards):
        fn.__annotations__["ctx"] = context
        fn.__annotations__["return"] = Annotated[CallToolResult, Structured] if fn in {get_image, get_images_batch} else Structured
        server.tool(annotations=QUERY if fn in writes else READ, meta=register_app(server, ui[fn]) if fn in ui else None)(fn)
