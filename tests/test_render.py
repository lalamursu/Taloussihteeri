"""Dropping rules, UNVERIFIED prefix, advice removal and splitting (SPEC 8.5)."""

import json
import unittest

from talossihteeri.api import build_result
from talossihteeri.evidence import default_store
from talossihteeri.instructions import RunState
from talossihteeri.pipeline import PipelineOutcome
from talossihteeri.registry import default_registry
from talossihteeri.render import (
    DISCLAIMER,
    UNVERIFIED_PREFIX,
    find_advice,
    remove_advice,
    render_message,
    split_message,
)
from talossihteeri.validation import parse_critic_output, validate_writer_output
from tests.helpers import TESTCO_DOWN, quiet_logs, synthetic_sources


def run_with_evidence():
    store = default_store()
    sources = synthetic_sources()
    for item in sources.news.get_news("TESTCO", TESTCO_DOWN.window_start, TESTCO_DOWN.window_end):
        store.add("news", "TESTCO", item)
    return RunState(event=TESTCO_DOWN, store=store, registry=default_registry())


def report(hypotheses, summary="TestCo fell after a profit warning."):
    return json.dumps(
        {
            "event_id": TESTCO_DOWN.event_id,
            "summary": summary,
            "hypotheses": hypotheses,
            "market_context": "The index fell 0.3 %, much less than the stock.",
            "no_company_specific_cause_found": not hypotheses,
        }
    )


def critic(verdicts, approve):
    return json.dumps(
        {
            "reviews": [
                {"hypothesis_index": i, "evidence_supports_claim": "yes" if v == "accept" else "no",
                 "verdict": v, "reason": f"reason {i}"}
                for i, v in enumerate(verdicts)
            ],
            "advice_or_prediction_found": False,
            "missing_angle": None,
            "approve": approve,
        }
    )


H_GOOD = {"claim": "A profit warning was issued.", "evidence_ids": ["news:TESTCO:n1"], "confidence": "high"}
H_OTHER = {"claim": "Media reported the fall.", "evidence_ids": ["news:TESTCO:n2"], "confidence": "low"}
H_BAD_ID = {"claim": "Invented cause.", "evidence_ids": ["news:TESTCO:zzz"], "confidence": "low"}


def result_for(writer_text, critic_text, error=None):
    run = run_with_evidence()
    run.writer_outputs.append(validate_writer_output(writer_text, 1, run.store, run.event))
    if critic_text is not None:
        run.critic_outputs.append(parse_critic_output(critic_text, 1, True))
    return build_result(run, PipelineOutcome(error=error), run.registry, run.store)


class DroppingTests(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)

    def test_rejected_and_invalid_are_dropped(self):
        result = result_for(
            report([H_GOOD, H_OTHER, H_BAD_ID]),
            critic(["accept", "reject", "accept"], approve=False),
        )
        self.assertEqual([h.claim for h in result.hypotheses], [H_GOOD["claim"]])
        reasons = [d["reason"] for d in result.dropped_hypotheses]
        self.assertIn("rejected by critic: reason 1", reasons)
        self.assertIn("failed validation", reasons)
        self.assertEqual([e.evidence_id for e in result.cited_evidence], ["news:TESTCO:n1"])

    def test_unverified_prefix_when_not_approved(self):
        message = render_message(result_for(report([H_GOOD]), critic(["accept"], approve=False)))
        self.assertTrue(message.startswith(UNVERIFIED_PREFIX))
        message = render_message(result_for(report([H_GOOD]), None))
        self.assertTrue(message.startswith(UNVERIFIED_PREFIX))

    def test_approved_message(self):
        result = result_for(report([H_GOOD]), critic(["accept"], approve=True))
        self.assertTrue(result.approved)
        self.assertEqual(result.approval_iteration, 1)
        message = render_message(result)
        self.assertFalse(message.startswith("UNVERIFIED"))
        self.assertIn("https://example.com/testco/releases/profit-warning-2025", message)
        self.assertIn("(2026-01-13)", message)
        self.assertTrue(message.endswith(DISCLAIMER))

    def test_error_is_never_approved(self):
        result = result_for(report([H_GOOD]), critic(["accept"], approve=True), error="boom")
        self.assertFalse(result.approved)
        self.assertIn("did not complete: boom", render_message(result))

    def test_no_report(self):
        result = result_for("not json", None)
        self.assertIsNone(result.final_report)
        self.assertIn("No analysis report was produced.", render_message(result))

    def test_no_company_cause(self):
        result = result_for(report([]), critic([], approve=True))
        self.assertIn("No company-specific cause", render_message(result))


class AdviceTests(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)

    def test_patterns(self):
        for text in ("You should buy now.", "SELL the shares.", "Hold the stock.",
                     "The target price is 12.", "Osta osakkeita.", "Tavoitehinta on 5.",
                     "The stock will rise."):
            self.assertTrue(find_advice(text), text)
        for text in ("The threshold was crossed.", "Shareholders received a dividend.",
                     "A board member sold shares.", "The holding company reported."):
            self.assertEqual(find_advice(text), [], text)

    def test_attributed_analyst_actions_are_not_advice(self):
        for text in (
            "TestCo rose after analysts upgraded the stock to Buy.",
            "OP analysts included TestCo in their list of recommended stocks.",
            "A broker raised its target price for TestCo.",
            "Analyytikko nosti TestCon suosituksen ostoon.",
            "Inderes nosti tavoitehintaa.",
        ):
            self.assertEqual(find_advice(text), [], text)
            self.assertEqual(remove_advice(text)[1], [], text)

    def test_direct_advice_is_removed_even_when_attributed(self):
        for text in (
            "Analysts say investors should buy the stock.",
            "Analysts upgraded the stock, so you should buy now.",
            "We recommend selling.",
            "Osta osakkeita.",
            "Analyytikon mukaan osaketta kannattaa ostaa.",
            "Analysts think the stock will rise.",
        ):
            self.assertTrue(find_advice(text), text)
            self.assertEqual(remove_advice(text)[1], [text], text)

    def test_sentence_removal(self):
        clean, removed = remove_advice("TestCo fell. Investors should buy the dip. Index flat.")
        self.assertEqual(clean, "TestCo fell. Index flat.")
        self.assertEqual(removed, ["Investors should buy the dip."])

    def test_removal_in_result(self):
        result = result_for(
            report([H_GOOD], summary="TestCo fell. We recommend selling."),
            critic(["accept"], approve=True),
        )
        self.assertEqual(result.advice_matches, ["We recommend selling."])
        self.assertNotIn("recommend", render_message(result))


class SplitTests(unittest.TestCase):
    def test_short_message_single_part(self):
        self.assertEqual(split_message("hello"), ["hello"])
        self.assertEqual(split_message(""), [""])

    def test_split_at_4096(self):
        lines = [f"line {i} " + "x" * 90 for i in range(200)]
        text = "\n".join(lines)
        parts = split_message(text)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p) <= 4096 for p in parts))
        self.assertEqual("\n".join(parts), text)

    def test_overlong_line_hard_split(self):
        text = "a" * 10000
        parts = split_message(text)
        self.assertEqual([len(p) for p in parts], [4096, 4096, 1808])
        self.assertEqual("".join(parts), text)


if __name__ == "__main__":
    unittest.main()
