"""Scripted fake models for offline tests (SPEC 11).

Both classes subclass google.adk.models.base_llm.BaseLlm (verified in
google-adk 2.14.1: abstract async generator
`generate_content_async(llm_request, stream)` yielding LlmResponse), so the
real ADK agent tree, tools, loop and exit_loop run end to end.

- ScriptedLlm returns predetermined steps in order.
- RuleFake derives tool calls and JSON from the request itself, so one
  instance works for any synthetic event (used by the eval test).
"""

from __future__ import annotations

import json
import re
from typing import Any, AsyncGenerator, Callable

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import Field

# --- step helpers --------------------------------------------------------------


def text(value: str | dict) -> dict:
    return {"text": value if isinstance(value, str) else json.dumps(value)}


def call(name: str, **args: Any) -> dict:
    return {"calls": [(name, args)]}


def text_and_call(value: str | dict, name: str, **args: Any) -> dict:
    return {**text(value), "calls": [(name, args)]}


def to_response(step: dict) -> LlmResponse:
    parts = []
    if "text" in step:
        parts.append(types.Part(text=step["text"]))
    for name, args in step.get("calls", []):
        parts.append(types.Part(function_call=types.FunctionCall(name=name, args=args)))
    return LlmResponse(
        content=types.Content(role="model", parts=parts),
        # ADK warns when usage metadata is missing; real models send it.
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=0, candidates_token_count=0, total_token_count=0
        ),
    )


# --- request inspection ------------------------------------------------------


def system_text(request: LlmRequest) -> str:
    si = request.config.system_instruction if request.config else None
    if si is None:
        return ""
    if isinstance(si, str):
        return si
    if isinstance(si, types.Content):
        return "".join(p.text or "" for p in si.parts or [])
    return str(si)


def function_responses(request: LlmRequest) -> list[types.FunctionResponse]:
    return [
        p.function_response
        for c in request.contents
        for p in c.parts or []
        if p.function_response
    ]


def declared_tools(request: LlmRequest) -> list[str]:
    names = []
    for tool in (request.config.tools or []) if request.config else []:
        for decl in getattr(tool, "function_declarations", None) or []:
            names.append(decl.name)
    return names


# --- fakes ---------------------------------------------------------------------


class ScriptedLlm(BaseLlm):
    """Returns `steps` in order. A step may also be an Exception to raise,
    or a callable taking the request and returning a step."""

    model: str = "scripted-fake"
    steps: list[Any] = Field(default_factory=list)
    requests: list[LlmRequest] = Field(default_factory=list)

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        self.requests.append(llm_request)
        if not self.steps:
            raise AssertionError(f"{self.model}: script exhausted")
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            step = step(llm_request)
        yield to_response(step)


_TOOL_ARGS_RE = re.compile(r'Call (\w+) with ((?:\w+="[^"]*"(?:, )?)+)')
_ARG_RE = re.compile(r'(\w+)="([^"]*)"')
_WEB_TOOL_RE = re.compile(r'(search_web_news|search_releases), start_date="([^"]+)", end_date="([^"]+)"')
_EVIDENCE_ID_RE = re.compile(r'"evidence_id": "([^"]+)"')
_EVENT_ID_RE = re.compile(r'"event_id" must be "([^"]+)"')


class RuleFake(BaseLlm):
    """Behaves like a cooperative model for any event.

    role: "research", "writer" or "critic".
    """

    model: str = "rule-fake"
    role: str = "research"
    calls: int = 0
    advice: bool = False  # writer adds an advice sentence to its summary

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        self.calls += 1
        handler: Callable[[LlmRequest], dict] = getattr(self, f"_{self.role}")
        yield to_response(handler(llm_request))

    def _research(self, request: LlmRequest) -> dict:
        instruction = system_text(request)
        planned = [
            (name, dict(_ARG_RE.findall(args)))
            for name, args in _TOOL_ARGS_RE.findall(instruction)
        ]
        # Web mode instructions (SPEC 7.6): one search with a fixed query.
        planned += [
            (name, {"query": "company news", "start_date": start, "end_date": end})
            for name, start, end in _WEB_TOOL_RE.findall(instruction)
        ]
        done = function_responses(request)
        if len(done) < len(planned):
            name, args = planned[len(done)]
            return call(name, **args)
        ids = []
        for response in done:
            for item in (response.response or {}).get("items", []):
                ids.append(item["evidence_id"])
        findings = [
            {"evidence_id": i, "relevance": "high", "note": "Item in window."}
            for i in ids
        ]
        return text({"findings": findings, "nothing_found": not findings})

    def _writer(self, request: LlmRequest) -> dict:
        instruction = system_text(request)
        event_id = _EVENT_ID_RE.search(instruction).group(1)
        ids = list(dict.fromkeys(_EVIDENCE_ID_RE.findall(instruction)))
        summary = "The move followed company news."
        if self.advice:
            summary += " Investors should buy the dip."
        report = {
            "event_id": event_id,
            "summary": summary,
            "hypotheses": [
                {"claim": "Company news on the day.", "evidence_ids": ids[:1],
                 "confidence": "high"}
            ] if ids else [],
            "market_context": "See index numbers.",
            "no_company_specific_cause_found": not ids,
        }
        return text(report)

    def _critic(self, request: LlmRequest) -> dict:
        review = {
            "reviews": [
                {"hypothesis_index": 0, "evidence_supports_claim": "yes",
                 "verdict": "accept", "reason": "Supported."}
            ],
            "advice_or_prediction_found": False,
            "missing_angle": None,
            "approve": True,
        }
        return text_and_call(review, "exit_loop")


def rule_fakes(advice: bool = False) -> dict[str, BaseLlm]:
    return {
        "news": RuleFake(role="research"),
        "fundamentals": RuleFake(role="research"),
        "writer": RuleFake(role="writer", advice=advice),
        "critic": RuleFake(role="critic"),
    }
