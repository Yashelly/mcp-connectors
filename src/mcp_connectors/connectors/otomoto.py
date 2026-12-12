"""Polish listings with separate sale price, offer identity, and gallery."""
import json
from urllib.parse import urlencode

from ..models import CarListing
from ..parsing import require_title, text_at
from .base import Connector, ConnectorInfo, ParsedPage
from .car_parsing import engine_fields, make_model, vin_fields, year


def advert(soup):
    return json.loads(soup.select_one("#__NEXT_DATA__").string)["props"]["pageProps"]["advert"]


def gallery(data):
    return [photo["url"] for photo in data.get("images", {}).get("photos", []) if isinstance(photo.get("url"), str)]


def whole(value):
    value = "".join(str(value).split())
    return int(value) if value.isascii() and value.isdecimal() and len(value) <= 10 else None


class OtomotoConnector(Connector):
    info = ConnectorInfo("otomoto", "OTOMOTO", "https://www.otomoto.pl", "cars")
    listing_pattern = r"/osobowe/oferta/[a-zA-Z0-9-]+-ID[A-Za-z0-9]+\.html"
    image_hosts = frozenset({"ireland.apollo.olxcdn.com"})
    filters = ()

    def search_url(self, options, page):
        return self.info.website + "/osobowe?" + urlencode({"page": page})

    def parse_search(self, html, url, page):
        soup = self.soup(html)
        items, seen = [], set()
        for card in soup.select("article"):
            heading = card.select_one('h2 a[href*="/osobowe/oferta/"], h3 a[href*="/osobowe/oferta/"]')
            if not heading:
                continue
            link = self.listing_url(heading["href"], relative=True)
            if link in seen:
                continue
            seen.add(link)
            title = require_title(heading.get_text(" ", strip=True))
            make, model = make_model(title)
            items.append(CarListing(source="otomoto", url=link, title=title, make=make, model=model, country="PL"))
        if not items:
            self.empty_or_changed(soup, ())
        return ParsedPage(items, len(items) >= 30)

    def parse_listing(self, html, url):
        soup = self.soup(html)
        data = advert(soup)
        params = data["parametersDict"]

        def attr(key):
            values = params.get(key, {}).get("values", [])
            return values[0].get("label") if values else None

        price = data.get("price") or {}
        currency = price.get("currency") if price.get("currency") in {"PLN", "EUR"} else None
        price_value = whole(price.get("value"))
        make, model = attr("make"), attr("model")
        engine = " ".join(x for x in [attr("engine_capacity"), attr("engine_power")] if x) or None
        vin = text_at(soup, '[data-testid="advert-vin"]')
        return CarListing(source="otomoto", url=url, title=require_title(data["title"]), make=make, model=model,
                          published_make_model=bool(make and model), country="PL", year=year(attr("year")),
                          price=price_value if currency else None, currency=currency,
                          price_raw=f"{price_value} {currency}" if price_value is not None and currency else None,
                          mileage_km=whole((attr("mileage") or "").removesuffix(" km")),
                          fuel=attr("fuel_type"), transmission=attr("gearbox"), body_type=attr("body_type"),
                          drivetrain=attr("transmission"), color=attr("color"), engine=engine,
                          date_posted=data.get("originalCreatedAt"),
                          image_count=len(gallery(data)) or None, **vin_fields(vin), **engine_fields(engine))

    def image_urls(self, html):
        return gallery(advert(self.soup(html)))
