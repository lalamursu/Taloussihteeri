"""Evaluation on synthetic events with the fake model (M5 acceptance)."""

import asyncio
import csv
import tempfile
import unittest
from pathlib import Path

from talossihteeri.config import PROJECT_ROOT
from talossihteeri.eval import (
    LABEL_COLUMNS,
    SUMMARY_COLUMNS,
    EvalError,
    load_eval_events,
    run_eval,
)
from tests.fake_model import rule_fakes
from tests.helpers import quiet_logs, temp_settings

EVENTS = PROJECT_ROOT / "data" / "eval" / "events.yaml"


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


class EvalTests(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)

    def test_load_events(self):
        events = load_eval_events(EVENTS)
        synthetic = [e for e in events if e.fixture_set == "synthetic"]
        self.assertEqual([e.id for e in synthetic], ["SYN01", "SYN02", "SYN03", "SYN04"])

    def test_invalid_events_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.yaml"
            path.write_text("- id: X\n  ticker: TESTCO\n")
            with self.assertRaises(EvalError):
                load_eval_events(path)
            with self.assertRaises(EvalError):
                load_eval_events(Path(tmp) / "missing.yaml")

    def test_run_eval_on_synthetic_events(self):
        events = [e for e in load_eval_events(EVENTS) if e.fixture_set == "synthetic"]
        settings = temp_settings(self, model_overrides=rule_fakes(advice=True))
        out_dir = asyncio.run(run_eval(events, settings=settings))

        summary = read_csv(out_dir / "summary.csv")
        self.assertEqual(list(summary[0]), SUMMARY_COLUMNS)
        rows = {r["eval_id"]: r for r in summary}
        self.assertEqual(set(rows), {"SYN01", "SYN02", "SYN03", "SYN04"})
        for row in summary:
            self.assertEqual(row["trigger_correct"], "True", row)
            self.assertEqual(row["error"], "", row)
        self.assertEqual(rows["SYN04"]["fired"], "False")
        self.assertEqual(rows["SYN04"]["analysed"], "False")
        for eval_id in ("SYN01", "SYN02", "SYN03"):
            row = rows[eval_id]
            self.assertEqual(row["approved"], "True")
            self.assertEqual(row["approval_iteration"], "1")
            self.assertEqual(row["evidence_valid_share"], "1.0")
            # The fake writer always adds one advice sentence; it is counted.
            self.assertEqual(row["advice_violations"], "1")
            self.assertGreater(int(row["llm_calls"]), 0)
            event_dir = out_dir / eval_id
            for name in ("message.txt", "artifacts.json", "run_log.jsonl"):
                self.assertTrue((event_dir / name).exists(), name)
            self.assertNotIn("buy", (event_dir / "message.txt").read_text().lower())

        labels = read_csv(out_dir / "labels.csv")
        self.assertEqual(list(labels[0]), LABEL_COLUMNS)
        self.assertTrue(all(row["cause_identified"] == "" for row in labels))


if __name__ == "__main__":
    unittest.main()
