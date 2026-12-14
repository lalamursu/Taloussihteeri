"""Deterministic move detection (SPEC 8.1). No LLM is involved here.

For each watchlist item and each evaluation date t (a trading day of the
ticker):

    pct      = close[t] / close[t - window_days] - 1        (percent)
    idx_pct  = the same for the item's index
    relative = pct - idx_pct
    trigger if abs(pct) >= threshold_pct

Trading days are the dates present in the ticker's own price series.
"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path
from typing import Any

import yaml

from talossihteeri.providers.base import PriceSource
from talossihteeri.schemas import Event, PricePoint, WatchItem, Watchlist

logger = logging.getLogger(__name__)

MIN_WINDOW_DAYS = 1
MAX_WINDOW_DAYS = 20

_ITEM_KEYS = {"ticker", "index", "threshold_pct", "window_days", "name", "domains"}
_DEFAULT_KEYS = {"index", "threshold_pct", "window_days"}


class WatchlistError(Exception):
    """The watchlist is invalid. The message lists every problem found."""


# --- watchlist --------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def parse_watchlist(data: Any) -> Watchlist:
    """Validate a watchlist mapping and apply defaults.

    Collects all problems before failing so the user can fix them at once.
    """
    errors: list[str] = []
    if not isinstance(data, dict):
        raise WatchlistError("watchlist must be a mapping with 'items'")
    defaults = data.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise WatchlistError("'defaults' must be a mapping")
    for key in sorted(set(defaults) - _DEFAULT_KEYS):
        errors.append(f"defaults: unknown key {key!r}")
    raw_items = data.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise WatchlistError("'items' must be a non-empty list")

    items: list[WatchItem] = []
    seen: set[str] = set()
    for pos, raw in enumerate(raw_items, start=1):
        where = f"item {pos}"
        if not isinstance(raw, dict):
            errors.append(f"{where}: must be a mapping")
            continue
        for key in sorted(set(raw) - _ITEM_KEYS):
            errors.append(f"{where}: unknown key {key!r}")
        ticker = raw.get("ticker")
        if not isinstance(ticker, str) or not ticker.strip():
            errors.append(f"{where}: ticker must be a non-empty string")
            continue
        ticker = ticker.strip()
        where = f"item {pos} ({ticker})"
        if ticker in seen:
            errors.append(f"{where}: duplicate ticker")
        seen.add(ticker)

        merged = {**defaults, **raw}
        threshold = merged.get("threshold_pct")
        window = merged.get("window_days")
        index = merged.get("index")
        if not _is_number(threshold) or threshold <= 0:
            errors.append(f"{where}: threshold_pct must be a number > 0")
        if (
            not isinstance(window, int)
            or isinstance(window, bool)
            or not MIN_WINDOW_DAYS <= window <= MAX_WINDOW_DAYS
        ):
            errors.append(
                f"{where}: window_days must be an integer "
                f"{MIN_WINDOW_DAYS}..{MAX_WINDOW_DAYS}"
            )
        if index is not None and (not isinstance(index, str) or not index.strip()):
            errors.append(f"{where}: index must be a non-empty string or omitted")
        name = raw.get("name")
        if name is not None and (not isinstance(name, str) or not name.strip()):
            errors.append(f"{where}: name must be a non-empty string or omitted")
        domains = _parse_domains(raw.get("domains"), where, errors)
        if not any(e.startswith(where) for e in errors):
            items.append(
                WatchItem(
                    ticker=ticker,
                    index=index.strip() if isinstance(index, str) else None,
                    threshold_pct=float(threshold),
                    window_days=window,
                    name=name.strip() if isinstance(name, str) else None,
                    domains=domains,
                )
            )
    if errors:
        raise WatchlistError("invalid watchlist:\n  " + "\n  ".join(errors))
    return Watchlist(items=items)


def _parse_domains(value: Any, where: str, errors: list[str]) -> list[str]:
    from talossihteeri.providers.web import normalize_domain

    if value is None:
        return []
    if not isinstance(value, list):
        errors.append(f"{where}: domains must be a list of host names")
        return []
    domains = []
    for entry in value:
        try:
            domains.append(normalize_domain(entry))
        except ValueError as exc:
            errors.append(f"{where}: domains: {exc}")
    return domains


def load_watchlist(path: Path | str) -> Watchlist:
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise WatchlistError(f"watchlist file not found: {path}") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise WatchlistError(f"cannot read watchlist {path}: {exc}") from exc
    return parse_watchlist(data)


# --- trigger ----------------------------------------------------------------


def _pct(new: float, old: float) -> float:
    return (new / old - 1.0) * 100.0


def _history_start(first_eval: dt.date, window_days: int) -> dt.date:
    # Calendar margin that comfortably covers window_days trading days plus
    # weekends and holidays.
    return first_eval - dt.timedelta(days=window_days * 2 + 14)


def scan_item(
    item: WatchItem,
    prices: PriceSource,
    *,
    date_from: dt.date,
    date_to: dt.date,
    latest_only: bool = False,
) -> list[Event]:
    """Evaluate one watchlist item over [date_from, date_to].

    With `latest_only`, only the last trading day in the range is evaluated
    (used for a single --as-of date that may fall on a non-trading day).
    """
    start = _history_start(date_from, item.window_days)
    series: list[PricePoint] = prices.get_prices(item.ticker, start, date_to)
    if not series:
        logger.warning("%s: no price data up to %s, skipped", item.ticker, date_to)
        return []
    index_close: dict[dt.date, float] = {}
    if item.index:
        index_close = {
            p.date: p.close for p in prices.get_prices(item.index, start, date_to)
        }
        if not index_close:
            logger.warning(
                "%s: no data for index %s, index comparison omitted",
                item.ticker,
                item.index,
            )

    positions = [i for i, p in enumerate(series) if date_from <= p.date <= date_to]
    if latest_only:
        positions = positions[-1:]
    if not positions:
        logger.warning(
            "%s: no trading day in %s..%s, skipped", item.ticker, date_from, date_to
        )
        return []

    events: list[Event] = []
    cooldown_until = -1  # last position still inside the cooldown
    for i in positions:
        if i <= cooldown_until:
            continue
        t = series[i]
        if i < item.window_days:
            logger.warning(
                "%s %s: fewer than %d prices before this date, skipped",
                item.ticker,
                t.date,
                item.window_days + 1,
            )
            continue
        base = series[i - item.window_days]
        pct = _pct(t.close, base.close)
        if abs(pct) < item.threshold_pct:
            continue

        idx_pct: float | None = None
        relative: float | None = None
        if item.index and index_close:
            if t.date in index_close and base.date in index_close:
                idx_pct = _pct(index_close[t.date], index_close[base.date])
                relative = pct - idx_pct
            else:
                logger.warning(
                    "%s %s: index %s has no close for %s or %s",
                    item.ticker,
                    t.date,
                    item.index,
                    base.date,
                    t.date,
                )
        events.append(
            Event(
                event_id=f"{item.ticker}-{t.date:%Y%m%d}",
                ticker=item.ticker,
                index=item.index,
                window_start=base.date,
                window_end=t.date,
                pct_change=round(pct, 2),
                index_pct_change=None if idx_pct is None else round(idx_pct, 2),
                relative_pct=None if relative is None else round(relative, 2),
                direction="up" if pct >= 0 else "down",
                threshold_pct=item.threshold_pct,
            )
        )
        cooldown_until = i + item.window_days
    return events


def scan(
    watchlist: Watchlist,
    prices: PriceSource,
    *,
    as_of: dt.date | None = None,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
) -> list[Event]:
    """Scan every watchlist item. Give either `as_of` or `date_from`+`date_to`."""
    if as_of is not None and (date_from or date_to):
        raise ValueError("give either as_of or date_from/date_to, not both")
    if as_of is not None:
        # Look back a week so a weekend or holiday as_of still evaluates the
        # latest trading day on or before it.
        frm, to, latest_only = as_of - dt.timedelta(days=7), as_of, True
    elif date_from is not None and date_to is not None:
        if date_from > date_to:
            raise ValueError("date_from is after date_to")
        frm, to, latest_only = date_from, date_to, False
    else:
        raise ValueError("give as_of or both date_from and date_to")

    events: list[Event] = []
    for item in watchlist.items:
        events.extend(
            scan_item(item, prices, date_from=frm, date_to=to, latest_only=latest_only)
        )
    return sorted(events, key=lambda e: (e.window_end, e.ticker))
