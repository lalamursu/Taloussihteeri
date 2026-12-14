"""Validator: tolerant parsing, missing IDs, window check, malformed output (SPEC 8.4)."""

import datetime as dt
import json
import unittest

from talossihteeri.evidence import default_store
from talossihteeri.schemas import NewsItem
from talossihteeri.validation import (
    ParseError,
    extract_json_object,
    facts_for_critic,
    parse_critic_output,
    parse_findings,
    validate_writer_output,
)
from tests.helpers import TESTCO_DOWN

D = dt.date.fromisoformat

REPORT = {
    "event_id": "TESTCO-20260113",
    "summary": "TestCo fell after a profit warning.",
    "hypotheses": [
        {"claim": "Profit warning.", "evidence_ids": ["news:TESTCO:n1"], "confidence": "high"}
    ],
    "market_context": "The index barely moved.",
    "no_company_specific_cause_found": False,
}


def store_with(*items):
    store = default_store()
    for id_, day in items:
        store.add(
            "news",
            "TESTCO",
            NewsItem(id=id_, published=D(day), kind="news", title=f"Fictional {id_}",
                     source="Fictional Daily", url="https://example.com/x"),
        )
    return store


class TolerantParsingTests(unittest.TestCase):
    def test_plain_fenced_and_surrounded(self):
        body = json.dumps(REPORT)
        for text in (
            body,
            f"```json\n{body}\n```",
            f"```\n{body}\n```",
            f"Here is the report:\n{body}\nThanks.",
            f"Sure! ```json {body} ``` Done.",
        ):
            self.assertEqual(extract_json_object(text)["event_id"], "TESTCO-20260113")

    def test_malformed(self):
        for text in ("", "   ", "no json here", "{broken: json", "[1, 2]"):
            with self.assertRaises(ParseError):
                extract_json_object(text)

    def test_schema_mismatch_is_reported(self):
        out = validate_writer_output('{"event_id": "x"}', 1, store_with(), TESTCO_DOWN)
        self.assertFalse(out.valid)
        self.assertIn("schema mismatch", out.parse_error)

    def test_too_many_hypotheses(self):
        report = dict(REPORT, hypotheses=REPORT["hypotheses"] * 4)
        out = validate_writer_output(json.dumps(report), 1, store_with(), TESTCO_DOWN)
        self.assertFalse(out.valid)


class CitationChecksTests(unittest.TestCase):
    def test_valid_report(self):
        store = store_with(("n1", "2026-01-13"))
        out = validate_writer_output(json.dumps(REPORT), 1, store, TESTCO_DOWN)
        self.assertTrue(out.valid)
        self.assertTrue(out.checks[0].ok)

    def test_missing_id(self):
        out = validate_writer_output(json.dumps(REPORT), 1, store_with(), TESTCO_DOWN)
        check = out.checks[0]
        self.assertFalse(check.ids_exist)
        self.assertEqual(check.missing_ids, ["news:TESTCO:n1"])
        self.assertFalse(check.ok)

    def test_out_of_window_date(self):
        store = store_with(("n1", "2026-01-02"))
        out = validate_writer_output(json.dumps(REPORT), 1, store, TESTCO_DOWN)
        self.assertTrue(out.checks[0].ids_exist)
        self.assertFalse(out.checks[0].dates_in_window)

    def test_no_citation(self):
        report = dict(REPORT, hypotheses=[{"claim": "c", "evidence_ids": [], "confidence": "low"}])
        out = validate_writer_output(json.dumps(report), 1, store_with(), TESTCO_DOWN)
        self.assertFalse(out.checks[0].has_citation)

    def test_wrong_event_id_is_corrected(self):
        report = dict(REPORT, event_id="OTHER-1")
        out = validate_writer_output(json.dumps(report), 1, store_with(), TESTCO_DOWN)
        self.assertEqual(out.report.event_id, "TESTCO-20260113")

    def test_facts_for_critic(self):
        store = store_with(("n1", "2026-01-02"))
        facts = facts_for_critic(validate_writer_output(json.dumps(REPORT), 1, store, TESTCO_DOWN))
        self.assertIn("all cited dates inside evidence window: no", facts)
        self.assertIn("outside window: news:TESTCO:n1", facts)
        bad = facts_for_critic(validate_writer_output("garbage", 1, store, TESTCO_DOWN))
        self.assertIn("approve must be false", bad)


class OtherParsersTests(unittest.TestCase):
    def test_findings(self):
        findings, err = parse_findings('```json\n{"findings": [], "nothing_found": true}\n```')
        self.assertIsNone(err)
        self.assertTrue(findings.nothing_found)
        findings, err = parse_findings("nothing")
        self.assertIsNone(findings)
        self.assertTrue(err)

    def test_critic_null_strings(self):
        out = parse_critic_output(
            '{"reviews": [], "approve": false, "missing_angle": "null"}', 1, False
        )
        self.assertIsNone(out.review.missing_angle)
        bad = parse_critic_output("I approve!", 1, True)
        self.assertIsNone(bad.review)
        self.assertTrue(bad.exit_loop_called)


if __name__ == "__main__":
    unittest.main()
