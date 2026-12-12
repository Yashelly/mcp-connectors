"""Bounded public HTTPS reads with DNS pinning and hostname-verified TLS."""
import asyncio
from contextlib import closing
from dataclasses import dataclass
import http.client
import ipaddress
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit

from .errors import ConnectorError
from .security import validate_url


@dataclass(frozen=True)
class Payload:
    url: str
    mime: str
    body: bytes


class PublicHTTP:
    def __init__(self):
        self.slots = asyncio.Semaphore(4)
        self.tls = ssl.create_default_context()

    async def get(self, url: str, hosts: frozenset[str], *, limit: int, timeout: int = 20) -> Payload:
        deadline = time.monotonic() + timeout
        try:
            async with asyncio.timeout(timeout):
                async with self.slots:
                    for _ in range(4):
                        url = validate_url(url, hosts)
                        parts = urlsplit(url)
                        if parts.scheme != "https":
                            raise ConnectorError("invalid_url", "Public data requests require HTTPS")
                        host = parts.hostname
                        records = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
                        addresses = list(dict.fromkeys(record[4][0] for record in records))
                        if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
                            raise ConnectorError("invalid_url", "Public HTTPS host resolved to a non-public address")
                        worker = asyncio.create_task(asyncio.to_thread(self._read, url, addresses, limit, deadline))
                        try:
                            payload = await asyncio.shield(worker)
                        except asyncio.CancelledError:
                            # Keep the request slot until the bounded worker actually exits.
                            await asyncio.gather(worker, return_exceptions=True)
                            raise
                        if isinstance(payload, Payload):
                            return payload
                        url = urljoin(url, payload)
                    raise ConnectorError("network_error", "Public HTTPS redirect limit exceeded")
        except TimeoutError as error:
            raise ConnectorError("timeout", "Public HTTPS request timed out") from error
        except (OSError, http.client.HTTPException) as error:
            raise ConnectorError("network_error", "Public HTTPS request failed") from error

    def _read(self, url, addresses, limit, deadline):
        parts = urlsplit(url)

        def remaining():
            duration = deadline - time.monotonic()
            if duration <= 0:
                raise TimeoutError
            return duration

        with closing(http.client.HTTPSConnection(parts.hostname, timeout=remaining(), context=self.tls)) as connection:
            for address in addresses[:4]:
                try:
                    raw = socket.create_connection((address, 443), min(4, remaining()))
                    break
                except OSError:
                    continue
            else:
                raise OSError("Connection failed")
            try:
                raw.settimeout(min(5, remaining()))
                connection.sock = self.tls.wrap_socket(raw, server_hostname=parts.hostname)
            except BaseException:
                raw.close()
                raise
            connection.sock.settimeout(min(5, remaining()))
            target = parts.path or "/"
            if parts.query:
                target += "?" + parts.query
            connection.request("GET", target, headers={"Accept-Encoding": "identity", "User-Agent": "MCP-Connectors/0.1"})
            with connection.getresponse() as response:
                code = response.status
                if code in {301, 302, 303, 307, 308} and response.getheader("Location"):
                    return response.getheader("Location")
                if code != 200:
                    status = {401: "blocked", 403: "blocked", 404: "not_found", 410: "not_found", 429: "blocked"}.get(code, "network_error")
                    raise ConnectorError(status, f"Public service returned HTTP {code}", http_status=code)
                mime = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
                declared = response.getheader("Content-Length", "")
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise ConnectorError("layout_changed", "Unexpected HTTP content encoding")
                if declared.isdecimal() and int(declared) > limit:
                    raise ConnectorError("payload_too_large", "Public response exceeds its byte budget")
                output = bytearray()
                while len(output) <= limit:
                    remaining()
                    chunk = response.read1(min(65536, limit + 1 - len(output)))
                    if not chunk:
                        if declared.isdecimal() and int(declared) != len(output):
                            raise ConnectorError("network_error", "Public response ended early")
                        return Payload(url, mime, bytes(output))
                    output.extend(chunk)
                raise ConnectorError("payload_too_large", "Public response exceeds its byte budget")
