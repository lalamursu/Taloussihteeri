# Talossihteeri

A multi-agent system that explains why a watched stock moved. You keep a
watchlist with your own thresholds ("tell me if X moves more than N % within
D trading days"). When a stock crosses its threshold, four LLM agents built
with Google's Agent Development Kit (ADK) look for the likely causes, and
every cause in the final message cites its source.

The output is a best guess of the causes of a move that has already happened.
It is not investment advice: the system gives no recommendations, target
prices, valuations or predictions.

Final project for AI Engineering (IC00BD87), University of Oulu.
The full specification is in [SPEC.md](SPEC.md).

## How it works

```
CLI (scan | analyze | eval | smoke)
  -> Trigger (Python, no LLM): % change, index change, relative move -> Event
  -> ADK pipeline, one run per Event
       SequentialAgent "pipeline"
        |- ParallelAgent "research"                    Concurrent pattern
        |   |- news_agent          tool: search_news
        |   '- fundamentals_agent  tools: get_financials, get_corporate_events
        '- LoopAgent "review_loop" (max 3 rounds)      Reflection (generator-critic)
            |- writer_agent        at most 3 hypotheses, each citing evidence IDs
            '- critic_agent        checklist review; tool: exit_loop
  -> Validator + renderer (Python): drop rejected or invalid hypotheses,
     remove advice-like sentences, format the message
  -> Delivery: stdout (always), Telegram (optional)
```

Numbers (percent changes, index comparison, evidence window) are computed in
Python and given to the agents as facts. The validator checks that every cited
evidence ID exists and is dated inside the evidence window; the critic sees
those facts and the raw evidence. If the critic does not approve, the message
starts with "UNVERIFIED". Agent roles are described in
[docs/agents-table.md](docs/agents-table.md).

## Requirements

- Python 3.11 or newer
- For analyses with real models: access to Lehmus AI, which works only from
  the University of Oulu network or VPN, and a Lehmus API key
- Everything else (scan, tests, the sample data) runs offline

## Setup

```bash
git clone <repository-url>
cd <repository-directory>
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then edit .env
```

Settings in `.env` (see [.env.example](.env.example)):

| Variable | Meaning | Default |
|---|---|---|
| `LEHMUS_API_KEY` | Lehmus API key | required for LLM runs |
| `LEHMUS_API_BASE` | OpenAI-compatible base URL | `https://api.lehmus-ai.oulu.fi/v1` in the example |
| `MODEL_NEWS`, `MODEL_FUNDAMENTALS`, `MODEL_WRITER`, `MODEL_CRITIC` | Model per agent, LiteLLM format `openai/<model-id>` | required for LLM runs |
| `LLM_TIMEOUT_S` | Timeout per model request (one retry on timeout or HTTP 5xx) | 180 |
| `MAX_LLM_CALLS_PER_RUN` | Hard cap of model calls per analysis | 30 |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Optional Telegram delivery | unset |

`.env` is git-ignored. Never commit it.

## Commands

All commands: `python -m talossihteeri [--log-level LEVEL] <command> ...`
(`--help` on any command lists its options).

### scan: detect moves (no LLM)

```bash
python -m talossihteeri scan --from 2026-01-01 --to 2026-02-27
python -m talossihteeri scan --as-of 2026-01-13 --json
```

| Option | Meaning |
|---|---|
| `--watchlist PATH` | Watchlist YAML. Default `config/watchlist.yaml`, else `config/watchlist.example.yaml` |
| `--data DIR` | Fixture set. Default `data/fixtures/synthetic` |
| `--as-of DATE` | Evaluate the last trading day on or before DATE |
| `--from DATE --to DATE` | Replay every trading day in the range |
| `--json` | One JSON Event per line |

Expected output on the sample data:

```
TESTCO-20260113: TESTCO -7.63 % (2026-01-09 -> 2026-01-13), index TESTIDX -0.30 %, relative -7.33 pp, threshold 4.0 %
TESTCO-20260205: TESTCO +6.09 % (2026-02-03 -> 2026-02-05), index TESTIDX -0.20 %, relative +6.30 pp, threshold 4.0 %
TESTCO2-20260217: TESTCO2 -5.62 % (2026-02-16 -> 2026-02-17), index TESTIDX -5.00 %, relative -0.62 pp, threshold 5.0 %
```

### analyze: explain triggered moves (needs Lehmus)

```bash
python -m talossihteeri analyze --as-of 2026-01-13
python -m talossihteeri analyze --from 2026-01-01 --to 2026-02-27 --event-id TESTCO2-20260217
python -m talossihteeri analyze --as-of 2026-01-13 --deliver telegram
```

Takes the same options as `scan`, plus:

| Option | Meaning |
|---|---|
| `--event-id ID` | Analyse only this triggered event |
| `--deliver telegram` | Also send the message to `TELEGRAM_CHAT_ID` (stdout is always used) |

The data comes from the fixture files, so the analysis is offline from any
market data source; only the model calls need the network.

### eval: run the evaluation set (needs Lehmus)

```bash
python -m talossihteeri eval --fixture-set synthetic
python -m talossihteeri eval --ids SYN01 SYN03
```

| Option | Meaning |
|---|---|
| `--events PATH` | Event file. Default `data/eval/events.yaml` |
| `--fixtures-root DIR` | Directory holding the fixture sets. Default `data/fixtures` |
| `--fixture-set NAME` | Only events whose `fixture_set` is NAME |
| `--ids ID ...` | Only these evaluation ids |

### smoke: live check of the models

```bash
python -m talossihteeri smoke
```

Runs one text completion and one tool call per configured model. Prints
`SKIPPED` and exits 0 when `LEHMUS_API_KEY` is unset or the endpoint cannot be
reached (no VPN).

Exit codes: 0 success, 1 a run or delivery failed, 2 invalid input or
configuration.

## Output

Every analysis writes `runs/analyze_<timestamp>/`:

- `message.txt`: the rendered message
- `artifacts.json`: the full structured result (findings, every writer report
  and critic review, validator results, delivered hypotheses, cited evidence,
  counts and timing)
- `run_log.jsonl`: one JSON object per agent event (author, type, tool name
  and arguments, timing), secrets removed

An evaluation writes `runs/eval_<timestamp>/` with one subdirectory per event,
`summary.csv` (automatic metrics) and `labels.csv` (a template where humans
record whether the cause was identified). `runs/` is git-ignored.

## Tests

```bash
python -m unittest discover -s tests -t .
```

The tests need no network, VPN, API key or Telegram token. A scripted fake
model (a subclass of ADK's `BaseLlm`, in `tests/fake_model.py`) runs the real
agent tree, tools, review loop and `exit_loop` end to end on the synthetic
data. `tests/test_live.py` runs the live smoke check and is skipped
automatically without `LEHMUS_API_KEY` or VPN.

GitHub Actions runs the same offline tests on Python 3.11 and 3.12 for every
push and pull request (`.github/workflows/tests.yml`). No secrets are needed.

## Data

- `data/fixtures/synthetic/`: fictional companies TESTCO, TESTCO2 and index
  TESTIDX. Used by the tests and for demos. Contains a profit warning, an
  earnings release, a market-wide fall, a quiet control period and one news
  item dated after an event window (to test that nothing after the window is
  ever visible).
- `data/fixtures/real/`: real historical data collected by the team (empty
  until open decisions D1 and D2 are made). Format and copyright rule:
  [data/fixtures/real/README.md](data/fixtures/real/README.md).
- `data/eval/events.yaml`: evaluation events with labels.
- `config/watchlist.example.yaml`: example watchlist.

## Repository layout

```
talossihteeri/      the package: CLI, API, trigger, data sources, tools,
                    agents, pipeline, validator, renderer, delivery, eval
tests/              offline unit and end-to-end tests
config/             example watchlist
data/               fixtures and evaluation events
docs/               decision log, agents table, report notes
```

## Status and open decisions

Open decisions (SPEC.md section 13) use these interim defaults: fixture data
only (D1), synthetic evaluation events only (D2), model ids from `.env` (D3),
English output (D4), no optional M6 features (D5). See
[docs/decisions.md](docs/decisions.md).
