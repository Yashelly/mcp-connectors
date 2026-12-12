import json
from urllib.parse import urlencode, parse_qs, urlsplit

from ..models import CarListing, CarSearch
from ..parsing import clean, text_at, require_title
from .base import Connector, ConnectorInfo, ParsedPage
from .car_parsing import engine_fields, make_model, mileage, parameter_values, price_fields, vin_fields, year


class AutopliusConnector(Connector):
    image_hosts = frozenset({"autoplius-img.dgn.lt"})
    info = ConnectorInfo("autoplius", "Autoplius", "https://autoplius.lt", "cars", live_status="passed", last_live_check="2026-09-21", live_browser="visible-chrome")
    listing_pattern = r"/skelbimai/[^/]+-\d+\.html"
    filters = ("query", "price_from", "price_to", "year_from", "year_to")

    def search_url(self, options: CarSearch, page: int):
        params = {"page_nr": page}
        for field, key in (("query", "qt"), ("price_from", "sell_price_from"), ("price_to", "sell_price_to"),
                           ("year_from", "make_date_from"), ("year_to", "make_date_to")):
            value = getattr(options, field)
            if value is not None and value != "":
                params[key] = value
        return self.info.website + "/skelbimai/naudoti-automobiliai?" + urlencode(params)

    def parse_search(self, html, url, page):
        soup = self.soup(html)
        items = []
        for node in soup.select("a.announcement-item"):
            title = require_title(text_at(node, ".announcement-title"))
            make, model = make_model(title)
            values = [clean(n) for n in node.select(".announcement-parameters-block span") if clean(n)]
            location = values[-1] if values and all(v is None for v in parameter_values([values[-1]]).values()) else None
            items.append(CarListing(source=self.info.id, url=self.listing_url(node["href"], relative=True),
                title=title, make=make, model=model, year=year(text_at(node, ".announcement-title-parameters")),
                location=location, country="LT",
                **price_fields(text_at(node, ".announcement-pricing-info > strong")), **parameter_values(values)))
        if not items:
            self.empty_or_changed(soup, ("Pagal šiuos paieškos kriterijus skelbimų nerasta",))
        more = any(parse_qs(urlsplit(a["href"]).query).get("page_nr") == [str(page + 1)] for a in soup.select('a[rel="next"][href]'))
        return ParsedPage(items, more)

    def parse_listing(self, html, url):
        soup = self.soup(html)
        title = require_title(text_at(soup, ".title-text"))
        fields = {text_at(n, ".parameter-label"): text_at(n, ".parameter-value") for n in soup.select(".parameter-row")}
        crumbs = [n for n in soup.select("li.crumb a") if "/skelbimai/naudoti-automobiliai/" in n.get("href", "")]
        price = soup.select_one(".price")
        if price:
            for extra in price.select(".cash-usage-limit-container"):
                extra.decompose()
        return CarListing(source=self.info.id, url=url, title=title,
            make=clean(crumbs[0]) if crumbs else None, model=clean(crumbs[1]) if len(crumbs) > 1 else None,
            year=year(fields.get("Pirma registracija")), fuel=fields.get("Kuro tipas"), transmission=fields.get("Pavarų dėžė"),
            mileage_km=mileage(fields.get("Rida")), engine=fields.get("Variklis"), color=fields.get("Spalva"),
            body_type=fields.get("Kėbulo tipas"), drivetrain=fields.get("Varantieji ratai"), country="LT",
            first_registration=fields.get("Pirma registracija"), published_make_model=len(crumbs) > 1,
            image_count=len(gallery(soup)) or None,
            **vin_fields(fields.get("Kėbulo numeris (VIN)")), **engine_fields(fields.get("Variklis")),
            description=text_at(soup, ".announcement-description"), location=text_at(soup, ".seller-contact-location-content"),
            **price_fields(clean(price)))

    def image_urls(self, html):
        return gallery(self.soup(html))


def gallery(soup):
    for script in soup.select("script"):
        raw = script.string or ""
        if "mediaGalleryItems =" in raw:
            data, _ = json.JSONDecoder().raw_decode(raw.split("mediaGalleryItems =", 1)[1].lstrip())
            if isinstance(data, list):
                return [item["url"] for item in data if isinstance(item, dict) and item.get("type") == "photo"
                        and not item.get("aiContent") and isinstance(item.get("url"), str)]
    return []
