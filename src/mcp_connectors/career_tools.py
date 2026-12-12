"""MCP contracts for company search, discovery, and historical observations."""
import asyncio
from typing import Annotated

from mcp_types import ToolAnnotations
from pydantic import Field

from .apps import READ, Structured, register_app
from .career import Board, CareerSearch, Company, Identifier, Label, Slug, detect, https_url
from .errors import ConnectorError
from .storage import since

WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
QUERY = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
Keys = Annotated[list[Label], Field(min_length=1, max_length=12)]
IDs = Annotated[list[Identifier], Field(min_length=1, max_length=20)]
Days = Annotated[int, Field(ge=1, le=90)]
Count = Annotated[int, Field(ge=1, le=100)]


def register_career(server, context):
    async def search_company_jobs(company_id: Label, options: CareerSearch, ctx):
        """Collect public vacancies from one registered employer."""
        return await ctx.request_context.lifespan_context.career.search([company_id], options)

    async def search_companies_jobs(company_ids: Keys, options: CareerSearch, ctx):
        """Collect company-first vacancies and report coverage per recruitment board."""
        return await ctx.request_context.lifespan_context.career.search(company_ids, options)

    async def get_job_details_batch(listing_ids: IDs, ctx):
        """Read complete stored public job records by listing ID."""
        state = ctx.request_context.lifespan_context
        async def detail(key):
            item = await asyncio.to_thread(state.store.get, key)
            if not item or item["kind"] != "job":
                return {"listing_id": key, "status": "not_found", "item": None}
            try:
                async with asyncio.timeout(12):
                    return {"listing_id": key, "status": "ok", "item": await state.career.detail(item)}
            except ConnectorError as error:
                return {"listing_id": key, "status": "partial", "item": item, "error": error.detail.message}
            except TimeoutError:
                return {"listing_id": key, "status": "partial", "item": item, "error": "Job detail budget expired"}
        return {"results": await asyncio.gather(*(detail(key) for key in dict.fromkeys(listing_ids)))}

    async def get_company_career_sources(company_id: Label, ctx):
        """Read recruitment source mappings, including ambiguous company aliases."""
        entry = await asyncio.to_thread(ctx.request_context.lifespan_context.store.company, company_id)
        return entry or {"status": "unverified", "company_id": company_id}

    async def register_career_company(company: Company, ctx):
        """Save an explicit company and its public board mappings to the local registry."""
        try:
            https_url(company.official_website)
            for board in company.boards:
                if board.career_page_url:
                    https_url(board.career_page_url)
                board.evidence, board.verified_at = "manual_registry", None
                if board.provider in {"ashby", "smartrecruiters"} and board.region:
                    return {"status": "unsupported_filter", "message": "Provider has no configured regional public endpoint"}
            if len({board.key for board in company.boards}) != len(company.boards):
                return {"status": "invalid_input", "message": "Duplicate board mappings"}
            await asyncio.to_thread(ctx.request_context.lifespan_context.store.put_company, company.model_dump())
            return {"status": "ok", "company": company.model_dump()}
        except ConnectorError as error:
            return {"status": error.detail.code, "message": error.detail.message}

    async def export_career_registry(ctx):
        """Export the local company registry as JSON-compatible structured results."""
        return {"companies": await asyncio.to_thread(ctx.request_context.lifespan_context.store.companies)}

    async def import_career_registry(companies: Annotated[list[Company], Field(min_length=1, max_length=30)], ctx):
        """Import explicit employer mappings. Each invalid entry retains its own error."""
        results = []
        for company in companies:
            results.append({"company_id": company.company_id, **await register_career_company(company, ctx)})
        return {"results": results}

    async def discover_career_page(name: Label, company_id: Slug, ctx,
                                   official_website: Annotated[str | None, Field(max_length=4096)] = None):
        """Find ATS links from a supplied official website, verify them, and save the mapping."""
        state = ctx.request_context.lifespan_context
        entry = await asyncio.to_thread(state.store.company, company_id)
        if entry and entry.get("status") == "ambiguous":
            return entry
        company = Company.model_validate(entry) if entry else None
        if company and company.company_id != company_id:
            return {"status": "ambiguous", "message": "Specify the registered company ID"}
        if not company and not official_website:
            return {"status": "unverified", "message": "An official employer website is required for discovery"}
        company = company or Company(company_id=company_id, name=name, official_website=official_website)
        if official_website and company.official_website != official_website:
            return {"status": "ambiguous", "message": "Website conflicts with existing registry entry"}
        try:
            return await state.career.discover(company, company.official_website)
        except ConnectorError as error:
            return {"status": error.detail.code, "message": error.detail.message}
        except TimeoutError:
            return {"status": "timeout", "message": "Career discovery budget expired"}

    def detect_ats_provider(url: Annotated[str, Field(max_length=4096)]):
        """Recognize supported ATS URL patterns. Detection alone does not verify company ownership."""
        try:
            board = detect(url)
        except ConnectorError as error:
            return {"status": error.detail.code, "message": error.detail.message}
        return {"status": "unverified", "board": board.model_dump() if board else None}

    async def get_career_source_status(company_id: Label, ctx):
        """Report last observed attempts and cache freshness for an employer's boards."""
        state = ctx.request_context.lifespan_context
        entry = await asyncio.to_thread(state.store.company, company_id)
        if not entry or entry.get("status") == "ambiguous":
            return entry or {"status": "unverified", "company_id": company_id}
        company = Company.model_validate(entry)
        results = []
        for board in company.boards:
            key = f"career:{company.company_id}:{board.key}"
            status, _ = await asyncio.to_thread(state.store.source, key, state.career.ttl)
            results.append({"board": board.key, **status})
        return {"company_id": company.company_id, "boards": results}

    async def get_job_history(listing_id: Identifier, ctx, limit: Count = 30):
        """Read material snapshots of a stored job in observation order."""
        store = ctx.request_context.lifespan_context.store
        items = await asyncio.to_thread(store.history, listing_id, limit)
        return {"status": "ok" if items and items[0]["kind"] == "job" else "not_found",
                "observations": items if items and items[0]["kind"] == "job" else []}

    async def get_new_jobs(ctx, days: Days = 7, limit: Count = 30, company_id: Slug | None = None):
        """Read vacancies first observed within the requested time window."""
        return {"items": await asyncio.to_thread(ctx.request_context.lifespan_context.store.listings, "job",
                                                 company_id=company_id, after=since(days * 86400),
                                                 field="first_seen", limit=limit)}

    async def get_changed_jobs(ctx, days: Days = 7, limit: Count = 30, company_id: Slug | None = None):
        """Read vacancies with material changes within the requested time window."""
        return {"items": await asyncio.to_thread(ctx.request_context.lifespan_context.store.listings, "job",
                                                 company_id=company_id, after=since(days * 86400),
                                                 field="changed_at", limit=limit)}

    async def show_career_cards(listing_ids: IDs, ctx):
        """Display stored vacancy cards in hosts with MCP Apps support."""
        report = await get_job_details_batch(listing_ids, ctx)
        return {"items": [row["item"] for row in report["results"] if row["item"]],
                "missing": [row["listing_id"] for row in report["results"] if not row["item"]]}

    for fn in (search_company_jobs, search_companies_jobs, get_job_details_batch, get_company_career_sources,
               register_career_company, discover_career_page, export_career_registry, import_career_registry, detect_ats_provider,
               get_career_source_status, get_job_history, get_new_jobs, get_changed_jobs, show_career_cards):
        if "ctx" in fn.__code__.co_varnames:
            fn.__annotations__["ctx"] = context
        fn.__annotations__["return"] = Structured
        annotation = WRITE if fn in {register_career_company, discover_career_page, import_career_registry} else (
            QUERY if fn in {search_company_jobs, search_companies_jobs} else READ)
        meta = register_app(server, "career-explorer") if fn == show_career_cards else None
        server.tool(annotations=annotation, meta=meta)(fn)
