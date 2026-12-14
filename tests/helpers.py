"""Shared helpers for the offline tests. Synthetic data only (SPEC 7.5)."""

from __future__ import annotations

import datetime as dt
import logging
import tempfile
from pathlib import Path

from talossihteeri.config import PROJECT_ROOT, Settings
from talossihteeri.providers.fixture import fixture_sources
from talossihteeri.schemas import Event, PricePoint

SYNTHETIC = PROJECT_ROOT / "data" / "fixtures" / "synthetic"

# Expected trigger output for the example watchlist on the synthetic data.
TESTCO_DOWN = Event(
    event_id="TESTCO-20260113",
    ticker="TESTCO",
    index="TESTIDX",
    window_start=dt.date(2026, 1, 9),
    window_end=dt.date(2026, 1, 13),
    pct_change=-7.63,
    index_pct_change=-0.3,
    relative_pct=-7.33,
    direction="down",
    threshold_pct=4.0,
)


def synthetic_sources():
    return fixture_sources(SYNTHETIC)


def temp_settings(test, **overrides) -> Settings:
    """Settings that write runs into a temporary directory removed after the test."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    return Settings(runs_dir=Path(tmp.name) / "runs", **overrides)


class DictPrices:
    """In-memory PriceSource for trigger math tests."""

    def __init__(self, series: dict[str, list[tuple[str, float]]]) -> None:
        self.series = {
            t: [PricePoint(date=dt.date.fromisoformat(d), close=c) for d, c in rows]
            for t, rows in series.items()
        }

    def get_prices(self, ticker, start, end):
        return [p for p in self.series.get(ticker, []) if start <= p.date <= end]


class StateContext:
    """Minimal stand-in for ADK's ReadonlyContext / ToolContext (`.state`)."""

    def __init__(self, state: dict) -> None:
        self.state = state


def quiet_logs(test) -> None:
    """Silence expected warnings during a test."""
    logging.disable(logging.CRITICAL)
    test.addCleanup(logging.disable, logging.NOTSET)
