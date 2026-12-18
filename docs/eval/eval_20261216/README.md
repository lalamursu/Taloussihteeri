# Evaluation run 16.12.2026

First and only evaluation run on the real events (`data/eval/events.yaml`,
labels committed in f5b75c1 before the run). Run from `main` at 7ef3e18 with

```
python -m talossihteeri eval --fixture-set real --evidence web
```

Models: Gemma4 31B on Lehmus for all four agents, default sampling (see the
run-to-run variation limitation in `docs/report-notes.md`). Web search:
Tavily, allowlist `config/web_domains.yaml` plus each company's domains.

## Files

- `summary.csv`: automatic metrics per event (SPEC 14.2).
- `labels.csv`: human labels. Filled in by the team (see below).
- `messages/EVTxx.txt`: the message the system delivered for each analysed
  event (causes, confidence, source titles, dates and links).

Not included: `artifacts.json` and `run_log.jsonl` from `runs/`. They hold
the full texts of the web pages, which stay out of the repository
(SPEC 3.3). EVT15 and EVT16 are control periods: the trigger did not fire
(correctly), so there is no analysis and no message.

## How to fill in labels.csv

For each row, compare `expected_cause` (the team's label) with
`system_summary` and `system_claims` (and `messages/EVTxx.txt`):

- `cause_identified`: `yes` (the main cause is named correctly), `partly`
  (the cause is there but incomplete, wrongly weighted, or mixed with a
  wrong or old cause given as a cause), `no` (main cause missing or wrong).
  For EVT13 and EVT14 (market-wide), `yes` means the system said the move
  follows the market and gave no company-specific cause.
- `key_evidence_found`: pre-filled by the automatic match. Correct it to
  `yes` if the system found the same release under another address or in
  another language (check the links in the message).
- `note`: one line explaining the label.

Do not change the other columns. Keep the row order.

Label every row the same way. In the report, EVT01 (Tokmanni, a
development case) is shown separately from the headline numbers, and EVT10
(Componenta) carries the note that the company was seen during development
(docs/decisions.md).
