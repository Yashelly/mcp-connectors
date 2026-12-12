# Career, automotive and MCP Apps

The intelligence tools extend the existing MCP server and its two transports.
The existing default job and car sources remain available. Public ATS requests
use bounded HTTPS with direct connections to checked public DNS addresses,
hostname-verified TLS, a redirect allowlist and streamed byte limits. Vehicle
pages use the shared Playwright runtime and its existing request guard.

## Windows installation and upgrade

From the checkout in an interactive Windows session, run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/setup.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run.ps1
```

For an existing deployment, update the checkout, run setup and checks, then
restart the existing server using its deployment configuration. Preserve its
profile directory, environment, LinkedIn backend and tunnel credentials.
The package includes the versioned HTML and compiled JavaScript. Rebuild only
when editing the TypeScript:

```powershell
npm.cmd ci --prefix ui --ignore-scripts
npm.cmd run build --prefix ui
```

Use the existing Secure MCP Tunnel configuration. In ChatGPT, open the
connection's details and refresh its tools after upgrading. Windows interactive
tasks require a signed-in user after reboot. See [Windows deployment](WINDOWS_CHATGPT.md)
and [LinkedIn setup](LINKEDIN.md).

## Local observations

The default database is `.mcp_data/intelligence.sqlite3`. Set
`MCP_DATABASE_PATH` to choose another local file. Migration 1 creates the
company registry, listing observations, source cache, image registry and cache,
and watch state. The database uses WAL, foreign keys, short connections and
transactional writes. Files and cached photos stay outside Git.

`MCP_CAREER_TTL_SECONDS` and `MCP_CAR_TTL_SECONDS` default to 1800.
`MCP_IMAGE_TTL_SECONDS` defaults to 604800. `MCP_IMAGE_CACHE_MIB` defaults to
1024 and limits cached payload bytes. SQLite can reuse freed pages. Its file
size may temporarily exceed the active cache volume. Observations retain up to
200 material snapshots per listing and scheduled pruning uses
`MCP_RETENTION_DAYS` (default 90). Cache responses include age, freshness,
and the latest attempt status. Collection observes visible listings rather
than inferring that missing or filtered-out vehicles were sold.

## Career tools

Pass `config/career-registry.example.json` as arguments to
`import_career_registry`, or supply an explicit mapping to
`register_career_company`. Examples are public sample boards and are not
automatically installed. Keep private watch lists in the local database or
ignored configuration. `export_career_registry` reads existing mappings.

- `discover_career_page` checks up to four pages on the supplied official
  website and verifies up to three candidate boards. A match needs a link or
  embed on the supplied site and a public board response.
- `detect_ats_provider`, `get_company_career_sources`, and
  `get_career_source_status` expose mappings and actual observations.
- `search_company_jobs` and `search_companies_jobs` support `live`, `cache` and
  `prefer_cache` mode, deterministic keyword, location and workplace filters,
  and per-board coverage. A named location is separate from eligibility to
  work there. Eligibility stays unknown unless a provider supplies reliable
  evidence.
- `get_job_details_batch`, `get_new_jobs`, `get_changed_jobs` and
  `get_job_history` use local listing IDs. SmartRecruiters full details are
  fetched on request, independently of board collection.
- `show_career_cards` renders stored jobs in a compatible host.

Greenhouse and Ashby are single response feeds within the request budget.
Lever and SmartRecruiters use bounded pagination. Lever may return useful
partial coverage after a timeout. Greenhouse and Lever support configured EU
hosts, with regional board availability dependent on the supplied token.
For API contracts see [Greenhouse](https://docs.greenhouse.io/job-board.html),
[Lever](https://github.com/lever/postings-api),
[Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api) and
[SmartRecruiters](https://developers.smartrecruiters.com/docs/endpoints).

Workday, Teamtailor, Work in Lithuania, EURES, and MeetFrank are not implemented.
Teamtailor's API documents a board owner's key even for public data. Workday
documents employer-hosted sites, but this release has no verified Workday
adapter. Published LinkedIn results retain the existing raw bridge contract.

## Vehicle tools and filter coverage

The default `search_cars` sources are Autoplius and Autogidas. Select available
additional sources explicitly. Search items include opaque listing IDs. Use
`get_car_details_batch` to collect detail and photo references for comparison.
Post-filtered searches can check a bounded set of candidates and may miss
matching listings outside the collected pages or when detail fields are absent.

| Source | Native filters | Post-fetch coverage and limitations |
|---|---|---|
| Autoplius | Query, EUR price bounds, year bounds | Make, model, body, drivetrain, fuel, transmission, condition-independent engine/mileage, color, visible VIN and image availability when present |
| Autogidas | Query, EUR price bounds, year bounds | Make/model, mileage, displacement, fuel and transmission when present. Detail access is unstable. Gallery, VIN, color, body, drivetrain and power filters are unavailable |
| SS.com | Observed make categories | Other filters use observed summary/detail fields. Drivetrain is unsupported. Default scope is the last five days, with incomplete market coverage |
| OTOMOTO | No source-native search filters exposed | Detail data supports PLN, engine, condition-independent mileage, color, body, fuel and transmission. Other fields may be missing. Bare search is a bounded sample |
| AutoScout24 | No source-native search filters exposed | Search/detail fields support vehicle specifications and EU asking prices. VIN is unsupported. Photos use the source's advertised gallery rendition |
| Auto24, Mobile.de | Unavailable | HTTP 403 access challenges were observed. No adapter is registered |

`get_car_price_history` returns changes in asking price using original currency
and observation times. `compare_car_market` and `get_similar_cars` use recent
stored details, exact or tolerance-based specs, same currency by default, full
VIN deduplication where present, and country summaries. For explicitly
requested EUR conversion, results preserve the original asking price and the
date, provider and value of the ECB reference rate. A small or incomplete
sample is labeled accordingly. `get_car_listing_sources` returns full-VIN
matches or possible duplicates with separate source URLs.

## Photo delivery and ChatGPT

`get_listing_images` accepts a listing ID and returns up to 30 references.
`get_image` and `get_images_batch` accept known image IDs only and return
actual JPEG, PNG or WebP content. The limits are 10 MiB and 24 megapixels per
original, six items and 12 MiB binary total per batch. Duplicate bytes are
suppressed in a batch. Some sources publish a large gallery rendition rather
than camera originals. Capability-bearing CDN paths stay in local storage.

`show_gallery`, `show_car_cards`, `show_market_comparison` and
`show_career_cards` use versioned `ui://` resources and keep structured
fallback results. Use the gallery to download selected photos. A compatible
ChatGPT widget can ask the user to select those downloaded files, verify the
bytes against the selection, upload them and store the returned file IDs.
Manual attachment in the chat is the fallback where widget file APIs fail.
The sandbox smoke check verifies image delivery and UI behavior locally.
ChatGPT rendering, model image access and follow-up persistence are pending.

To run the controlled experiment in a test deployment, set `MCP_MEDIA_DEMO=1`
before server startup, refresh the connection and invoke `media_render_demo`.
Ask the model for the four colors in reading order and compare the response
with the visible random test image. For the file-only test, call with
`native_image=false`, download and attach exactly that image, then repeat the
question without telling the model any colors. Test a new follow-up turn
separately. Disable the experiment after verification. See
[MCP Apps UI](https://developers.openai.com/plugins/build/chatgpt-ui) and the
[file API reference](https://developers.openai.com/plugins/reference).

## Optional background collection

Use `create_watch`, `update_watch`, `list_watches`, `delete_watch`,
`run_collection`, `get_collection_status`, and `get_watch_changes` for local
saved searches. A watch defaults to disabled and requires an explicit enabled
state plus `MCP_COLLECTION_ENABLED=1` or the autostart flag
`-EnableCollection` for recurrence. One SQLite lease prevents overlapping
watch runs. Scheduled browser checks return pending verification immediately
and leave the tab open. The collector runs in the main process independently
of ChatGPT. It does not launch a separate persistent browser profile.

For new LinkedIn deployments use `scripts/linkedin-autostart.ps1 -Action Export`
to inspect the task, then `-Action Install` after setup and manual login. The
task binds to loopback and recovers at logon or on its retry trigger. Existing
manually managed LinkedIn tasks must be migrated explicitly. The installation
script refuses a task-name collision instead of replacing that task.
