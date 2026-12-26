"""Data checks over the warehouse, evaluated after every run and on request.

Each check is one query returning a single row: how many records break the rule, how many it looked at and
a short sample of what is wrong. Rules that a broken load would violate are errors; the ones that point at a
source or a schedule needing attention are warnings.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import duckdb

Severity = Literal["error", "warning"]

RECENT_DAYS = 7
FRESH_CANDLE_HOURS = 3
SILENT_SOURCE_DAYS = 7


@dataclass(frozen=True)
class DataCheck:
    name: str
    severity: Severity
    sql: str


# Every check may use $now (naive UTC), $sources (the news sources the extractor reads) and the limits above
CHECKS: tuple[DataCheck, ...] = (
    DataCheck(
        "valid_candles",
        "error",
        """
        SELECT COUNT(*) FILTER (WHERE bad), COUNT(*), MIN(asset_ticker || ' ' || timestamp_hour) FILTER (WHERE bad)
        FROM (
            SELECT *, NOT COALESCE(
                low_price > 0 AND volume >= 0
                AND low_price <= LEAST(open_price, close_price)
                AND high_price >= GREATEST(open_price, close_price), FALSE) AS bad
            FROM silver_market_prices
        )
        """,
    ),
    DataCheck(
        "valid_sentiment",
        "error",
        """
        SELECT COUNT(*) FILTER (WHERE bad), COUNT(*), MIN(post_id) FILTER (WHERE bad)
        FROM (
            SELECT post_id, NOT COALESCE(
                sentiment_score BETWEEN -1 AND 1 AND confidence BETWEEN 0 AND 1
                AND sentiment_label IN ('bullish', 'bearish', 'neutral'), FALSE) AS bad
            FROM silver_social_sentiment
        )
        """,
    ),
    DataCheck(
        # A local time stored as UTC shifts every headline to another hour's price
        "utc_hours",
        "error",
        """
        SELECT COUNT(*) FILTER (WHERE bad), COUNT(*), MIN(source || ' ' || timestamp_hour) FILTER (WHERE bad)
        FROM (
            SELECT source, timestamp_hour, timestamp_hour IS DISTINCT FROM strftime(moment, '%Y-%m-%d %H:00:00') AS bad
            FROM (
                SELECT source, timestamp_hour, datetime_open_utc AS moment FROM silver_market_prices
                UNION ALL
                SELECT source, timestamp_hour, created_utc FROM silver_social_sentiment
            )
        )
        """,
    ),
    DataCheck(
        "future_headlines",
        "error",
        """
        SELECT COUNT(*) FILTER (WHERE bad), COUNT(*), MIN(source) FILTER (WHERE bad)
        FROM (
            SELECT source, COALESCE(created_utc > ingested_at + INTERVAL 1 HOUR, FALSE) AS bad
            FROM silver_social_sentiment
        )
        """,
    ),
    DataCheck(
        # The hourly join must neither drop candles nor repeat them
        "gold_matches_candles",
        "error",
        """
        SELECT ABS(candles - gold_rows), candles, NULL
        FROM (
            SELECT
                (SELECT COUNT(*) FROM silver_market_prices) AS candles,
                (SELECT COUNT(*) FROM gold_hourly_market_sentiment) AS gold_rows
        )
        """,
    ),
    DataCheck(
        "candle_gaps",
        "warning",
        """
        WITH per_asset AS (
            SELECT
                asset_ticker,
                COUNT(*) AS present,
                date_diff('hour', MIN(datetime_open_utc), MAX(datetime_open_utc)) + 1 AS expected
            FROM silver_market_prices
            WHERE datetime_open_utc > $now - to_days($recent_days) AND interval = '1h'
            GROUP BY 1
        )
        SELECT
            SUM(expected - present), SUM(expected),
            string_agg(asset_ticker || ' ' || (expected - present) || ' h', ', ' ORDER BY asset_ticker)
                FILTER (WHERE expected > present)
        FROM per_asset
        """,
    ),
    DataCheck(
        "fresh_candles",
        "warning",
        """
        WITH per_asset AS (
            SELECT asset_ticker, date_diff('hour', MAX(datetime_open_utc), $now) AS age
            FROM silver_market_prices GROUP BY 1
        )
        SELECT
            COUNT(*) FILTER (WHERE age > $fresh_hours), COUNT(*),
            string_agg(asset_ticker || ' ' || age || ' h', ', ' ORDER BY asset_ticker)
                FILTER (WHERE age > $fresh_hours)
        FROM per_asset
        """,
    ),
    DataCheck(
        # Counted from the last load, so a pipeline that has not run does not blame its sources
        "silent_sources",
        "warning",
        """
        WITH latest AS (
            SELECT source, MAX(ingested_at) AS last_load FROM silver_social_sentiment GROUP BY 1
        ),
        expected AS (
            SELECT name, date_diff('day', last_load, (SELECT MAX(last_load) FROM latest)) AS days
            FROM (SELECT unnest($sources::VARCHAR[]) AS name) LEFT JOIN latest ON source = name
            WHERE (SELECT MAX(last_load) FROM latest) IS NOT NULL
        ),
        judged AS (SELECT *, COALESCE(days >= $silent_days, TRUE) AS silent FROM expected)
        SELECT
            COUNT(*) FILTER (WHERE silent), COUNT(*),
            string_agg(name || COALESCE(' ' || days || ' d', ''), ', ' ORDER BY name) FILTER (WHERE silent)
        FROM judged
        """,
    ),
    DataCheck(
        "repeated_headlines",
        "warning",
        """
        WITH titles AS (
            SELECT lower(trim(title)) AS title, COUNT(*) AS times
            FROM silver_social_sentiment
            WHERE ingested_at > $now - to_days($recent_days)
            GROUP BY 1
        )
        SELECT SUM(times - 1), SUM(times), arg_max(title, times) FILTER (WHERE times > 1) FROM titles
        """,
    ),
    DataCheck(
        # The word list only stands in for FinBERT: mixing both in the same series distorts it
        "heuristic_scores",
        "warning",
        """
        SELECT COUNT(*) FILTER (WHERE nlp_engine = 'heuristic'), COUNT(*), NULL
        FROM silver_social_sentiment
        WHERE ingested_at > $now - to_days($recent_days)
        """,
    ),
)


def run_checks(
    conn: duckdb.DuckDBPyConnection, sources: list[str], now: datetime | None = None
) -> list[dict[str, Any]]:
    """Evaluates every check. A check with nothing to look at passes nothing and fails nothing: 'no_data'."""
    moment = (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None)
    values = {
        "now": moment,
        "sources": sources,
        "recent_days": RECENT_DAYS,
        "fresh_hours": FRESH_CANDLE_HOURS,
        "silent_days": SILENT_SOURCE_DAYS,
    }
    results = []
    for check in CHECKS:
        params = {name: value for name, value in values.items() if f"${name}" in check.sql}
        violations, examined, sample = conn.execute(check.sql, params).fetchall()[0]
        violations, examined = int(violations or 0), int(examined or 0)
        results.append(
            {
                "name": check.name,
                "severity": check.severity,
                "status": check.severity if violations else "ok" if examined else "no_data",
                "violations": violations,
                "examined": examined,
                "sample": sample[:200] if violations and sample else None,
            }
        )
    return results
