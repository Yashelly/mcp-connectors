"""Verify MCP image bytes and the UI bridge in an isolated Chromium host."""
import asyncio
import base64
import sys

from mcp import Client, StdioServerParameters
from playwright.async_api import async_playwright


async def main():
    async with Client(StdioServerParameters(command=sys.executable, args=["-m", "mcp_connectors"],
                                           env={"MCP_MEDIA_DEMO": "1"})) as client:
        descriptor = next(t for t in (await client.list_tools()).tools if t.name == "media_render_demo")
        uri = descriptor.meta["ui"]["resourceUri"]
        result = await client.call_tool(descriptor.name, {})
        assert not result.is_error, result
        image = next(c for c in result.content if c.type == "image")
        assert base64.b64decode(image.data).startswith(b"\x89PNG\r\n\x1a\n")
        resource = (await client.read_resource(uri)).contents[0]
        assert resource.mime_type == "text/html;profile=mcp-app"
        assert resource.meta["ui"]["csp"]["connectDomains"] == []
        widget_only = await client.call_tool(descriptor.name, {"native_image": False})
        assert all(c.type != "image" for c in widget_only.content)
        assert "data" not in widget_only.structured_content["images"][0]

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            page = await browser.new_page(offline=True)
            await page.set_content("""<iframe sandbox="allow-scripts"></iframe>
              <script>
              window.addEventListener("message", ({source, data}) => {
                if (data.method === "ui/initialize") {
                  source.postMessage({jsonrpc:"2.0", id:data.id, result:{protocolVersion:"2026-01-26"}}, "*");
                }
                if (data.method === "ui/notifications/initialized") {
                  source.postMessage({jsonrpc:"2.0", method:"ui/notifications/tool-result", params:window.toolResult}, "*");
                }
              });
              </script>""")
            await page.evaluate("""({html, result}) => {
                window.toolResult = result;
                document.querySelector("iframe").srcdoc = html;
            }""", {"html": resource.text, "result": widget_only.model_dump(by_alias=True, mode="json")})
            frame = page.frame_locator("iframe")
            await frame.locator("img").wait_for(state="visible")
            assert await frame.locator("img").evaluate("img => img.decode().then(() => img.naturalWidth)") == 128
            await frame.get_by_role("checkbox").check()
            await frame.get_by_role("button", name="Analyze selected images").click()
            await frame.get_by_text("Download the selected photographs, then attach them in chat.").wait_for()
        finally:
            await browser.close()
    print("MCP image, UI resource, sandboxed rendering, selection and manual fallback passed.")


if __name__ == "__main__":
    asyncio.run(main())
