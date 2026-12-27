"""The container's way out: a proxy that reaches the sources of the pipeline and nothing else.

The app parses feeds written by others and answers to anybody. In Docker its network has no other exit, so if
somebody ever took it over there would be nowhere to send data and no way into the network this machine is in.
"""

import asyncio
import logging
import socket
from ipaddress import IPv6Address, ip_address
from urllib.parse import urlsplit

from .configs.log_setup import configure_logging
from .configs.settings import GITHUB_API_URL, settings
from .extractors.news import GOOGLE_NEWS_URL, NewsExtractor

logger = logging.getLogger("egress")

PORT = 3128
HTTPS_PORT = 443
MAX_HEAD_BYTES = 16 * 1024
HEAD_SECONDS = 10
CONNECT_SECONDS = 10
# A run reuses its connections, so they have to outlast all its downloads
TUNNEL_SECONDS = 600


class RefusedError(Exception):
    """The answer for whoever asked, when it is not a tunnel."""

    def __init__(self, status: str):
        super().__init__(status)
        self.status = status


def source_domains() -> frozenset[str]:
    """Taken from the configuration itself, so a new feed needs nothing here."""
    urls = [settings.binance_base_url, settings.binance_fallback_url, GITHUB_API_URL, GOOGLE_NEWS_URL]
    urls += [url for _, url in NewsExtractor.RSS_FEEDS]
    return frozenset((urlsplit(url).hostname or "").removeprefix("www.") for url in urls)


DOMAINS = source_domains()


def is_source(host: str) -> bool:
    """A source or a subdomain of one: publishers move between the bare domain and its www now and then."""
    return any(host == domain or host.endswith(f".{domain}") for domain in DOMAINS)


def public_addresses(host: str) -> list[str]:
    """Where a host is. A single address off the Internet rules out all of them: no honest site has one."""
    found = [str(info[4][0]) for info in socket.getaddrinfo(host, HTTPS_PORT, type=socket.SOCK_STREAM)]
    for found_address in found:
        address = ip_address(found_address.partition("%")[0])
        if isinstance(address, IPv6Address):
            address = address.ipv4_mapped or address
        if not address.is_global or address.is_multicast:
            raise RefusedError("403 Forbidden")
    return list(dict.fromkeys(found))


async def _open(target: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    url = urlsplit(f"//{target}")
    host = (url.hostname or "").rstrip(".")
    if url.port != HTTPS_PORT or not is_source(host):
        logger.warning("Refused: %s is not a source of the pipeline", ascii(target[:100]))
        raise RefusedError("403 Forbidden")
    try:
        addresses = await asyncio.to_thread(public_addresses, host)
    except (OSError, UnicodeError) as exc:
        raise RefusedError("502 Bad Gateway") from exc
    for address in addresses:
        try:
            async with asyncio.timeout(CONNECT_SECONDS):
                return await asyncio.open_connection(address, HTTPS_PORT)
        except (OSError, TimeoutError):
            continue
    raise RefusedError("502 Bad Gateway")


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    writer.write_eof()


async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """One CONNECT per connection. What goes through is TLS between the pipeline and the source."""
    upstream = None
    try:
        async with asyncio.timeout(HEAD_SECONDS):
            head = await reader.readuntil(b"\r\n\r\n")
        method, target, _ = head.split(b"\r\n", 1)[0].decode("ascii").split(" ")
        if target == "/health":
            raise RefusedError("200 OK")
        if method != "CONNECT":
            raise RefusedError("405 Method Not Allowed")
        upstream = await _open(target)
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        async with asyncio.timeout(TUNNEL_SECONDS), asyncio.TaskGroup() as both:
            both.create_task(_copy(reader, upstream[1]))
            both.create_task(_copy(upstream[0], writer))
    except RefusedError as exc:
        writer.write(f"HTTP/1.1 {exc.status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
    except (TimeoutError, OSError, ValueError, EOFError, asyncio.LimitOverrunError, ExceptionGroup):
        pass  # One side left, went quiet or does not speak HTTP
    finally:
        writer.close()
        if upstream is not None:
            upstream[1].close()


async def main() -> None:
    # Reached only from the app: the port is not published
    server = await asyncio.start_server(serve, "0.0.0.0", PORT, limit=MAX_HEAD_BYTES)  # noqa: S104
    logger.info("Way out to %d sources, listening on port %d", len(DOMAINS), PORT)
    await server.serve_forever()


if __name__ == "__main__":
    configure_logging()
    asyncio.run(main())
