"""Public ATS boards, explicit employer mappings, and company-first collection."""
import asyncio
from datetime import UTC, datetime
from html import unescape
import json
import logging
import math
import re
import time
from typing import Annotated, Literal
from urllib.parse import quote, urljoin, urlsplit

from bs4 import BeautifulSoup
from pydantic import Field, StringConstraints

from .errors import ConnectorError
from .models import Model
from .security import validate_url
from .storage import now, stable_id

logger = logging.getLogger(__name__)
Slug = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
Mode = Literal["live", "cache", "prefer_cache"]
Provider = Literal["greenhouse", "lever", "ashby", "smartrecruiters"]
WorkType = Literal["remote", "hybrid", "on_site"]

BOARD_HOSTS = {
    "boards.greenhouse.io": ("greenhouse", None),
    "job-boards.greenhouse.io": ("greenhouse", None),
    "job-boards.eu.greenhouse.io": ("greenhouse", "eu"),
    "jobs.lever.co": ("lever", None),
    "jobs.eu.lever.co": ("lever", "eu"),
    "jobs.ashbyhq.com": ("ashby", None),
    "jobs.smartrecruiters.com": ("smartrecruiters", None),
    "careers.smartrecruiters.com": ("smartrecruiters", None),
}
LEVER_PAGE_SIZE = 25
SMART_PAGE_SIZE = 50


class Board(Model):
    provider: Provider
    token: Slug
    region: Literal["eu"] | None = None
    career_page_url: str | None = Field(default=None, max_length=4096)
    evidence: str = Field(default="manual_registry", max_length=200)
    verified_at: str | None = None

    @property
    def key(self):
        return f"{self.provider}:{self.region or 'default'}:{self.token}"


class Company(Model):
    company_id: Slug
    name: Label
    official_website: str = Field(max_length=4096)
    aliases: list[Label] = Field(default_factory=list, max_length=20)
    boards: list[Board] = Field(default_factory=list, max_length=6)


class CareerSearch(Model):
    keywords: list[Label] = Field(default_factory=list, max_length=16)
    locations: list[Label] = Field(default_factory=list, max_length=16)
    work_types: list[WorkType] = Field(default_factory=list, max_length=3)
    include_unknown_eligibility: bool = True
    eligible_country: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")] | None = None
    limit: int = Field(default=30, ge=1, le=100, strict=True)
    mode: Mode = "prefer_cache"


def https_url(value):
    value = validate_url(value)
    if urlsplit(value).scheme != "https":
        raise ConnectorError("invalid_url", "The source URL must use HTTPS")
    return value


def detect(url: str) -> Board | None:
    parts = urlsplit(https_url(url))
    target = BOARD_HOSTS.get(parts.hostname)
    segments = parts.path.strip("/").split("/")
    if target is None or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", segments[0]):
        return None
    if len(segments) > 1 and not ((target[0] == "greenhouse" and segments[1] == "jobs") or
                                  (target[0] == "smartrecruiters" and re.match(r"^\d+(?:-|$)", segments[1]))):
        if target[0] == "greenhouse" or not re.fullmatch(r"[a-fA-F0-9-]{36}", segments[1]):
            return None
    return Board(provider=target[0], region=target[1], token=segments[0], career_page_url=url)


def plain(value):
    return BeautifulSoup(unescape(value), "html.parser").get_text(" ", strip=True)[:30000] if isinstance(value, str) else None


def workplace(value):
    if not isinstance(value, str):
        return None
    return {"remote": "remote", "hybrid": "hybrid", "onsite": "on_site", "on-site": "on_site"}.get(value.lower())


def salary(low=None, high=None, currency=None, period=None, raw=None):
    def number(x):
        return x if type(x) in (float, int) and math.isfinite(x) and 0 <= x < 1e12 else None
    return {"salary_min": number(low), "salary_max": number(high), "salary_currency": currency,
            "salary_period": period, "salary_basis": None, "salary_raw": raw}


def normalize(company: Company, board: Board, item: dict) -> dict:
    if not isinstance(item, dict):
        raise ValueError("Expected object")
    source_id = item.get("id")
    if type(source_id) not in {str, int} or not 1 <= len(str(source_id)) <= 200:
        raise ValueError("Invalid job identity")
    department = team = employment = work = published = updated = country = application = seniority = None
    pay = salary()
    requirements = None
    if board.provider == "greenhouse":
        title, url = item["title"], item["absolute_url"]
        locations = [(item.get("location") or {}).get("name")]
        departments = [entry["name"] for entry in item.get("departments", []) if entry.get("name")]
        department = ", ".join(departments) or None
        description = plain(item.get("content"))
        published, updated = item.get("first_published"), item.get("updated_at")
    elif board.provider == "lever":
        title, url, application = item["text"], item["hostedUrl"], item.get("applyUrl")
        categories = item.get("categories") or {}
        locations = [categories.get("location"), *(categories.get("allLocations") or [])]
        department, team, employment = (categories.get(f) for f in ("department", "team", "commitment"))
        description = item.get("descriptionPlain") or plain(item.get("description"))
        sections = [plain(section.get("content")) for section in item.get("lists", [])
                    if "requirement" in (section.get("text") or "").casefold()]
        requirements = [value for value in sections if value] or None
        work, country = workplace(item.get("workplaceType")), item.get("country")
        bounds = item.get("salaryRange") or {}
        pay = salary(bounds.get("min"), bounds.get("max"), bounds.get("currency"), bounds.get("interval"),
                     item.get("salaryDescriptionPlain"))
        created = item.get("createdAt")
        if type(created) in (int, float) and 0 < created < 4102444800000:
            published = datetime.fromtimestamp(created / 1000, UTC).isoformat()
    elif board.provider == "ashby":
        title, url, application = item["title"], item["jobUrl"], item.get("applyUrl")
        locations = [item.get("location"), *[entry.get("location") for entry in item.get("secondaryLocations") or []]]
        department, team, employment = (item.get(f) for f in ("department", "team", "employmentType"))
        work = workplace(item.get("workplaceType")) or ("remote" if item.get("isRemote") is True else None)
        published = item.get("publishedAt")
        description = item.get("descriptionPlain") or plain(item.get("descriptionHtml"))
        comp = item.get("compensation") or {}
        if item.get("shouldDisplayCompensationOnJobPostings") is not False:
            entries = [part for part in comp.get("summaryComponents") or [] if part.get("compensationType") == "Salary"]
            primary = entries[0] if len(entries) == 1 else {}
            pay = salary(primary.get("minValue"), primary.get("maxValue"), primary.get("currencyCode"),
                         primary.get("interval"), comp.get("compensationTierSummary"))
    else:
        title = item["name"]
        if not re.fullmatch(r"[0-9]+", str(source_id)):
            raise ValueError("Invalid SmartRecruiters posting ID")
        # The public list identifies a posting, but does not publish its human-facing job URL.
        # Use the documented public detail endpoint unless that record supplies a posting URL.
        url = f"https://api.smartrecruiters.com/v1/companies/{quote(board.token, safe='')}/postings/{source_id}"
        location = item.get("location") or {}
        locations = [location.get("fullLocation") or location.get("city")]
        country = location.get("country")
        country = country.upper() if isinstance(country, str) else None
        work = "remote" if location.get("remote") is True else "hybrid" if location.get("hybrid") is True else None
        department = (item.get("department") or {}).get("label")
        employment = (item.get("typeOfEmployment") or {}).get("label")
        seniority = (item.get("experienceLevel") or {}).get("label")
        published = item.get("releasedDate")
        description = None
    url = https_url(url)
    if application:
        application = https_url(application)
    if not isinstance(title, str) or not title.strip() or len(title) > 1000:
        raise ValueError("Invalid job title")
    locations = list(dict.fromkeys(value[:500] for value in locations if isinstance(value, str) and value.strip()))
    return {
        "kind": "job", "listing_id": stable_id(company.company_id, board.key, str(source_id)),
        "source": board.provider, "source_listing_id": str(source_id), "canonical_url": url, "apply_url": application,
        "company_id": company.company_id, "company_name": company.name, "title": title,
        "department": department, "team": team, "seniority": seniority, "employment_type": employment,
        "locations": locations, "location": locations[0] if locations else None,
        "country_codes": [country] if isinstance(country, str) and re.fullmatch(r"[A-Z]{2}", country) else [],
        "work_type": work, "remote_eligibility": "unknown", "eligible_countries": [], "eligibility_evidence": None,
        **pay, "description": description[:30000] if isinstance(description, str) else None,
        "requirements": requirements, "benefits": None, "published_at": published, "updated_at": updated,
        "listing_status": "active", "field_provenance": {"board": board.key, "location": "published",
                                                        "company_name": "registry"},
        "source_metadata": {"board": board.key},
    }


def endpoint(board: Board, offset: int) -> str:
    token = quote(board.token, safe="")
    if board.provider == "greenhouse":
        prefix = "boards-api.eu.greenhouse.io" if board.region == "eu" else "boards-api.greenhouse.io"
        return f"https://{prefix}/v1/boards/{token}/jobs?content=true"
    if board.provider == "lever":
        prefix = "api.eu.lever.co" if board.region == "eu" else "api.lever.co"
        return f"https://{prefix}/v0/postings/{token}?mode=json&limit={LEVER_PAGE_SIZE}&skip={offset}"
    if board.provider == "smartrecruiters":
        return f"https://api.smartrecruiters.com/v1/companies/{token}/postings?destination=PUBLIC&limit={SMART_PAGE_SIZE}&offset={offset}"
    return f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true"


class Career:
    def __init__(self, store, http, ttl=1800):
        self.store, self.http, self.ttl = store, http, ttl

    async def detail(self, row):
        if row["source"] != "smartrecruiters":
            return row
        url = row["canonical_url"]
        response = await self.http.get(url, frozenset({"api.smartrecruiters.com"}), limit=500_000, timeout=8)
        try:
            data = json.loads(response.body)
            if str(data["id"]) != row["source_listing_id"] or data.get("active") is False:
                raise ValueError("Posting identity or active status changed")
            sections = data["jobAd"]["sections"]
            def section(name):
                value = sections.get(name)
                return plain(value.get("text") if isinstance(value, dict) else value)
            requirements = section("qualifications")
            return {**row, "canonical_url": https_url(data["postingUrl"]),
                    "apply_url": https_url(data["applyUrl"]) if data.get("applyUrl") else None,
                    "description": section("jobDescription"),
                    "requirements": [requirements] if requirements else None,
                    "source_metadata": {**row["source_metadata"], "detail_url": url}}
        except (ValueError, KeyError, TypeError, RecursionError) as error:
            raise ConnectorError("layout_changed", "Invalid SmartRecruiters posting detail") from error

    async def fetch(self, company, board, *, max_pages=5):
        rows, errors, pages, complete = [], [], 0, False
        ids = set()
        size = {"lever": LEVER_PAGE_SIZE, "smartrecruiters": SMART_PAGE_SIZE}.get(board.provider)
        for page in range(max_pages if size else 1):
            try:
                url = endpoint(board, page * (size or 0))
                try:
                    payload = await self.http.get(url, frozenset({urlsplit(url).hostname}), limit=20 * 1024 * 1024,
                                                  timeout=9 if size else 20)
                except ConnectorError as error:
                    if page != 0 or board.provider != "lever" or error.detail.code not in {"timeout", "network_error"}:
                        raise
                    # Preserve a first, smaller page as partial evidence when a larger request stalls.
                    url = url.replace(f"&limit={size}&", "&limit=5&")
                    payload = await self.http.get(url, frozenset({urlsplit(url).hostname}), limit=2 * 1024 * 1024,
                                                  timeout=9)
                    errors.append("Initial Lever page failed; collected a reduced first page")
                    size = 5
                    max_pages = 1
                if payload.mime != "application/json":
                    raise ValueError("Unexpected content type")
                data = json.loads(payload.body)
                jobs = data if board.provider == "lever" else data["content" if board.provider == "smartrecruiters" else "jobs"]
                if not isinstance(jobs, list):
                    raise ValueError("Missing jobs array")
                pages += 1
                duplicates = 0
                for item in jobs[:2000]:
                    try:
                        if board.provider == "ashby" and item.get("isListed") is False:
                            continue
                        row = normalize(company, board, item)
                        key = row["listing_id"]
                        if key in ids:
                            duplicates += 1
                        else:
                            ids.add(key)
                            rows.append(row)
                    except (ConnectorError, KeyError, TypeError, ValueError, AttributeError):
                        if "Malformed job records" not in errors:
                            errors.append("Malformed job records")
                if duplicates:
                    errors.append("Board repeated listing IDs")
                    break
                if max_pages == 1 and board.provider == "lever" and size == 5:
                    complete = len(jobs) < size
                    break
                if size is None:
                    total = data.get("meta", {}).get("total", len(jobs))
                    complete = total == len(jobs) and len(jobs) <= 2000
                    break
                if len(jobs) < size or (board.provider == "smartrecruiters" and page * size + len(jobs) >= data["totalFound"]):
                    complete = True
                    break
                if len(jobs) > size:
                    errors.append("Board did not honor page size")
                    break
            except ConnectorError as error:
                errors.append(error.detail.message)
                return rows, ("partial" if rows else error.detail.code), pages, False, errors
            except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
                errors.append("Unexpected public board response")
                return rows, ("partial" if rows else "layout_changed"), pages, False, errors
        status = ("partial" if rows else "layout_changed") if errors else "partial" if not complete else "ok" if rows else "empty"
        return rows, status, pages, complete and not errors, errors

    async def collect_board(self, company, board, mode):
        started = time.monotonic()
        key = f"career:{company.company_id}:{board.key}"
        fresh, cached = await asyncio.to_thread(self.store.source, key, self.ttl)
        summary = {"board": board.key, "new": 0, "changed": 0}
        if mode == "cache" or (mode == "prefer_cache" and cached is not None and not fresh["stale"] and fresh["status"] in {"ok", "empty"}):
            status = "partial" if cached is not None and (fresh.get("newer_attempt_failed") or fresh["status"] == "partial") else (
                "ok" if cached else "empty" if cached == [] else "unverified")
            return cached or [], {**summary, "status": status, "freshness": fresh, "mode": "cache",
                                  "pages_fetched": 0, "coverage_complete": cached is not None and status != "partial"}
        try:
            async with asyncio.timeout(45):
                rows, status, pages, complete, errors = await self.fetch(company, board)
        except TimeoutError:
            rows, status, pages, complete, errors = [], "timeout", 0, False, ["Board budget expired"]
        rows, changes = await asyncio.to_thread(self.store.observe, rows, source_result=(key, status))
        fresh, _ = await asyncio.to_thread(self.store.source, key, self.ttl)
        logger.info("career_board board=%s status=%s pages=%d records=%d duration_ms=%d",
                    board.key, status, pages, len(rows), int(1000 * (time.monotonic() - started)))
        return rows, {**summary, **changes, "status": status, "freshness": fresh, "mode": "live",
                      "pages_fetched": pages, "coverage_complete": complete, "truncated": not complete and bool(pages),
                      "errors": errors}

    async def search(self, keys, options):
        async def collect(key):
            entry = await asyncio.to_thread(self.store.company, key)
            if not entry or entry.get("status") == "ambiguous":
                return [], {"company_id": key, "status": "unverified" if not entry else "ambiguous"}
            company = Company.model_validate(entry)
            if not company.boards:
                return [], {"company_id": company.company_id, "status": "unverified"}
            outcomes = await asyncio.gather(*(self.collect_board(company, board, options.mode)
                                              for board in company.boards))
            items = [item for rows, _ in outcomes for item in rows]
            coverage = [details for _, details in outcomes]
            successes = [detail for detail in coverage if detail["status"] in {"ok", "empty"}]
            status = "ok" if len(successes) == len(coverage) else "partial" if successes or items else "unavailable"
            return items, {"company_id": company.company_id, "status": status, "boards": coverage}

        outcomes = await asyncio.gather(*(collect(key) for key in dict.fromkeys(keys)))
        dedup = {}
        coverage = []
        discovered = 0
        for rows, details in outcomes:
            coverage.append(details)
            discovered += len(rows)
            for row in rows:
                if not matches(row, options):
                    continue
                key = (row["company_id"], row["canonical_url"])
                if key not in dedup:
                    dedup[key] = {**row, "related_listing_ids": []}
                elif row["listing_id"] != dedup[key]["listing_id"]:
                    dedup[key]["related_listing_ids"].append(row["listing_id"])
        return {"companies_requested": list(keys), "coverage": coverage, "vacancies_discovered": discovered,
                "companies_checked": [c["company_id"] for c in coverage if c["status"] == "ok"],
                "companies_partial": [c["company_id"] for c in coverage if c["status"] == "partial"],
                "companies_unavailable": [c["company_id"] for c in coverage if c["status"] == "unavailable"],
                "companies_without_sources": [c["company_id"] for c in coverage if c["status"] in {"unverified", "ambiguous"}],
                "new": sum(board["new"] for company in coverage for board in company.get("boards", [])),
                "changed": sum(board["changed"] for company in coverage for board in company.get("boards", [])),
                "truncated": len(dedup) > options.limit,
                "items": list(dedup.values())[:options.limit]}

    async def discover(self, company, website):
        url = https_url(website)
        if urlsplit(url).query:
            raise ConnectorError("invalid_url", "Official website must not contain a query")
        host = urlsplit(url).hostname
        bare = host.removeprefix("www.")
        hosts = frozenset({host, bare, "www." + bare})
        queue, seen, boards, failures, attempted = [url], set(), {}, [], set()
        async with asyncio.timeout(50):
            while queue and len(seen) < 4:
                current = queue.pop(0)
                if current in seen:
                    continue
                seen.add(current)
                try:
                    response = await self.http.get(current, hosts, limit=2_000_000, timeout=10)
                    if response.mime != "text/html":
                        raise ConnectorError("layout_changed", "Expected an official HTML page")
                except ConnectorError as error:
                    failures.append(error.detail.model_dump(exclude_none=True))
                    continue
                soup = BeautifulSoup(response.body, "html.parser")
                for element in soup.select("a[href], iframe[src]")[:500]:
                    target = urljoin(response.url, element.get("href") or element.get("src"))
                    try:
                        target = https_url(target)
                        board = detect(target)
                    except ConnectorError:
                        continue
                    if board and len(attempted) < 3 and board.key not in attempted:
                        attempted.add(board.key)
                        _, status, _, _, _ = await self.fetch(company, board, max_pages=1)
                        if status in {"ok", "empty", "partial"}:
                            board.evidence = response.url
                            board.verified_at = now()
                            boards[board.key] = board
                        else:
                            failures.append({"board": board.key, "status": status})
                    if (urlsplit(target).hostname in hosts and not urlsplit(target).query and
                            re.search(r"/(careers?|jobs?|join-us|work-with-us)(/|$)", urlsplit(target).path, re.I)):
                        queue.append(target)
        if boards:
            company.boards = list({board.key: board for board in [*company.boards, *boards.values()]}.values())[:6]
            await asyncio.to_thread(self.store.put_company, company.model_dump())
        return {"company": company.model_dump(), "status": "verified" if boards else "unverified",
                "pages_checked": len(seen), "failures": failures}


def matches(row, options):
    terms = f"{row['title']} {row['description'] or ''}".casefold()
    places = " ".join(row["locations"]).casefold()
    return (not options.keywords or any(word.casefold() in terms for word in options.keywords)) and (
        not options.locations or any(place.casefold() in places for place in options.locations)) and (
        not options.work_types or row["work_type"] in options.work_types) and (
        not options.eligible_country or options.eligible_country in row["eligible_countries"] or
        (row["remote_eligibility"] == "unknown" and options.include_unknown_eligibility))
