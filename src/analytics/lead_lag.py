"""Does sentiment move before the price or after it? Correlation between both series, shifted hour by hour."""

import math
from typing import Any

import duckdb

MIN_PAIRS = 30
Z_95 = 1.96

# Joined on the hour itself, not on the row number: a missing candle must not shift the rest of the series.
# A positive lag pairs the sentiment of an hour with the return of a later one.
LEAD_LAG_SQL = """
    WITH hours AS (
        SELECT
            strptime(timestamp_hour, '%Y-%m-%d %H:%M:%S') AS hour,
            avg_hourly_sentiment AS sentiment,
            CASE WHEN open_price > 0 THEN close_price / open_price - 1 END AS price_return
        FROM gold_hourly_market_sentiment
        WHERE asset_ticker = $asset
    ),
    recent AS (
        SELECT * FROM hours WHERE hour > (SELECT MAX(hour) FROM hours) - to_days($days)
    )
    SELECT lag, corr(s.sentiment, r.price_return), COUNT(*)
    FROM range(-$max_lag, $max_lag + 1) AS lags(lag)
    JOIN recent s ON s.sentiment IS NOT NULL
    JOIN recent r ON r.hour = s.hour + to_hours(lag) AND r.price_return IS NOT NULL
    GROUP BY lag
    ORDER BY lag
"""


def lead_lag(conn: duckdb.DuckDBPyConnection, asset: str, days: int, max_lag: int) -> dict[str, Any]:
    """
    Pearson correlation of hourly sentiment with the hourly return `lag` hours later, for each lag.
    `band` is where the correlation of two unrelated series would fall 95% of the time.
    """
    rows = conn.execute(LEAD_LAG_SQL, {"asset": asset, "days": days, "max_lag": max_lag}).fetchall()
    points = [
        {
            "lag": lag,
            # A constant series has no correlation; DuckDB returns NaN for it
            "correlation": round(value, 4) if value is not None and math.isfinite(value) else None,
            "pairs": pairs,
            "band": round(Z_95 / math.sqrt(pairs), 4),
        }
        for lag, value, pairs in rows
        if pairs >= MIN_PAIRS
    ]
    return {"asset": asset, "days": days, "max_lag": max_lag, "points": points}
