"""AutoScout24 public pages using observed search and detail structured data."""
import json
import re
from urllib.parse import urlencode

from ..errors import ConnectorError
from ..models import CarListing
from ..parsing import require_title
from .base import Connector, ConnectorInfo, ParsedPage
from .car_parsing import engine_fields, year


def page_data(soup):
    node = soup.select_one("#__NEXT_DATA__")
    if node is None or not node.string:
        raise ConnectorError("layout_changed", "Expected AutoScout24 structured listing data")
    return json.loads(node.string)["props"]["pageProps"]


def numeric(value):
    if type(value) in {int, float} and 0 <= value <= 100_000_000:
        return value
    return None


def units(value, suffix):
    match = re.fullmatch(rf"([0-9][0-9,]*) {suffix}", value or "")
    return numeric(int(match[1].replace(",", ""))) if match else None


class AutoScoutConnector(Connector):
    info = ConnectorInfo("autoscout24", "AutoScout24", "https://www.autoscout24.com", "cars")
    listing_pattern = r"/offers/[a-zA-Z0-9_+-]+-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
    filters = ()
    image_hosts = frozenset({"prod.pictures.autoscout24.net"})

    def search_url(self, options, page):
        return self.info.website + "/lst?" + urlencode({"page": page})

    def parse_search(self, html, url, page):
        data = page_data(self.soup(html))
        items = []
        if not isinstance(data["listings"], list):
            raise TypeError("Expected listings array")
        for item in data["listings"]:
            vehicle = item["vehicle"]
            if vehicle["articleType"] != "Car":
                continue
            price = item.get("price") or {}
            raw = price.get("priceFormatted")
            currency = "EUR" if raw and raw.startswith("€") and price.get("isConditionalPrice") is False else None
            metrics = {entry.get("ariaLabel"): entry.get("data") for entry in item.get("vehicleDetails", [])}
            engine = metrics.get("Power")
            first = metrics.get("First registration")
            location = item.get("location") or {}
            items.append(CarListing(source="autoscout24", url=self.listing_url(item["url"], relative=True),
                                    title=require_title(item["title"]), make=vehicle.get("make"), model=vehicle.get("model"),
                                    published_make_model=True, year=year(first), first_registration=first,
                                    price_raw=raw if currency else None, price=numeric(price.get("priceRaw")) if currency else None,
                                    currency=currency, mileage_km=units(vehicle.get("mileageInKm"), "km"),
                                    country=location.get("countryCode"), location=location.get("city"), city=location.get("city"),
                                    fuel=vehicle.get("fuel"), transmission=vehicle.get("transmission"),
                                    engine=engine, engine_power_kw=engine_fields(engine)["engine_power_kw"],
                                    engine_displacement_cc=units(vehicle.get("engineDisplacementInCCM"), "cc")))
        if not items and data.get("numberOfResults") != 0:
            self.empty_or_changed(self.soup(html), ())
        return ParsedPage(items, page < int(data["numberOfPages"]))

    def parse_listing(self, html, url):
        soup = self.soup(html)
        item = page_data(soup)["listingDetails"]
        vehicle = item["vehicle"]
        offer = {}
        for node in soup.select('script[type="application/ld+json"]'):
            data = json.loads(node.string)
            if isinstance(data, dict) and data.get("@type") == "Product":
                offer = data.get("offers") or {}
                break
        currency = offer.get("priceCurrency") if not item["price"].get("isConditionalPrice") else None
        currency = currency if isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency) else None
        place = item.get("location") or {}
        first = vehicle.get("firstRegistrationDate")
        original_color = vehicle.get("bodyColorOriginal") or vehicle.get("bodyColor")
        equipment = [value["id"] for entries in (vehicle.get("equipment") or {}).values() if isinstance(entries, list)
                     for value in entries if isinstance(value, dict) and isinstance(value.get("id"), str)]
        condition = vehicle.get("damageConditions")
        damage = ", ".join(value for value in condition if isinstance(value, str)) if isinstance(condition, list) else None
        return CarListing(source="autoscout24", url=url, title=require_title(item["title"]),
                          make=vehicle.get("make"), model=vehicle.get("model"), published_make_model=True,
                          year=year(first), first_registration=first, body_type=vehicle.get("bodyType"),
                          mileage_km=numeric(vehicle.get("mileageInKmRaw")), engine=vehicle.get("powerInKw"),
                          engine_displacement_cc=numeric(vehicle.get("rawDisplacementInCCM")),
                          engine_power_kw=numeric(vehicle.get("rawPowerInKw")), engine_power_hp=numeric(vehicle.get("rawPowerInHp")),
                          fuel=(vehicle.get("fuelCategory") or {}).get("formatted"), transmission=vehicle.get("transmissionType"),
                          drivetrain=vehicle.get("driveTrain"), color=original_color,
                          price=numeric(offer.get("price")) if currency else None, currency=currency,
                          price_raw=item["price"].get("priceFormatted") if currency else None,
                          country=place.get("countryCode"), location=place.get("city"), city=place.get("city"),
                          equipment=equipment[:100] or None, condition_raw=damage or None,
                          image_count=len(item.get("images") or []) or None)

    def image_urls(self, html):
        return page_data(self.soup(html))["listingDetails"].get("images") or []
