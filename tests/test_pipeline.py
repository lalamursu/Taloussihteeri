"""Full pipeline with a scripted fake model (SPEC 11, M2/M3 acceptance).

The real ADK agent tree runs: ParallelAgent research stage, tools, LoopAgent
with writer and critic, exit_loop, plugin callbacks and RunConfig limits.
"""

import asyncio
import json
import unittest
from pathlib import Path

import litellm

from talossihteeri import api
from talossihteeri.llm import RetryingLlm
from talossihteeri.render import UNVERIFIED_PREFIX, render_message
from talossihteeri.runlog import load_result
from tests.fake_model import ScriptedLlm, call, system_text, text, text_and_call
from tests.helpers import TESTCO_DOWN, quiet_logs, synthetic_sources, temp_settings

WINDOW = {"start_date": "2026-01-06", "end_date": "2026-01-13"}

H1 = {"claim": "TestCo issued a profit warning on the day of the fall.",
      "evidence_ids": ["news:TESTCO:n1", "evt:TESTCO:e1"], "confidence": "high"}
H2 = {"claim": "Media coverage amplified the fall.",
      "evidence_ids": ["news:TESTCO:n2"], "confidence": "low"}


def report(*hyps):
    return {
        "event_id": "TESTCO-20260113",
        "summary": "TestCo fell after it issued a profit warning.",
        "hypotheses": list(hyps),
        "market_context": "The index fell only 0.3 %, so the move was company specific.",
        "no_company_specific_cause_found": False,
    }


def review(verdicts, approve, missing=None):
    return {
        "reviews": [
            {"hypothesis_index": i, "evidence_supports_claim": "yes" if v == "accept" else "partly",
             "verdict": v, "reason": "Supported." if v == "accept" else "Coverage is not a cause."}
            for i, v in enumerate(verdicts)
        ],
        "advice_or_prediction_found": False,
        "missing_angle": missing,
        "approve": approve,
    }


def research_models():
    news = ScriptedLlm(steps=[
        call("search_news", ticker="TESTCO", **WINDOW),
        text({"findings": [
            {"evidence_id": "news:TESTCO:n1", "relevance": "high", "note": "Profit warning."},
            {"evidence_id": "news:TESTCO:n2", "relevance": "medium", "note": "Media report."},
        ], "nothing_found": False}),
    ])
    fundamentals = ScriptedLlm(steps=[
        call("get_financials", ticker="TESTCO", as_of="2026-01-13"),
        call("get_corporate_events", ticker="TESTCO", **WINDOW),
        text("```json\n" + json.dumps({"findings": [
            {"evidence_id": "evt:TESTCO:e1", "relevance": "high", "note": "Profit warning event."}
        ], "nothing_found": False}) + "\n```"),
    ])
    return news, fundamentals


class PipelineTests(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self.sources = synthetic_sources()

    def run_pipeline(self, writer_steps, critic_steps, **settings_kw):
        news, fundamentals = research_models()
        self.writer = ScriptedLlm(steps=writer_steps)
        self.critic = ScriptedLlm(steps=critic_steps)
        overrides = {"news": news, "fundamentals": fundamentals,
                     "writer": self.writer, "critic": self.critic}
        overrides.update(settings_kw.pop("overrides", {}))
        settings = temp_settings(self, model_overrides=overrides, **settings_kw)
        return asyncio.run(api.analyze_event(TESTCO_DOWN, sources=self.sources, settings=settings))

    def test_approve_on_first_round(self):
        result = self.run_pipeline(
            [text(report(H1, H2))],
            [text_and_call(review(["accept", "accept"], True), "exit_loop")],
        )
        self.assertIsNone(result.error)
        self.assertTrue(result.approved)
        self.assertEqual((result.iterations, result.approval_iteration), (1, 1))
        self.assertEqual(result.llm_calls, 7)
        self.assertTrue(result.critic_outputs[0].exit_loop_called)
        self.assertEqual(len(result.hypotheses), 2)
        self.assertEqual(set(result.findings), {"news", "fundamentals"})
        self.assertEqual(len(result.findings["fundamentals"].findings), 1)
        self.assertEqual(
            [e.evidence_id for e in result.cited_evidence],
            ["news:TESTCO:n1", "evt:TESTCO:e1", "news:TESTCO:n2"],
        )
        message = render_message(result)
        self.assertFalse(message.startswith("UNVERIFIED"))
        self.assertIn("TestCo Oyj issues profit warning for fiscal year 2025", message)

        run_dir = Path(result.run_dir)
        self.assertEqual(load_result(run_dir), result)
        log = (run_dir / "run_log.jsonl").read_text()
        records = [json.loads(line) for line in log.splitlines()]
        authors = {r["author"] for r in records}
        self.assertTrue({"news_agent", "fundamentals_agent", "writer_agent", "critic_agent", "validator"} <= authors)
        self.assertTrue(any(r.get("type", "").endswith("escalate") for r in records))
        # Look-ahead: the item published after window_end never appears.
        self.assertNotIn("news:TESTCO:n3", log)

    def test_critic_sees_validator_facts_and_raw_evidence_only(self):
        self.run_pipeline(
            [text(report(H1))],
            [text_and_call(review(["accept"], True), "exit_loop")],
        )
        instruction = system_text(self.critic.requests[0])
        self.assertIn("VALIDATOR FACTS", instruction)
        self.assertIn("hypothesis 0: cites at least one ID: yes", instruction)
        self.assertIn('"evidence_id": "news:TESTCO:n1"', instruction)
        self.assertNotIn("You are writer_agent", instruction)
        # The critic is offered exit_loop and nothing else (no transfers).
        tools = [d.name for t in self.critic.requests[0].config.tools for d in t.function_declarations]
        self.assertEqual(tools, ["exit_loop"])

    def test_reject_then_revise(self):
        result = self.run_pipeline(
            [text(report(H1, H2)), text(report(H1))],
            [
                text(review(["accept", "reject"], False, missing="None needed")),
                text_and_call(review(["accept"], True), "exit_loop"),
            ],
        )
        self.assertTrue(result.approved)
        self.assertEqual((result.iterations, result.approval_iteration), (2, 2))
        self.assertEqual([h.claim for h in result.hypotheses], [H1["claim"]])
        self.assertFalse(result.critic_outputs[0].exit_loop_called)
        second = system_text(self.writer.requests[1])
        self.assertIn("REVISION ROUND", second)
        self.assertIn("Coverage is not a cause.", second)

    def test_max_iterations_reached(self):
        result = self.run_pipeline(
            [text(report(H1, H2))] * 3,
            [text(review(["accept", "reject"], False))] * 3,
        )
        self.assertFalse(result.approved)
        self.assertEqual(result.iterations, 3)
        self.assertEqual(len(result.critic_outputs), 3)
        self.assertIsNone(result.error)
        self.assertEqual([h.claim for h in result.hypotheses], [H1["claim"]])
        self.assertTrue(render_message(result).startswith(UNVERIFIED_PREFIX))

    def test_invalid_writer_output_then_fixed(self):
        result = self.run_pipeline(
            [text("Sorry, here it is: {broken"), text(report(H1))],
            [text(review([], False)), text_and_call(review(["accept"], True), "exit_loop")],
        )
        self.assertFalse(result.writer_outputs[0].valid)
        self.assertTrue(result.approved)
        self.assertIn("could not be parsed", system_text(self.critic.requests[0]))

    def test_llm_call_cap(self):
        result = self.run_pipeline([], [], max_llm_calls=4)
        self.assertIn("LLM call limit of 4", result.error)
        self.assertFalse(result.approved)
        self.assertIn("did not complete", render_message(result))

    def test_timeout_retried_once_then_fails_cleanly(self):
        def timeout():
            return litellm.Timeout("timed out", model="fake", llm_provider="openai")

        writer = RetryingLlm(inner=ScriptedLlm(steps=[timeout(), timeout()]))
        result = self.run_pipeline([], [], overrides={"writer": writer})
        self.assertIn("model endpoint unavailable", result.error)
        self.assertEqual(len(writer.inner.requests), 2)

    def test_single_timeout_recovers(self):
        timeout = litellm.Timeout("timed out", model="fake", llm_provider="openai")
        writer = RetryingLlm(inner=ScriptedLlm(steps=[timeout, text(report(H1))]))
        result = self.run_pipeline(
            [], [text_and_call(review(["accept"], True), "exit_loop")],
            overrides={"writer": writer},
        )
        self.assertIsNone(result.error)
        self.assertTrue(result.approved)


if __name__ == "__main__":
    unittest.main()
