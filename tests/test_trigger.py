"""Watchlist validation, trigger math, cooldown and missing data (SPEC 6.2, 8.1)."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path

from talossihteeri.config import PROJECT_ROOT
from talossihteeri.schemas import WatchItem, Watchlist
from talossihteeri.trigger import (
    WatchlistError,
    load_watchlist,
    parse_watchlist,
    scan,
    scan_item,
)
from tests.helpers import TESTCO_DOWN, DictPrices, quiet_logs, synthetic_sources

EXAMPLE = PROJECT_ROOT / "config" / "watchlist.example.yaml"
REAL_EXAMPLE = PROJECT_ROOT / "config" / "watchlist.real.example.yaml"
D = dt.date.fromisoformat


class WatchlistTests(unittest.TestCase):
    def test_example_loads_with_defaults(self):
        wl = load_watchlist(EXAMPLE)
        by_ticker = {i.ticker: i for i in wl.items}
        self.assertEqual(by_ticker["TESTCO"].threshold_pct, 4.0)
        self.assertEqual(by_ticker["TESTCO"].window_days, 2)
        self.assertEqual(by_ticker["TESTCO2"].threshold_pct, 5.0)
        self.assertEqual(by_ticker["TESTCO2"].window_days, 1)
        self.assertEqual(by_ticker["TESTCO2"].index, "TESTIDX")

    def test_real_example_has_price_files(self):
        wl = load_watchlist(REAL_EXAMPLE)
        prices = PROJECT_ROOT / "data" / "fixtures" / "real" / "prices"
        self.assertTrue(wl.items)
        for item in wl.items:
            with self.subTest(ticker=item.ticker):
                self.assertEqual(item.index, "OMXH25")
                self.assertTrue((prices / f"{item.ticker}.csv").exists())
                self.assertTrue(item.name)
                self.assertTrue(item.domains)
        self.assertTrue((prices / "OMXH25.csv").exists())

    def test_invalid_entries_are_all_reported(self):
        data = {
            "defaults": {"threshold_pct": 5.0, "window_days": 1},
            "items": [
                {"ticker": "A", "threshold_pct": 0},
                {"ticker": "B", "window_days": 21},
                {"ticker": "C", "window_days": 0},
                {"ticker": "A"},
                {"ticker": ""},
                {"ticker": "D", "treshold": 3},
                {"ticker": "E", "window_days": 1.5},
            ],
        }
        with self.assertRaises(WatchlistError) as ctx:
            parse_watchlist(data)
        message = str(ctx.exception)
        for fragment in (
            "item 1 (A): threshold_pct",
            "item 2 (B): window_days",
            "item 3 (C): window_days",
            "item 4 (A): duplicate ticker",
            "item 5: ticker must be",
            "unknown key 'treshold'",
            "item 7 (E): window_days",
        ):
            self.assertIn(fragment, message)

    def test_boolean_is_not_a_number(self):
        with self.assertRaises(WatchlistError):
            parse_watchlist({"items": [{"ticker": "A", "threshold_pct": True, "window_days": 1}]})

    def test_missing_items_and_missing_file(self):
        with self.assertRaises(WatchlistError):
            parse_watchlist({"defaults": {}})
        with self.assertRaises(WatchlistError):
            load_watchlist(Path("does/not/exist.yaml"))

    def test_malformed_yaml(self):
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as fh:
            fh.write("items: [unclosed\n")
        self.addCleanup(Path(fh.name).unlink)
        with self.assertRaises(WatchlistError):
            load_watchlist(fh.name)


class TriggerMathTests(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)

    def item(self, **kw):
        base = {"ticker": "X", "index": "IDX", "threshold_pct": 5.0, "window_days": 1}
        return WatchItem(**{**base, **kw})

    def test_pct_index_and_relative(self):
        prices = DictPrices(
            {
                "X": [("2026-01-05", 100.0), ("2026-01-06", 94.0)],
                "IDX": [("2026-01-05", 1000.0), ("2026-01-06", 990.0)],
            }
        )
        events = scan_item(self.item(), prices, date_from=D("2026-01-06"), date_to=D("2026-01-06"))
        self.assertEqual(len(events), 1)
        e = events[0]
        self.assertEqual(e.pct_change, -6.0)
        self.assertEqual(e.index_pct_change, -1.0)
        self.assertEqual(e.relative_pct, -5.0)
        self.assertEqual(e.direction, "down")
        self.assertEqual(e.event_id, "X-20260106")
        self.assertEqual((e.window_start, e.window_end), (D("2026-01-05"), D("2026-01-06")))

    def test_threshold_is_inclusive_and_below_does_not_fire(self):
        prices = DictPrices({"X": [("2026-01-05", 100.0), ("2026-01-06", 105.0), ("2026-01-07", 109.0)]})
        events = scan_item(self.item(index=None), prices, date_from=D("2026-01-06"), date_to=D("2026-01-07"))
        self.assertEqual([e.window_end for e in events], [D("2026-01-06")])
        self.assertEqual(events[0].direction, "up")

    def test_window_uses_trading_days_not_calendar_days(self):
        # Friday -> Monday is one trading day.
        prices = DictPrices({"X": [("2026-01-09", 100.0), ("2026-01-12", 110.0)]})
        events = scan_item(self.item(index=None), prices, date_from=D("2026-01-12"), date_to=D("2026-01-12"))
        self.assertEqual(events[0].window_start, D("2026-01-09"))

    def test_cooldown_blocks_window_days(self):
        rows = [("2026-01-05", 100.0), ("2026-01-06", 90.0), ("2026-01-07", 80.0),
                ("2026-01-08", 70.0), ("2026-01-09", 60.0)]
        prices = DictPrices({"X": rows})
        events = scan_item(self.item(index=None, window_days=2), prices,
                           date_from=D("2026-01-05"), date_to=D("2026-01-09"))
        # Fires on 01-07 (first with 2 days of history), then 01-08 and 01-09
        # are inside the cooldown.
        self.assertEqual([e.window_end for e in events], [D("2026-01-07")])

    def test_too_few_prices_is_skipped(self):
        prices = DictPrices({"X": [("2026-01-05", 100.0)]})
        self.assertEqual(scan_item(self.item(), prices, date_from=D("2026-01-05"), date_to=D("2026-01-05")), [])
        self.assertEqual(scan_item(self.item(ticker="NOPE"), prices, date_from=D("2026-01-05"), date_to=D("2026-01-05")), [])

    def test_missing_index_still_triggers_with_nulls(self):
        prices = DictPrices({"X": [("2026-01-05", 100.0), ("2026-01-06", 90.0)],
                             "IDX": [("2026-01-06", 1000.0)]})
        events = scan_item(self.item(), prices, date_from=D("2026-01-06"), date_to=D("2026-01-06"))
        self.assertEqual(len(events), 1)
        self.assertIsNone(events[0].index_pct_change)
        self.assertIsNone(events[0].relative_pct)
        no_index = DictPrices({"X": [("2026-01-05", 100.0), ("2026-01-06", 90.0)]})
        events = scan_item(self.item(), no_index, date_from=D("2026-01-06"), date_to=D("2026-01-06"))
        self.assertIsNone(events[0].relative_pct)

    def test_scan_argument_errors(self):
        wl = Watchlist(items=[self.item()])
        prices = DictPrices({})
        with self.assertRaises(ValueError):
            scan(wl, prices)
        with self.assertRaises(ValueError):
            scan(wl, prices, as_of=D("2026-01-05"), date_from=D("2026-01-01"))
        with self.assertRaises(ValueError):
            scan(wl, prices, date_from=D("2026-01-06"), date_to=D("2026-01-05"))


class SyntheticScanTests(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self.prices = synthetic_sources().prices
        self.wl = load_watchlist(EXAMPLE)

    def test_replay_finds_expected_events(self):
        events = scan(self.wl, self.prices, date_from=D("2026-01-01"), date_to=D("2026-02-27"))
        self.assertEqual(
            [e.event_id for e in events],
            ["TESTCO-20260113", "TESTCO-20260205", "TESTCO2-20260217"],
        )
        self.assertEqual(events[0], TESTCO_DOWN)
        market_wide = events[2]
        self.assertAlmostEqual(market_wide.index_pct_change, -5.0)
        self.assertLess(abs(market_wide.relative_pct), 1.0)

    def test_as_of_on_weekend_uses_last_trading_day(self):
        # 2026-01-17 is a Saturday; the last trading day is Friday 01-16,
        # which is not a trigger day.
        self.assertEqual(scan(self.wl, self.prices, as_of=D("2026-01-17")), [])
        events = scan(self.wl, self.prices, as_of=D("2026-01-13"))
        self.assertEqual([e.event_id for e in events], ["TESTCO-20260113"])

    def test_control_period_does_not_fire(self):
        events = scan(self.wl, self.prices, date_from=D("2026-01-26"), date_to=D("2026-01-30"))
        self.assertEqual(events, [])


if __name__ == "__main__":
    unittest.main()
