"""Live data source stubs (SPEC 7.4).

Not implemented on purpose. D1 (SPEC 13) chose Nasdaq Helsinki and Tavily
web search for news and releases (`--evidence web`, providers/web.py); a
live price source is post-course work. Do not scrape any website.
"""

from __future__ import annotations

import datetime as dt

from talossihteeri.schemas import CorporateEvent, NewsItem, PricePoint, QuarterFigures

_MESSAGE = (
    "Live market data is not implemented (SPEC.md 7.4, decision D1). Use "
    "the fixture data with --data, and --evidence web for news and releases "
    "from web search."
)


class LivePriceSource:
    def get_prices(
        self, ticker: str, start: dt.date, end: dt.date
    ) -> list[PricePoint]:
        raise NotImplementedError(_MESSAGE)


class LiveNewsSource:
    def get_news(self, ticker: str, start: dt.date, end: dt.date) -> list[NewsItem]:
        raise NotImplementedError(_MESSAGE)


class LiveFundamentalsSource:
    def get_financials(self, ticker: str, as_of: dt.date) -> list[QuarterFigures]:
        raise NotImplementedError(_MESSAGE)

    def get_corporate_events(
        self, ticker: str, start: dt.date, end: dt.date
    ) -> list[CorporateEvent]:
        raise NotImplementedError(_MESSAGE)
