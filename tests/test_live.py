"""Live check against Lehmus (SPEC 11). Skipped automatically when
LEHMUS_API_KEY is unset or the endpoint is unreachable (no VPN)."""

import asyncio
import unittest

from talossihteeri import api
from talossihteeri.config import load_settings


class LiveSmokeTest(unittest.TestCase):
    def test_smoke(self):
        settings = load_settings()
        if not settings.api_key:
            self.skipTest("LEHMUS_API_KEY is not set")
        report = asyncio.run(api.smoke(settings))
        if report["status"] == "skipped":
            self.skipTest(report["reason"])
        self.assertEqual(report["status"], "ok", report)


if __name__ == "__main__":
    unittest.main()
