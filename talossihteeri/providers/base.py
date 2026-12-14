"""Data source protocols (SPEC 7.1).

One protocol per data domain, so a new research agent can bring its own source
without changing the existing ones. All dates are `datetime.date`; all returned
lists are sorted by date ascending.

Look-ahead rule (MUST): no method returns anything published or reported after
its `end` / `as_of` date.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from talossihteeri.schemas import (
    CorporateEvent,
    NewsItem,
    PricePoint,
    QuarterFigures,
    WebSearchResponse,
)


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


@runtime_checkable
class WebSearchSource(Protocol):
    async def search(
        self, query: str, start: dt.date, end: dt.date, domains: list[str]
    ) -> WebSearchResponse:
        """Results published in [start, end] on the given domains.

        Results without a parseable publish date, outside [start, end] or
        on other domains are returned in `dropped` with the reason, never in
        `results` (look-ahead rule). Raises DataSourceError on failure.
        """
        ...


@dataclass(frozen=True)
class Company:
    """What web search needs to know about a watched company (SPEC 6.2)."""

    name: str | None = None
    domains: tuple[str, ...] = ()


@dataclass(frozen=True)
class DomainAllowlist:
    """Domains web search may return (SPEC 7.6, config/web_domains.yaml)."""

    news: tuple[str, ...] = ()
    releases: tuple[str, ...] = ()


@dataclass
class WebSearch:
    """Everything the web tools need: the source, the allowlist and the
    company details per ticker."""

    source: WebSearchSource
    allowlist: DomainAllowlist
    companies: dict[str, Company] = field(default_factory=dict)

    def company(self, ticker: str) -> Company:
        return self.companies.get(ticker, Company())


@dataclass
class Sources:
    """One implementation per protocol. Adding a domain adds a field here.

    When `web` is set, the research agents use the web tools (SPEC 7.6)
    instead of the news and fundamentals sources.
    """

    prices: PriceSource
    news: NewsSource
    fundamentals: FundamentalsSource
    web: WebSearch | None = None
