"""Opt-in collection loop using the server's own browser and SQLite leases."""
import asyncio
from datetime import datetime, UTC, timedelta
import json
import logging
import os
import uuid

from pydantic import Field, model_validator

from .browser import BACKGROUND_FETCH
from .career import CareerSearch, Label, Slug
from .models import CarSearch, CarSource, Model
from .storage import encode, now

LOG = logging.getLogger(__name__)


class Watch(Model):
    watch_id: Slug
    title: Label
    company_ids: list[Label] = Field(default_factory=list, max_length=12)
    car_sources: list[CarSource] = Field(default_factory=list, max_length=5)
    career_options: CareerSearch | None = None
    car_options: CarSearch | None = None
    interval_minutes: int = Field(default=360, ge=15, le=10080, strict=True)
    enabled: bool = False

    @model_validator(mode="after")
    def exclusive_category(self):
        if self.company_ids and not self.car_sources and self.car_options is None:
            return self
        if self.car_sources and not self.company_ids and self.career_options is None:
            return self
        raise ValueError("Choose exactly one watch category")


class Collector:
    def __init__(self, state):
        self.state = state
        self.store = state.store
        self.enabled = os.getenv("MCP_COLLECTION_ENABLED") == "1"
        self.retention = max(7, min(365, int(os.getenv("MCP_RETENTION_DAYS", "90"))))

    def save(self, watch, replace=False):
        with self.store.connection(write=True) as db:
            row = db.execute("SELECT leased_until FROM watches WHERE id=?", (watch.watch_id,)).fetchone()
            if bool(row) != replace:
                return {"status": "already_exists" if row else "not_found"}
            if row and row[0] and row[0] > now():
                return {"status": "busy"}
            db.execute("""INSERT INTO watches (id, next_run, payload) VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET next_run=excluded.next_run, payload=excluded.payload""",
                       (watch.watch_id, now(), encode(watch.model_dump())))
        return {"status": "ok", "watch": watch.model_dump()}

    def remove(self, watch_id):
        with self.store.connection(write=True) as db:
            row = db.execute("SELECT leased_until FROM watches WHERE id=?", (watch_id,)).fetchone()
            if not row:
                return {"status": "not_found"}
            if row[0] and row[0] > now():
                return {"status": "busy"}
            db.execute("DELETE FROM watches WHERE id=?", (watch_id,))
        return {"status": "ok"}

    def list(self):
        with self.store.connection() as db:
            return [{**json.loads(row["payload"]), "next_run": row["next_run"], "leased_until": row["leased_until"],
                     "last_result": json.loads(row["last_result"]) if row["last_result"] else None}
                    for row in db.execute("SELECT * FROM watches ORDER BY id LIMIT 100")]

    def lease(self, watch_id, scheduled):
        with self.store.connection(write=True) as db:
            row = db.execute("SELECT * FROM watches WHERE id=?", (watch_id,)).fetchone()
            if not row:
                return "not_found", None, None
            stamp = now()
            if db.execute("SELECT 1 FROM watches WHERE leased_until>? LIMIT 1", (stamp,)).fetchone():
                return "busy", None, None
            watch = Watch.model_validate_json(row["payload"])
            if scheduled and (not watch.enabled or row["next_run"] > stamp):
                return "not_due", None, None
            expiry = (datetime.now(UTC) + timedelta(seconds=185)).isoformat()
            db.execute("UPDATE watches SET leased_until=? WHERE id=?", (expiry, watch_id))
        return "ok", watch, expiry

    def finish(self, watch, expiry, report):
        next_time = (datetime.now(UTC) + timedelta(minutes=watch.interval_minutes)).isoformat()
        with self.store.connection(write=True) as db:
            db.execute("""UPDATE watches SET leased_until=NULL, next_run=?, last_result=?
                WHERE id=? AND leased_until=?""", (next_time, encode(report), watch.watch_id, expiry))

    async def run(self, watch_id, *, scheduled=False):
        status, watch, expiry = await asyncio.to_thread(self.lease, watch_id, scheduled)
        if not watch:
            return {"status": status}
        run_id = uuid.uuid4().hex
        report = {"run_id": run_id, "watch_id": watch_id, "started_at": now()}
        token = BACKGROUND_FETCH.set(scheduled)
        try:
            async with asyncio.timeout(165):
                if watch.company_ids:
                    options = (watch.career_options or CareerSearch()).model_copy(update={"mode": "live"})
                    result = await self.state.career.search(watch.company_ids, options)
                    report.update({key: value for key, value in result.items() if key != "items"})
                    report["status"] = "ok" if all(c["status"] == "ok" for c in result["coverage"]) else "partial"
                else:
                    options = (watch.car_options or CarSearch()).model_copy(update={"mode": "live"})
                    report["sources"] = []
                    for source in watch.car_sources:
                        result = await self.state.automotive.search(source, options)
                        report["sources"].append({"source": source, "status": result.status,
                                                   "records": len(result.items), "pages": result.pages_fetched,
                                                   "coverage_complete": result.coverage_complete,
                                                   "errors": [error.code for error in result.errors]})
                    report["status"] = "ok" if all(c["status"] in {"ok", "empty"} for c in report["sources"]) else "partial"
        except TimeoutError:
            report["status"] = "timeout"
        except asyncio.CancelledError:
            report["status"] = "interrupted"
            raise
        except Exception as error:
            report["status"] = "network_error"
            LOG.error("collection run=%s failure_type=%s", run_id, type(error).__name__)
        finally:
            BACKGROUND_FETCH.reset(token)
            report["finished_at"] = now()
            await asyncio.to_thread(self.finish, watch, expiry, report)
        LOG.info("collection run=%s watch=%s status=%s", run_id, watch_id, report["status"])
        return report

    async def loop(self):
        last_prune = 0.0
        while True:
            try:
                moment = asyncio.get_running_loop().time()
                if not last_prune or moment - last_prune >= 3600:
                    await asyncio.to_thread(self.store.prune, self.retention)
                    last_prune = moment
                watches = await asyncio.to_thread(self.list)
                for watch in watches:
                    if watch["enabled"] and watch["next_run"] <= now():
                        await self.run(watch["watch_id"], scheduled=True)
            except Exception as error:
                LOG.error("collection loop failure_type=%s", type(error).__name__)
            await asyncio.sleep(60)
