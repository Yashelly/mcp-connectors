"""Explicit MCP operations for local saved searches."""
import asyncio

from mcp_types import ToolAnnotations

from .apps import READ, Structured
from .career import Slug
from .career_tools import QUERY, WRITE
from .collection import Watch


def register_collection(server, context):
    async def create_watch(watch: Watch, ctx):
        """Create a local saved search. Recurrence requires an enabled watch and opt-in server collector."""
        return await asyncio.to_thread(ctx.request_context.lifespan_context.collector.save, watch)

    async def update_watch(watch: Watch, ctx):
        """Replace an existing local saved search; use list_watches to inspect it first."""
        return await asyncio.to_thread(ctx.request_context.lifespan_context.collector.save, watch, True)

    async def delete_watch(watch_id: Slug, ctx):
        """Delete a saved search while retaining previously observed listing history."""
        return await asyncio.to_thread(ctx.request_context.lifespan_context.collector.remove, watch_id)

    async def list_watches(ctx):
        """List local searches and their last recorded run outcomes."""
        return {"watches": await asyncio.to_thread(ctx.request_context.lifespan_context.collector.list)}

    async def get_collection_status(ctx):
        """Report whether background collection is enabled and list local run outcomes."""
        collector = ctx.request_context.lifespan_context.collector
        return {"background_enabled": collector.enabled, "watches": await asyncio.to_thread(collector.list)}

    async def run_collection(watch_id: Slug, ctx):
        """Run an existing local search once, even if recurrence is disabled."""
        return await ctx.request_context.lifespan_context.collector.run(watch_id)

    async def get_watch_changes(watch_id: Slug, ctx):
        """Read the latest collection summary and its per-source change counts."""
        watches = await asyncio.to_thread(ctx.request_context.lifespan_context.collector.list)
        watch = next((w for w in watches if w["watch_id"] == watch_id), None)
        return {"status": "ok", "last_result": watch["last_result"]} if watch else {"status": "not_found"}

    operations = {
        create_watch: WRITE, update_watch: WRITE, delete_watch: ToolAnnotations(read_only_hint=False,
            destructive_hint=True, idempotent_hint=True, open_world_hint=False),
        list_watches: READ, get_collection_status: READ, run_collection: QUERY, get_watch_changes: READ,
    }
    for fn, annotations in operations.items():
        fn.__annotations__["ctx"] = context
        fn.__annotations__["return"] = Structured
        server.tool(annotations=annotations)(fn)
