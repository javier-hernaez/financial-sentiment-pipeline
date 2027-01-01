"""Data checks: each rule catches the load it was written for and stays quiet on a healthy one."""

from datetime import UTC, datetime, timedelta

import duckdb
import polars as pl
import pytest

from src.storage import MarketWarehouse
from src.storage.checks import CHECKS

NOW = datetime(2026, 11, 20, 12, 30, tzinfo=UTC)
SOURCES = ["googlenews", "coindesk"]


def _hour(hours_ago: int) -> datetime:
    return NOW.replace(minute=0) - timedelta(hours=hours_ago)


def _candle(hours_ago: int, **changes) -> dict:
    opened = _hour(hours_ago)
    candle = {
        "source": "binance",
        "asset_ticker": "BTCUSDT",
        "interval": "1h",
        "timestamp_open_ms": int(opened.timestamp() * 1000),
        "timestamp_close_ms": int(opened.timestamp() * 1000) + 3_599_999,
        "datetime_open_utc": opened.isoformat(),
        "datetime_close_utc": (opened + timedelta(minutes=59, seconds=59)).isoformat(),
        "timestamp_hour": opened.strftime("%Y-%m-%d %H:00:00"),
        "open_price": 100.0,
        "high_price": 110.0,
        "low_price": 90.0,
        "close_price": 105.0,
        "volume": 1.0,
        "quote_volume": 1.0,
        "trades_count": 1,
    }
    return candle | changes


def _post(post_id: str, source: str = "googlenews", hours_ago: int = 1, loaded_hours_ago: int = 0, **changes) -> dict:
    published = _hour(hours_ago)
    post = {
        "source": source,
        "post_id": post_id,
        "subreddit": "x",
        "asset_ticker": "BTCUSDT",
        "title": f"Story {post_id}",
        "cleaned_text": "",
        "author": None,
        "created_utc": published.isoformat(),
        "timestamp_hour": published.strftime("%Y-%m-%d %H:00:00"),
        "sentiment_score": 0.5,
        "sentiment_label": "bullish",
        "confidence": 0.9,
        "nlp_engine": "finbert",
        "ingested_at": _hour(loaded_hours_ago).isoformat(),
    }
    return post | changes


def _healthy() -> tuple[list[dict], list[dict]]:
    return [_candle(h) for h in range(6)], [_post("a"), _post("b", "coindesk")]


def _evaluate(candles: list[dict], posts: list[dict]) -> dict[str, dict]:
    with MarketWarehouse() as warehouse:
        if candles:
            warehouse.upsert_market_prices(pl.DataFrame(candles))
        if posts:
            warehouse.upsert_social_sentiment(pl.DataFrame(posts, infer_schema_length=None))
        return {r["name"]: r for r in warehouse.run_checks(SOURCES, NOW)}


def test_a_healthy_load_passes_every_check():
    results = _evaluate(*_healthy())

    assert {name: r["status"] for name, r in results.items()} == {c.name: "ok" for c in CHECKS}
    assert all(r["violations"] == 0 and r["sample"] is None for r in results.values())


def test_an_empty_warehouse_has_nothing_to_judge():
    assert {r["status"] for r in _evaluate([], []).values()} == {"no_data"}


@pytest.mark.parametrize(
    "name, candles, posts, violations, sample",
    [
        ("valid_candles", [_candle(6, low_price=101.0)], [], 1, "BTCUSDT 2026-11-20 06:00:00"),
        ("valid_candles", [_candle(6, high_price=104.0)], [], 1, "BTCUSDT 2026-11-20 06:00:00"),
        ("valid_candles", [_candle(6, volume=None)], [], 1, "BTCUSDT 2026-11-20 06:00:00"),
        ("valid_sentiment", [], [_post("c", sentiment_score=1.4)], 1, "c"),
        ("valid_sentiment", [], [_post("c", sentiment_label="POSITIVE")], 1, "c"),
        ("utc_hours", [], [_post("c", timestamp_hour="2026-11-20 13:00:00")], 1, "googlenews 2026-11-20 13:00:00"),
        ("future_headlines", [], [_post("c", hours_ago=-3)], 1, "googlenews"),
        ("candle_gaps", [_candle(9)], [], 3, "BTCUSDT 3 h"),
        ("repeated_headlines", [], [_post("c", title=" STORY a ")], 1, "story a"),
        ("heuristic_scores", [], [_post("c", nlp_engine="heuristic")], 1, None),
    ],
)
def test_each_check_reports_what_it_was_written_for(name, candles, posts, violations, sample):
    good_candles, good_posts = _healthy()

    results = _evaluate(good_candles + candles, good_posts + posts)

    severity = next(c.severity for c in CHECKS if c.name == name)
    assert results[name]["status"] == severity
    assert (results[name]["violations"], results[name]["sample"]) == (violations, sample)
    assert [n for n, r in results.items() if r["status"] not in ("ok", "no_data")] == [name]


def test_candles_that_stopped_arriving_are_not_fresh():
    results = _evaluate([_candle(h) for h in range(5, 10)], [])

    assert results["fresh_candles"]["status"] == "warning"
    assert results["fresh_candles"]["sample"] == "BTCUSDT 5 h"
    assert results["candle_gaps"]["status"] == "ok"


def test_a_source_that_stopped_or_never_delivered_is_silent():
    # Reddit closed its feeds and answered 404 for weeks: every run logged it and nobody saw it
    stopped = _evaluate([], [_post("a"), _post("b", "coindesk", hours_ago=24 * 9, loaded_hours_ago=24 * 9)])
    assert (stopped["silent_sources"]["status"], stopped["silent_sources"]["sample"]) == ("warning", "coindesk 9 d")


def test_a_source_with_no_headlines_at_all_is_silent():
    never = _evaluate([], [_post("a")])
    assert (never["silent_sources"]["violations"], never["silent_sources"]["sample"]) == (1, "coindesk")


def test_a_paused_pipeline_does_not_blame_its_sources():
    month_ago = {"hours_ago": 24 * 30, "loaded_hours_ago": 24 * 30}
    results = _evaluate([], [_post("a", **month_ago), _post("b", "coindesk", **month_ago)])
    assert results["silent_sources"]["status"] == "ok"


def test_gold_must_have_one_row_per_candle():
    with MarketWarehouse() as warehouse:
        warehouse.upsert_market_prices(pl.DataFrame([_candle(0), _candle(1)]))
        warehouse.conn.execute(
            "CREATE OR REPLACE VIEW gold_hourly_market_sentiment AS SELECT * FROM silver_market_prices LIMIT 1"
        )
        result = {r["name"]: r for r in warehouse.run_checks(SOURCES, NOW)}["gold_matches_candles"]
    assert (result["status"], result["violations"], result["examined"]) == ("error", 1, 2)


def test_headlines_tagged_with_an_asset_they_do_not_name_are_corrected(tmp_path):
    path = tmp_path / "old.duckdb"
    posts = [
        _post("sol", title="Solana ETF sees record inflows"),
        _post("both", title="Solana outpaces Bitcoin"),
        _post("none", title="Fees fall again"),
        _post("btc", title="Bitcoin slides"),
    ]
    with MarketWarehouse(db_path=path) as warehouse:
        warehouse.upsert_social_sentiment(pl.DataFrame(posts, infer_schema_length=None))

    with MarketWarehouse(db_path=path) as warehouse:
        assets = dict(warehouse.conn.execute("SELECT post_id, asset_ticker FROM silver_social_sentiment").fetchall())
    assert assets == {"sol": "SOLUSDT", "both": "BTCUSDT", "none": "BTCUSDT", "btc": "BTCUSDT"}


def test_run_history_from_before_the_checks_is_upgraded(tmp_path):
    path = tmp_path / "old.duckdb"
    with MarketWarehouse(db_path=path) as warehouse:
        warehouse.conn.execute("ALTER TABLE pipeline_runs DROP COLUMN failed_checks")
    with duckdb.connect(str(path)) as con:
        assert "failed_checks" not in {r[0] for r in con.execute("DESCRIBE pipeline_runs").fetchall()}

    with MarketWarehouse(db_path=path) as warehouse:
        columns = {r[0] for r in warehouse.conn.execute("DESCRIBE pipeline_runs").fetchall()}
    assert "failed_checks" in columns
