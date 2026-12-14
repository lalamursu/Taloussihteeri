"""Environment and model configuration.

All tunable constants live here so that they are easy to find and to cite in
the report. Secrets are read from the environment (optionally from `.env`) and
are never logged.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from google.adk.models.base_llm import BaseLlm

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# --- Constants (SPEC sections 8 and 9) --------------------------------------

# Evidence is relevant if dated within [window_start - LOOKBACK_DAYS, window_end]
# (calendar days). News often appears the evening before a move.
LOOKBACK_DAYS = 3

# Reflection loop: writer + critic rounds.
MAX_LOOP_ITERATIONS = 3

# Research agents may call their tools at most this many times per run.
MAX_RESEARCH_TOOL_CALLS = 4

# A move "roughly matches the index" when index data exists, both moved in the
# same direction and the relative move is less than this share of the stock's
# own move. Computed in Python and given to the writer as a fact.
ROUGH_MATCH_RATIO = 0.5

# Telegram Bot API limit for one message.
TELEGRAM_MAX_CHARS = 4096

# Web search (SPEC 7.6). Results per search (Tavily allows 0-20) and an
# optional cut of each page text (0 = no cut). Raw page content can make a
# Tavily request slow, hence the generous timeout.
DEFAULT_WEB_MAX_RESULTS = 5
DEFAULT_WEB_MAX_CHARS = 0
WEB_TIMEOUT_S = 60.0

DEFAULT_LLM_TIMEOUT_S = 180
DEFAULT_MAX_LLM_CALLS_PER_RUN = 30

DEFAULT_RUNS_DIR = PROJECT_ROOT / "runs"
DEFAULT_FIXTURES_DIR = PROJECT_ROOT / "data" / "fixtures"
DEFAULT_WEB_DOMAINS = PROJECT_ROOT / "config" / "web_domains.yaml"

# Agent role names. A research agent added later gets its model from the
# environment variable MODEL_<NAME>.
ROLES = ("news", "fundamentals", "writer", "critic")


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


@dataclass
class Settings:
    """Runtime settings. Build with `load_settings()` or directly in tests."""

    api_key: str | None = None
    api_base: str | None = None
    # role name -> LiteLLM model string (for example "openai/<model-id>")
    models: dict[str, str] = field(default_factory=dict)
    llm_timeout_s: float = DEFAULT_LLM_TIMEOUT_S
    max_llm_calls: int = DEFAULT_MAX_LLM_CALLS_PER_RUN
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    tavily_api_key: str | None = None
    web_max_results: int = DEFAULT_WEB_MAX_RESULTS
    web_max_chars: int = DEFAULT_WEB_MAX_CHARS
    runs_dir: Path = DEFAULT_RUNS_DIR
    # role name -> ready model object. Used by tests to inject a scripted
    # fake model; takes precedence over `models`.
    model_overrides: dict[str, Any] = field(default_factory=dict)

    def secrets(self) -> list[str]:
        """Values that must never appear in logs or output files."""
        return [
            s
            for s in (self.api_key, self.telegram_bot_token, self.tavily_api_key)
            if s
        ]

    def model_id_for(self, role: str) -> str | None:
        return self.models.get(role) or _env(f"MODEL_{role.upper()}")

    def model_for(self, role: str) -> "BaseLlm":
        """Return the model object for an agent role.

        Raises ConfigError with a clear message if the live configuration is
        incomplete. Model ids are never hard-coded (open decision D3).
        """
        if role in self.model_overrides:
            return self.model_overrides[role]
        model_id = self.model_id_for(role)
        missing = []
        if not model_id:
            missing.append(f"MODEL_{role.upper()}")
        if not self.api_key:
            missing.append("LEHMUS_API_KEY")
        if not self.api_base:
            missing.append("LEHMUS_API_BASE")
        if missing:
            raise ConfigError(
                "Missing configuration for live LLM runs: "
                + ", ".join(missing)
                + ". Copy .env.example to .env and fill in the values."
            )
        # Imported lazily so that offline code paths do not import LiteLLM.
        from google.adk.models.lite_llm import LiteLlm

        from talossihteeri.llm import RetryingLlm

        inner = LiteLlm(
            model=model_id,
            api_base=self.api_base,
            api_key=self.api_key,
            timeout=self.llm_timeout_s,
            # Retries are handled by RetryingLlm so that the policy (one retry
            # on timeout or HTTP 5xx) is explicit and testable.
            num_retries=0,
        )
        return RetryingLlm(inner=inner)


def _env(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def _env_number(name: str, default: float, cast: type) -> Any:
    raw = _env(name)
    if raw is None:
        return default
    try:
        value = cast(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc
    if value <= 0:
        raise ConfigError(f"{name} must be positive, got {raw!r}")
    return value


def _env_int_range(name: str, default: int, lo: int, hi: int | None) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if value < lo or (hi is not None and value > hi):
        upper = "" if hi is None else f"..{hi}"
        raise ConfigError(f"{name} must be in {lo}{upper or ' or more'}, got {raw!r}")
    return value


def load_settings(env_file: Path | None = None) -> Settings:
    """Load settings from the environment, reading `.env` if present.

    Values already set in the process environment win over `.env`.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - python-dotenv is pinned
        load_dotenv = None
    path = env_file or PROJECT_ROOT / ".env"
    if load_dotenv is not None and path.exists():
        load_dotenv(path, override=False)

    models = {role: m for role in ROLES if (m := _env(f"MODEL_{role.upper()}"))}
    return Settings(
        api_key=_env("LEHMUS_API_KEY"),
        api_base=_env("LEHMUS_API_BASE"),
        models=models,
        llm_timeout_s=_env_number("LLM_TIMEOUT_S", DEFAULT_LLM_TIMEOUT_S, float),
        max_llm_calls=_env_number(
            "MAX_LLM_CALLS_PER_RUN", DEFAULT_MAX_LLM_CALLS_PER_RUN, int
        ),
        telegram_bot_token=_env("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=_env("TELEGRAM_CHAT_ID"),
        tavily_api_key=_env("TAVILY_API_KEY"),
        web_max_results=_env_int_range(
            "WEB_MAX_RESULTS", DEFAULT_WEB_MAX_RESULTS, 1, 20
        ),
        web_max_chars=_env_int_range("WEB_MAX_CHARS", DEFAULT_WEB_MAX_CHARS, 0, None),
    )
