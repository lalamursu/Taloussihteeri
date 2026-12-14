"""Final message rendering and the advice check (SPEC 8.5).

The renderer only formats an AnalysisResult. Dropping rejected or invalid
hypotheses and removing advice sentences happen in api.py when the result is
built, using `remove_advice` from this module.

The advice check runs on model-written text only (summary, claims, market
context). Source titles are external data and are shown as they are; a news
title such as "Company to sell unit" is not advice by this system.
"""

from __future__ import annotations

import re

from talossihteeri.config import TELEGRAM_MAX_CHARS
from talossihteeri.schemas import AnalysisResult

# One reviewable list (English and Finnish). Word boundaries avoid matches
# inside other words ("threshold", "shareholders"). Known false positive:
# "on hold" in a neutral sense; this errs on the safe side.
ADVICE_PATTERNS: tuple[str, ...] = (
    r"\bbuy(?:ing)?\b",
    r"\bsell(?:ing)?\b",
    r"\bhold\b",
    r"\btarget price\b",
    r"\bprice target\b",
    r"\brecommend\w*",
    r"\bundervalued\b",
    r"\bovervalued\b",
    r"\bshould (?:invest|consider investing)\b",
    r"\bwill (?:rise|fall|rebound|recover|increase|decrease)\b",
    r"\bosta\b",
    r"\bostaa\b",
    r"\bmyy\b",
    r"\bmyydä\b",
    r"\bpidä\b",
    r"\btavoitehin\w*",
    r"\bsuosit\w*",
)
_ADVICE_RE = re.compile("|".join(ADVICE_PATTERNS), re.IGNORECASE)
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")

UNVERIFIED_PREFIX = "UNVERIFIED: the review did not approve this analysis."
DISCLAIMER = (
    "This is a best guess of the causes of a price move that has already "
    "happened. It is not investment advice."
)


def find_advice(text: str) -> list[str]:
    return [m.group(0) for m in _ADVICE_RE.finditer(text or "")]


def remove_advice(text: str) -> tuple[str, list[str]]:
    """Remove sentences that match an advice pattern.

    Returns the cleaned text and the removed sentences.
    """
    if not text:
        return text, []
    kept, removed = [], []
    for sentence in _SENTENCE_RE.split(text.strip()):
        if _ADVICE_RE.search(sentence):
            removed.append(sentence)
        else:
            kept.append(sentence)
    return " ".join(kept), removed


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.2f} %"


def render_message(result: AnalysisResult) -> str:
    e = result.event
    lines: list[str] = []
    if not result.approved:
        lines += [UNVERIFIED_PREFIX, ""]
    lines.append(
        f"{e.ticker} moved {_pct(e.pct_change)} from {e.window_start.isoformat()} "
        f"to {e.window_end.isoformat()} (alert threshold {e.threshold_pct:.1f} %)."
    )
    if e.index:
        rel = "n/a" if e.relative_pct is None else f"{e.relative_pct:+.2f} pp"
        lines.append(
            f"Index {e.index}: {_pct(e.index_pct_change)}; relative to index: {rel}."
        )
    lines.append("")

    if result.error:
        lines.append(f"The analysis did not complete: {result.error}")
        lines.append("")

    report = result.final_report
    if report is None:
        lines += ["No analysis report was produced.", ""]
    else:
        if report.summary:
            lines += [f"Summary: {report.summary}", ""]
        if report.market_context:
            lines += [f"Market context: {report.market_context}", ""]
        if result.hypotheses:
            lines.append("Possible causes:")
            evidence = {i.evidence_id: i for i in result.cited_evidence}
            for n, hyp in enumerate(result.hypotheses, start=1):
                lines.append(f"{n}. {hyp.claim} (confidence: {hyp.confidence})")
                for evidence_id in hyp.evidence_ids:
                    item = evidence.get(evidence_id)
                    if item is None:
                        continue
                    url = f" {item.url}" if item.url else ""
                    lines.append(
                        f"   - {item.title} ({item.date.isoformat()}){url}"
                    )
            lines.append("")
        if report.no_company_specific_cause_found or not result.hypotheses:
            lines += [
                "No company-specific cause was found in the available evidence.",
                "",
            ]
    if result.dropped_hypotheses:
        lines += [
            f"{len(result.dropped_hypotheses)} hypothesis(es) were removed "
            "because they were rejected or lacked valid sources.",
            "",
        ]
    lines.append(DISCLAIMER)
    return "\n".join(lines).strip()


def split_message(text: str, limit: int = TELEGRAM_MAX_CHARS) -> list[str]:
    """Split text into chunks of at most `limit` characters.

    Splits at line breaks where possible; a single longer line is cut hard.
    """
    if limit <= 0:
        raise ValueError("limit must be positive")
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = line if not current else f"{current}\n{line}"
        if len(candidate) <= limit:
            current = candidate
        else:
            chunks.append(current)
            current = line
    if current or not chunks:
        chunks.append(current)
    return chunks
