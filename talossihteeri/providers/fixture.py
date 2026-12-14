"""Fixture (stored data) implementations of all data source protocols.

Layout of one fixture set (SPEC 7.2):

    <set>/prices/<TICKER>.csv        header: date,close
    <set>/news/<TICKER>.json         list of NewsItem
    <set>/financials/<TICKER>.json   list of QuarterFigures
    <set>/events/<TICKER>.json       list of CorporateEvent

A missing file means "no data for this ticker" and gives an empty list. A
malformed file raises DataSourceError, because silently ignoring it would hide
a data problem in an evaluation.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import logging
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from talossihteeri.providers.base import DataSourceError, Sources
from talossihteeri.schemas import CorporateEvent, NewsItem, PricePoint, QuarterFigures

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


def _safe_ticker(ticker: str) -> str:
    # Tickers become file names, so refuse anything that could leave the
    # fixture directory.
    if not ticker or any(c in ticker for c in "/\\") or ticker.startswith("."):
        raise DataSourceError(f"invalid ticker {ticker!r}")
    return ticker


class FixtureSource:
    """Implements PriceSource, NewsSource and FundamentalsSource from files."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        if not self.root.is_dir():
            raise DataSourceError(f"fixture directory not found: {self.root}")
        self._cache: dict[Path, list[Any]] = {}

    # --- loading -------------------------------------------------------

    def _load_json_list(self, path: Path, model: type[T]) -> list[T]:
        if path in self._cache:
            return self._cache[path]
        if not path.exists():
            logger.debug("no fixture file %s", path)
            self._cache[path] = []
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DataSourceError(f"cannot read {path}: {exc}") from exc
        if not isinstance(raw, list):
            raise DataSourceError(f"{path}: expected a JSON list")
        try:
            items = [model.model_validate(entry) for entry in raw]
        except ValidationError as exc:
            raise DataSourceError(f"{path}: invalid entry: {exc}") from exc
        self._cache[path] = items
        return items

    def _load_prices(self, ticker: str) -> list[PricePoint]:
        path = self.root / "prices" / f"{_safe_ticker(ticker)}.csv"
        if path in self._cache:
            return self._cache[path]
        if not path.exists():
            logger.debug("no price file %s", path)
            self._cache[path] = []
            return []
        points: list[PricePoint] = []
        try:
            with path.open(newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                if reader.fieldnames is None or not {"date", "close"} <= set(
                    reader.fieldnames
                ):
                    raise DataSourceError(f"{path}: header must be date,close")
                for line_no, row in enumerate(reader, start=2):
                    try:
                        points.append(
                            PricePoint(
                                date=dt.date.fromisoformat(row["date"].strip()),
                                close=float(row["close"]),
                            )
                        )
                    except (ValueError, ValidationError, AttributeError) as exc:
                        raise DataSourceError(
                            f"{path}:{line_no}: bad row {row}: {exc}"
                        ) from exc
        except OSError as exc:
            raise DataSourceError(f"cannot read {path}: {exc}") from exc
        points.sort(key=lambda p: p.date)
        dates = [p.date for p in points]
        if len(dates) != len(set(dates)):
            raise DataSourceError(f"{path}: duplicate dates")
        self._cache[path] = points
        return points

    # --- protocols -----------------------------------------------------

    def get_prices(
        self, ticker: str, start: dt.date, end: dt.date
    ) -> list[PricePoint]:
        return [p for p in self._load_prices(ticker) if start <= p.date <= end]

    def get_news(self, ticker: str, start: dt.date, end: dt.date) -> list[NewsItem]:
        path = self.root / "news" / f"{_safe_ticker(ticker)}.json"
        items = self._load_json_list(path, NewsItem)
        selected = [n for n in items if start <= n.published <= end]
        return sorted(selected, key=lambda n: (n.published, n.id))

    def get_financials(self, ticker: str, as_of: dt.date) -> list[QuarterFigures]:
        path = self.root / "financials" / f"{_safe_ticker(ticker)}.json"
        items = self._load_json_list(path, QuarterFigures)
        # Look-ahead rule: the report date decides visibility, not the period.
        selected = [q for q in items if q.report_date <= as_of]
        return sorted(selected, key=lambda q: (q.report_date, q.period_end))

    def get_corporate_events(
        self, ticker: str, start: dt.date, end: dt.date
    ) -> list[CorporateEvent]:
        path = self.root / "events" / f"{_safe_ticker(ticker)}.json"
        items = self._load_json_list(path, CorporateEvent)
        selected = [e for e in items if start <= e.date <= end]
        return sorted(selected, key=lambda e: (e.date, e.id))


def fixture_sources(root: Path | str) -> Sources:
    """A Sources bundle where every protocol reads the same fixture set."""
    source = FixtureSource(root)
    return Sources(prices=source, news=source, fundamentals=source)
