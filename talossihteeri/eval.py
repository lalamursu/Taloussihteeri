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
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from talossihteeri import api
from talossihteeri.config import (
    DEFAULT_FIXTURES_DIR,
    DEFAULT_WEB_DOMAINS,
    ConfigError,
    Settings,
)
from talossihteeri.evidence import evidence_window
from talossihteeri.providers.fixture import fixture_sources
from talossihteeri.providers.web import (
    company_from,
    make_web_search,
    normalize_domain,
    normalize_title,
    normalize_url,
)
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


class KeyEvidence(BaseModel):
    """Hand-collected ground truth: the source that shows the cause.
    Title, date and URL only (SPEC 7.3, 14.1). Never given to the agents."""

    title: str = Field(min_length=1)
    published: dt.date
    url: str = Field(min_length=1)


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
    # Web search (SPEC 7.6, 14.1).
    company_name: str | None = None
    company_domains: list[str] = Field(default_factory=list)
    key_evidence: list[KeyEvidence] = Field(default_factory=list)

    @field_validator("company_domains")
    @classmethod
    def _domains(cls, value: list[str]) -> list[str]:
        return [normalize_domain(d) for d in value]

    @model_validator(mode="after")
    def _key_evidence_in_time(self) -> "EvalEvent":
        for item in self.key_evidence:
            if item.published > self.window_end:
                raise ValueError(
                    f"key_evidence {item.title!r} is dated after window_end; "
                    "the system could not find it by design"
                )
        return self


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
    "evidence_mode",
    "web_searches",
    "web_errors",
    "web_kept",
    "web_kept_dated_from_text",
    "web_dropped_no_date",
    "web_dropped_after_window",
    "web_dropped_before_window",
    "web_dropped_domain",
    "key_evidence_found",
    "key_evidence_cited",
    "error",
]

LABEL_COLUMNS = [
    "eval_id",
    "ticker",
    "cause_category",
    "expected_cause",
    "key_evidence",
    "system_summary",
    "system_claims",
    # Pre-filled by the automatic match (yes / dropped / no); humans confirm
    # or correct it, since the same release may sit at another URL.
    "key_evidence_found",
    "cause_identified",  # humans fill in: yes / partly / no
    "note",  # humans fill in: one line
]

DROP_REASONS = ("no_date", "after_window", "before_window", "domain")


# A key title shorter than this (in words) must match the whole result title;
# a longer one may also sit inside it, e.g. "<title> | Kauppalehti" or
# "Company Oyj: <title>". A result title cut with "..." needs at least this
# many words before the cut (SPEC 14.2).
MIN_CONTAINED_TITLE_WORDS = 4


def _matches(url: str, title: str, key: KeyEvidence) -> bool:
    if url and normalize_url(url) == normalize_url(key.url):
        return True
    norm = normalize_title(title)
    key_norm = normalize_title(key.title)
    if not norm or not key_norm:
        return False
    if norm == key_norm:
        return True
    if (
        len(key_norm.split()) >= MIN_CONTAINED_TITLE_WORDS
        and f" {key_norm} " in f" {norm} "
    ):
        return True
    # A title cut short by the site ("Componenta confirms EUR 155 million
    # order from the Finnish ...") matches when the key title starts with it.
    if title.rstrip().endswith(("...", "\u2026")):
        return (
            len(norm.split()) >= MIN_CONTAINED_TITLE_WORDS
            and f"{key_norm} ".startswith(f"{norm} ")
        )
    return False


def key_evidence_found(result: AnalysisResult, keys: list[KeyEvidence]) -> str:
    """"yes" if a kept web result matches a key evidence item, "dropped" if
    only a dropped one does, "no" otherwise; "" when not applicable."""
    if result.evidence_mode != "web" or not keys:
        return ""
    kept = [r for s in result.web_searches for r in s.kept]
    if any(_matches(r.url, r.title, k) for r in kept for k in keys):
        return "yes"
    dropped = [d for s in result.web_searches for d in s.dropped]
    if any(_matches(d.url, d.title, k) for d in dropped for k in keys):
        return "dropped"
    return "no"


def key_evidence_cited(result: AnalysisResult, keys: list[KeyEvidence]) -> str:
    """Whether a delivered hypothesis cites a result matching key evidence."""
    if result.evidence_mode != "web" or not keys:
        return ""
    for item in result.cited_evidence:
        url = str(item.url or "")
        if any(_matches(url, item.title, k) for k in keys):
            return "yes"
    return "no"


def web_counts(result: AnalysisResult) -> dict[str, Any]:
    if result.evidence_mode != "web":
        return {}
    counts: dict[str, Any] = {
        "web_searches": len(result.web_searches),
        "web_errors": sum(1 for s in result.web_searches if s.error),
        "web_kept": len({r.id for s in result.web_searches for r in s.kept}),
        "web_kept_dated_from_text": len(
            {r.id for s in result.web_searches for r in s.kept if r.date_source == "text"}
        ),
    }
    for reason in DROP_REASONS:
        counts[f"web_dropped_{reason}"] = sum(
            1 for s in result.web_searches for d in s.dropped if d.reason == reason
        )
    return counts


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
            evidence_mode=result.evidence_mode,
            key_evidence_found=key_evidence_found(result, ev.key_evidence),
            key_evidence_cited=key_evidence_cited(result, ev.key_evidence),
            error=result.error or error or "",
        )
        row.update(web_counts(result))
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
    evidence: Literal["fixture", "web"] = "fixture",
    domains_path: Path = DEFAULT_WEB_DOMAINS,
    web: Any = None,
) -> Path:
    """Run every evaluation event and write the outputs. Returns the run dir.

    With evidence="web" the research agents search the web (SPEC 7.6); the
    fixture set then provides only prices, and `key_evidence` is used for
    the key-evidence metrics. `web` may be given a ready WebSearch (tests).
    """
    registry = registry or default_registry()
    # Fail on incomplete configuration before creating any output.
    for role in [*registry.names, "writer", "critic"]:
        settings.model_for(role)
    if evidence == "web" and web is None:
        web = make_web_search(
            settings,
            {e.ticker: company_from(e.company_name, e.company_domains) for e in events},
            domains_path,
        )
    if evidence != "web":
        web = None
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
            sources.web = web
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
                "key_evidence": " | ".join(
                    f"{k.published} {k.title} <{k.url}>" for k in ev.key_evidence
                ),
                "key_evidence_found": key_evidence_found(result, ev.key_evidence)
                if result
                else "",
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
