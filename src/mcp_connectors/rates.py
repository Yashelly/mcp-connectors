"""Published ECB reference rates. Each converted value carries rate provenance."""
import asyncio
from datetime import date
from decimal import Decimal, InvalidOperation
import re
import xml.etree.ElementTree as ET

from .errors import ConnectorError

URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
HOSTS = frozenset({"www.ecb.europa.eu"})
NS = "{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}"


def parse_rates(body):
    text = body.decode("utf-8-sig")
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("Unexpected XML declarations")
    root = ET.fromstring(text)
    cube = root.find(f".//{NS}Cube[@time]")
    if cube is None:
        raise ValueError("Missing ECB observation date")
    published = date.fromisoformat(cube.attrib["time"])
    rates = {}
    for row in cube.findall(f"{NS}Cube"):
        currency = row.attrib["currency"]
        rate = Decimal(row.attrib["rate"])
        if re.fullmatch(r"[A-Z]{3}", currency) and rate.is_finite() and 0 < rate < 1_000_000:
            rates[currency] = str(rate)
    return {"date": published.isoformat(), "rates": rates}


class Rates:
    def __init__(self, http, store):
        self.http, self.store = http, store
        self.lock = asyncio.Lock()

    async def current(self):
        async with self.lock:
            status, cached = await asyncio.to_thread(self.store.source, "rates:ecb", 3600)
            if cached and not status["stale"]:
                return cached
            try:
                body = (await self.http.get(URL, HOSTS, limit=65536, timeout=8)).body
                result = parse_rates(body)
                await asyncio.to_thread(self.store.save_source, "rates:ecb", "ok", result)
                return result
            except (ConnectorError, ValueError, ET.ParseError, KeyError, InvalidOperation):
                await asyncio.to_thread(self.store.save_source, "rates:ecb", "network_error", None)
                # Preserve published provenance. Weekend reference rates are not live quote data.
                return cached if cached and (date.today() - date.fromisoformat(cached["date"])).days <= 7 else None


def convert(record, rates):
    currency, price = record["currency"], record["price"]
    if not rates or price is None or currency not in rates["rates"]:
        return record
    rate = Decimal(rates["rates"][currency])
    return {**record, "price_eur": float(round(Decimal(str(price)) / rate, 2)),
            "exchange_rate": str(rate), "exchange_rate_date": rates["date"], "exchange_rate_provider": "ECB"}
