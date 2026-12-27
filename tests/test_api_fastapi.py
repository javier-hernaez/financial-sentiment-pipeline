"""Integration tests of the public and admin HTTP API."""

from datetime import UTC, datetime, timedelta

import polars as pl
import pytest
from httpx import ASGITransport, AsyncClient

from src.configs.settings import settings
from src.dashboard import project_facts
from src.dashboard.server import app
from src.storage import MarketWarehouse


async def test_health_and_status_endpoints(client):
    res_health = await client.get("/api/health")
    assert res_health.status_code == 200
    assert res_health.json() == {"status": "healthy", "service": "market-intelligence-api"}

    res_status = await client.get("/api/status")
    assert res_status.status_code == 200
    assert res_status.json()["supported_assets"] == settings.supported_assets


async def test_analyze_text_endpoint(client):
    res = await client.post("/api/analyze-text", json={"text": "Bitcoin surges to new record high with massive volume"})
    assert res.status_code == 200
    body = res.json()
    assert body["sentiment_label"] == "bullish"
    assert body["sentiment_score"] > 0
    assert 0 <= body["confidence"] <= 1


async def test_analyze_text_without_content_is_rejected_instead_of_scored(client):
    res = await client.post("/api/analyze-text", json={"text": "   "})
    assert res.status_code == 422


async def test_admin_endpoints_require_the_secret(client, admin_headers):
    assert (await client.get("/api/admin/metrics")).status_code == 401
    assert (await client.get("/api/admin/metrics", headers={"Authorization": "Bearer wrong"})).status_code == 401

    bearer = {"Authorization": f"Bearer {settings.api_secret_key}"}
    res = await client.get("/api/admin/metrics", headers=bearer)
    assert res.status_code == 200
    assert set(res.json()) == {"duckdb_size_kb", "bronze", "silver", "gold"}

    assert (await client.get("/api/admin/metrics", headers=admin_headers)).status_code == 200


async def test_gold_and_csv_export(client):
    res = await client.get("/api/gold?symbol=BTCUSDT&limit=5")
    assert res.status_code == 200
    assert res.json() == []

    res_csv = await client.get("/api/export-csv?symbol=BTCUSDT")
    assert res_csv.status_code == 200
    assert "text/csv" in res_csv.headers["content-type"]
    assert 'filename="btcusdt_market_sentiment_gold.csv"' in res_csv.headers["content-disposition"]


async def test_exports_carry_the_requested_hours_in_both_formats(client):
    start = datetime(2026, 9, 1, tzinfo=UTC)
    candles = [
        {
            "source": "binance",
            "asset_ticker": "BTCUSDT",
            "interval": "1h",
            "timestamp_open_ms": int(hour.timestamp() * 1000),
            "timestamp_close_ms": int(hour.timestamp() * 1000) + 3_599_999,
            "datetime_open_utc": hour.isoformat(),
            "datetime_close_utc": hour.isoformat(),
            "timestamp_hour": hour.strftime("%Y-%m-%d %H:00:00"),
            "open_price": 100.0,
            "high_price": 110.0,
            "low_price": 90.0,
            "close_price": 105.0,
            "volume": 1.0,
            "quote_volume": 1.0,
            "trades_count": 1,
        }
        for hour in (start + timedelta(hours=i) for i in range(600))
    ]
    with MarketWarehouse() as warehouse:
        warehouse.upsert_market_prices(pl.DataFrame(candles))

    # It used to stop at 500 rows without saying so
    everything = await client.get("/api/export-csv")
    assert len(pl.read_csv(everything.content)) == 600

    parquet = await client.get("/api/export-parquet?symbol=btcusdt&hours=24")
    assert parquet.headers["content-type"] == "application/vnd.apache.parquet"
    assert 'filename="btcusdt_market_sentiment_gold.parquet"' in parquet.headers["content-disposition"]
    rows = pl.read_parquet(parquet.content)
    csv = pl.read_csv((await client.get("/api/export-csv?hours=24")).content)
    assert rows.columns == csv.columns
    assert rows["timestamp_hour"].to_list() == csv["timestamp_hour"].to_list()
    assert len(rows) == 24


async def test_lead_lag_and_data_checks_answer_on_an_empty_warehouse(client):
    lead_lag = await client.get("/api/lead-lag?symbol=ethusdt&days=30&max_lag=6")
    assert lead_lag.json() == {"asset": "ETHUSDT", "days": 30, "max_lag": 6, "points": []}

    checks = (await client.get("/api/data-checks")).json()["checks"]
    assert {c["status"] for c in checks} == {"no_data"}
    assert {"name", "severity", "status", "violations", "examined", "sample"} == set(checks[0])


async def test_runs_and_lineage_endpoints(client, admin_headers):
    assert (await client.get("/api/admin/runs")).status_code == 401

    runs = await client.get("/api/admin/runs", headers=admin_headers)
    assert runs.status_code == 200
    assert runs.json() == {"runs": []}

    lineage = await client.get("/api/admin/lineage", headers=admin_headers)
    assert lineage.status_code == 200
    body = lineage.json()
    assert body["sources"]["social"]["rss_feeds"]
    assert body["sources"]["binance"]["assets"] == settings.supported_assets
    names = {t["name"] for t in body["tables"]}
    assert {"silver_market_prices", "silver_social_sentiment", "gold_hourly_market_sentiment"} <= names


async def test_project_quality_reads_repository(client, monkeypatch):
    async def no_network():
        return None

    monkeypatch.setattr(project_facts, "latest_ci_run", no_network)
    res = await client.get("/api/project/quality")
    assert res.status_code == 200
    body = res.json()
    files = {f["file"] for f in body["tests"]["files"]}
    assert "test_api_fastapi.py" in files
    assert body["tests"]["total"] == sum(f["tests"] for f in body["tests"]["files"])
    assert "3.12" in body["ci"]["python_versions"]
    assert body["latest_ci_run"] is None


async def test_diagnostics_reports_each_subsystem(client, admin_headers, monkeypatch):
    async def healthy():
        return {"status": 200, "latency_ms": 12.3}

    monkeypatch.setattr(project_facts, "binance_health", healthy)
    body = (await client.get("/api/admin/diagnostics", headers=admin_headers)).json()
    assert body["binance"]["status"] == 200
    assert body["finbert"]["status"] == "loading"  # nothing has asked for the engine yet
    assert body["duckdb"]["status"] == "missing"

    await client.post("/api/analyze-text", json={"text": "Bitcoin rallies"})
    assert (await client.get("/api/gold")).status_code == 200  # opening the warehouse creates the file
    body = (await client.get("/api/admin/diagnostics", headers=admin_headers)).json()
    assert body["finbert"]["status"] == "heuristic_fallback"
    assert body["duckdb"]["status"] == "ok"


@pytest.mark.parametrize(
    "url",
    [
        "/api/gold?symbol=@@@",
        "/api/gold?symbol=BTC'%20OR%201=1",
        "/api/export-csv?symbol=../../etc",
        "/api/social-posts?limit=0",
        "/api/gold?limit=100000",
        "/api/export-csv?hours=0",
        "/api/export-parquet?hours=1000000",
        "/api/lead-lag?symbol=BTC'--",
        "/api/lead-lag?days=1",
        "/api/lead-lag?max_lag=500",
    ],
)
async def test_invalid_public_input_is_rejected_not_reinterpreted(client, url):
    # A bad symbol used to answer silently with BTCUSDT data
    assert (await client.get(url)).status_code == 422


async def test_table_data_only_serves_known_tables(client, admin_headers):
    res = await client.get("/api/admin/table-data?table=information_schema.tables", headers=admin_headers)
    assert res.status_code == 400


async def test_table_data_treats_search_as_data(client, admin_headers):
    res = await client.get(
        "/api/admin/table-data",
        params={"table": "pipeline_runs", "search": "'; DROP TABLE pipeline_runs; --"},
        headers=admin_headers,
    )
    assert res.status_code == 200
    assert res.json()["total_count"] == 0
    assert (await client.get("/api/admin/runs", headers=admin_headers)).status_code == 200


async def test_unexpected_errors_do_not_leak_details(monkeypatch, admin_headers):
    from src.storage import MarketWarehouse

    def explode(self, limit=20):
        raise RuntimeError("secret path C:/data/warehouse.duckdb")

    monkeypatch.setattr(MarketWarehouse, "list_runs", explode)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.get("/api/admin/runs", headers=admin_headers)
    assert res.status_code == 500
    assert res.json() == {"detail": "Internal server error"}


async def test_large_responses_are_compressed(client, admin_headers):
    res = await client.get("/api/admin/lineage", headers={**admin_headers, "Accept-Encoding": "gzip"})
    assert res.headers.get("content-encoding") == "gzip"
