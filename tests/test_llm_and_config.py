"""Retry policy (SPEC 9.5) and configuration handling (SPEC 6.1)."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import litellm

from talossihteeri.config import ConfigError, Settings, load_settings
from talossihteeri.llm import LlmUnavailableError, RetryingLlm, is_retryable
from tests.fake_model import ScriptedLlm, text


def server_error():
    return litellm.InternalServerError("boom", llm_provider="openai", model="fake")


def collect(llm, request=None):
    async def go():
        return [r async for r in llm.generate_content_async(request, False)]

    return asyncio.run(go())


class RetryTests(unittest.TestCase):
    def test_classification(self):
        self.assertTrue(is_retryable(litellm.Timeout("t", model="m", llm_provider="openai")))
        self.assertTrue(is_retryable(server_error()))
        self.assertTrue(is_retryable(asyncio.TimeoutError()))
        self.assertFalse(is_retryable(ValueError("x")))
        self.assertFalse(
            is_retryable(litellm.BadRequestError("bad", model="m", llm_provider="openai"))
        )

    def test_retry_once_then_succeed(self):
        inner = ScriptedLlm(steps=[server_error(), text("ok")])
        responses = collect(RetryingLlm(inner=inner))
        self.assertEqual(responses[0].content.parts[0].text, "ok")
        self.assertEqual(len(inner.requests), 2)

    def test_two_failures_raise_clean_error(self):
        inner = ScriptedLlm(steps=[server_error(), server_error(), text("never")])
        with self.assertLogs("talossihteeri.llm", "WARNING"):
            with self.assertRaises(LlmUnavailableError):
                collect(RetryingLlm(inner=inner))
        self.assertEqual(len(inner.requests), 2)

    def test_non_retryable_is_not_retried(self):
        inner = ScriptedLlm(steps=[ValueError("bad request"), text("never")])
        with self.assertRaises(ValueError):
            collect(RetryingLlm(inner=inner))
        self.assertEqual(len(inner.requests), 1)


class ConfigTests(unittest.TestCase):
    def test_missing_live_config_is_clear(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ConfigError) as ctx:
                Settings().model_for("writer")
        message = str(ctx.exception)
        for name in ("MODEL_WRITER", "LEHMUS_API_KEY", "LEHMUS_API_BASE"):
            self.assertIn(name, message)

    def test_live_model_is_wrapped(self):
        settings = Settings(api_key="k", api_base="http://localhost:9", models={"writer": "openai/x"})
        model = settings.model_for("writer")
        self.assertIsInstance(model, RetryingLlm)
        self.assertEqual(model.model, "openai/x")

    def test_override_wins(self):
        fake = ScriptedLlm()
        self.assertIs(Settings(model_overrides={"critic": fake}).model_for("critic"), fake)

    def test_load_settings_reads_env_and_validates_numbers(self):
        env = {"LEHMUS_API_KEY": "secret-key", "MODEL_NEWS": "openai/a", "LLM_TIMEOUT_S": "60"}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, env, clear=True):
            settings = load_settings(Path(tmp) / "none.env")
            self.assertEqual(settings.models, {"news": "openai/a"})
            self.assertEqual(settings.llm_timeout_s, 60.0)
            self.assertEqual(settings.secrets(), ["secret-key"])
        with mock.patch.dict(os.environ, {"MAX_LLM_CALLS_PER_RUN": "many"}, clear=True):
            with self.assertRaises(ConfigError):
                load_settings(Path("/nonexistent/.env"))


if __name__ == "__main__":
    unittest.main()
