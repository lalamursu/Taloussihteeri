"""Live data source stubs (SPEC 7.4).

Not implemented on purpose: the market and the live data source are open
decision D1. Do not implement this module, and do not scrape any website,
until D1 is decided and recorded in docs/decisions.md.
"""

from __future__ import annotations

import datetime as dt

from talossihteeri.schemas import CorporateEvent, NewsItem, PricePoint, QuarterFigures

_MESSAGE = (
    "Live data is not implemented: the market and data source are open "
    "decision D1 (see SPEC.md section 13 and docs/decisions.md). Use the "
    "fixture data with --data."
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
