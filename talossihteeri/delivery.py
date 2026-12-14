"""Delivery to stdout (always) and Telegram (optional) (SPEC 4.1, M4).

Telegram: send-only, Bot API `sendMessage`, plain text, split at 4096
characters, only to TELEGRAM_CHAT_ID. The bot does not read incoming messages.
httpx is used because it is already a dependency of google-adk and litellm.

The bot token is part of the request URL, so it must never appear in logs or
error messages; all error texts are redacted.
"""

from __future__ import annotations

import logging
import sys
from typing import TextIO

import httpx

from talossihteeri.config import TELEGRAM_MAX_CHARS, Settings
from talossihteeri.render import split_message
from talossihteeri.runlog import redact

logger = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org"
TELEGRAM_TIMEOUT_S = 20.0


class DeliveryError(Exception):
    """Delivery failed. The message never contains secrets."""


def deliver_stdout(message: str, stream: TextIO | None = None) -> None:
    out = stream or sys.stdout
    out.write(message + "\n")
    out.flush()


def deliver_telegram(
    message: str,
    settings: Settings,
    client: httpx.Client | None = None,
) -> int:
    """Send the message to the configured chat. Returns the number of parts."""
    token, chat_id = settings.telegram_bot_token, settings.telegram_chat_id
    if not token or not chat_id:
        missing = [
            name
            for name, value in (
                ("TELEGRAM_BOT_TOKEN", token),
                ("TELEGRAM_CHAT_ID", chat_id),
            )
            if not value
        ]
        raise DeliveryError(
            "Telegram delivery is not configured: set " + " and ".join(missing)
            + " in .env"
        )
    parts = split_message(message, TELEGRAM_MAX_CHARS)
    url = f"{TELEGRAM_API}/bot{token}/sendMessage"
    own_client = client is None
    http = client or httpx.Client(timeout=TELEGRAM_TIMEOUT_S)
    try:
        for n, part in enumerate(parts, start=1):
            try:
                response = http.post(url, json={"chat_id": chat_id, "text": part})
            except httpx.HTTPError as exc:
                raise DeliveryError(
                    redact(f"Telegram request failed: {type(exc).__name__}: {exc}", [token])
                ) from None
            if response.status_code != 200:
                description = ""
                try:
                    description = str(response.json().get("description", ""))
                except ValueError:
                    pass
                raise DeliveryError(
                    redact(
                        f"Telegram rejected part {n}/{len(parts)}: HTTP "
                        f"{response.status_code} {description}".strip(),
                        [token],
                    )
                )
    finally:
        if own_client:
            http.close()
    logger.info("sent %d Telegram message part(s)", len(parts))
    return len(parts)
