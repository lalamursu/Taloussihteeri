"""Build and run the ADK pipeline for one Event (SPEC 4.1, 9.5).

    SequentialAgent "pipeline"
     |- ParallelAgent "research"   (built from the registry)   Concurrent
     '- LoopAgent "review_loop"    (max_iterations=3)          Reflection
         |- writer_agent
         '- critic_agent           tools: exit_loop

ADK APIs used, verified in the installed google-adk 2.14.1 source:
- SequentialAgent, ParallelAgent and LoopAgent are marked deprecated in 2.x in
  favour of Workflow, but still work. They are required by the design, so the
  DeprecationWarning is filtered here (see docs/decisions.md).
- RunConfig.max_llm_calls caps model calls per invocation and raises
  LlmCallsLimitExceededError (google/adk/agents/invocation_context.py).
- BasePlugin callbacks (before/after model and agent) are used to count calls
  and to capture each agent's text. Capturing is needed because ADK writes
  output_key only for a final text-only response; a critic reply that contains
  both the review text and the exit_loop call is not saved to output_key.
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass, field
from typing import Any, Optional

from google.adk.agents import LlmAgent
from google.adk.agents.run_config import RunConfig
from google.adk.apps import App
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.runners import InMemoryRunner
from google.genai import types

from talossihteeri.agents import (
    CRITIC_NAME,
    WRITER_NAME,
    build_critic_agent,
    build_writer_agent,
)
from talossihteeri.config import MAX_LOOP_ITERATIONS, Settings
from talossihteeri.instructions import RunState
from talossihteeri.llm import LlmUnavailableError
from talossihteeri.providers.base import Sources
from talossihteeri.registry import Registry
from talossihteeri.runlog import RunLogger
from talossihteeri.validation import parse_critic_output, validate_writer_output

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    from google.adk.agents import LoopAgent, ParallelAgent, SequentialAgent

logger = logging.getLogger(__name__)

APP_NAME = "talossihteeri"
USER_ID = "local"


class RunTracker(BasePlugin):
    """Counts LLM calls and captures agent texts for one run."""

    def __init__(self, run: RunState, run_logger: RunLogger | None = None) -> None:
        super().__init__(name="talossihteeri_run_tracker")
        self.run = run
        self.run_logger = run_logger
        self.last_text: dict[str, str] = {}
        self.exit_loop_called: dict[str, bool] = {}

    async def before_agent_callback(self, *, agent, callback_context) -> Optional[Any]:
        self.last_text.pop(agent.name, None)
        self.exit_loop_called[agent.name] = False
        return None

    async def before_model_callback(
        self, *, callback_context, llm_request
    ) -> Optional[Any]:
        self.run.llm_calls += 1
        return None

    async def after_model_callback(
        self, *, callback_context, llm_response
    ) -> Optional[Any]:
        name = callback_context.agent_name
        content = llm_response.content
        if content and content.parts:
            text = "".join(
                p.text for p in content.parts if p.text and not p.thought
            )
            if text.strip():
                self.last_text[name] = text
            for part in content.parts:
                if part.function_call and part.function_call.name == "exit_loop":
                    self.exit_loop_called[name] = True
        return None

    async def after_agent_callback(self, *, agent, callback_context) -> Optional[Any]:
        name = agent.name
        if name == WRITER_NAME:
            output = validate_writer_output(
                self.last_text.get(name, ""),
                iteration=len(self.run.writer_outputs) + 1,
                store=self.run.store,
                event=self.run.event,
            )
            self.run.writer_outputs.append(output)
            if self.run_logger:
                self.run_logger.write(
                    {
                        "author": "validator",
                        "type": "validation",
                        "iteration": output.iteration,
                        "parse_error": output.parse_error,
                        "checks": [c.model_dump() for c in output.checks],
                    }
                )
        elif name == CRITIC_NAME:
            output = parse_critic_output(
                self.last_text.get(name, ""),
                iteration=len(self.run.writer_outputs),
                exit_loop_called=self.exit_loop_called.get(name, False),
            )
            self.run.critic_outputs.append(output)
        return None


def build_pipeline(
    sources: Sources, settings: Settings, registry: Registry, run: RunState
) -> SequentialAgent:
    research_agents: list[LlmAgent] = []
    for spec in registry:
        agent = spec.factory(sources, settings, run.store)
        if agent.output_key != spec.output_key:
            raise ValueError(
                f"research agent {spec.name!r} writes output_key "
                f"{agent.output_key!r}, registry expects {spec.output_key!r}"
            )
        research_agents.append(agent)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        research = ParallelAgent(name="research", sub_agents=research_agents)
        review_loop = LoopAgent(
            name="review_loop",
            sub_agents=[build_writer_agent(settings, run), build_critic_agent(settings, run)],
            max_iterations=MAX_LOOP_ITERATIONS,
        )
        return SequentialAgent(name="pipeline", sub_agents=[research, review_loop])


@dataclass
class PipelineOutcome:
    state: dict[str, Any] = field(default_factory=dict)
    captured_text: dict[str, str] = field(default_factory=dict)
    error: str | None = None


def _initial_state(run: RunState, sources: Sources) -> dict[str, Any]:
    state: dict[str, Any] = {"event": run.event.model_dump(mode="json")}
    if sources.web is not None:
        company = sources.web.company(run.event.ticker)
        state["company"] = {"name": company.name, "domains": list(company.domains)}
    return state


async def run_pipeline(
    run: RunState,
    sources: Sources,
    settings: Settings,
    run_logger: RunLogger,
) -> PipelineOutcome:
    """Run the agent tree once. Errors are returned, not raised."""
    from google.adk.agents.invocation_context import LlmCallsLimitExceededError

    root = build_pipeline(sources, settings, run.registry, run)
    tracker = RunTracker(run, run_logger)
    # Plugins are passed through App; the Runner `plugins` argument is
    # deprecated in google-adk 2.x.
    runner = InMemoryRunner(app=App(name=APP_NAME, root_agent=root, plugins=[tracker]))
    outcome = PipelineOutcome()
    session = await runner.session_service.create_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        state=_initial_state(run, sources),
    )
    message = types.Content(
        role="user",
        parts=[types.Part(text=f"Analyse event {run.event.event_id}.")],
    )
    try:
        async for adk_event in runner.run_async(
            user_id=USER_ID,
            session_id=session.id,
            new_message=message,
            run_config=RunConfig(max_llm_calls=settings.max_llm_calls),
        ):
            run_logger.log_adk_event(adk_event)
    except LlmCallsLimitExceededError:
        outcome.error = f"LLM call limit of {settings.max_llm_calls} per run exceeded"
    except LlmUnavailableError as exc:
        outcome.error = f"model endpoint unavailable: {exc}"
    except Exception as exc:  # noqa: BLE001 - reported cleanly, details logged
        outcome.error = f"pipeline failed: {type(exc).__name__}: {exc}"
        logger.debug("pipeline exception", exc_info=True)
    if outcome.error:
        run_logger.write({"author": "pipeline", "type": "error", "error": outcome.error})
        logger.error("%s: %s", run.event.event_id, outcome.error)

    final = await runner.session_service.get_session(
        app_name=APP_NAME, user_id=USER_ID, session_id=session.id
    )
    outcome.state = dict(final.state) if final else {}
    outcome.captured_text = dict(tracker.last_text)
    try:
        await runner.close()
    except Exception:  # noqa: BLE001 - closing must not mask the result
        logger.debug("runner close failed", exc_info=True)
    return outcome


# --- live smoke check (SPEC 11) ------------------------------------------------


def get_smoke_number() -> dict:
    """Return the smoke test number.

    Returns:
        A dict with the number.
    """
    return {"status": "ok", "number": 42}


async def _run_single_agent(agent: LlmAgent, prompt: str, timeout_s: float) -> list:
    import asyncio

    runner = InMemoryRunner(agent=agent, app_name="talossihteeri_smoke")
    session = await runner.session_service.create_session(
        app_name="talossihteeri_smoke", user_id=USER_ID
    )
    events = []

    async def consume() -> None:
        async for event in runner.run_async(
            user_id=USER_ID,
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text=prompt)]),
            run_config=RunConfig(max_llm_calls=4),
        ):
            events.append(event)

    try:
        await asyncio.wait_for(consume(), timeout=timeout_s)
    finally:
        try:
            await runner.close()
        except Exception:  # noqa: BLE001
            logger.debug("runner close failed", exc_info=True)
    return events


async def smoke_model(model: Any, timeout_s: float) -> dict[str, Any]:
    """One text completion and one tool call with the given model."""
    result: dict[str, Any] = {"text_ok": False, "tool_ok": False, "detail": ""}
    try:
        text_agent = LlmAgent(
            name="smoke_text",
            model=model,
            instruction="Reply with the single word OK.",
            include_contents="none",
        )
        events = await _run_single_agent(text_agent, "Say OK.", timeout_s)
        texts = [
            p.text
            for e in events
            if e.content and e.content.parts
            for p in e.content.parts
            if p.text
        ]
        result["text_ok"] = bool("".join(texts).strip())

        tool_agent = LlmAgent(
            name="smoke_tool",
            model=model,
            instruction=(
                "Call the get_smoke_number tool once, then reply with the "
                "number it returned."
            ),
            tools=[get_smoke_number],
        )
        events = await _run_single_agent(tool_agent, "What is the number?", timeout_s)
        result["tool_ok"] = any(
            c.name == "get_smoke_number" for e in events for c in e.get_function_calls()
        )
    except Exception as exc:  # noqa: BLE001 - reported as data
        result["detail"] = f"{type(exc).__name__}: {exc}"
    return result
