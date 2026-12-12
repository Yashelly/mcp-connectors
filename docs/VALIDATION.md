# Validation record

## Windows autostart: September 21, 2026

`scripts/autostart.ps1` installs an interactive, least-privilege scheduled task
for the current Windows user and checkout. The exported definition has a logon
trigger, an indefinite one-minute recovery trigger, no execution time limit,
and `IgnoreNew` for concurrent starts. Stop disables recovery before terminating
the task. No Windows automatic-login settings or user credentials are changed.

The console-free Python entry point fixes visible browser settings, writes
rotating local logs, and assigns itself and browser descendants to a Windows
job with kill-on-close behavior. A forced-exit test verifies descendant cleanup.
`pywin32==312`, already present in `requirements.lock`, is now an explicit
Windows runtime dependency.

The Windows check suite contains 42 tests plus real stdio and HTTP MCP checks.
The additional tests cover the actual exported task definition, management
ordering, unrelated-task protection, and forced process-tree termination.

The opt-in `scripts/smoke_autostart.ps1` check registers a temporary real task,
verifies MCP and visible Chromium offline, kills the server process, waits for
the actual recovery trigger, verifies MCP again, and confirms that stopping the
task releases its port. The temporary task is removed afterward. This check
passed on Windows 11. Reboot/logon triggers were inspected in the task definition;
the host was not rebooted or signed out during validation. Windows Server,
automatic Windows login, and a ChatGPT tunnel were not tested or configured.

## Visible-session follow-up: September 21, 2026

The user requested visible operation after the headless car-site failures.
Visible Google Chrome is now the default, driven by Playwright's Chromium
engine, with a dedicated `.browser_profiles/chrome` profile. Bundled Chromium
is available through `MCP_BROWSER_CHANNEL=chromium`; explicit headless mode
retains isolated temporary contexts. No personal browser profile was imported.

Final real MCP stdio command:

```powershell
$env:MCP_VERIFICATION_TIMEOUT_SECONDS = "0"
.\.venv\Scripts\python.exe .\scripts\live_smoke.py --extended --output artifacts/live-visible-final.json
```

Verification waiting was disabled only for this final test to avoid asking the
user to repeat a looping challenge. Production defaults to a bounded 120-second
manual wait. The final report records `headless=false`, `browser_channel=chrome`.

| Source | Filtered search | Detail | Empty probe | Page 2 |
|---|---|---|---|---|
| CVbankas | `ok`, 2 items | `ok` | `empty` | `ok`, 2 items |
| CVmarket | `ok`, 2 items | `ok` | `empty` | `ok`, 2 items |
| CVonline | `ok`, 2 items | `ok` | `empty` | `ok`, 2 items |
| Autoplius | `ok`, 2 items | `ok` | `empty` | `ok`, 2 items |
| Autogidas | `blocked`, HTTP 403 | `blocked`, pending verification | Not run | Not run |

The suite exits **1** because Autogidas remains blocked. Its final detail call
did not overwrite the pending search challenge. An earlier direct detail
navigation also returned a verification page. Four sources passed all live
probes. Autoplius detail populated make/model, year, sale price/currency/raw
text, mileage, fuel, transmission, engine, location, and description; no
publication date was available.

Autogidas was investigated with visible bundled Chromium and installed Chrome,
both using new dedicated profiles. Some unfiltered/filtered pages returned
HTTP 200, but other searches and detail navigation requested Cloudflare
verification. The user reported that manual completion looped. The same
filtered request could fail without our request interception, so the loop is
not explained solely by the network guard. A single successful page was not
counted as a successful connector.

An accessible Autogidas page also exposed native finance banners sharing the
`item-link` class. The parser now excludes the observed `rel="sponsored"`
banners while still rejecting malformed real cards. A fixture-based regression
test covers that distinction.

Persistent-session tests use real Chromium with synthetic local responses and
temporary profiles. They check source-tab reuse, closed-tab recovery, cookie
persistence after restart, manual completion, bounded expiry, immediate return
for an unresolved retry, and no manual wait in headless mode. The challenge
provider frame is permitted with public DNS checks; unrelated frames remain
blocked. Existing redirect/private-address tests remain in place.

Windows setup was repeated successfully. The current `scripts/check.ps1`
suite includes **36 tests** and real MCP stdio/Streamable HTTP checks.
No automated CAPTCHA solving, fingerprint spoofing, or personal cookie import
was added. A visible desktop and installed Google Chrome are required by the
default mode. One process can use a profile at a time. Manual verification does
not guarantee acceptance by the site.

## Initial headless baseline

Date: September 21, 2026. Platform: Windows 11, Python 3.12, Playwright 1.63.0
bundled Chromium, headless mode, MCP Python SDK 2.2.0. No saved browser profile,
cookies, login state, proxy rotation, or CAPTCHA solving was used.

### Headless MCP results

Equivalent command with the current CLI:

```powershell
.\.venv\Scripts\python.exe .\scripts\live_smoke.py --headless --extended
```

The check used a real MCP stdio client. Job queries were `python`, city `Vilnius`,
limit 2, one page. Car filters were EUR 10,000–20,000 and years 2015–2020,
limit 2. A separate impossible keyword and unfiltered page 2 were checked for
accessible sources. Full local reports are in Git-ignored
`artifacts/live-smoke.json`; this document records the shareable summary.

| Source | Search | Detail | Empty probe | Page 2 |
|---|---|---|---|---|
| CVbankas | `ok`, 2 items | `ok` | `empty`, 0 items | `ok`, 2 items |
| CVmarket | `ok`, 2 items | `ok` | `empty`, 0 items | `ok`, 2 items |
| CVonline | `ok`, 2 items | `ok` | `empty`, 0 items | `ok`, 2 items |
| Autoplius | `blocked`, HTTP 403 | `blocked`, HTTP 403 | Not run locally | Not run locally |
| Autogidas | `blocked`, HTTP 403 | `blocked`, HTTP 403 | Not run locally | Not run locally |

The complete live suite exits **1**, correctly reflecting two blocked sources.
It is not an all-sites pass. The job-only suite can be run separately.
CVbankas and CVmarket detail records populated company, location, salary,
description, requirements, and publication date. CVonline populated company,
location, salary, description, and publication date; the checked card did not
produce a recognized requirements list, so that field remained null.

Both car sites returned localized Cloudflare verification pages. The observed
markers included `Luktelėkite...`, `Tikriname jūsų naršyklę`, and
`Saugumo patvirtinimo atlikimas`. Blocking remained explicit for search and
direct detail requests, with no records fabricated from the challenge page.

### Observed structures and regressions

| Source | Verified search parameters | Primary search/detail evidence |
|---|---|---|
| CVbankas | `keyw`, `location[]`, `page` | `a.list_a`; `#jobad_heading1`, `#jobad_company_title`, salary component, itemprop description/date |
| CVmarket | `search[keyword]`, `search[locations][]`, `start` in steps of 30 | `a.jobad-url`; public JobPosting JSON-LD and employer header |
| CVonline | `keywords[0]`, `towns[0]`, `limit=20`, `offset` | `__NEXT_DATA__`, `searchResults`, vacancy ID links and detail payload |
| Autoplius | `qt`, `sell_price_from/to`, `make_date_from/to`, `page_nr` | `a.announcement-item`; `.title-text`, `.parameter-row`, `.price` |
| Autogidas | `f_376`, `f_215/216`, `f_41/42`, `page` | `a.item-link`; `h1.sticky-title`, `.sticky-price strong`, label/value pairs |

CVonline keyword/city parameters were captured by submitting the actual public
form, then checked with a fresh headless navigation. City IDs for all exposed
cities came from site forms or public location data; the live smoke exercised
Vilnius, not every city individually.

CVmarket's `start=0` redirect double-encoded bracketed parameters and silently
dropped filters. The adapter omits `start` on page 1. Its JSON-LD also referenced
`PostalAddress` IDs while defining `Address` IDs; the adapter resolves this
observed discrepancy and uses the visible employer header when the referenced
organization has no definition. Tests reproduce both failures.

CVonline's town dictionary sometimes arrives as a list. Both representations
are fixture-tested. A simple `keywords` parameter was rejected by the site;
the adapter uses the observed indexed key `keywords[0]`.

Public car DOM was inspected through the in-app browser because local headless
requests were blocked. Price/year values were verified on filtered page 2,
including selected form values and the next-page links. Explicit empty messages
and detail fields were inspected. These observations support selectors and
fixture parsing, **not** local runtime accessibility. Full attribution and
example public paths are in [fixture provenance](../tests/fixtures/README.md).

### Automated checks at the initial baseline

Completed on the recorded host: `scripts/setup.ps1` exited 0;
`scripts/check.ps1` exited 0 with **29 tests passed**, consistent installed
dependencies, and successful real MCP stdio and Streamable HTTP checks.

Run `scripts/check.ps1` for dependency consistency, all unit/integration tests,
and real MCP stdio plus loopback Streamable HTTP smoke. Coverage includes:

- Search/detail parsing, missing fields, empty markers, and challenge pages for
  all five sources.
- Salary decimals/ranges, sale price versus loan/export amounts, verified query
  parameters, city mappings, and source data variations.
- Input bounds, unknown options, invalid URLs, private DNS/mixed DNS answers,
  blocked subresources, and navigation limits.
- A real Chromium redirect fulfilled locally with an HTTP 302 to loopback;
  interception rejects it before following the destination.
- Pagination limits, deduplication, repeated-page detection, and retained
  records when a later page fails.
- Lazy startup, browser recovery/cleanup, tool registration, MCP validation,
  and JavaScript execution over both transports.

Windows setup installs the pinned dependencies and Chromium. Check scripts do
not contact target sites. Live checks are separate and intentionally small.

### Remaining limits at the initial baseline

- Car-site local headless access is blocked. Successful end-to-end car search
  and detail extraction has not been demonstrated on this host.
- Only the documented filters and five job cities are exposed. The live suite
  does not exhaust all combinations, cities, or pages.
- Fixtures are reduced and anonymized DOM excerpts, not complete site archives.
  Rare listing layouts may require additional fixtures.
- Requirements extraction recognizes specific heading/list structures. Dates,
  currency, periods, and other absent source values remain null rather than
  being inferred. Autoplius detail publication date was not available.
- URL/DNS checks are an application safeguard. They are not DNS pinning or an
  operating-system network sandbox; sites remain untrusted external content.
- Remote hosting, authentication, TLS, Windows service installation, and
  sustained-load testing were not part of this implementation.


## Tunnel deployment and recovery (September 22, 2026)

- The user supplied successful home-host client v0.0.14 startup logs and a
  `ready` response from `/readyz`, then reported successful ChatGPT health,
  connector listing and CVbankas search calls. This is user-provided deployment
  evidence, not a fresh live check of every source.
- `scripts/check.ps1` passed 48 tests and both stdio and HTTP MCP/browser smoke
  checks after the tunnel launcher was added.
- `scripts/smoke_tunnel_autostart.ps1` passed with a real temporary Windows
  scheduled task and dummy child: launch, restart after forced child exit,
  and descendant termination when the task stops. Temporary artifacts were
  removed. No real tunnel credential or OpenAI connection was used in this test.
- Tests cover task XML, secret decoding, child-only environment, log redaction,
  safe preflight failure output, and disabling recovery before stopping.
- The new managed tunnel task still needs installation on the home server.
  Reboot, sign-out, Windows Server editions, and real OpenAI outage recovery
  were not tested. Periodic triggers recover exited processes, not hangs.


## Autoplius exterior color (September 26, 2026)

Inspected a real visible-Chrome search result and listing 32152464 (Volkswagen
Passat). Its `.parameter-row` contained `.parameter-label` = `Spalva` and
`.parameter-value` = `Pilka / sidabrinė`. A real stdio MCP `get_listing` call
returned `status: ok` and that exact value in `item.color` after the fix.
The reduced fixture preserves the observed color row. Regression coverage checks
serialization, absent/blank color and search summaries returning null.

`scripts/check.ps1` passed 49 tests and stdio/HTTP smoke. The initial sandboxed
run denied CIM access for three existing Task Scheduler tests; rerunning with
Windows CIM access passed. Other source websites were not live-tested for this
field-only change. Autogidas color extraction is not implemented.

## Optional LinkedIn MCP backend (October 29, 2026)

- Confirmed that Agent Reach 1.5's LinkedIn channel references
  `stickerdaniel/linkedin-mcp-server`. Agent Reach's current main branch uses
  OpenCLI; this integration intentionally follows the requested earlier MCP
  backend. Inspected the published 4.28.0 wheel, rather than assuming its API
  matches the upstream main branch. The published package is now named
  `mcp-server-linkedin`.
- Installed the backend in an isolated `.venv-linkedin` using Python 3.12.14.
  The existing main environment remains Python 3.12.2 with MCP SDK 2.2.0.
  All optional dependencies are pinned in `requirements.linkedin.lock`.
  `scripts/linkedin.ps1 -Action Setup` and the isolated dependency check passed.
- Started the actual upstream 4.28.0 HTTP server on loopback port 8001.
  A real MCP client connected through the main server's stdio tools and
  `linkedin_status` found all four required upstream read tools, with no
  missing tools. This verifies MCP transport compatibility, not LinkedIn login.
- The first live search attempt exposed an upstream Windows private-state
  preflight rejection: the home-directory ancestry grants a sandbox account
  replacement rights, so the managed browser installer refused its temporary
  directory. This occurred before a LinkedIn request; it was not site blocking.
  No home-directory ACLs or existing AppContainer/sandbox grants were changed.
- The launcher now selects installed Chrome and creates a separate per-user
  state root under ProgramData, with owner-only state/installer directories.
  New directories are hardened with upstream helpers; existing directories
  and their ancestry are verified without changing their ACLs. Repeated
  private-state preflight passed. The backend then opened a separate visible
  Chrome profile for manual LinkedIn login, with automatic browser-cookie
  imports disabled.
- The subsequent live search returned the upstream's explicit login-in-progress
  message. Authentication, successful live job search/detail extraction, people
  profiles, company pages, and LinkedIn filter behavior remain **unverified**.
  The login window and backend were left running for manual completion.
  `scripts/smoke_linkedin.py --live` repeats one search page and one detail read
  after login; it requires job IDs and no failed sections before reporting success.
- `scripts/check.ps1` passed **57 tests** and real stdio/HTTP offline Chromium
  checks. LinkedIn coverage includes public tool argument forwarding, input
  rejection, read-only tool allowlisting, optional/disabled startup, raw and
  structured upstream content, tool errors, missing upstream tools, sanitized
  connection errors, bounded queue wait, cancellation and client cleanup.
  The ordinary check does not require an installed or running LinkedIn backend.
- No remote workloads, existing scheduled tasks, tunnel configuration, personal
  browser profiles, or other sites were changed or live-revalidated. Enabling
  the bridge in an existing deployment still requires setting its launch
  environment's `MCP_LINKEDIN_URL` and restarting that main server.

## LinkedIn geography and international remote search (November 1, 2026)

- After manual sign-in on the authorized Windows host, real searches confirmed
  that the redesigned LinkedIn route drops legacy `location` and `f_WT` URL
  parameters. A plain `remote python` search remained in the account's current
  Lithuanian geography. That is a query/compatibility issue, not failed login.
- `python in Lithuania` produced a `Lithuania` result header and job cards in
  Vilnius, Kaunas and Lithuania, including hybrid, on-site and remote postings.
  `remote python in Europe` produced a `Europe` header and remote postings in
  Latvia, Poland, Austria, Bulgaria, Ireland and other European locations.
  `remote python in United States` also produced the matching country header
  and remote US postings. These observations justify using the keyword syntax.
- A `Worldwide` query did not reliably replace the current region. The bridge
  therefore defaults to named `Lithuania` and `Europe` searches, and exposes
  configurable remote countries/regions. It verifies a named location against
  the displayed search header and returns partial results if that evidence is
  absent. This is not an item-level guarantee of employer hiring eligibility.
- The new stdio MCP implementation was live-tested against the existing signed-in
  upstream backend through a loopback SSH forward before production rollout.
  It returned **25 Lithuanian jobs plus 25 European remote jobs**, with matching
  location evidence, **50 distinct IDs**, and no section errors. One regional
  attempt first captured only the navigation shell; the single bounded retry
  recovered the actual result page. A job detail read returned `job_posting`
  without section errors. The saved login and upstream installation were retained.
- `scripts/check.ps1` passed **65 tests**, dependency checks and both stdio/HTTP
  offline browser smoke checks. Added coverage verifies keyword conversion,
  separate search scopes, deduplication, explicit empty results, malformed
  payloads, rejection of an unconfirmed geography, a single loading-shell retry,
  and preservation of completed results when another scope fails or times out.
- All scopes share the configured total timeout. Other legacy filters are still
  passed to upstream; any warnings that LinkedIn drops them are retained. The
  change does not claim live verification of every filter, every country,
  every page count, or eligibility to work from Lithuania for remote vacancies.

## Intelligence platform: December 12, 2026

- **Implemented and live-verified:** a real MCP client collected 733 public
  Greenhouse postings from Stripe and 30 Ashby postings from Linear. A Lever
  check collected 50 Palantir postings over two pages before a timeout. Another
  run recovered five records through the smaller first-page request. The
  coverage explicitly remained partial. A fresh MCP process read the persisted
  job history after a restart. Public SmartRecruiters list and detail
  endpoints returned Bosch Group postings and published application links.
- **Implemented and live-verified:** search, detail, ordered photo references
  and actual image bytes for Autoplius, SS.com, OTOMOTO and AutoScout24 using
  visible Chromium and a separate temporary profile. The observed gallery
  sizes on the final recorded run were 10, 18, 12 and 30 respectively. Three
  sources returned JPEG and AutoScout24 returned WebP. The reference cap is
  30. A prior local page inspection verified distinct second pages for OTOMOTO
  and AutoScout24 and a next-page link for SS.com.
- **Blocked by external source:** Autogidas search returned cards in visible
  mode, but detail stopped at its verification prompt. Auto24 and Mobile.de
  public requests received HTTP 403. No automated verification was attempted.
- **Implemented and fixture-verified:** migration 1, WAL persistence, concurrent
  writes, unchanged observations, historical prices, cache metadata, lease
  recovery, foreign URL and private DNS rejection, scoped filters, VIN
  deduplication, stale snapshot exclusion, ECB provenance and bounded raster
  decoding. The ECB public XML separately returned a December 11 PLN reference
  rate. These checks do not represent a complete market sample.
- **Implemented and fixture-verified:** a real MCP client received valid PNG
  bytes and read the declared MCP Apps HTML resource. Sandboxed, offline
  Chromium rendered the image and exercised selection and the manual fallback.
  The ordinary server tool list excludes the test tool.
- **Implemented but live verification pending:** ChatGPT rendering, widget
  file selection and upload, model visibility, and preservation of image
  context in a follow-up. The configured Secure MCP Tunnel reported
  `tunnel_client_not_seen`. The Windows host reported no interactive user
  session after reboot, and its three existing MCP tasks were ready with no
  listeners. No deployment changes were made to that host during this check.
- `scripts/check.ps1` passed 80 tests, dependency checks, real stdio and
  Streamable HTTP tool/resource discovery, offline browser checks and the
  sandboxed media smoke check.
- **Not implemented:** Workday, Teamtailor, Work in Lithuania, EURES, and
  MeetFrank adapters, per-listing LinkedIn normalization, complete native
  filter coverage, and a complete visual comparison workflow across selected
  cards. Source-specific limitations and Windows commands are in
  [INTELLIGENCE.md](INTELLIGENCE.md).
