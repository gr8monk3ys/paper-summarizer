"""Download a user-supplied URL without letting it reach private addresses.

Every hop is resolved once, every address it resolves to is checked, and the
connection goes to the checked address. A redirect or a DNS answer that changes
between the check and the connection (DNS rebinding) cannot get around it.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass

import httpx

ALLOWED_PORTS = {80, 443}
MAX_BYTES = 16 * 1024 * 1024
MAX_REDIRECTS = 5
TOTAL_TIMEOUT_SECONDS = 30.0
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


@dataclass
class Page:
    """A downloaded document."""

    content: bytes
    content_type: str
    encoding: str


def is_public_ip(address: str) -> bool:
    """True only for addresses that are reachable on the public internet."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        # IPv6 forms that carry an IPv4 address inside are judged by that address.
        embedded = ip.ipv4_mapped or ip.sixtofour or (ip.teredo and ip.teredo[1])
        if ip in _NAT64:
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded:
            return is_public_ip(str(embedded))
        if ip.is_site_local:
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def check_url(url: str) -> httpx.URL:
    """Check the parts of a URL that need no DNS lookup."""
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise ValueError(f"URL is not valid: {exc}") from exc
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("URL scheme must be http or https")
    if not parsed.host:
        raise ValueError("URL must include a host")
    if parsed.userinfo:
        raise ValueError("URL credentials are not allowed")
    if parsed.port is not None and parsed.port not in ALLOWED_PORTS:
        raise ValueError("URL port is not allowed (only 80 and 443 are permitted)")
    host = parsed.host.lower().rstrip(".")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("URL host is not allowed")
    return parsed


def resolve_public(host: str, port: int) -> str:
    """Resolve a host and return one address, refusing it if any is not public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise ValueError("URL host could not be resolved") from exc
    addresses = [str(info[4][0]) for info in infos]
    if not addresses or not all(is_public_ip(address) for address in addresses):
        raise ValueError("URL host is not allowed")
    return addresses[0]


def fetch(url: str) -> Page:
    """Download a URL. Blocks, so call it from a worker thread."""

    async def run() -> Page:
        return await asyncio.wait_for(_fetch(url), TOTAL_TIMEOUT_SECONDS)

    try:
        return asyncio.run(run())
    except (asyncio.TimeoutError, httpx.TimeoutException) as exc:
        raise ValueError(f"Request timed out for URL {url}") from exc
    except httpx.HTTPError as exc:
        raise ValueError(f"Connection failed for URL {url}: {exc}") from exc


async def _fetch(url: str) -> Page:
    # trust_env=False: a proxy from the environment would connect on our behalf,
    # to an address we did not check. One connection per hop, so none is reused
    # for a different host that shares the address.
    async with httpx.AsyncClient(
        trust_env=False, limits=httpx.Limits(max_keepalive_connections=0)
    ) as client:
        current = httpx.URL(url)
        for _ in range(MAX_REDIRECTS + 1):
            current = check_url(str(current))
            port = current.port or (443 if current.scheme == "https" else 80)
            address = await asyncio.to_thread(resolve_public, current.host, port)
            request = client.build_request(
                "GET",
                current.copy_with(host=address),
                headers={
                    "Host": current.netloc.decode("ascii"),
                    "User-Agent": "paper-summarizer",
                    # No compression, so the size limit counts real bytes.
                    "Accept-Encoding": "identity",
                },
                # TLS still checks the certificate against the name, not the IP.
                extensions={"sni_hostname": current.raw_host.decode("ascii")},
            )
            response = await client.send(request, stream=True)
            try:
                if response.has_redirect_location:
                    current = current.join(response.headers["location"])
                    continue
                if response.status_code != 200:
                    raise ValueError(
                        f"Failed to fetch URL {current}: HTTP {response.status_code}"
                    )
                return await _read(response)
            finally:
                await response.aclose()
        raise ValueError(f"Too many redirects for URL {url}")


async def _read(response: httpx.Response) -> Page:
    if response.headers.get("content-encoding", "identity") != "identity":
        raise ValueError("The server sent a compressed page that was not asked for")
    body = bytearray()
    async for chunk in response.aiter_raw():
        body += chunk
        if len(body) > MAX_BYTES:
            raise ValueError(f"The page is larger than {MAX_BYTES // 2**20} MB")
    return Page(
        content=bytes(body),
        content_type=response.headers.get("content-type", ""),
        encoding=response.charset_encoding or "utf-8",
    )
