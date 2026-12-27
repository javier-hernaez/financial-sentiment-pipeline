"""Lead-lag: finds a known shift between both series and says nothing when there is not enough to compare."""

import random
from datetime import datetime, timedelta

import pytest

from src.storage import MarketWarehouse

START = datetime(2026, 10, 1)


def _load(
    warehouse: MarketWarehouse, sentiment: list[float | None], returns: list[float], skip: set[int] = frozenset()
):
    """Replaces the Gold view with two known series; `skip` leaves out whole hours, as a missing candle does."""
    warehouse.conn.execute("DROP VIEW IF EXISTS gold_hourly_market_sentiment")
    warehouse.conn.execute(
        "CREATE OR REPLACE TABLE gold_hourly_market_sentiment "
        "(asset_ticker VARCHAR, timestamp_hour VARCHAR, avg_hourly_sentiment DOUBLE, open_price DOUBLE, "
        "close_price DOUBLE)"
    )
    rows = [
        ("BTCUSDT", (START + timedelta(hours=i)).strftime("%Y-%m-%d %H:00:00"), s, 100.0, 100.0 * (1 + r))
        for i, (s, r) in enumerate(zip(sentiment, returns, strict=True))
        if i not in skip
    ]
    warehouse.conn.executemany("INSERT INTO gold_hourly_market_sentiment VALUES (?, ?, ?, ?, ?)", rows)


@pytest.fixture
def warehouse(tmp_path):
    with MarketWarehouse(db_path=tmp_path / "lead_lag.duckdb") as own:
        yield own


def _shifted(shift: int, hours: int = 300) -> tuple[list[float], list[float]]:
    """Returns that repeat the sentiment of `shift` hours before."""
    noise = random.Random(7)
    sentiment = [noise.uniform(-1, 1) for _ in range(hours)]
    return sentiment, [sentiment[i - shift] / 100 if 0 <= i - shift < hours else 0.0 for i in range(hours)]


@pytest.mark.parametrize("shift", [3, 0, -2])
def test_finds_the_hours_between_both_series(warehouse, shift):
    _load(warehouse, *_shifted(shift))

    result = warehouse.lead_lag("btcusdt", days=30, max_lag=6)

    assert [p["lag"] for p in result["points"]] == list(range(-6, 7))
    by_lag = {p["lag"]: p for p in result["points"]}
    assert by_lag[shift]["correlation"] > 0.95
    assert all(abs(p["correlation"]) < 0.25 for lag, p in by_lag.items() if lag != shift)
    assert by_lag[3]["pairs"] == 297
    assert by_lag[3]["band"] == pytest.approx(1.96 / 297**0.5, abs=1e-4)


def test_a_missing_candle_does_not_shift_the_rest(warehouse):
    _load(warehouse, *_shifted(2), skip={50, 51, 120})

    points = {p["lag"]: p for p in warehouse.lead_lag("BTCUSDT", days=30, max_lag=3)["points"]}

    assert points[2]["correlation"] > 0.95
    assert points[2]["pairs"] < 298


def test_too_few_pairs_give_no_points(warehouse):
    _load(warehouse, *_shifted(1, hours=30))
    # 30 pairs at lag 0, 29 one hour away on each side
    assert [p["lag"] for p in warehouse.lead_lag("BTCUSDT", days=30, max_lag=2)["points"]] == [0]


def test_hours_without_headlines_do_not_count(warehouse):
    sentiment, returns = _shifted(0, hours=80)
    _load(warehouse, [None if i % 2 else s for i, s in enumerate(sentiment)], returns)
    assert warehouse.lead_lag("BTCUSDT", days=30, max_lag=1)["points"][1]["pairs"] == 40


def test_only_the_requested_days_are_used(warehouse):
    _load(warehouse, *_shifted(0, hours=24 * 20))
    points = {p["lag"]: p for p in warehouse.lead_lag("BTCUSDT", days=7, max_lag=1)["points"]}
    assert points[0]["pairs"] == 24 * 7


def test_a_flat_series_has_no_correlation(warehouse):
    _load(warehouse, [0.0] * 60, _shifted(0, hours=60)[1])
    points = warehouse.lead_lag("BTCUSDT", days=30, max_lag=1)["points"]
    assert len(points) == 3
    assert {p["correlation"] for p in points} == {None}


def test_an_unknown_asset_has_no_points(warehouse):
    assert warehouse.lead_lag("SOLUSDT", days=30, max_lag=2)["points"] == []
