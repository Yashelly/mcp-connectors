"""Latvian public classifieds using the observed listing tables and gallery."""
import re
from urllib.parse import urlsplit

from ..models import CarListing
from ..parsing import require_title, text_at
from .base import Connector, ConnectorInfo, ParsedPage
from .car_parsing import engine_fields, make_model, price_fields, vin_fields, year


class SSConnector(Connector):
    info = ConnectorInfo("ss", "SS.com", "https://www.ss.com", "cars")
    listing_pattern = r"/msg/lv/transport/cars/[a-z0-9-]+/[a-z0-9-]+/[a-z]+\.html"
    image_hosts = frozenset({"i.ss.com"})
    filters = ()
    make_paths = {"audi": "audi", "bmw": "bmw", "volkswagen": "volkswagen", "toyota": "toyota",
                  "mercedes": "mercedes", "volvo": "volvo", "skoda": "skoda", "honda": "honda",
                  "ford": "ford", "opel": "opel", "nissan": "nissan", "mazda": "mazda",
                  "land rover": "land-rover", "hyundai": "hyundai", "kia": "kia", "lexus": "lexus"}

    def search_url(self, options, page):
        area = self.make_paths.get((options.make or "").casefold(), "today-5")
        tail = f"page{page}.html" if page > 1 else ""
        return f"{self.info.website}/lv/transport/cars/{area}/{tail}"

    def parse_search(self, html, url, page):
        soup = self.soup(html)
        items = []
        for node in soup.select('a.am[href^="/msg/lv/transport/cars/"]'):
            row = node.find_parent("tr")
            fields = row.find_all("td", recursive=False)
            path = urlsplit(node["href"]).path.split("/")
            make = path[5].replace("-", " ").title()
            label = fields[-5].get_text(" ", strip=True)
            label = label.removeprefix(make + " ")
            raw_mileage = fields[-2].get_text(" ", strip=True)
            compact = raw_mileage.split(" ")[0].replace(",", ".")
            odometer = round(float(compact) * 1000) if "tūkst." in raw_mileage and compact.replace(".", "", 1).isdigit() else None
            items.append(CarListing(source="ss", url=self.listing_url(node["href"], relative=True),
                                    title=require_title(f"{make} {label}".strip()), make=make, model=label,
                                    year=year(fields[-4].get_text(strip=True)), country="LV",
                                    mileage_km=odometer, engine=fields[-3].get_text(strip=True),
                                    **price_fields(fields[-1].get_text(" ", strip=True))))
        if not items:
            self.empty_or_changed(soup, ())
        return ParsedPage(items, any(urlsplit(a["href"]).path.endswith(f"/page{page + 1}.html")
                                     for a in soup.select('a[rel="next"][href]')))

    def parse_listing(self, html, url):
        soup = self.soup(html)
        title = require_title(text_at(soup, "#tdo_31"))
        make, model = make_model(title)
        engine = text_at(soup, "#tdo_15")
        fuel = next((token for token in ("dīzelis", "benzīns", "elektrisks") if token in (engine or "").lower()), None)
        odometer = "".join((text_at(soup, "#tdo_16") or "").split())
        metrics = engine_fields(engine)
        size = re.fullmatch(r"(\d[.,]\d) (dīzelis|benzīns)", engine or "")
        if size:
            metrics["engine_displacement_cc"] = round(float(size[1].replace(",", ".")) * 1000)
        return CarListing(source="ss", url=url, title=title, make=make, model=model, country="LV",
                          year=year(text_at(soup, "#tdo_18")), fuel=fuel, engine=engine,
                          mileage_km=int(odometer) if odometer.isdecimal() else None,
                          transmission=text_at(soup, "#tdo_35"), color=text_at(soup, "#tdo_17"),
                          body_type=text_at(soup, "#tdo_32"), image_count=len(gallery(soup)) or None,
                          **metrics, **vin_fields(text_at(soup, "#tdo_1678")),
                          **price_fields(text_at(soup, "#tdo_8")))

    def image_urls(self, html):
        return gallery(self.soup(html))


def gallery(soup):
    return [node["href"] for node in soup.select('a[href^="https://i.ss.com/gallery/"]')
            if node["href"].endswith(".jpg")]
