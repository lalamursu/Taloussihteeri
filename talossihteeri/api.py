"""Programmatic API (SPEC 4.4). All front ends go through this module.

    analyze_event(event, *, sources, settings) -> AnalysisResult    (async)
    scan(watchlist, *, sources, settings, as_of=None, date_from=None, date_to=None)
        -> list[Event]

`analyze_event` returns structured data only; it never formats text for a
channel and never prints. It writes run_log.jsonl and artifacts.json into the
run directory.
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from pathlib import Path

from talossihteeri import trigger
from talossihteeri.config import Settings
from talossihteeri.evidence import EvidenceStore, default_store
from talossihteeri.instructions import RunState
from talossihteeri.pipeline import PipelineOutcome, run_pipeline
from talossihteeri.providers.base import Sources
from talossihteeri.registry import Registry, default_registry
from talossihteeri.render import remove_advice
from talossihteeri.runlog import RunLogger, new_run_dir, write_artifacts
from talossihteeri.schemas import (
    AnalysisResult,
    CriticOutput,
    Event,
    Findings,
    Hypothesis,
    Watchlist,
    WriterOutput,
)
from talossihteeri.validation import parse_findings

logger = logging.getLogger(__name__)


def scan(
    watchlist: Watchlist,
    *,
    sources: Sources,
    settings: Settings,
    as_of: dt.date | None = None,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
) -> list[Event]:
    """Deterministic trigger over the watchlist. `settings` is unused today
    but part of the stable signature for front ends."""
    del settings
    return trigger.scan(
        watchlist, sources.prices, as_of=as_of, date_from=date_from, date_to=date_to
    )


async def analyze_event(
    event: Event,
    *,
    sources: Sources,
    settings: Settings,
    registry: Registry | None = None,
    run_dir: Path | None = None,
) -> AnalysisResult:
    """Run the agent pipeline for one Event and return the structured result.

    Raises ConfigError (from settings.model_for) before any work is done if the
    model configuration is incomplete. Failures during the run (timeouts, call
    cap) are returned in `AnalysisResult.error`.
    """
    started = time.monotonic()
    registry = registry or default_registry()
    # Fail on incomplete model configuration before creating any output.
    for role in [*registry.names, "writer", "critic"]:
        settings.model_for(role)
    store = default_store()
    run = RunState(event=event, store=store, registry=registry)
    run_dir = run_dir or new_run_dir(settings.runs_dir, "analyze")
    run_dir.mkdir(parents=True, exist_ok=True)
    run_logger = RunLogger(run_dir / "run_log.jsonl", settings.secrets())
    try:
        run_logger.write(
            {"author": "api", "type": "start", "event": event.model_dump(mode="json")}
        )
        outcome = await run_pipeline(run, sources, settings, run_logger)
        result = build_result(run, outcome, registry, store)
        result.duration_s = round(time.monotonic() - started, 2)
        result.run_dir = str(run_dir)
        result.evidence_mode = "web" if sources.web is not None else "fixture"
        for record in result.web_searches:
            run_logger.write(
                {
                    "author": "web_search",
                    "type": "search",
                    "tool": record.tool,
                    "query": record.query,
                    "start": record.start,
                    "end": record.end,
                    "kept": [r.url for r in record.kept],
                    "dropped": [d.model_dump() for d in record.dropped],
                    "error": record.error,
                }
            )
        run_logger.write(
            {
                "author": "api",
                "type": "end",
                "approved": result.approved,
                "iterations": result.iterations,
                "llm_calls": result.llm_calls,
                "advice_matches": result.advice_matches,
                "error": result.error,
            }
        )
    finally:
        run_logger.close()
    write_artifacts(run_dir, result, settings.secrets())
    return result


def _findings(
    registry: Registry, outcome: PipelineOutcome
) -> tuple[dict[str, Findings | None], dict[str, str]]:
    from talossihteeri.agents import research_agent_name

    parsed: dict[str, Findings | None] = {}
    raw: dict[str, str] = {}
    for spec in registry:
        text = outcome.state.get(spec.output_key) or outcome.captured_text.get(
            research_agent_name(spec.name), ""
        )
        raw[spec.name] = str(text)
        findings, error = parse_findings(str(text))
        if error:
            logger.warning("%s findings unparseable: %s", spec.name, error)
        parsed[spec.name] = findings
    return parsed, raw


def _review_for(
    critic_outputs: list[CriticOutput], iteration: int
) -> CriticOutput | None:
    for output in reversed(critic_outputs):
        if output.iteration == iteration and output.review is not None:
            return output
    return None


def build_result(
    run: RunState,
    outcome: PipelineOutcome,
    registry: Registry,
    store: EvidenceStore,
) -> AnalysisResult:
    """Apply the delivery rules of SPEC 8.5 to the raw run outputs."""
    findings, findings_raw = _findings(registry, outcome)
    result = AnalysisResult(
        event=run.event,
        findings=findings,
        findings_raw=findings_raw,
        writer_outputs=run.writer_outputs,
        critic_outputs=run.critic_outputs,
        iterations=len(run.writer_outputs),
        llm_calls=run.llm_calls,
        error=outcome.error,
        web_searches=list(store.web_searches),
    )

    final: WriterOutput | None = next(
        (w for w in reversed(run.writer_outputs) if w.valid), None
    )
    if final is None or final.report is None:
        return result
    review_output = _review_for(run.critic_outputs, final.iteration)
    review = review_output.review if review_output else None
    is_latest = final.iteration == len(run.writer_outputs)
    result.approved = bool(
        review is not None and review.approve and is_latest and not outcome.error
    )
    if result.approved:
        result.approval_iteration = final.iteration

    verdicts = {r.hypothesis_index: r for r in review.reviews} if review else {}
    delivered: list[Hypothesis] = []
    for index, hyp in enumerate(final.report.hypotheses):
        check = final.checks[index]
        if not check.ok:
            result.dropped_hypotheses.append(
                {"index": index, "claim": hyp.claim, "reason": "failed validation"}
            )
            continue
        verdict = verdicts.get(index)
        if verdict is not None and verdict.verdict == "reject":
            result.dropped_hypotheses.append(
                {
                    "index": index,
                    "claim": hyp.claim,
                    "reason": f"rejected by critic: {verdict.reason}",
                }
            )
            continue
        claim, removed = remove_advice(hyp.claim)
        result.advice_matches += removed
        if not claim.strip():
            result.dropped_hypotheses.append(
                {"index": index, "claim": hyp.claim, "reason": "advice removed"}
            )
            continue
        delivered.append(hyp.model_copy(update={"claim": claim}))

    summary, removed = remove_advice(final.report.summary)
    result.advice_matches += removed
    market_context, removed = remove_advice(final.report.market_context)
    result.advice_matches += removed
    if result.advice_matches:
        logger.warning(
            "%s: removed %d advice-like sentence(s)",
            run.event.event_id,
            len(result.advice_matches),
        )

    result.final_report = final.report.model_copy(
        update={
            "summary": summary,
            "market_context": market_context,
            "hypotheses": delivered,
        }
    )
    result.final_report_iteration = final.iteration
    result.hypotheses = delivered
    cited = dict.fromkeys(i for h in delivered for i in h.evidence_ids)
    result.cited_evidence = [store.get(i) for i in cited if store.get(i) is not None]
    return result


async def smoke(settings: Settings) -> dict:
    """Live check: one text completion and one tool call per configured model.

    Returns {"status": "skipped" | "ok" | "failed", "reason": str,
    "models": {model_id: {...}}}. Skips when LEHMUS_API_KEY is unset or the
    endpoint cannot be reached (no VPN); never raises for those cases. With
    TAVILY_API_KEY set, also makes one web search and adds "web": {...}.
    """
    web = await smoke_web(settings) if settings.tavily_api_key else None
    report = await _smoke_models(settings)
    if web is not None:
        report["web"] = web
        if not web["ok"] and report["status"] == "ok":
            report["status"] = "failed"
            report["reason"] = "web search failed"
    return report


async def smoke_web(settings: Settings) -> dict:
    """One Tavily search over the release allowlist for the last 7 days."""
    from talossihteeri.config import DEFAULT_WEB_DOMAINS, ConfigError
    from talossihteeri.providers.base import DataSourceError
    from talossihteeri.providers.web import make_web_search

    try:
        web = make_web_search(settings, {}, DEFAULT_WEB_DOMAINS)
        end = dt.date.today()
        response = await web.source.search(
            "Nasdaq Helsinki", end - dt.timedelta(days=7), end, list(web.allowlist.releases)
        )
    except (ConfigError, DataSourceError) as exc:
        return {"ok": False, "detail": str(exc)}
    return {
        "ok": True,
        "kept": len(response.results),
        "dropped": len(response.dropped),
        "with_text": sum(1 for r in response.results if r.text),
    }


async def _smoke_models(settings: Settings) -> dict:
    import httpx

    from talossihteeri.config import ROLES, ConfigError
    from talossihteeri.pipeline import smoke_model

    if not settings.api_key:
        return {"status": "skipped", "reason": "LEHMUS_API_KEY is not set", "models": {}}
    if not settings.api_base:
        return {"status": "failed", "reason": "LEHMUS_API_BASE is not set", "models": {}}
    try:
        # Any HTTP answer proves the endpoint is reachable; only connection
        # problems mean "skip". The key is sent in a header, never logged.
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.get(
                settings.api_base.rstrip("/") + "/models",
                headers={"Authorization": f"Bearer {settings.api_key}"},
            )
    except httpx.HTTPError as exc:
        return {
            "status": "skipped",
            "reason": f"endpoint unreachable ({type(exc).__name__}); "
            "university network or VPN needed",
            "models": {},
        }

    by_model: dict[str, list[str]] = {}
    missing = []
    for role in ROLES:
        model_id = settings.model_id_for(role)
        if model_id:
            by_model.setdefault(model_id, []).append(role)
        else:
            missing.append(f"MODEL_{role.upper()}")
    if missing:
        return {
            "status": "failed",
            "reason": "missing " + ", ".join(missing),
            "models": {},
        }
    results = {}
    for model_id, roles in by_model.items():
        try:
            model = settings.model_for(roles[0])
        except ConfigError as exc:
            return {"status": "failed", "reason": str(exc), "models": results}
        check = await smoke_model(model, timeout_s=settings.llm_timeout_s)
        check["roles"] = roles
        results[model_id] = check
    ok = all(r["text_ok"] and r["tool_ok"] for r in results.values())
    return {"status": "ok" if ok else "failed", "reason": "", "models": results}
