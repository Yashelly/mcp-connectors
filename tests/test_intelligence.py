import asyncio
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

from mcp_connectors.automotive import Comparison, compare, evaluate, record
from mcp_connectors.career import Board, Career, CareerSearch, Company, detect, endpoint, matches, normalize
from mcp_connectors.collection import Collector, Watch
from mcp_connectors.connectors import create_connectors
from mcp_connectors.errors import ConnectorError
from mcp_connectors.media import Media, decode
from mcp_connectors.models import CarListing, CarSearch
from mcp_connectors.public_http import Payload, PublicHTTP
from mcp_connectors.rates import convert, parse_rates
from mcp_connectors.storage import Store


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "test.sqlite3")

    def car(self, source_id="123", price=10000, **kwargs):
        defaults = dict(make="Audi", model="A5", year=2015, mileage_km=150000, body_type="Kupė",
                        transmission="Automatinė", country="LT", drivetrain="Priekiniai", fuel="Benzinas")
        return record(CarListing(source="autoplius", url=f"https://autoplius.lt/skelbimai/example-{source_id}.html",
                                 title="Example Car", price=price, currency="EUR", **{**defaults, **kwargs}), True)

    def test_restart_concurrent_writes_and_material_price_changes(self):
        item = self.car()
        self.assertEqual(self.store.status(), {"schema_version": 1, "journal_mode": "wal", "status": "ok"})
        with ThreadPoolExecutor(max_workers=4) as threads:
            list(threads.map(self.store.observe, [[item]] * 8))
        copied = Store(self.store.path)
        self.assertEqual(len(copied.history(item["listing_id"])), 1)
        cheaper = self.car(price=8500)
        copied.observe([cheaper])
        copied.observe([], source_result=("cars", "empty"))
        row = self.store.get(item["listing_id"])
        self.assertEqual(row["listing_status"], "active")
        self.assertEqual([x["price"] for x in copied.history(item["listing_id"])], [10000, 8500])
        self.assertLessEqual(row["first_seen_at"], row["last_seen_at"])

    def test_failed_refresh_preserves_cache_age(self):
        self.store.save_source("feed", "ok", {"items": [1]})
        self.store.save_source("feed", "blocked", None)
        status, cache = self.store.source("feed", -1)
        self.assertEqual(cache, {"items": [1]})
        self.assertTrue(status["stale"])
        self.assertTrue(status["newer_attempt_failed"])
        self.assertEqual(status["status"], "blocked")

    def test_market_filters_freshness_and_vin_deduplication(self):
        target = self.car()
        vin = "WVWZZZ1KZ6W000001"
        records = [target, self.car("124", 10000, vin=vin), self.car("125", 20000, vin=vin),
                   self.car("126", 30000, mileage_km=240000), self.car("127", 16000, country="LV"),
                   self.car("128", 15000, drivetrain=None), self.car("129", 12000)]
        self.store.observe(records)
        with self.store.connection(write=True) as db:
            db.execute("UPDATE listings SET payload=json_set(payload,'$.last_seen_at','2000-01-01') WHERE id=?",
                       (records[-1]["listing_id"],))
        result = compare(self.store, target["listing_id"], Comparison())
        self.assertEqual(result["sample_size"], 2)
        self.assertEqual(set(result["countries"]), {"LT", "LV"})
        self.assertIn(result["median_price"], (13000, 18000))
        self.assertEqual(result["assessment"], "insufficient_market_evidence")
        self.assertEqual(result["excluded_records"], {"stale_or_summary": 1, "duplicate_vin": 1, "specifications": 2})

    def test_watch_lease_prevents_overlap_and_recovers_expired_run(self):
        collector = Collector(type("State", (), {"store": self.store})())
        self.assertEqual(collector.save(Watch(watch_id="a", title="Example", company_ids=["sample"]))["status"], "ok")
        self.assertEqual(collector.lease("a", True)[0], "not_due")
        self.assertEqual(collector.lease("a", False)[0], "ok")
        self.assertEqual(collector.lease("a", False)[0], "busy")
        with self.store.connection(write=True) as db:
            db.execute("UPDATE watches SET leased_until='2000-01-01' WHERE id='a'")
        self.assertEqual(collector.lease("a", False)[0], "ok")


class CareerTests(unittest.IsolatedAsyncioTestCase):
    company = Company(company_id="sample", name="Example", official_website="https://example.com")

    def test_normalization_does_not_infer_eligibility(self):
        board = Board(provider="ashby", token="sample")
        job = normalize(self.company, board, {"id": "test1", "title": "Engineer", "jobUrl": "https://jobs.ashbyhq.com/sample",
            "location": "Europe", "workplaceType": "Remote", "descriptionHtml": "<p>Hello</p>",
            "compensation": {"compensationTierSummary": "€40–60k", "summaryComponents": [
                {"compensationType": "Salary", "minValue": 40000, "maxValue": 60000,
                 "currencyCode": "EUR", "interval": "Year"}]}})
        self.assertEqual((job["salary_min"], job["salary_period"]), (40000, "Year"))
        self.assertEqual(job["description"], "Hello")
        self.assertEqual(job["remote_eligibility"], "unknown")
        self.assertFalse(matches(job, CareerSearch(eligible_country="LT", include_unknown_eligibility=False)))
        self.assertTrue(matches(job, CareerSearch(locations=["Europe"], work_types=["remote"])))

    async def test_lever_regional_pagination_retains_partial_results(self):
        board = detect("https://jobs.eu.lever.co/sample")
        self.assertEqual(endpoint(board, 25), "https://api.eu.lever.co/v0/postings/sample?mode=json&limit=25&skip=25")
        data = [{"id": str(i), "text": "Engineer", "hostedUrl": f"https://jobs.eu.lever.co/sample/{i}"} for i in range(25)]
        http = AsyncMock()
        http.get.side_effect = [Payload(endpoint(board, 0), "application/json", json.dumps(data).encode()),
                                ConnectorError("blocked", "Public service returned HTTP 429", http_status=429)]
        rows, status, pages, complete, errors = await Career(None, http).fetch(self.company, board)
        self.assertEqual((len(rows), status, pages, complete), (25, "partial", 1, False))
        self.assertIn("429", errors[0])

    async def test_greenhouse_distinguishes_empty_malformed_and_unknown(self):
        board = Board(provider="greenhouse", token="sample")
        http = AsyncMock()
        http.get.side_effect = [Payload("", "application/json", b'{"jobs": [], "meta": {"total": 0}}'),
                                Payload("", "application/json", b'{"error": "broken"}'),
                                ConnectorError("not_found", "Not found")]
        career = Career(None, http)
        self.assertEqual([(await career.fetch(self.company, board))[1] for _ in range(3)],
                         ["empty", "layout_changed", "not_found"])

    async def test_smartrecruiters_public_detail_uses_nested_sections(self):
        board = Board(provider="smartrecruiters", token="Sample")
        http = AsyncMock()
        item = {"id": "123", "name": "Engineer", "location": {"city": "Vilnius", "country": "lt"}}
        row = normalize(self.company, board, item)
        http.get.return_value = Payload("", "application/json", json.dumps({
            "id": "123", "active": True, "postingUrl": "https://jobs.smartrecruiters.com/Sample/123-engineer",
            "applyUrl": "https://jobs.smartrecruiters.com/Sample/123-engineer?oga=true",
            "jobAd": {"sections": {"jobDescription": {"title": "Description", "text": "<p>Example job.</p>"},
                                   "qualifications": {"title": "Qualifications", "text": "<p>Example criteria.</p>"}}}
        }).encode())
        detail = await Career(None, http).detail(row)
        self.assertEqual(detail["description"], "Example job.")
        self.assertEqual(detail["requirements"], ["Example criteria."])
        self.assertEqual(detail["country_codes"], ["LT"])
        self.assertIn("destination=PUBLIC", endpoint(board, 0))

    async def test_discovery_uses_links_from_supplied_official_site(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "registry.sqlite3")
            http = AsyncMock()
            http.get.side_effect = [
                Payload("https://example.com", "text/html", b'<a href="/careers">Jobs</a>'),
                Payload("https://example.com/careers", "text/html", b'<iframe src="https://jobs.ashbyhq.com/sample"></iframe>'),
                Payload("", "application/json", b'{"jobs": []}'),
            ]
            result = await Career(store, http).discover(self.company.model_copy(), "https://example.com")
            self.assertEqual(result["status"], "verified")
            self.assertEqual(store.company("sample")["boards"][0]["evidence"], "https://example.com/careers")


class MarketMediaTests(unittest.IsolatedAsyncioTestCase):
    def test_european_vehicle_details_and_photo_order(self):
        fixtures = Path(__file__).parent / "fixtures"
        adapters = create_connectors(None)
        sources = {
            "ss": ("https://www.ss.com/msg/lv/transport/cars/audi/a6/abc.html", (1590, "EUR", 350000, 3000, None, 2)),
            "otomoto": ("https://www.otomoto.pl/osobowe/oferta/example-ID6foo.html", (129900, "PLN", 5, 1333, 95.61, 1)),
            "autoscout24": ("https://www.autoscout24.com/offers/example+-c236a025-bf6a-432c-bea9-542db62c1018",
                            (154900, "EUR", 32465, 3982, 520, 1)),
        }
        for source, (url, expected) in sources.items():
            with self.subTest(source=source):
                adapter = adapters[source]
                html = (fixtures / f"{source}_listing.html").read_text(encoding="utf-8")
                item = adapter.parse_listing(html, adapter.listing_url(url))
                self.assertEqual((item.price, item.currency, item.mileage_km, item.engine_displacement_cc,
                                  item.engine_power_kw, item.image_count), expected)
                self.assertEqual(len(adapter.image_urls(html)), expected[-1])
                self.assertIsNone(item.vin)
        ss = (fixtures / "ss_listing.html").read_text(encoding="utf-8")
        self.assertEqual(adapters["ss"].image_urls(ss), ["https://i.ss.com/gallery/1/example-1.800.jpg",
                                                         "https://i.ss.com/gallery/1/example-2.800.jpg"])

    async def test_dns_and_redirect_rejection_before_connection(self):
        http = PublicHTTP()
        with patch.object(asyncio.get_running_loop(), "getaddrinfo", new=AsyncMock(return_value=[
                (None, None, None, None, ("127.0.0.1", 443))])), patch.object(http, "_read") as read:
            with self.assertRaises(ConnectorError):
                await http.get("https://example.com/photo", frozenset({"example.com"}), limit=1024)
            read.assert_not_called()
        with patch.object(asyncio.get_running_loop(), "getaddrinfo", new=AsyncMock(return_value=[
                (None, None, None, None, ("8.8.8.8", 443))])), patch.object(http, "_read", return_value="https://other.example/x") as read:
            with self.assertRaises(ConnectorError):
                await http.get("https://example.com/photo", frozenset({"example.com"}), limit=1024)
            read.assert_called_once()

    def test_media_checks_mime_bytes_and_pixels(self):
        output = io.BytesIO()
        Image.new("RGB", (800, 600)).save(output, "JPEG")
        raw = output.getvalue()
        self.assertEqual(decode(raw, "image/jpeg")[:2], (raw, "image/jpeg"))
        self.assertEqual(decode(raw, "image/jpeg", thumbnail=True)[2:], (400, 300))
        for body, mime, status in [(raw, "image/png", "unsupported_media"),
                                   (b"<svg/>", "image/png", "unsupported_media"),
                                   (b"\x00" * (10 * 1024 * 1024 + 1), "image/png", "payload_too_large")]:
            with self.assertRaises(ConnectorError) as error:
                decode(body, mime)
            self.assertEqual(error.exception.detail.code, status)
        with patch.object(Image, "open") as opener:
            fake = opener.return_value.__enter__.return_value
            fake.width = fake.height = 5000
            fake.format, fake.n_frames = "PNG", 1
            with self.assertRaises(ConnectorError) as error:
                decode(b"header", "image/png")
            self.assertEqual(error.exception.detail.code, "payload_too_large")
            fake.load.assert_not_called()

    async def test_image_order_duplicate_content_and_registry_boundary(self):
        out = io.BytesIO()
        Image.new("RGB", (20, 20)).save(out, "PNG")
        http = AsyncMock()
        http.get.return_value = Payload("", "image/png", out.getvalue())
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "photos.sqlite3")
            photo = Media(store, http, create_connectors(None))
            car = record(CarListing(source="ss", url="https://www.ss.com/msg/lv/transport/cars/audi/a6/abc.html", title="A6"))
            store.observe([car])
            refs = photo.register(car["listing_id"], "ss", ["https://i.ss.com/gallery/a.jpg", "https://i.ss.com/gallery/a.jpg",
                 "https://evil.example/x.png", "https://i.ss.com/gallery/b.jpg"])
            self.assertEqual([r["position"] for r in refs], [0, 1])
            result = await photo.batch([refs[0]["image_id"], refs[1]["image_id"], "0" * 32])
            self.assertEqual([r["status"] for r in result.structured_content["images"]], ["ok", "duplicate", "not_found"])
            self.assertEqual(len([c for c in result.content if c.type == "image"]), 1)
            self.assertEqual(http.get.await_count, 2)

    def test_eur_conversion_retains_original(self):
        rates = parse_rates(b'<root xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">'
                            b'<Cube><Cube time="2026-07-01"><Cube currency="PLN" rate="4.25"/></Cube></Cube></root>')
        value = convert({"currency": "PLN", "price": 42500}, rates)
        self.assertEqual((value["price"], value["price_eur"], value["exchange_rate_provider"]), (42500, 10000, "ECB"))

    def test_unknown_vehicle_filter_does_not_pass_without_opt_in(self):
        record = CarListing(source="ss", url="https://www.ss.com/msg/lv/transport/cars/audi/a6/abc.html",
                            title="A6", color="Melna metālika", mileage_km=160000)
        filters = ["colors", "mileage_to", "drivetrains"]
        opts = CarSearch(colors=["black"], mileage_to=170000, drivetrains=["awd"])
        self.assertEqual(evaluate(record, opts, filters), (False, True))
        self.assertEqual(evaluate(record, opts.model_copy(update={"include_unknown": True}), filters), (True, True))
