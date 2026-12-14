"""Data source protocols (SPEC 7.1).

One protocol per data domain, so a new research agent can bring its own source
without changing the existing ones. All dates are `datetime.date`; all returned
lists are sorted by date ascending.

Look-ahead rule (MUST): no method returns anything published or reported after
its `end` / `as_of` date.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from talossihteeri.schemas import CorporateEvent, NewsItem, PricePoint, QuarterFigures


class DataSourceError(Exception):
    """A data source could not deliver data (malformed file, I/O error)."""


@runtime_checkable
class PriceSource(Protocol):
    def get_prices(
        self, ticker: str, start: dt.date, end: dt.date
    ) -> list[PricePoint]:
        """Closing prices on trading days in [start, end]."""
        ...


@runtime_checkable
class NewsSource(Protocol):
    def get_news(self, ticker: str, start: dt.date, end: dt.date) -> list[NewsItem]:
        """News and company releases published in [start, end]."""
        ...


@runtime_checkable
class FundamentalsSource(Protocol):
    def get_financials(self, ticker: str, as_of: dt.date) -> list[QuarterFigures]:
        """Quarterly figures reported on or before `as_of`."""
        ...

    def get_corporate_events(
        self, ticker: str, start: dt.date, end: dt.date
    ) -> list[CorporateEvent]:
        """Corporate events dated in [start, end]."""
        ...


@dataclass
class Sources:
    """One implementation per protocol. Adding a domain adds a field here."""

    prices: PriceSource
    news: NewsSource
    fundamentals: FundamentalsSource
