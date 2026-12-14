"""Tool behaviour: clamping, errors as data, budget, evidence registration."""

import unittest

from talossihteeri.config import MAX_RESEARCH_TOOL_CALLS
from talossihteeri.evidence import default_store
from talossihteeri.tools import make_fundamentals_tools, make_news_tools
from tests.helpers import TESTCO_DOWN, StateContext, quiet_logs, synthetic_sources


class ToolTests(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self.store = default_store()
        self.sources = synthetic_sources()
        self.ctx = StateContext({"event": TESTCO_DOWN.model_dump(mode="json")})
        (self.search_news,) = make_news_tools(self.sources, self.store)
        self.get_financials, self.get_events = make_fundamentals_tools(self.sources, self.store)

    def test_search_news_clamps_to_window(self):
        result = self.search_news("TESTCO", "2025-01-01", "2026-12-31", tool_context=self.ctx)
        self.assertEqual(result["status"], "ok")
        self.assertEqual((result["searched_from"], result["searched_to"]), ("2026-01-06", "2026-01-13"))
        self.assertTrue(result["dates_were_clamped_to_evidence_window"])
        ids = [i["evidence_id"] for i in result["items"]]
        self.assertEqual(ids, ["news:TESTCO:n1", "news:TESTCO:n2"])  # n3 is after window_end
        self.assertIn("news:TESTCO:n1", self.store)

    def test_range_outside_window_falls_back_to_window(self):
        result = self.search_news("TESTCO", "2027-01-01", "2027-02-01", tool_context=self.ctx)
        self.assertEqual(result["searched_to"], "2026-01-13")

    def test_errors_are_data(self):
        self.assertEqual(
            self.search_news("OTHER", "2026-01-06", "2026-01-13", tool_context=self.ctx)["status"], "error"
        )
        bad = self.search_news("TESTCO", "13.1.2026", "2026-01-13", tool_context=self.ctx)
        self.assertEqual(bad["status"], "error")
        self.assertIn("YYYY-MM-DD", bad["message"])
        no_event = self.get_financials("TESTCO", "2026-01-13", tool_context=StateContext({}))
        self.assertEqual(no_event["status"], "error")

    def test_budget(self):
        for _ in range(MAX_RESEARCH_TOOL_CALLS):
            self.assertEqual(self.search_news("TESTCO", "2026-01-06", "2026-01-13", tool_context=self.ctx)["status"], "ok")
        over = self.search_news("TESTCO", "2026-01-06", "2026-01-13", tool_context=self.ctx)
        self.assertEqual(over["status"], "error")
        self.assertIn("limit", over["message"])

    def test_financials_only_inside_window(self):
        result = self.get_financials("TESTCO", "2026-12-31", tool_context=self.ctx)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["count"], 0)  # Q3 was reported 2025-10-23, Q4 after the window
        self.assertEqual(result["reported_to"], "2026-01-13")

    def test_corporate_events(self):
        result = self.get_events("testco", "2026-01-01", "2026-01-31", tool_context=self.ctx)
        self.assertEqual([i["evidence_id"] for i in result["items"]], ["evt:TESTCO:e1"])
        self.assertEqual(result["items"][0]["type"], "profit_warning")


if __name__ == "__main__":
    unittest.main()
