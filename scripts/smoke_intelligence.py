"""Verify public ATS integrations, car adapters and image bytes over real MCP."""
import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from mcp import Client, StdioServerParameters

from smoke import unpack

SAMPLES = [
    ("stripe", "Stripe", "https://stripe.com/jobs", "greenhouse"),
    ("palantir", "Palantir", "https://www.palantir.com/careers/", "lever"),
    ("linear", "Linear", "https://linear.app/careers", "ashby"),
]


async def main():
    with TemporaryDirectory() as temp:
        target = StdioServerParameters(command=sys.executable, args=["-m", "mcp_connectors"], env={
            "MCP_HEADLESS": "false", "MCP_BROWSER_CHANNEL": "chromium", "MCP_BROWSER_PROFILE_DIR": str(Path(temp) / "profile"),
            "MCP_DATABASE_PATH": str(Path(temp) / "test.sqlite3"), "MCP_VERIFICATION_TIMEOUT_SECONDS": "0",
        })
        async with Client(target, read_timeout_seconds=180) as client:
            for key, name, url, provider in SAMPLES:
                report = unpack(await client.call_tool("register_career_company", {"company": {
                    "company_id": key, "name": name, "official_website": url,
                    "boards": [{"provider": provider, "token": key}],
                }}))
                assert report["status"] == "ok", report
            report = unpack(await client.call_tool("search_companies_jobs", {
                "company_ids": [key for key, _, _, _ in SAMPLES], "options": {"limit": 1, "mode": "live"}}))
            print("ATS", json.dumps(report["coverage"], ensure_ascii=True), flush=True)
            unavailable = [company["company_id"] for company in report["coverage"] if not company["boards"][0]["new"]]
            for src in ("autoplius", "ss", "otomoto", "autoscout24", "autogidas"):
                result = unpack(await client.call_tool("search_cars", {"options": {"limit": 1}, "sources": [src]}))["results"][0]
                print("Search", src, result["status"], len(result["items"]),
                      [e["code"] for e in result["errors"]], flush=True)
                if not result["items"]:
                    continue
                details = unpack(await client.call_tool("get_car_details_batch", {"listings": [
                    {"source": src, "url": result["items"][0]["url"]}]}))["results"][0]
                print("Detail", src, details["status"], len(details.get("images", [])), flush=True)
                if details.get("images"):
                    image = await client.call_tool("get_image", {"image_id": details["images"][0]["image_id"]})
                    print("Photo", src, (image.structured_content or {}).get("status", "tool_error"),
                          [c.mime_type for c in image.content if c.type == "image"], flush=True)
            key = report["items"][0]["listing_id"]
        async with Client(target) as client:
            history = unpack(await client.call_tool("get_job_history", {"listing_id": key}))
            assert history["status"] == "ok" and len(history["observations"]) == 1, history
            print("History survived a server restart.", flush=True)
        if unavailable:
            raise RuntimeError(f"No live ATS records: {unavailable}")


if __name__ == "__main__":
    asyncio.run(main())
