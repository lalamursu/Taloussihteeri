"""Model wrapper that applies the retry policy of SPEC 9.5.

Policy: one retry on a timeout or an HTTP 5xx error, then give up with
`LlmUnavailableError`. Other errors (for example 4xx) are not retried.

Verified against the installed packages: `google.adk.models.base_llm.BaseLlm`
(abstract `generate_content_async(llm_request, stream)` async generator) and
the exception classes in `litellm.exceptions` (Timeout, InternalServerError,
ServiceUnavailableError, BadGatewayError).
"""

from __future__ import annotations

import asyncio
import logging
from typing import AsyncGenerator

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse

logger = logging.getLogger(__name__)

try:
    import litellm

    # LiteLLM prints help banners to stdout on errors; the run log and the
    # CLI's own error message are enough.
    litellm.suppress_debug_info = True
except ImportError:  # pragma: no cover - litellm is pinned
    pass


class LlmUnavailableError(Exception):
    """The model endpoint failed even after the retry."""


def is_retryable(exc: BaseException) -> bool:
    """True for timeouts and HTTP 5xx errors."""
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return True
    try:
        import litellm.exceptions as lexc
    except ImportError:  # pragma: no cover - litellm is pinned
        lexc = None
    if lexc is not None and isinstance(
        exc,
        (
            lexc.Timeout,
            lexc.InternalServerError,
            lexc.ServiceUnavailableError,
            lexc.BadGatewayError,
        ),
    ):
        return True
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and status >= 500


class RetryingLlm(BaseLlm):
    """Delegates to `inner` and retries once on retryable errors."""

    inner: BaseLlm
    max_retries: int = 1

    def __init__(self, inner: BaseLlm, max_retries: int = 1) -> None:
        super().__init__(model=inner.model, inner=inner, max_retries=max_retries)

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        for attempt in range(self.max_retries + 1):
            try:
                # Non-streaming use only, so nothing is yielded twice on retry.
                async for response in self.inner.generate_content_async(
                    llm_request, stream
                ):
                    yield response
                return
            except Exception as exc:  # noqa: BLE001 - classified below
                if not is_retryable(exc):
                    raise
                if attempt >= self.max_retries:
                    raise LlmUnavailableError(
                        f"model {self.model} failed after {attempt + 1} "
                        f"attempts: {type(exc).__name__}"
                    ) from exc
                logger.warning(
                    "model %s: %s, retrying once",
                    self.model,
                    type(exc).__name__,
                )
