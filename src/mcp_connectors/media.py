"""Registry-backed photo retrieval with raster decoding and bounded original data."""
import asyncio
import base64
import hashlib
import io
import json
import logging
import os
from urllib.parse import urlsplit

from mcp_types import CallToolResult, ImageContent, TextContent
from PIL import Image, ImageOps, UnidentifiedImageError

from .errors import ConnectorError
from .security import validate_url
from .storage import encode, now, since, stable_id

MIB = 1024 * 1024
MIME = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
LOG = logging.getLogger(__name__)


def decode(body, mime, *, thumbnail=False):
    if len(body) > 10 * MIB:
        raise ConnectorError("payload_too_large", "Image exceeds the download budget")
    try:
        with Image.open(io.BytesIO(body), formats=list(MIME)) as im:
            if MIME.get(im.format) != mime or getattr(im, "n_frames", 1) != 1:
                raise ConnectorError("unsupported_media", "Image does not match the advertised static raster type")
            if im.width * im.height > 24_000_000:
                raise ConnectorError("payload_too_large", "Image exceeds the decoded pixel budget")
            im.load()
            if thumbnail:
                im = ImageOps.exif_transpose(im)
                im.thumbnail((400, 300))
                out = io.BytesIO()
                im.convert("RGB").save(out, format="JPEG", quality=78)
                body, mime = out.getvalue(), "image/jpeg"
            return body, mime, im.width, im.height
    except Image.DecompressionBombError as error:
        raise ConnectorError("payload_too_large", "Image exceeds the decoded pixel budget") from error
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as error:
        raise ConnectorError("unsupported_media", "Invalid raster image data") from error


class Media:
    def __init__(self, store, http, adapters):
        self.store, self.http, self.adapters = store, http, adapters
        self.ttl = max(60, min(30 * 86400, int(os.getenv("MCP_IMAGE_TTL_SECONDS", "604800"))))
        self.cache_limit = max(10, min(4096, int(os.getenv("MCP_IMAGE_CACHE_MIB", "1024")))) * MIB
        self.decode_slots = asyncio.Semaphore(2)

    def refs(self, listing_id):
        with self.store.connection() as db:
            rows = db.execute("SELECT payload FROM listing_images WHERE listing_id=?", (listing_id,))
            refs = sorted((json.loads(row[0]) for row in rows), key=lambda row: row["position"])
        return [{k: v for k, v in ref.items() if k != "fetch_url"} for ref in refs]

    def register(self, listing_id, source, urls):
        adapter = self.adapters[source]
        hosts = getattr(adapter, "image_hosts", frozenset())
        refs, seen = [], set()
        for raw in urls[:100]:
            try:
                url = validate_url(raw, hosts)
            except ConnectorError:
                continue
            parts = urlsplit(url)
            if parts.scheme != "https" or parts.query or url in seen:
                continue
            seen.add(url)
            # OLX's capability-bearing CDN path is kept server-side.
            safe_url = url if source != "otomoto" else None
            refs.append({"image_id": stable_id(listing_id, url), "listing_id": listing_id, "source": source,
                         "position": len(refs), "width": None, "height": None, "mime_type": None,
                         "is_thumbnail": False, "original_url": safe_url, "fetch_url": url, "fetched_at": None,
                         "source_rendition": "published_gallery"})
            if len(refs) == 30:
                break
        with self.store.connection(write=True) as db:
            for ref in refs:
                old = db.execute("SELECT payload FROM listing_images WHERE id=?", (ref["image_id"],)).fetchone()
                value = {**json.loads(old[0]), "position": ref["position"]} if old else ref
                db.execute("""INSERT INTO listing_images VALUES (?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET payload=excluded.payload""",
                           (ref["image_id"], listing_id, encode(value)))
            ids = [ref["image_id"] for ref in refs]
            where = " AND id NOT IN (" + ",".join("?" for _ in ids) + ")" if ids else ""
            db.execute("DELETE FROM listing_images WHERE listing_id=?" + where, (listing_id, *ids))
        return self.refs(listing_id)

    def _record(self, image_id):
        with self.store.connection() as db:
            row = db.execute("SELECT payload FROM listing_images WHERE id=?", (image_id,)).fetchone()
            cached = db.execute("SELECT mime, body FROM image_cache WHERE id=? AND observed_at>=?",
                                (image_id, since(self.ttl))).fetchone()
            return json.loads(row[0]) if row else None, cached

    def _save(self, ref, body, mime, width, height):
        stamp = now()
        key = ref["image_id"]
        with self.store.connection(write=True) as db:
            current = db.execute("SELECT payload FROM listing_images WHERE id=?", (key,)).fetchone()
            if current is None:
                return
            ref.update(json.loads(current[0]))
            ref.update({"fetched_at": stamp, "mime_type": mime, "width": width, "height": height})
            db.execute("UPDATE listing_images SET payload=? WHERE id=?", (encode(ref), key))
            db.execute("INSERT OR REPLACE INTO image_cache VALUES (?, ?, ?, ?)", (key, stamp, mime, body))
            db.execute("DELETE FROM image_cache WHERE observed_at<?", (since(self.ttl),))
            count = db.execute("SELECT COALESCE(SUM(length(body)), 0) FROM image_cache").fetchone()[0]
            if count > self.cache_limit:
                for item in db.execute("SELECT id, length(body) FROM image_cache ORDER BY observed_at").fetchall():
                    if count <= self.cache_limit:
                        break
                    db.execute("DELETE FROM image_cache WHERE id=?", (item[0],))
                    count -= item[1]

    async def get(self, image_id, thumbnail):
        ref, cached = await asyncio.to_thread(self._record, image_id)
        if not ref:
            raise ConnectorError("not_found", "Image ID is not registered")
        if cached:
            mime, body = cached
        else:
            hosts = self.adapters[ref["source"]].image_hosts
            data = await self.http.get(ref["fetch_url"], hosts, limit=10 * MIB)
            async with self.decode_slots:
                body, mime, width, height = await asyncio.to_thread(decode, data.body, data.mime)
            await asyncio.to_thread(self._save, ref, body, mime, width, height)
        if thumbnail:
            async with self.decode_slots:
                body, mime, width, height = await asyncio.to_thread(decode, body, mime, thumbnail=True)
        else:
            width, height = ref["width"], ref["height"]
        return ({**{k: v for k, v in ref.items() if k != "fetch_url"}, "mime_type": mime, "width": width,
                 "height": height, "is_thumbnail": thumbnail, "byte_count": len(body)}, body)

    async def batch(self, keys, thumbnail=False):
        entries, blocks, hashes, total = [], [], set(), 0
        for key in dict.fromkeys(keys):
            try:
                ref, raw = await self.get(key, thumbnail)
                digest = hashlib.sha256(raw).digest()
                if digest in hashes:
                    entries.append({"image_id": key, "status": "duplicate"})
                    continue
                if total + len(raw) > 12 * MIB:
                    raise ConnectorError("payload_too_large", "Image batch exceeds its combined byte budget")
                hashes.add(digest)
                total += len(raw)
                entries.append({**ref, "status": "ok"})
                blocks.append(ImageContent(type="image", mime_type=ref["mime_type"],
                                           data=base64.b64encode(raw).decode("ascii")))
            except ConnectorError as error:
                LOG.info("image_read image=%s status=%s", key, error.detail.code)
                entries.append({"image_id": key, "status": error.detail.code, "error": error.detail.message})
        status = "ok" if all(row["status"] in {"ok", "duplicate"} for row in entries) else (
            "partial" if blocks else entries[0]["status"])
        return CallToolResult(content=[TextContent(type="text", text=f"{len(blocks)} image payload(s)."), *blocks],
                              structured_content={"status": status, "images": entries})
