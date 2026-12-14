"""Agent factory functions (SPEC 9).

Every call returns a fresh agent, so no instance is ever shared between two
parents in the agent tree.

ADK details verified in the installed google-adk 2.14.1 source:
- `disallow_transfer_to_parent` / `disallow_transfer_to_peers` on LlmAgent
  turn off LLM-controlled transfers (google/adk/agents/llm_agent.py).
- `include_contents="none"` gives the model only the current turn, not the
  session history; all inputs come through the instruction provider. This is
  how the critic is kept from seeing the writer's conversation.
- `output_schema` is not used: agents return JSON text that is parsed
  tolerantly (validation.py), which works the same with and without tools.
- `exit_loop` lives in google/adk/tools/exit_loop_tool.py and is exported as
  `google.adk.tools.exit_loop`; it sets `actions.escalate`, which ends the
  enclosing LoopAgent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from google.adk.agents import LlmAgent
from google.adk.tools import exit_loop

from talossihteeri.instructions import (
    RunState,
    fundamentals_instruction,
    make_critic_instruction,
    make_writer_instruction,
    news_instruction,
    web_news_instruction,
    web_releases_instruction,
)
from talossihteeri.tools import (
    make_fundamentals_tools,
    make_news_tools,
    make_web_news_tools,
    make_web_release_tools,
)

if TYPE_CHECKING:
    from talossihteeri.config import Settings
    from talossihteeri.evidence import EvidenceStore
    from talossihteeri.providers.base import Sources

WRITER_NAME = "writer_agent"
CRITIC_NAME = "critic_agent"


def research_agent_name(registry_name: str) -> str:
    return f"{registry_name}_agent"


def _common_kwargs() -> dict:
    return {
        "disallow_transfer_to_parent": True,
        "disallow_transfer_to_peers": True,
        "include_contents": "none",
    }


def build_news_agent(
    sources: "Sources", settings: "Settings", evidence_store: "EvidenceStore"
) -> LlmAgent:
    # With web search configured (SPEC 7.6) the agent searches the web;
    # otherwise it reads the fixture news source.
    if sources.web is not None:
        instruction = web_news_instruction
        tools = make_web_news_tools(sources.web, evidence_store)
    else:
        instruction = news_instruction
        tools = make_news_tools(sources, evidence_store)
    return LlmAgent(
        name=research_agent_name("news"),
        model=settings.model_for("news"),
        description="Finds news and company releases that could explain the move.",
        instruction=instruction,
        tools=tools,
        output_key="news_findings",
        **_common_kwargs(),
    )


def build_fundamentals_agent(
    sources: "Sources", settings: "Settings", evidence_store: "EvidenceStore"
) -> LlmAgent:
    if sources.web is not None:
        instruction = web_releases_instruction
        tools = make_web_release_tools(sources.web, evidence_store)
    else:
        instruction = fundamentals_instruction
        tools = make_fundamentals_tools(sources, evidence_store)
    return LlmAgent(
        name=research_agent_name("fundamentals"),
        model=settings.model_for("fundamentals"),
        description="Reports relevant quarterly figures and corporate events.",
        instruction=instruction,
        tools=tools,
        output_key="fundamentals_findings",
        **_common_kwargs(),
    )


def build_writer_agent(settings: "Settings", run: RunState) -> LlmAgent:
    return LlmAgent(
        name=WRITER_NAME,
        model=settings.model_for("writer"),
        description="Forms at most 3 cited cause hypotheses and revises them.",
        instruction=make_writer_instruction(run),
        output_key="writer_report",
        **_common_kwargs(),
    )


def build_critic_agent(settings: "Settings", run: RunState) -> LlmAgent:
    return LlmAgent(
        name=CRITIC_NAME,
        model=settings.model_for("critic"),
        description="Checks each hypothesis against the raw evidence.",
        instruction=make_critic_instruction(run),
        tools=[exit_loop],
        output_key="critic_review",
        **_common_kwargs(),
    )
