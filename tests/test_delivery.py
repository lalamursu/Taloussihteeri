"""Telegram delivery with a mocked HTTP transport (no network)."""

import json
import unittest

import httpx

from talossihteeri.config import Settings
from talossihteeri.delivery import DeliveryError, deliver_telegram

TOKEN = "123456:FAKE-TOKEN"


def settings(**kw):
    base = {"telegram_bot_token": TOKEN, "telegram_chat_id": "42"}
    return Settings(**{**base, **kw})


class TelegramTests(unittest.TestCase):
    def client(self, status=200, body=None):
        self.sent = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.sent.append(request)
            return httpx.Response(status, json=body or {"ok": status == 200})

        return httpx.Client(transport=httpx.MockTransport(handler))

    def test_sends_parts_only_to_configured_chat(self):
        message = "\n".join("x" * 100 for _ in range(100))  # about 10 000 characters
        parts = deliver_telegram(message, settings(), client=self.client())
        self.assertEqual(parts, 3)
        for request in self.sent:
            self.assertTrue(request.url.path.endswith("/sendMessage"))
            payload = json.loads(request.content)
            self.assertEqual(payload["chat_id"], "42")
            self.assertLessEqual(len(payload["text"]), 4096)

    def test_missing_configuration(self):
        with self.assertRaises(DeliveryError) as ctx:
            deliver_telegram("hi", settings(telegram_bot_token=None))
        self.assertIn("TELEGRAM_BOT_TOKEN", str(ctx.exception))
        with self.assertRaises(DeliveryError) as ctx:
            deliver_telegram("hi", settings(telegram_chat_id=None))
        self.assertIn("TELEGRAM_CHAT_ID", str(ctx.exception))

    def test_rejection_message_never_contains_token(self):
        client = self.client(status=401, body={"ok": False, "description": f"bad token {TOKEN}"})
        with self.assertRaises(DeliveryError) as ctx:
            deliver_telegram("hi", settings(), client=client)
        self.assertIn("HTTP 401", str(ctx.exception))
        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_network_error_never_contains_token(self):
        def handler(request):
            raise httpx.ConnectError(f"cannot connect to {request.url}")

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with self.assertRaises(DeliveryError) as ctx:
            deliver_telegram("hi", settings(), client=client)
        self.assertNotIn(TOKEN, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
