"""Deterministic checks on agent output (SPEC 8.4).

Runs on every writer output before the critic sees it. The results are given
to the critic as facts (yes/no per hypothesis).
"""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from talossihteeri.evidence import EvidenceStore
from talossihteeri.schemas import (
    CriticOutput,
    CriticReview,
    Event,
    Findings,
    HypothesisCheck,
    WriterOutput,
    WriterReport,
)

T = TypeVar("T", bound=BaseModel)

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)


class ParseError(ValueError):
    pass


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from model text, tolerating fences and extra text.

    Tries, in order: the text as is, the content of each code fence, and the
    span from the first "{" to the last "}".
    """
    if text is None or not text.strip():
        raise ParseError("empty output")
    candidates = [text.strip()]
    candidates += [m.group(1).strip() for m in _FENCE_RE.finditer(text)]
    first, last = text.find("{"), text.rfind("}")
    if first != -1 and last > first:
        candidates.append(text[first : last + 1])
    last_error = "no JSON object found"
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = f"invalid JSON: {exc.msg} at position {exc.pos}"
            continue
        if isinstance(value, dict):
            return value
        last_error = "JSON value is not an object"
    raise ParseError(last_error)


def parse_model(text: str, model: type[T]) -> T:
    data = extract_json_object(text)
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or '(root)'}: {err['msg']}"
            for err in exc.errors()
        )
        raise ParseError(f"schema mismatch: {problems}") from exc


def parse_findings(text: str) -> tuple[Findings | None, str | None]:
    try:
        return parse_model(text, Findings), None
    except ParseError as exc:
        return None, str(exc)


def check_hypotheses(
    report: WriterReport, store: EvidenceStore, event: Event
) -> list[HypothesisCheck]:
    checks = []
    for index, hyp in enumerate(report.hypotheses):
        missing = [i for i in hyp.evidence_ids if i not in store]
        out_of_window = [
            i for i in hyp.evidence_ids if i in store and not store.in_window(i, event)
        ]
        checks.append(
            HypothesisCheck(
                hypothesis_index=index,
                has_citation=bool(hyp.evidence_ids),
                ids_exist=not missing,
                dates_in_window=not out_of_window,
                missing_ids=missing,
                out_of_window_ids=out_of_window,
            )
        )
    return checks


def validate_writer_output(
    text: str, iteration: int, store: EvidenceStore, event: Event
) -> WriterOutput:
    try:
        report = parse_model(text, WriterReport)
    except ParseError as exc:
        return WriterOutput(iteration=iteration, raw_text=text, parse_error=str(exc))
    if report.event_id != event.event_id:
        # Not fatal: the ID is fixed by us, so correct it instead of failing.
        report = report.model_copy(update={"event_id": event.event_id})
    return WriterOutput(
        iteration=iteration,
        raw_text=text,
        report=report,
        checks=check_hypotheses(report, store, event),
    )


def parse_critic_output(
    text: str, iteration: int, exit_loop_called: bool
) -> CriticOutput:
    try:
        review = parse_model(text, CriticReview)
    except ParseError as exc:
        return CriticOutput(
            iteration=iteration,
            raw_text=text,
            parse_error=str(exc),
            exit_loop_called=exit_loop_called,
        )
    return CriticOutput(
        iteration=iteration,
        raw_text=text,
        review=review,
        exit_loop_called=exit_loop_called,
    )


def facts_for_critic(output: WriterOutput) -> str:
    """Validator results as plain-text facts for the critic's instruction."""
    if output.report is None:
        return (
            f"The writer output could not be parsed ({output.parse_error}). "
            "There are no hypotheses to review; approve must be false."
        )
    if not output.checks:
        return "The report contains no hypotheses."

    def yn(flag: bool) -> str:
        return "yes" if flag else "no"

    lines = []
    for c in output.checks:
        line = (
            f"hypothesis {c.hypothesis_index}: cites at least one ID: "
            f"{yn(c.has_citation)}; all cited IDs exist: {yn(c.ids_exist)}; "
            f"all cited dates inside evidence window: {yn(c.dates_in_window)}"
        )
        if c.missing_ids:
            line += f"; unknown IDs: {', '.join(c.missing_ids)}"
        if c.out_of_window_ids:
            line += f"; outside window: {', '.join(c.out_of_window_ids)}"
        lines.append(line)
    return "\n".join(lines)
