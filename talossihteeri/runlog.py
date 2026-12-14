"""Per-run logging (SPEC 15).

Each run writes to runs/<kind>_<timestamp>/:
- run_log.jsonl   one JSON object per ADK event, secrets removed
- message.txt     the rendered output (written by the front end)
- artifacts.json  the serialised AnalysisResult
"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any

from talossihteeri.schemas import AnalysisResult

_TEXT_LIMIT = 4000
REDACTED = "[REDACTED]"


def new_run_dir(runs_dir: Path, kind: str) -> Path:
    """Create a fresh run directory; adds a suffix if the name is taken."""
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    base = runs_dir / f"{kind}_{stamp}"
    path, n = base, 1
    while path.exists():
        n += 1
        path = runs_dir / f"{kind}_{stamp}_{n}"
    path.mkdir(parents=True)
    return path


def redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    return text


class RunLogger:
    def __init__(self, path: Path, secrets: list[str]) -> None:
        self.path = path
        self.secrets = secrets
        self.start = time.monotonic()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("a", encoding="utf-8")

    def write(self, record: dict[str, Any]) -> None:
        record = {
            "ts": dt.datetime.now().isoformat(timespec="milliseconds"),
            "elapsed_s": round(time.monotonic() - self.start, 3),
            **record,
        }
        line = json.dumps(record, ensure_ascii=False, default=str)
        self._fh.write(redact(line, self.secrets) + "\n")
        self._fh.flush()

    def log_adk_event(self, event: Any) -> None:
        """Summarise one google.adk Event: author, type, tools, text."""
        record: dict[str, Any] = {"author": event.author}
        branch = getattr(event, "branch", None)
        if branch:
            record["branch"] = str(branch)
        types_seen: list[str] = []
        calls = event.get_function_calls() or []
        responses = event.get_function_responses() or []
        if calls:
            types_seen.append("function_call")
            record["tool_calls"] = [
                {"name": c.name, "args": dict(c.args or {})} for c in calls
            ]
        if responses:
            types_seen.append("function_response")
            record["tool_responses"] = [
                _summarise_response(r.name, r.response) for r in responses
            ]
        texts = []
        if event.content and event.content.parts:
            texts = [p.text for p in event.content.parts if p.text and not p.thought]
        if texts:
            types_seen.append("text")
            text = "".join(texts)
            record["text"] = text[:_TEXT_LIMIT]
            if len(text) > _TEXT_LIMIT:
                record["text_truncated"] = True
        if event.actions and event.actions.escalate:
            types_seen.append("escalate")
        if getattr(event, "error_code", None) or getattr(event, "error_message", None):
            types_seen.append("error")
            record["error"] = f"{event.error_code}: {event.error_message}"
        record["type"] = "+".join(types_seen) or "other"
        self.write(record)

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()


def _summarise_response(name: str, response: Any) -> dict[str, Any]:
    if not isinstance(response, dict):
        return {"name": name}
    summary: dict[str, Any] = {"name": name, "status": response.get("status")}
    if "items" in response and isinstance(response["items"], list):
        summary["evidence_ids"] = [
            i.get("evidence_id") for i in response["items"] if isinstance(i, dict)
        ]
    if response.get("status") == "error":
        summary["message"] = response.get("message")
    return summary


def write_artifacts(run_dir: Path, result: AnalysisResult, secrets: list[str]) -> Path:
    path = run_dir / "artifacts.json"
    path.write_text(
        redact(result.model_dump_json(indent=2), secrets) + "\n", encoding="utf-8"
    )
    return path


def write_message(run_dir: Path, message: str) -> Path:
    path = run_dir / "message.txt"
    path.write_text(message + "\n", encoding="utf-8")
    return path


def load_result(run_dir: Path) -> AnalysisResult:
    """Read a past run back (for a later UI or the eval summary)."""
    return AnalysisResult.model_validate_json(
        (run_dir / "artifacts.json").read_text(encoding="utf-8")
    )
