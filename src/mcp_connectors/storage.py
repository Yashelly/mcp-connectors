"""Versioned SQLite storage for observed public listings and local configuration."""
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3

SCHEMA = (
    "CREATE TABLE registry (company_id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    """CREATE TABLE listings (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, source TEXT NOT NULL,
        company_id TEXT, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
        changed_at TEXT, fingerprint TEXT NOT NULL, payload TEXT NOT NULL
    )""",
    "CREATE INDEX listings_lookup ON listings(kind, company_id, last_seen DESC)",
    """CREATE TABLE observations (
        id INTEGER PRIMARY KEY, listing_id TEXT NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
        observed_at TEXT NOT NULL, payload TEXT NOT NULL
    )""",
    "CREATE INDEX observations_history ON observations(listing_id, id DESC)",
    """CREATE TABLE source_results (
        key TEXT PRIMARY KEY, attempted_at TEXT NOT NULL, last_success TEXT,
        status TEXT NOT NULL, payload TEXT
    )""",
    """CREATE TABLE listing_images (
        id TEXT PRIMARY KEY, listing_id TEXT NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
        payload TEXT NOT NULL
    )""",
    """CREATE TABLE image_cache (
        id TEXT PRIMARY KEY REFERENCES listing_images(id) ON DELETE CASCADE,
        observed_at TEXT NOT NULL, mime TEXT NOT NULL, body BLOB NOT NULL
    )""",
    """CREATE TABLE watches (
        id TEXT PRIMARY KEY, next_run TEXT NOT NULL, leased_until TEXT, payload TEXT NOT NULL,
        last_result TEXT
    )""",
)


def now() -> str:
    return datetime.now(UTC).isoformat()


def since(seconds: int) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def stable_id(*parts) -> str:
    return hashlib.sha256(encode(parts).encode()).hexdigest()[:32]


class Store:
    def __init__(self, path: Path):
        self.path = path

    @classmethod
    def from_env(cls):
        return cls(Path(os.getenv("MCP_DATABASE_PATH") or
                        Path(__file__).resolve().parents[2] / ".mcp_data" / "intelligence.sqlite3"))

    @contextmanager
    def connection(self, *, write=False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if not db.execute("PRAGMA user_version").fetchone()[0]:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("PRAGMA user_version").fetchone()[0]:
                    db.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
                    for statement in SCHEMA:
                        db.execute(statement)
                    db.execute("INSERT INTO schema_migrations VALUES (1, ?)", (now(),))
                    db.execute("PRAGMA user_version=1")
                db.commit()
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise RuntimeError("Unsupported intelligence database version")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    def company(self, key: str):
        matches = [company for company in self.companies() if key.casefold() in
                   {v.casefold() for v in [company["company_id"], company["name"], *company["aliases"]]}]
        return matches[0] if len(matches) == 1 else {"status": "ambiguous", "matches": matches} if matches else None

    def companies(self):
        with self.connection() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT payload FROM registry ORDER BY company_id LIMIT 1000")]

    def put_company(self, company: dict):
        with self.connection(write=True) as db:
            db.execute("INSERT INTO registry VALUES (?, ?) ON CONFLICT(company_id) DO UPDATE SET payload=excluded.payload",
                       (company["company_id"], encode(company)))

    def get(self, listing_id: str):
        with self.connection() as db:
            row = db.execute("SELECT payload FROM listings WHERE id=?", (listing_id,)).fetchone()
            return json.loads(row[0]) if row else None

    def listings(self, kind, *, company_id=None, after="", field="last_seen", limit=100):
        field = {"last_seen": "last_seen", "first_seen": "first_seen", "changed_at": "changed_at"}[field]
        with self.connection() as db:
            query = f"SELECT payload FROM listings WHERE kind=? AND {field}>=?"
            params = [kind, after]
            if company_id is not None:
                query += " AND company_id=?"
                params.append(company_id)
            query += f" ORDER BY {field} DESC, id LIMIT ?"
            return [json.loads(row[0]) for row in db.execute(query, (*params, limit))]

    def observe(self, records: list[dict], *, source_result=None):
        stamp = now()
        changes = {"new": 0, "changed": 0}
        seen_ids = set()
        output = []
        with self.connection(write=True) as db:
            for record in records:
                key = record["listing_id"]
                if key in seen_ids:
                    continue
                seen_ids.add(key)
                incoming_detail = record.get("detail_level") == "detail"
                prior = db.execute("SELECT * FROM listings WHERE id=?", (key,)).fetchone()
                if prior and record.get("detail_level") == "summary":
                    old = json.loads(prior["payload"])
                    if old.get("detail_level") == "detail":
                        fresh_fields = {k: v for k, v in record.items() if v is not None and
                                        k in {"price", "price_raw", "currency", "year", "mileage_km", "title"}}
                        record = {**old, **fresh_fields}
                        if (record["price"], record["currency"]) != (old["price"], old["currency"]):
                            record.update(price_original=record["price"], currency_original=record["currency"],
                                          price_eur=record["price"] if record["currency"] == "EUR" else None,
                                          exchange_rate=None, exchange_rate_date=None, exchange_rate_provider=None)
                fields = {k: v for k, v in record.items() if k not in
                          {"first_seen_at", "last_seen_at", "fetched_at", "updated_at", "detail_fetched_at",
                           "price_eur", "exchange_rate", "exchange_rate_date", "exchange_rate_provider"}}
                fingerprint = stable_id(fields)
                changed = prior is not None and prior["fingerprint"] != fingerprint
                row = {**record, "first_seen_at": prior["first_seen"] if prior else stamp,
                       "last_seen_at": stamp, "fetched_at": stamp}
                if incoming_detail:
                    row["detail_fetched_at"] = stamp
                changed_at = stamp if changed else prior["changed_at"] if prior else None
                db.execute("""INSERT INTO listings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen, changed_at=excluded.changed_at,
                    fingerprint=excluded.fingerprint, payload=excluded.payload""",
                           (key, row["kind"], row["source"], row.get("company_id"), row["first_seen_at"],
                            stamp, changed_at, fingerprint, encode(row)))
                if prior is None or changed:
                    changes["changed" if changed else "new"] += 1
                    db.execute("INSERT INTO observations(listing_id, observed_at, payload) VALUES (?, ?, ?)",
                               (key, stamp, encode(row)))
                    db.execute("""DELETE FROM observations WHERE listing_id=? AND id NOT IN
                        (SELECT id FROM observations WHERE listing_id=? ORDER BY id DESC LIMIT 200)""", (key, key))
                output.append(row)
            if source_result is not None:
                key, status = source_result
                self._record_source(db, key, status, output if status in {"ok", "empty"} or output and status == "partial" else None, stamp)
        return output, changes

    def history(self, listing_id, limit=200):
        with self.connection() as db:
            rows = db.execute("SELECT payload FROM observations WHERE listing_id=? ORDER BY id DESC LIMIT ?",
                              (listing_id, limit))
            return [json.loads(row[0]) for row in rows][::-1]

    def _record_source(self, db, key, status, payload, stamp):
        db.execute("""INSERT INTO source_results VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET attempted_at=excluded.attempted_at, status=excluded.status,
            last_success=COALESCE(excluded.last_success, last_success),
            payload=COALESCE(excluded.payload, payload)""",
                   (key, stamp, stamp if payload is not None else None, status,
                    encode(payload) if payload is not None else None))

    def save_source(self, key, status, payload):
        with self.connection(write=True) as db:
            self._record_source(db, key, status, payload, now())

    def source(self, key, ttl):
        with self.connection() as db:
            row = db.execute("SELECT * FROM source_results WHERE key=?", (key,)).fetchone()
        if not row:
            return {"status": "unverified", "cached_result_available": False}, None
        last = row["last_success"]
        age = max(0, (datetime.now(UTC) - datetime.fromisoformat(last)).total_seconds()) if last else None
        return {"status": row["status"], "last_attempt_at": row["attempted_at"], "last_success_at": last,
                "cache_age_seconds": age, "stale": age is None or age > ttl,
                "newer_attempt_failed": last is not None and row["attempted_at"] > last,
                "cached_result_available": last is not None}, json.loads(row["payload"]) if last else None

    def prune(self, retention_days):
        cutoff = since(retention_days * 86400)
        with self.connection(write=True) as db:
            db.execute("DELETE FROM listings WHERE last_seen<?", (cutoff,))
            db.execute("DELETE FROM observations WHERE observed_at<?", (cutoff,))
            db.execute("DELETE FROM source_results WHERE attempted_at<?", (cutoff,))

    def status(self):
        with self.connection() as db:
            return {"status": "ok", "schema_version": db.execute("PRAGMA user_version").fetchone()[0],
                    "journal_mode": db.execute("PRAGMA journal_mode").fetchone()[0]}
