"""Registry: the ParallelAgent and writer/critic instructions pick up every
registered research agent (SPEC 9.0, 11)."""

import unittest

from google.adk.agents import LlmAgent

from talossihteeri.config import Settings
from talossihteeri.evidence import default_store
from talossihteeri.instructions import (
    NOVELTY_TEST,
    RunState,
    make_critic_instruction,
    make_writer_instruction,
)
from talossihteeri.pipeline import build_pipeline
from talossihteeri.registry import Registry, ResearchAgentSpec, default_registry
from tests.fake_model import ScriptedLlm
from tests.helpers import TESTCO_DOWN, StateContext, synthetic_sources


def dummy_factory(sources, settings, evidence_store):
    return LlmAgent(
        name="dummy_agent",
        model=settings.model_for("dummy"),
        instruction="dummy",
        output_key="dummy_findings",
    )


DUMMY = ResearchAgentSpec(
    name="dummy", factory=dummy_factory, description="Dummy domain for tests."
)


def registry_with_dummy() -> Registry:
    registry = default_registry()
    registry.register(DUMMY)
    return registry


class RegistryTests(unittest.TestCase):
    def test_default_entries(self):
        registry = default_registry()
        self.assertEqual(registry.names, ["news", "fundamentals"])
        self.assertEqual([s.output_key for s in registry], ["news_findings", "fundamentals_findings"])

    def test_duplicate_and_invalid_names(self):
        registry = default_registry()
        with self.assertRaises(ValueError):
            registry.register(DUMMY)
            registry.register(DUMMY)
        with self.assertRaises(ValueError):
            ResearchAgentSpec(name="Bad Name", factory=dummy_factory, description="x")

    def test_parallel_agent_includes_dummy(self):
        settings = Settings(
            model_overrides={r: ScriptedLlm() for r in ("news", "fundamentals", "writer", "critic", "dummy")}
        )
        run = RunState(event=TESTCO_DOWN, store=default_store(), registry=registry_with_dummy())
        root = build_pipeline(synthetic_sources(), settings, run.registry, run)
        research = root.sub_agents[0]
        self.assertEqual(
            [a.name for a in research.sub_agents],
            ["news_agent", "fundamentals_agent", "dummy_agent"],
        )
        loop = root.sub_agents[1]
        self.assertEqual([a.name for a in loop.sub_agents], ["writer_agent", "critic_agent"])
        self.assertEqual(loop.max_iterations, 3)
        for agent in (*research.sub_agents[:2], *loop.sub_agents):
            self.assertTrue(agent.disallow_transfer_to_parent)
            self.assertTrue(agent.disallow_transfer_to_peers)

    def test_output_key_mismatch_is_rejected(self):
        bad = ResearchAgentSpec(name="dummy", factory=dummy_factory, description="x",
                                output_key="other_key")
        registry = default_registry()
        registry.register(bad)
        settings = Settings(
            model_overrides={r: ScriptedLlm() for r in ("news", "fundamentals", "writer", "critic", "dummy")}
        )
        run = RunState(event=TESTCO_DOWN, store=default_store(), registry=registry)
        with self.assertRaises(ValueError):
            build_pipeline(synthetic_sources(), settings, registry, run)

    def test_writer_and_critic_instructions_include_dummy(self):
        run = RunState(event=TESTCO_DOWN, store=default_store(), registry=registry_with_dummy())
        ctx = StateContext({"dummy_findings": '{"findings": [], "nothing_found": true}'})
        writer_text = make_writer_instruction(run)(ctx)
        self.assertIn("[dummy_findings] covers: Dummy domain for tests.", writer_text)
        self.assertIn("[news_findings]", writer_text)
        self.assertIn("(no findings were produced)", writer_text)
        critic_text = make_critic_instruction(run)(ctx)
        self.assertIn("There is no report; approve must be false.", critic_text)
        self.assertIn("[dummy_findings] covers: Dummy domain for tests.", critic_text)
        self.assertIn("[fundamentals_findings]", critic_text)


    def test_writer_and_critic_instructions_include_novelty_rule(self):
        run = RunState(event=TESTCO_DOWN, store=default_store(), registry=registry_with_dummy())
        ctx = StateContext({})
        writer_text = make_writer_instruction(run)(ctx)
        critic_text = make_critic_instruction(run)(ctx)
        self.assertIn("- Novelty: before you set confidence", writer_text)
        self.assertIn("dates the same event", writer_text)
        self.assertIn('never "high"', writer_text)
        self.assertIn("- Novelty (part of evidence_supports_claim, not a separate field)", critic_text)
        self.assertIn("as previously communicated", critic_text)
        self.assertIn("dates the same event", critic_text)
        # Both roles apply the same test text.
        self.assertIn(NOVELTY_TEST, writer_text)
        self.assertIn(NOVELTY_TEST, critic_text)
        self.assertIn('at most "partly"', critic_text)

if __name__ == "__main__":
    unittest.main()
