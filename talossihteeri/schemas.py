"""Pydantic models shared by all modules (SPEC sections 4.4, 6.2, 7, 8, 9)."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

# --- Market data (SPEC 7.2) -------------------------------------------------


class PricePoint(BaseModel):
    date: dt.date
    close: float = Field(gt=0)


class NewsItem(BaseModel):
    id: str = Field(min_length=1)
    published: dt.date
    kind: Literal["news", "company_release"]
    title: str = Field(min_length=1)
    source: str
    url: str
    summary: str | None = Field(default=None, max_length=300)


class QuarterFigures(BaseModel):
    period_end: dt.date
    report_date: dt.date
    currency: str
    revenue: float | None = None
    operating_profit: float | None = None
    eps: float | None = None
    guidance_note: str | None = None


CorporateEventType = Literal[
    "earnings",
    "guidance_change",
    "profit_warning",
    "insider_buy",
    "insider_sell",
    "dividend",
    "other",
]


class CorporateEvent(BaseModel):
    id: str = Field(min_length=1)
    date: dt.date
    type: CorporateEventType
    description: str
    url: str | None = None


# --- Watchlist and trigger (SPEC 6.2, 8.1) ----------------------------------


class WatchItem(BaseModel):
    ticker: str
    index: str | None
    threshold_pct: float
    window_days: int
    # Optional, for web search (SPEC 6.2, 7.6): company name used in queries
    # and the company's own site(s), added to the domain allowlist.
    name: str | None = None
    domains: list[str] = Field(default_factory=list)


class Watchlist(BaseModel):
    items: list[WatchItem]


class Event(BaseModel):
    event_id: str
    ticker: str
    index: str | None
    window_start: dt.date
    window_end: dt.date
    pct_change: float
    index_pct_change: float | None
    relative_pct: float | None
    direction: Literal["up", "down"]
    threshold_pct: float


# --- Web search (SPEC 7.6) --------------------------------------------------


class WebResult(BaseModel):
    """One kept web search result. `text` is the full page text."""

    id: str
    url: str
    title: str
    published: dt.date
    source: str
    snippet: str = ""
    text: str = ""
    # Where the publish date came from: the search result, an extract call,
    # or a publication stamp at the start of the page text (SPEC 7.6).
    date_source: Literal["search", "extract", "text"] = "search"


DropReason = Literal["no_date", "after_window", "before_window", "domain"]


class DroppedResult(BaseModel):
    url: str
    title: str
    published: str | None = None
    reason: DropReason


class WebSearchResponse(BaseModel):
    results: list[WebResult] = Field(default_factory=list)
    dropped: list[DroppedResult] = Field(default_factory=list)


class WebSearchRecord(BaseModel):
    """One web search made by a tool during a run (for logs and evaluation)."""

    tool: str
    query: str
    start: dt.date
    end: dt.date
    kept: list[WebResult] = Field(default_factory=list)
    dropped: list[DroppedResult] = Field(default_factory=list)
    error: str | None = None


# --- Evidence (SPEC 8.3) ----------------------------------------------------


class EvidenceItem(BaseModel):
    """One registered piece of evidence, as shown to agents and the renderer."""

    evidence_id: str
    kind: str
    ticker: str
    date: dt.date
    title: str
    url: str | None = None
    data: dict[str, Any]


# --- Agent outputs (SPEC 9) -------------------------------------------------


class Finding(BaseModel):
    evidence_id: str
    relevance: Literal["high", "medium", "low"]
    note: str


class Findings(BaseModel):
    """Common output schema of every research agent (SPEC 9.0, 9.1)."""

    findings: list[Finding] = Field(default_factory=list)
    nothing_found: bool = False


class Hypothesis(BaseModel):
    claim: str = Field(min_length=1)
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: Literal["low", "medium", "high"]


class WriterReport(BaseModel):
    event_id: str
    summary: str
    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=3)
    market_context: str = ""
    no_company_specific_cause_found: bool = False


class HypothesisReview(BaseModel):
    hypothesis_index: int = Field(ge=0)
    evidence_supports_claim: Literal["yes", "partly", "no"]
    verdict: Literal["accept", "reject"]
    reason: str = ""


class CriticReview(BaseModel):
    reviews: list[HypothesisReview] = Field(default_factory=list)
    advice_or_prediction_found: bool = False
    missing_angle: str | None = None
    approve: bool

    @field_validator("missing_angle", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        # Models often write "null" or "" instead of JSON null.
        if isinstance(value, str) and value.strip().lower() in ("", "null", "none"):
            return None
        return value


# --- Deterministic checks (SPEC 8.4) ----------------------------------------


class HypothesisCheck(BaseModel):
    hypothesis_index: int
    has_citation: bool
    ids_exist: bool
    dates_in_window: bool
    missing_ids: list[str] = Field(default_factory=list)
    out_of_window_ids: list[str] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.has_citation and self.ids_exist and self.dates_in_window


class WriterOutput(BaseModel):
    """One writer turn: raw text, parse result and validator facts."""

    iteration: int
    raw_text: str
    report: WriterReport | None = None
    parse_error: str | None = None
    checks: list[HypothesisCheck] = Field(default_factory=list)

    @property
    def valid(self) -> bool:
        return self.report is not None


class CriticOutput(BaseModel):
    """One critic turn. `iteration` is the writer turn it reviewed."""

    iteration: int
    raw_text: str
    review: CriticReview | None = None
    parse_error: str | None = None
    exit_loop_called: bool = False


# --- Programmatic API result (SPEC 4.4) -------------------------------------


class AnalysisResult(BaseModel):
    event: Event
    # research agent name -> parsed findings (None if missing or unparseable)
    findings: dict[str, Findings | None] = Field(default_factory=dict)
    findings_raw: dict[str, str] = Field(default_factory=dict)
    writer_outputs: list[WriterOutput] = Field(default_factory=list)
    critic_outputs: list[CriticOutput] = Field(default_factory=list)
    # The writer report the delivery is based on (last valid one), already
    # cleaned of advice sentences; None if the writer never produced one.
    final_report: WriterReport | None = None
    final_report_iteration: int | None = None
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    dropped_hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    cited_evidence: list[EvidenceItem] = Field(default_factory=list)
    approved: bool = False
    approval_iteration: int | None = None
    iterations: int = 0
    llm_calls: int = 0
    duration_s: float = 0.0
    advice_matches: list[str] = Field(default_factory=list)
    run_dir: str | None = None
    error: str | None = None
    # "fixture" or "web" (SPEC 7.6); web searches made during the run.
    evidence_mode: Literal["fixture", "web"] = "fixture"
    web_searches: list[WebSearchRecord] = Field(default_factory=list)
