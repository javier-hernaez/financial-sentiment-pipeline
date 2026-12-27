"""The proxy that is the container's only way out to the Internet."""

import asyncio
import socket

import pytest

from src import egress
from src.configs.settings import settings
from src.extractors.news import NewsExtractor


async def _ask(request: bytes, after: bytes = b"") -> bytes:
    """What the proxy answers. `after` goes through the tunnel once it is open."""
    near = await asyncio.start_server(egress.serve, "127.0.0.1", 0, limit=egress.MAX_HEAD_BYTES)
    try:
        reader, writer = await asyncio.open_connection(*near.sockets[0].getsockname())
        writer.write(request)
        answer = b""
        if after:
            answer = await reader.readuntil(b"\r\n\r\n")
            writer.write(after)
        answer += await asyncio.wait_for(reader.read(), 5)
        writer.close()
        return answer
    finally:
        near.close()


@pytest.fixture
async def source(monkeypatch):
    """Stands in for every source: returns what reached it."""
    received = bytearray()

    async def answer(reader, writer):
        received.extend(await reader.read(65536))
        writer.write(b"headlines")
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    connect = asyncio.open_connection

    async def open_connection(host, port, **kwargs):
        # Only the proxy goes out to 443. The client of the test connects as usual
        return await connect(*server.sockets[0].getsockname()) if port == 443 else await connect(host, port, **kwargs)

    monkeypatch.setattr(egress.asyncio, "open_connection", open_connection)
    monkeypatch.setattr(egress, "public_addresses", lambda host: ["198.51.100.7"])
    yield received
    server.close()


def _resolve_to(monkeypatch, *addresses: str) -> None:
    found = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)) for address in addresses]
    monkeypatch.setattr(egress.socket, "getaddrinfo", lambda *args, **kwargs: found)


def test_every_source_of_the_pipeline_can_be_reached():
    urls = [url for _, url in NewsExtractor.RSS_FEEDS]
    urls += [settings.binance_base_url, settings.binance_fallback_url, egress.GOOGLE_NEWS_URL, egress.GITHUB_API_URL]
    for url in urls:
        # The proxy only opens tunnels, so a source without TLS would be out of reach
        assert url.startswith("https://"), url
        assert egress.is_source(url.split("/")[2]), url


@pytest.mark.parametrize("host", ["www.coindesk.com", "coindesk.com", "feeds.coindesk.com"])
def test_subdomains_of_a_source_belong_to_it(host):
    assert egress.is_source(host)


@pytest.mark.parametrize(
    "host", ["", "example.com", "notcoindesk.com", "coindesk.com.example.com", "google.com", "com"]
)
def test_other_hosts_do_not(host):
    assert not egress.is_source(host)


async def test_a_tunnel_carries_both_directions(source):
    answer = await _ask(b"CONNECT www.coindesk.com:443 HTTP/1.1\r\nHost: www.coindesk.com:443\r\n\r\n", after=b"hello")
    assert answer == b"HTTP/1.1 200 Connection established\r\n\r\nheadlines"
    assert source == b"hello"


@pytest.mark.parametrize(
    "request_line, status",
    [
        (b"CONNECT example.com:443 HTTP/1.1", b"403"),
        (b"CONNECT www.coindesk.com:22 HTTP/1.1", b"403"),
        (b"CONNECT www.coindesk.com HTTP/1.1", b"403"),
        (b"CONNECT 172.17.0.1:443 HTTP/1.1", b"403"),
        (b"CONNECT [::1]:443 HTTP/1.1", b"403"),
        (b"GET http://www.coindesk.com/ HTTP/1.1", b"405"),
        (b"GET /health HTTP/1.1", b"200"),
    ],
)
async def test_nothing_else_goes_out(source, request_line, status):
    answer = await _ask(request_line + b"\r\n\r\n")
    assert answer.split(b" ")[1] == status
    assert not source


@pytest.mark.parametrize(
    "request_bytes", [b"hello\r\n\r\n", b"CONNECT www.coindesk.com:x HTTP/1.1\r\n\r\n", b"\xff" * 20_000]
)
async def test_nonsense_is_dropped(source, request_bytes):
    assert await _ask(request_bytes) == b""


async def test_a_request_that_never_ends_is_dropped(source, monkeypatch):
    monkeypatch.setattr(egress, "HEAD_SECONDS", 0.05)
    assert await _ask(b"CONNECT www.coindesk.com:443 HTTP/1.1\r\n") == b""


@pytest.mark.parametrize(
    "addresses",
    [
        ["127.0.0.1"],
        ["192.168.1.1"],
        ["169.254.169.254"],
        ["100.64.0.1"],
        ["224.0.0.1"],
        ["::1"],
        ["fd00::1"],
        ["fe80::1%eth0"],
        ["::ffff:10.0.0.1"],
        ["8.8.8.8", "10.0.0.1"],
    ],
)
async def test_a_source_that_points_inside_the_network_is_refused(monkeypatch, addresses):
    _resolve_to(monkeypatch, *addresses)
    answer = await _ask(b"CONNECT www.coindesk.com:443 HTTP/1.1\r\n\r\n")
    assert answer.startswith(b"HTTP/1.1 403")


async def test_a_source_that_is_down(monkeypatch):
    connect = asyncio.open_connection

    async def refuse(host, port, **kwargs):
        if port == 443:
            raise ConnectionRefusedError
        return await connect(host, port, **kwargs)

    monkeypatch.setattr(egress.asyncio, "open_connection", refuse)
    _resolve_to(monkeypatch, "8.8.8.8", "8.8.8.8", "1.1.1.1")
    assert egress.public_addresses("www.coindesk.com") == ["8.8.8.8", "1.1.1.1"]
    assert (await _ask(b"CONNECT www.coindesk.com:443 HTTP/1.1\r\n\r\n")).startswith(b"HTTP/1.1 502")

    def unknown(*args, **kwargs):
        raise socket.gaierror("Name or service not known")

    monkeypatch.setattr(egress.socket, "getaddrinfo", unknown)
    assert (await _ask(b"CONNECT www.coindesk.com:443 HTTP/1.1\r\n\r\n")).startswith(b"HTTP/1.1 502")
