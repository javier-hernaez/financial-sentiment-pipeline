"""Unit and integration tests for modular pipeline stages."""

import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

from src.configs.settings import settings
from src.extractors.binance import BinanceKlinesExtractor
from src.extractors.news import NewsExtractor
from src.pipeline.orchestrator import MarketIntelligencePipeline
from src.storage import MarketWarehouse


@pytest.fixture
def mock_pipeline_network(monkeypatch):
    """Mocks external HTTP extractors for deterministic, hermetic pipeline tests."""

    async def mock_binance_fetch(self, endpoint, params=None, headers=None):
        return [
            [
                1710000000000,
                "65000.0",
                "65500.0",
                "64800.0",
                "65200.0",
                "120.5",
                1710003599999,
                "7860000.0",
                1500,
                "60.0",
                "3930000.0",
                "0",
            ],
            [
                1710003600000,
                "65200.0",
                "65800.0",
                "65100.0",
                "65700.0",
                "110.2",
                1710007199999,
                "7200000.0",
                1400,
                "55.0",
                "3600000.0",
                "0",
            ],
        ]

    async def mock_social_extract(self, limit_per_feed=15):
        return [
            {
                "source": "reddit",
                "post_id": "mock_post_1",
                "subreddit": "Bitcoin",
                "title": "Bitcoin surges past resistance with high volume",
                "text_body": "Massive institutional buying detected",
                "author": "crypto_trader",
                "upvotes": 150,
                "upvote_ratio": 0.98,
                "num_comments": 42,
                "created_utc": "2026-09-07T12:00:00+00:00",
                "timestamp_hour": "2026-09-07 12:00:00",
            }
        ]

    monkeypatch.setattr(BinanceKlinesExtractor, "fetch_json", mock_binance_fetch)
    monkeypatch.setattr(NewsExtractor, "extract", mock_social_extract)


@pytest.mark.asyncio
async def test_pipeline_stages_modular(mock_pipeline_network, monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        monkeypatch.setattr(settings, "duckdb_path", Path(tmpdir) / "test.duckdb")
        monkeypatch.setattr(settings, "bronze_dir", Path(tmpdir) / "bronze")

        pipeline = MarketIntelligencePipeline(symbol="BTCUSDT", hours=2, force_mock_nlp=True)
        try:
            # 1. Extract stage
            extracted = await pipeline.extract()
            assert "market" in extracted
            assert "social" in extracted
            assert len(extracted["market"]) == 2
            assert len(extracted["social"]) > 0

            # 2. Land Bronze stage
            bronze_res = pipeline.land_bronze(
                raw_market=extracted["market"],
                raw_social=extracted["social"],
            )
            assert len(bronze_res["files"]) == 2

            # 3. Transform Silver stage
            silver_res = pipeline.transform_silver(
                raw_market=extracted["market"],
                raw_social=extracted["social"],
            )
            assert silver_res["total_silver_market"] == 2
            assert silver_res["total_silver_social"] > 0

            # 4. Gold Consolidation (NLP-derived Fear & Greed)
            gold_df = pipeline.aggregate_gold()
            assert isinstance(gold_df, pl.DataFrame)
            assert len(gold_df) > 0
            assert "alpha_signal" in gold_df.columns
            assert "fear_and_greed_score" in gold_df.columns
            assert "finbert_sentiment_index" in gold_df.columns
        finally:
            pipeline.close()


@pytest.mark.asyncio
async def test_pipeline_run_end_to_end(mock_pipeline_network, monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        monkeypatch.setattr(settings, "duckdb_path", Path(tmpdir) / "test_e2e.duckdb")
        monkeypatch.setattr(settings, "bronze_dir", Path(tmpdir) / "bronze_e2e")

        pipeline = MarketIntelligencePipeline(symbol="ETHUSDT", hours=2, force_mock_nlp=True)
        result = await pipeline.run()

        assert result["symbol"] == "ETHUSDT"
        assert result["candles_processed"] == 2
        assert result["posts_processed"] > 0
        assert isinstance(result["gold_preview"], pl.DataFrame)
        assert result["elapsed_seconds"] > 0


@pytest.mark.asyncio
async def test_pipeline_run_is_recorded_with_stage_timings(mock_pipeline_network, monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        db = Path(tmpdir) / "runs.duckdb"
        monkeypatch.setattr(settings, "duckdb_path", db)
        monkeypatch.setattr(settings, "bronze_dir", Path(tmpdir) / "bronze_runs")
        try:
            pipeline = MarketIntelligencePipeline(symbol="BTCUSDT", hours=2, force_mock_nlp=True)
            result = await pipeline.run(triggered_by="test")

            with MarketWarehouse(db_path=db) as warehouse:
                runs = warehouse.list_runs()
            assert len(runs) == 1
            run = runs[0]
            assert run["run_id"] == result["run_id"]
            assert run["status"] == "success"
            assert run["stage"] == "full"
            assert run["triggered_by"] == "test"
            assert run["candles"] == 2
            assert run["bronze_files"] == 2
            assert run["gold_rows"] > 0
            for key in ("extract_seconds", "load_seconds", "transform_seconds", "gold_seconds"):
                assert run[key] is not None and run[key] >= 0
            assert run["elapsed_seconds"] >= run["transform_seconds"]
            # The mocked candles are from 2024
            assert run["failed_checks"] == "fresh_candles"
        finally:
            MarketWarehouse.close_all_shared()


@pytest.mark.asyncio
async def test_a_run_survives_data_checks_that_cannot_be_evaluated(mock_pipeline_network, monkeypatch):
    def broken_checks(self, sources, now=None):
        raise RuntimeError("the checks are broken")

    monkeypatch.setattr(MarketWarehouse, "run_checks", broken_checks)

    await MarketIntelligencePipeline(symbol="BTCUSDT", hours=2, force_mock_nlp=True).run(triggered_by="test")

    with MarketWarehouse() as warehouse:
        run = warehouse.list_runs()[0]
    assert (run["status"], run["failed_checks"]) == ("success", None)


@pytest.mark.asyncio
async def test_run_records_each_finished_stage_while_running(mock_pipeline_network, monkeypatch):
    seen: dict = {}
    original_gold = MarketIntelligencePipeline.aggregate_gold

    def spying_gold(self):
        # What a client polling the run would read while Gold is still working
        seen.update(self.warehouse.list_runs()[0])
        return original_gold(self)

    monkeypatch.setattr(MarketIntelligencePipeline, "aggregate_gold", spying_gold)
    with tempfile.TemporaryDirectory() as tmpdir:
        db = Path(tmpdir) / "runs_progress.duckdb"
        monkeypatch.setattr(settings, "duckdb_path", db)
        monkeypatch.setattr(settings, "bronze_dir", Path(tmpdir) / "bronze_progress")
        try:
            pipeline = MarketIntelligencePipeline(symbol="BTCUSDT", hours=2, force_mock_nlp=True)
            await pipeline.run(triggered_by="test")

            assert seen["status"] == "running"
            assert seen["candles"] == 2
            assert seen["bronze_files"] == 2
            for key in ("extract_seconds", "load_seconds", "transform_seconds"):
                assert seen[key] is not None and seen[key] >= 0
            assert seen["gold_seconds"] is None
        finally:
            MarketWarehouse.close_all_shared()


@pytest.mark.asyncio
async def test_failed_stage_is_recorded_with_error(mock_pipeline_network, monkeypatch):
    def broken_gold(self):
        raise RuntimeError("gold view unavailable")

    monkeypatch.setattr(MarketIntelligencePipeline, "aggregate_gold", broken_gold)
    with tempfile.TemporaryDirectory() as tmpdir:
        db = Path(tmpdir) / "runs_fail.duckdb"
        monkeypatch.setattr(settings, "duckdb_path", db)
        monkeypatch.setattr(settings, "bronze_dir", Path(tmpdir) / "bronze_fail")
        try:
            pipeline = MarketIntelligencePipeline(symbol="BTCUSDT", hours=2, force_mock_nlp=True)
            with pytest.raises(RuntimeError):
                await pipeline.run_stage("gold")

            with MarketWarehouse(db_path=db) as warehouse:
                runs = warehouse.list_runs()
            assert len(runs) == 1
            assert runs[0]["status"] == "failed"
            assert runs[0]["stage"] == "gold"
            assert "gold view unavailable" in runs[0]["error"]
        finally:
            MarketWarehouse.close_all_shared()


def test_only_new_posts_skips_known_ids_known_stories_and_batch_repeats():
    df = pl.DataFrame(
        {
            "post_id": ["seen_id", "other_outlet", "new_1", "new_1_copy", "new_2"],
            "title": ["Old story", "Known Story!", "Fresh story", "Fresh Story", "Another story"],
        }
    )
    known = [("seen_id", "Old story"), ("known_id", "known story")]

    new = MarketIntelligencePipeline._only_new_posts(df, known)

    assert new["post_id"].to_list() == ["new_1", "new_2"]


@pytest.mark.parametrize(
    "hours_down, candles, news",
    [(0, 24, 24), (100, 101, 101), (24 * 30, 721, 168), (24 * 365, 1000, 168)],
)
def test_a_run_after_an_outage_covers_what_was_missed(monkeypatch, tmp_path, hours_down, candles, news):
    monkeypatch.setattr(settings, "duckdb_path", tmp_path / "outage.duckdb")
    monkeypatch.setattr(settings, "bronze_dir", tmp_path / "bronze")
    last = datetime.now(UTC) - timedelta(hours=hours_down, minutes=-1)
    try:
        with MarketIntelligencePipeline(symbol="BTCUSDT", hours=24, force_mock_nlp=True) as pipeline:
            assert pipeline._hours_to_cover() == (24, 24), "an empty warehouse is not an outage"
            pipeline.warehouse.conn.execute(
                "INSERT INTO silver_market_prices (asset_ticker, timestamp_open_ms, datetime_open_utc) VALUES (?, ?, ?)",
                ["BTCUSDT", int(last.timestamp() * 1000), last.replace(tzinfo=None)],
            )
            pipeline.warehouse.conn.execute(
                "INSERT INTO silver_social_sentiment (source, post_id, ingested_at) VALUES ('x', '1', ?)",
                [last.replace(tzinfo=None)],
            )
            assert pipeline._hours_to_cover() == (candles, news)
            # A hole further back is filled too, as long as Binance returns it in the same call
            pipeline.warehouse.conn.execute(
                "INSERT INTO silver_market_prices (asset_ticker, timestamp_open_ms, datetime_open_utc) VALUES (?, ?, ?)",
                ["BTCUSDT", 1, last.replace(tzinfo=None) - timedelta(hours=200)],
            )
            assert pipeline._hours_to_cover()[0] == (hours_down + 201 if hours_down + 200 < 1000 else 1000)
    finally:
        MarketWarehouse.close_all_shared()


def test_only_new_posts_drops_pages_that_are_not_news():
    titles = [
        "XRP price at Nov 7, 2026 at 4pm EST Crypto Prediction Market",
        "Howmet xStock Price | HWMX Price Today, Live Chart",
        "Prediction market volume hits a record",
        "Bitcoin price today: BTC falls below support",
    ]
    df = pl.DataFrame({"post_id": [str(i) for i in range(len(titles))], "title": titles})

    new = MarketIntelligencePipeline._only_new_posts(df, [])

    assert new["title"].to_list() == titles[2:]
