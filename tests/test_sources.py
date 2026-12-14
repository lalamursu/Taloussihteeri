"""Fixture sources and the look-ahead rule (SPEC 7.1, 7.4)."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from talossihteeri.providers.base import (
    DataSourceError,
    FundamentalsSource,
    NewsSource,
    PriceSource,
)
from talossihteeri.providers.fixture import FixtureSource
from talossihteeri.providers.live import (
    LiveFundamentalsSource,
    LiveNewsSource,
    LivePriceSource,
)
from tests.helpers import SYNTHETIC

D = dt.date.fromisoformat


class LookAheadTests(unittest.TestCase):
    def setUp(self):
        self.src = FixtureSource(SYNTHETIC)

    def test_implements_all_protocols(self):
        for proto in (PriceSource, NewsSource, FundamentalsSource):
            self.assertIsInstance(self.src, proto)

    def test_news_never_after_end(self):
        for end in (D("2026-01-12"), D("2026-01-13"), D("2026-02-04")):
            items = self.src.get_news("TESTCO", D("2025-01-01"), end)
            self.assertTrue(all(n.published <= end for n in items))
        ids = [n.id for n in self.src.get_news("TESTCO", D("2026-01-10"), D("2026-01-13"))]
        self.assertEqual(ids, ["n1", "n2"])  # n3 (2026-01-14) is excluded

    def test_prices_never_after_end(self):
        prices = self.src.get_prices("TESTCO", D("2026-01-01"), D("2026-01-13"))
        self.assertEqual(prices[-1].date, D("2026-01-13"))
        self.assertEqual(prices, sorted(prices, key=lambda p: p.date))

    def test_financials_use_report_date(self):
        before = self.src.get_financials("TESTCO", D("2026-02-04"))
        self.assertEqual([q.period_end for q in before], [D("2025-09-30")])
        after = self.src.get_financials("TESTCO", D("2026-02-05"))
        self.assertEqual(len(after), 2)

    def test_corporate_events_in_range_sorted(self):
        events = self.src.get_corporate_events("TESTCO", D("2026-01-01"), D("2026-02-05"))
        self.assertTrue(all(e.date <= D("2026-02-05") for e in events))
        self.assertEqual([e.date for e in events], sorted(e.date for e in events))
        self.assertEqual(
            self.src.get_corporate_events("TESTCO", D("2026-01-01"), D("2026-01-12")), []
        )

    def test_missing_file_is_empty(self):
        self.assertEqual(self.src.get_news("TESTIDX", D("2025-01-01"), D("2027-01-01")), [])
        self.assertEqual(self.src.get_prices("NOPE", D("2025-01-01"), D("2027-01-01")), [])


class MalformedDataTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for sub in ("prices", "news", "financials", "events"):
            (self.root / sub).mkdir()

    def test_bad_json_raises(self):
        (self.root / "news" / "BAD.json").write_text("{not json")
        with self.assertRaises(DataSourceError):
            FixtureSource(self.root).get_news("BAD", D("2026-01-01"), D("2026-01-02"))

    def test_invalid_entry_raises(self):
        (self.root / "news" / "BAD.json").write_text(json.dumps([{"id": "x"}]))
        with self.assertRaises(DataSourceError):
            FixtureSource(self.root).get_news("BAD", D("2026-01-01"), D("2026-01-02"))

    def test_bad_price_rows_raise(self):
        (self.root / "prices" / "BAD.csv").write_text("date,close\n2026-01-01,abc\n")
        with self.assertRaises(DataSourceError):
            FixtureSource(self.root).get_prices("BAD", D("2026-01-01"), D("2026-01-02"))
        (self.root / "prices" / "HDR.csv").write_text("day,price\n2026-01-01,1\n")
        with self.assertRaises(DataSourceError):
            FixtureSource(self.root).get_prices("HDR", D("2026-01-01"), D("2026-01-02"))

    def test_path_like_ticker_rejected(self):
        with self.assertRaises(DataSourceError):
            FixtureSource(self.root).get_news("../x", D("2026-01-01"), D("2026-01-02"))

    def test_missing_directory(self):
        with self.assertRaises(DataSourceError):
            FixtureSource(self.root / "nope")


class LiveStubTests(unittest.TestCase):
    def test_live_stubs_point_to_d1(self):
        for call in (
            lambda: LivePriceSource().get_prices("X", D("2026-01-01"), D("2026-01-02")),
            lambda: LiveNewsSource().get_news("X", D("2026-01-01"), D("2026-01-02")),
            lambda: LiveFundamentalsSource().get_financials("X", D("2026-01-01")),
            lambda: LiveFundamentalsSource().get_corporate_events("X", D("2026-01-01"), D("2026-01-02")),
        ):
            with self.assertRaises(NotImplementedError) as ctx:
                call()
            self.assertIn("D1", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
