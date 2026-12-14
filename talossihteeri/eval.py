"""Evaluation runner and metrics (SPEC 14).

Outputs in runs/eval_<timestamp>/:
- <eval id>/ with message.txt, artifacts.json (writer reports, critic
  reviews, validator results) and run_log.jsonl
- summary.csv with the automatic metrics
- labels.csv, a template where humans record whether the cause was found
"""

from __future__ import annotations

import csv
import datetime as dt
import logging
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError

from talossihteeri import api
from talossihteeri.config import DEFAULT_FIXTURES_DIR, ConfigError, Settings
from talossihteeri.evidence import evidence_window
from talossihteeri.providers.fixture import fixture_sources
from talossihteeri.registry import Registry, default_registry
from talossihteeri.render import render_message
from talossihteeri.runlog import new_run_dir, write_message
from talossihteeri.schemas import AnalysisResult, WatchItem
from talossihteeri.trigger import scan_item

logger = logging.getLogger(__name__)

CauseCategory = Literal[
    "company_news",
    "earnings",
    "guidance",
    "profit_warning",
    "insider",
    "market_wide",
    "unknown",
]


class EvalEvent(BaseModel):
    id: str = Field(min_length=1)
    ticker: str = Field(min_length=1)
    index: str | None = None
    window_start: dt.date
    window_end: dt.date
    threshold_pct: float = Field(gt=0)
    window_days: int = Field(ge=1, le=20)
    expected_trigger: bool
    cause_category: CauseCategory
    expected_cause: str
    labelled_by: str
    labelled_on: dt.date
    # Name of the directory under data/fixtures/ that holds this event's data.
    fixture_set: str = "real"


class EvalError(Exception):
    pass


def load_eval_events(path: Path | str) -> list[EvalEvent]:
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise EvalError(f"evaluation file not found: {path}") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise EvalError(f"cannot read {path}: {exc}") from exc
    if not isinstance(raw, list):
        raise EvalError(f"{path}: expected a list of events")
    events, errors, seen = [], [], set()
    for pos, entry in enumerate(raw, start=1):
        try:
            event = EvalEvent.model_validate(entry)
        except ValidationError as exc:
            errors.append(f"entry {pos}: {exc}")
            continue
        if event.id in seen:
            errors.append(f"entry {pos}: duplicate id {event.id}")
        seen.add(event.id)
        events.append(event)
    if errors:
        raise EvalError("invalid evaluation events:\n  " + "\n  ".join(errors))
    return events


SUMMARY_COLUMNS = [
    "eval_id",
    "ticker",
    "fixture_set",
    "cause_category",
    "expected_trigger",
    "fired",
    "trigger_correct",
    "pct_change",
    "analysed",
    "approved",
    "approval_iteration",
    "iterations",
    "delivered_hypotheses",
    "evidence_valid_share",
    "pre_drop_valid_share",
    "advice_violations",
    "llm_calls",
    "duration_s",
    "error",
]

LABEL_COLUMNS = [
    "eval_id",
    "ticker",
    "cause_category",
    "expected_cause",
    "system_summary",
    "system_claims",
    "cause_identified",  # humans fill in: yes / partly / no
    "note",  # humans fill in: one line
]


def evidence_valid_share(result: AnalysisResult) -> float | None:
    """Share of delivered hypotheses whose cited IDs all exist and are in window."""
    if not result.hypotheses:
        return None
    start, end = evidence_window(result.event)
    known = {e.evidence_id: e for e in result.cited_evidence}
    ok = sum(
        1
        for h in result.hypotheses
        if h.evidence_ids
        and all(i in known and start <= known[i].date <= end for i in h.evidence_ids)
    )
    return round(ok / len(result.hypotheses), 3)


def pre_drop_valid_share(result: AnalysisResult) -> float | None:
    """The same share on the final writer report before anything was dropped."""
    if result.final_report_iteration is None:
        return None
    output = result.writer_outputs[result.final_report_iteration - 1]
    if not output.checks:
        return None
    return round(sum(c.ok for c in output.checks) / len(output.checks), 3)


def _row(ev: EvalEvent, fired: bool, pct: float | None, result: AnalysisResult | None,
         error: str | None) -> dict[str, Any]:
    row: dict[str, Any] = {c: "" for c in SUMMARY_COLUMNS}
    row.update(
        eval_id=ev.id,
        ticker=ev.ticker,
        fixture_set=ev.fixture_set,
        cause_category=ev.cause_category,
        expected_trigger=ev.expected_trigger,
        fired=fired,
        trigger_correct=fired == ev.expected_trigger,
        pct_change="" if pct is None else pct,
        analysed=result is not None,
        error=error or "",
    )
    if result is not None:
        row.update(
            approved=result.approved,
            approval_iteration=result.approval_iteration or "",
            iterations=result.iterations,
            delivered_hypotheses=len(result.hypotheses),
            evidence_valid_share=_blank(evidence_valid_share(result)),
            pre_drop_valid_share=_blank(pre_drop_valid_share(result)),
            advice_violations=len(result.advice_matches),
            llm_calls=result.llm_calls,
            duration_s=result.duration_s,
            error=result.error or error or "",
        )
    return row


def _blank(value: Any) -> Any:
    return "" if value is None else value


async def run_eval(
    events: list[EvalEvent],
    *,
    settings: Settings,
    fixtures_root: Path = DEFAULT_FIXTURES_DIR,
    out_dir: Path | None = None,
    registry: Registry | None = None,
) -> Path:
    """Run every evaluation event and write the outputs. Returns the run dir."""
    registry = registry or default_registry()
    # Fail on incomplete model configuration before creating any output.
    for role in [*registry.names, "writer", "critic"]:
        settings.model_for(role)
    out_dir = out_dir or new_run_dir(settings.runs_dir, "eval")
    rows: list[dict[str, Any]] = []
    labels: list[dict[str, Any]] = []
    for ev in events:
        logger.info("evaluating %s (%s)", ev.id, ev.ticker)
        result: AnalysisResult | None = None
        error: str | None = None
        fired, pct = False, None
        try:
            sources = fixture_sources(fixtures_root / ev.fixture_set)
            item = WatchItem(
                ticker=ev.ticker,
                index=ev.index,
                threshold_pct=ev.threshold_pct,
                window_days=ev.window_days,
            )
            triggered = [
                e
                for e in scan_item(
                    item,
                    sources.prices,
                    date_from=ev.window_end,
                    date_to=ev.window_end,
                )
                if e.window_end == ev.window_end
            ]
            fired = bool(triggered)
            if fired:
                event = triggered[0]
                pct = event.pct_change
                if event.window_start != ev.window_start:
                    logger.warning(
                        "%s: computed window starts %s, label says %s",
                        ev.id,
                        event.window_start,
                        ev.window_start,
                    )
                run_dir = out_dir / ev.id
                result = await api.analyze_event(
                    event,
                    sources=sources,
                    settings=settings,
                    registry=registry,
                    run_dir=run_dir,
                )
                write_message(run_dir, render_message(result))
        except ConfigError:
            raise
        except Exception as exc:  # noqa: BLE001 - one bad event must not stop the eval
            error = f"{type(exc).__name__}: {exc}"
            logger.error("%s: %s", ev.id, error)
        rows.append(_row(ev, fired, pct, result, error))
        labels.append(
            {
                "eval_id": ev.id,
                "ticker": ev.ticker,
                "cause_category": ev.cause_category,
                "expected_cause": ev.expected_cause,
                "system_summary": result.final_report.summary
                if result and result.final_report
                else "",
                "system_claims": " | ".join(h.claim for h in result.hypotheses)
                if result
                else "",
                "cause_identified": "",
                "note": "",
            }
        )
    _write_csv(out_dir / "summary.csv", SUMMARY_COLUMNS, rows)
    _write_csv(out_dir / "labels.csv", LABEL_COLUMNS, labels)
    return out_dir


def _write_csv(path: Path, columns: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
