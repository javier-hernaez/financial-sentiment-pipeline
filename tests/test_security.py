"""Authentication, rate limiting and client identification."""

import base64
import hashlib
import json
import re
import threading

import pytest
from starlette.requests import Request

from src.configs.settings import INSECURE_DEFAULT_SECRET, settings
from src.dashboard import routes_public, security
from src.dashboard.security import RateLimiter, client_id
from src.dashboard.server import MAX_BODY_BYTES, check_secret_key


def _request(peer: str) -> Request:
    return Request({"type": "http", "client": (peer, 1234), "headers": []})


class _Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_non_ascii_token_is_rejected_cleanly(client):
    # hmac.compare_digest raises TypeError on non-ASCII str, which used to end in an HTTP 500
    res = await client.get("/api/admin/runs", headers={"X-API-Key": "contraseña".encode()})
    assert res.status_code == 401


async def test_empty_secret_admits_nobody(client, monkeypatch):
    # It used to disable authentication altogether
    monkeypatch.setattr(settings, "api_secret_key", "")
    assert (await client.get("/api/admin/runs")).status_code == 401
    assert (await client.get("/api/admin/runs", headers={"X-API-Key": ""})).status_code == 401


def test_default_secret_stops_startup_in_production(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "api_secret_key", INSECURE_DEFAULT_SECRET)
    with pytest.raises(RuntimeError, match="API_SECRET_KEY"):
        check_secret_key()

    monkeypatch.setattr(settings, "api_secret_key", "a-private-value")
    check_secret_key()

    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(settings, "api_secret_key", INSECURE_DEFAULT_SECRET)
    check_secret_key()


def test_rate_limiter_enforces_a_sliding_window():
    clock = _Clock()
    limiter = RateLimiter(max_requests=2, window_seconds=60, clock=clock)

    assert not limiter.is_exceeded("a")
    assert not limiter.is_exceeded("a")
    assert limiter.is_exceeded("a")
    assert not limiter.is_exceeded("b")

    clock.now += 61
    assert not limiter.is_exceeded("a")


def test_rate_limiter_forgets_idle_clients():
    clock = _Clock()
    limiter = RateLimiter(max_requests=1, window_seconds=60, clock=clock)
    for i in range(50):
        limiter.is_exceeded(f"client-{i}")

    clock.now += 61
    limiter.is_exceeded("new")

    assert list(limiter._hits) == ["new"]


async def test_inference_endpoint_is_rate_limited(client, monkeypatch):
    monkeypatch.setattr(security.inference_limiter, "max_requests", 1)
    assert (await client.post("/api/analyze-text", json={"text": "Bitcoin rallies"})).status_code == 200

    res = await client.post("/api/analyze-text", json={"text": "Bitcoin rallies"})
    assert res.status_code == 429
    assert res.headers["retry-after"] == "60"


def test_client_id_is_the_address_uvicorn_resolved():
    assert client_id(_request("198.51.100.7")) == "198.51.100.7"
    assert client_id(Request({"type": "http", "client": None, "headers": []})) == "unknown"


def test_an_ipv6_network_counts_as_one_client():
    # Every home gets a /64, so a limit per address could be dodged with a new one for each request
    assert client_id(_request("2001:db8:1:2:aaaa::1")) == client_id(_request("2001:db8:1:2:bbbb::9"))
    assert client_id(_request("2001:db8:1:2::1")) != client_id(_request("2001:db8:1:3::1"))


async def test_a_flood_of_texts_is_turned_away_instead_of_piling_up(client, monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(routes_public, "inference_slots", slots)
    text = {"text": "Bitcoin rallies"}

    slots.acquire()
    busy = await client.post("/api/analyze-text", json=text)
    assert busy.status_code == 503
    assert busy.headers["retry-after"] == "5"

    slots.release()
    assert (await client.post("/api/analyze-text", json=text)).status_code == 200
    # Given back afterwards, or the first texts would be the last ones
    assert (await client.post("/api/analyze-text", json=text)).status_code == 200


async def test_huge_bodies_are_refused(client):
    headers = {"Content-Type": "application/json"}
    longest = json.dumps({"text": "Bitcoin rallies ".ljust(10_000, "\U0001f680")})
    assert (await client.post("/api/analyze-text", content=longest, headers=headers)).status_code == 200
    res = await client.post("/api/analyze-text", content=b" " * (MAX_BODY_BYTES + 1), headers=headers)
    assert res.status_code == 413


async def test_the_api_docs_only_run_the_scripts_they_name(client):
    res = await client.get("/docs")
    assert res.status_code == 200
    directives = dict(d.split(" ", 1) for d in res.headers["content-security-policy"].split("; "))
    assert directives["default-src"] == "'none'"

    external = re.findall(
        r'<(?:script src|link rel="stylesheet" href)="([^"]+)" integrity="(sha384-[^"]{64})"', res.text
    )
    assert len(external) == 2
    for url, _ in external:
        assert url in f"{directives['script-src']} {directives['style-src']}".split()
        assert re.search(r"@\d+\.\d+\.\d+/", url)
    (inline,) = re.findall(r"<script>(.*?)</script>", res.text, re.DOTALL)
    assert f"'sha256-{base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()}'" in directives["script-src"]

    assert (await client.get("/redoc")).status_code == 404


async def test_answers_of_the_api_are_data_and_never_a_page(client):
    for path in ("/api/health", "/api/export-csv", "/api/nothing", "/api/admin/runs"):
        headers = (await client.get(path)).headers
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    # The one page there is keeps its own policy
    assert "swagger-ui" in (await client.get("/docs")).headers["content-security-policy"]


def test_server_only_trusts_the_local_proxy_for_client_addresses(monkeypatch):
    import uvicorn

    from src.dashboard import server

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: seen.update(kwargs))
    server.run_server()
    assert seen["forwarded_allow_ips"] == "127.0.0.1"
    assert seen["host"] == "127.0.0.1"
