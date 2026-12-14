"""Research agent registry (SPEC 9.0).

The `research` ParallelAgent and the writer's and critic's instructions are
built by iterating over the registry. Adding a research agent means: a data
source protocol if needed, an evidence kind if needed, tools, a factory and one
registry entry. Nothing else changes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Iterator

if TYPE_CHECKING:
    from google.adk.agents import LlmAgent

    from talossihteeri.config import Settings
    from talossihteeri.evidence import EvidenceStore
    from talossihteeri.providers.base import Sources

AgentFactory = Callable[["Sources", "Settings", "EvidenceStore"], "LlmAgent"]

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class ResearchAgentSpec:
    # Unique; also the key in AnalysisResult.findings and the model role
    # (environment variable MODEL_<NAME>).
    name: str
    factory: AgentFactory
    description: str
    output_key: str = field(default="")

    def __post_init__(self) -> None:
        if not _NAME_RE.match(self.name):
            raise ValueError(f"invalid research agent name {self.name!r}")
        if not self.output_key:
            object.__setattr__(self, "output_key", f"{self.name}_findings")


class Registry:
    def __init__(self, specs: list[ResearchAgentSpec] | None = None) -> None:
        self._specs: dict[str, ResearchAgentSpec] = {}
        for spec in specs or []:
            self.register(spec)

    def register(self, spec: ResearchAgentSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"research agent {spec.name!r} already registered")
        if spec.output_key in {s.output_key for s in self._specs.values()}:
            raise ValueError(f"output_key {spec.output_key!r} already in use")
        self._specs[spec.name] = spec

    def __iter__(self) -> Iterator[ResearchAgentSpec]:
        return iter(self._specs.values())

    def __len__(self) -> int:
        return len(self._specs)

    @property
    def names(self) -> list[str]:
        return list(self._specs)


def default_registry() -> Registry:
    # Imported here to avoid a circular import (agents imports instructions,
    # which needs the registry type only for annotations).
    from talossihteeri.agents import build_fundamentals_agent, build_news_agent

    return Registry(
        [
            ResearchAgentSpec(
                name="news",
                factory=build_news_agent,
                description=(
                    "News and company releases about the stock published in "
                    "the evidence window."
                ),
            ),
            ResearchAgentSpec(
                name="fundamentals",
                factory=build_fundamentals_agent,
                description=(
                    "Quarterly figures reported in the evidence window and "
                    "corporate events (earnings, guidance changes, profit "
                    "warnings, insider transactions, dividends)."
                ),
            ),
        ]
    )
