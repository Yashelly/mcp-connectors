"""MCP Apps resources and the opt-in image transport experiment."""
import base64
from importlib.resources import files
import os
import secrets
import struct
from typing import Annotated, Any
import zlib

from mcp.server import MCPServer
from mcp_types import CallToolResult, ImageContent, TextContent, ToolAnnotations

APP_MIME = "text/html;profile=mcp-app"
APP_META = {"ui": {"csp": {"connectDomains": [], "resourceDomains": []}}}
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
Structured = dict[str, Any]


def register_app(server: MCPServer, name: str) -> dict:
    uri = f"ui://mcp-connectors/{name}-v1.html"
    assets = files("mcp_connectors").joinpath("ui")

    @server.resource(uri, name=name, mime_type=APP_MIME, meta=APP_META)
    def resource() -> str:
        template = assets.joinpath("shell.html").read_text(encoding="utf-8")
        script = assets.joinpath("widget.js").read_text(encoding="utf-8")
        return template.replace("@@APP@@", name).replace("@@SCRIPT@@", script)

    return {"ui": {"resourceUri": uri}}


def challenge_png() -> bytes:
    """Encode four random colored tiles. The answer exists only in the pixels."""
    colors = [(200, 19, 51), (20, 128, 45), (28, 73, 220), (255, 202, 25), (160, 47, 187)]
    tiles = [secrets.choice(colors) for _ in range(4)]
    rows = b"".join(b"\x00" + bytes(tiles[(y // 64) * 2]) * 64 +
                    bytes(tiles[(y // 64) * 2 + 1]) * 64 for y in range(128))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 128, 128, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def register_demo(server: MCPServer) -> None:
    if os.getenv("MCP_MEDIA_DEMO") != "1":
        return
    meta = register_app(server, "media-demo")

    @server.tool(meta=meta, annotations=READ)
    def media_render_demo(native_image: bool = True) -> Annotated[CallToolResult, Structured]:
        """Open an experimental image. Disable native_image to test file transfer separately."""
        encoded = base64.b64encode(challenge_png()).decode("ascii")
        image = ImageContent(type="image", mime_type="image/png", data=encoded)
        metadata = {"image_id": secrets.token_hex(12), "width": 128, "height": 128, "mime_type": "image/png"}
        content = [TextContent(type="text", text="A visual verification image is ready.")]
        if native_image:
            content.append(image)
        return CallToolResult(content=content, structured_content={"images": [metadata]},
                              _meta={"images": [image.model_dump(by_alias=True)]})
