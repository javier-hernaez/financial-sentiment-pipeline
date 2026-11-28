"""Unattended runs started by the API itself."""

import asyncio

import pytest

from src.configs.settings import settings
from src.dashboard import scheduler
from src.dashboard.jobs import pipeline_jobs
from src.extractors.binance import BinanceKlinesExtractor
from src.extractors.social_reddit import SocialRedditExtractor
from src.storage import MarketWarehouse

KLINE = [1710000000000, "1", "2", "0.5", "1.5", "10", 1710003599999, "15", 5, "0", "0", "0"]


@pytest.fixture
def social_calls(monkeypatch):
    """Stubs the external sources and returns how often the news feeds were downloaded."""
    calls = []

    async def fake_klines(self, endpoint, params=None, headers=None):
        return [KLINE]

    async def fake_social(self, limit_per_sub=None):
        calls.append(1)
        return []

    monkeypatch.setattr(BinanceKlinesExtractor, "fetch_json", fake_klines)
    monkeypatch.setattr(SocialRedditExtractor, "extract", fake_social)
    return calls


def recorded_runs():
    with MarketWarehouse() as warehouse:
        return list(reversed(warehouse.list_runs()))


async def test_cycle_runs_every_asset_and_downloads_the_news_once(social_calls, monkeypatch):
    monkeypatch.setattr(settings, "schedule_hours", 6)

    assert await scheduler.run_cycle() == len(settings.supported_assets)

    runs = recorded_runs()
    assert [run["symbol"] for run in runs] == settings.supported_assets
    assert {run["triggered_by"] for run in runs} == {"schedule"}
    assert {run["stage"] for run in runs} == {"full"}
    assert {run["hours"] for run in runs} == {6}
    assert {run["status"] for run in runs} == {"success"}
    assert len(social_calls) == 1


async def test_cycle_gives_way_to_a_run_already_in_progress(social_calls, monkeypatch):
    release = asyncio.Event()

    async def slow_social(self, limit_per_sub=None):
        await release.wait()
        return []

    monkeypatch.setattr(SocialRedditExtractor, "extract", slow_social)
    await pipeline_jobs.start("extract", "BTCUSDT", 1)

    assert await scheduler.run_cycle() == 0

    release.set()
    await pipeline_jobs.wait()
    assert [run["triggered_by"] for run in recorded_runs()] == ["api"]


async def test_loop_survives_a_failed_cycle(monkeypatch):
    cycles = []

    async def flaky_cycle():
        cycles.append(1)
        if len(cycles) == 1:
            raise RuntimeError("warehouse unavailable")
        if len(cycles) == 3:
            raise asyncio.CancelledError
        return 0

    monkeypatch.setattr(scheduler, "run_cycle", flaky_cycle)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(scheduler.asyncio, "sleep", lambda seconds: real_sleep(0))

    with pytest.raises(asyncio.CancelledError):
        await scheduler.run_forever(60)
    assert len(cycles) == 3
