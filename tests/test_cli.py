"""Command line interface (M0, M1 acceptance). No network, no .env."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from talossihteeri.__main__ import main
from talossihteeri.config import Settings
from tests.helpers import quiet_logs


def run_cli(*argv, settings=None):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch("talossihteeri.__main__.load_settings", return_value=settings or Settings()):
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(list(argv))
            except SystemExit as exc:  # argparse --help / usage errors
                code = exc.code
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)

    def test_help(self):
        code, out, _ = run_cli("--help")
        self.assertEqual(code, 0)
        for command in ("scan", "analyze", "eval", "smoke"):
            self.assertIn(command, out)

    def test_scan_prints_expected_events(self):
        code, out, _ = run_cli("scan", "--from", "2026-01-01", "--to", "2026-02-27")
        self.assertEqual(code, 0)
        self.assertIn("TESTCO-20260113: TESTCO -7.63 %", out)
        self.assertIn("TESTCO-20260205", out)
        self.assertIn("TESTCO2-20260217", out)

    def test_scan_json_and_no_events(self):
        code, out, _ = run_cli("scan", "--as-of", "2026-01-13", "--json")
        self.assertEqual(code, 0)
        self.assertIn('"event_id":"TESTCO-20260113"', out)
        code, out, _ = run_cli("scan", "--as-of", "2026-01-28")
        self.assertIn("No moves crossed", out)

    def test_scan_argument_errors(self):
        code, _, err = run_cli("scan")
        self.assertEqual(code, 2)
        self.assertIn("--as-of", err)
        code, _, _ = run_cli("scan", "--as-of", "13.1.2026")
        self.assertEqual(code, 2)

    def test_invalid_watchlist_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "w.yaml"
            path.write_text("items:\n  - ticker: X\n    threshold_pct: -1\n    window_days: 1\n")
            code, _, err = run_cli("scan", "--watchlist", str(path), "--as-of", "2026-01-13")
        self.assertEqual(code, 2)
        self.assertIn("threshold_pct", err)

    def test_analyze_without_model_config_is_clean(self):
        code, _, err = run_cli("analyze", "--as-of", "2026-01-13")
        self.assertEqual(code, 2)
        self.assertIn("LEHMUS_API_KEY", err)
        self.assertNotIn("Traceback", err)

    def test_telegram_without_token_fails_before_llm(self):
        code, _, err = run_cli("analyze", "--as-of", "2026-01-13", "--deliver", "telegram")
        self.assertEqual(code, 1)
        self.assertIn("TELEGRAM_BOT_TOKEN", err)
        self.assertNotIn("Traceback", err)

    def test_smoke_skips_without_key(self):
        code, out, err = run_cli("smoke")
        self.assertEqual(code, 0)
        self.assertIn("SKIPPED", err)


if __name__ == "__main__":
    unittest.main()
