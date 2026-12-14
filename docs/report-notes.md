# Report notes

Facts for the course report, collected while building the system. The team
writes the report itself; the reflection section is written without AI and is
not covered here.

SPEC.md names three template sections by number: section 2 (run instructions
and data), section 7 (evaluation) and section 11 (safety and security). The
other headings below are topics; the team maps them to the template's
sections 1-11.

## Problem and purpose

- The user keeps a watchlist of stocks with personal thresholds ("tell me if
  X moves more than N % within D trading days").
- When a watched stock crosses its threshold, the system explains the most
  likely causes of the move, each backed by a cited source, and delivers the
  explanation to the command line and optionally Telegram.
- The output is a best guess of the causes of a move that has already
  happened. It is not investment advice: no recommendations, target prices,
  valuations or predictions.
- Out of scope: macroeconomic and peer analysis, email, asset classes other
  than stocks, running as a server, live data (open decision D1).

## Section 2: running the system and data

- Run instructions: see README.md (setup, `.env`, every command, offline run,
  tests, output location).
- Sample data in the repository: `data/fixtures/synthetic/` (fictional
  tickers TESTCO, TESTCO2, index TESTIDX; prices, news, quarterly figures,
  corporate events) and `config/watchlist.example.yaml`. It lets the whole
  system run offline from any data source.
- Real fixtures (team-collected) go into `data/fixtures/real/`; only title,
  date, source, URL and a short team-written summary are stored (copyright).
- LLM access: Lehmus AI (OpenAI-compatible) through LiteLLM; needs the
  university network or VPN.

## Architecture and orchestration pattern

- Framework: Google Agent Development Kit (ADK) 2.14.1 with LiteLLM 1.109.1.
- Four LLM agents: news_agent, fundamentals_agent, writer_agent, critic_agent
  (see docs/agents-table.md).
- Pattern: a sequential pipeline containing a Concurrent stage and a
  Reflection (generator-critic) loop (open decision D6 on naming).
  - Concurrent: the two research tasks are independent, so an ADK
    ParallelAgent runs both. Both always run; with two specialists there is no
    routing decision worth giving to an LLM (Lecture 4, slide 91).
  - Reflection: a LoopAgent (max 3 rounds) runs writer then critic; the critic
    ends the loop with `exit_loop` when it approves. The critic exists because
    a single synthesis step on 26-35B models produces unsupported claims.
  - An earlier 8-agent hierarchy (seniors, board, coordinator) was rejected:
    those layers only rewrite text, adding cost and grounding drift (Lecture 4,
    slides 91-92).
- Deterministic parts (no LLM): trigger, EvidenceStore, validator, renderer
  with advice check, delivery. R2 interpretation (team): a deterministic
  trigger is acceptable because the analysis itself is done by agents.
- Design principles: the critic sees raw evidence, not only the writer's
  text; all numbers are computed in Python and given as facts; checklist
  instead of scores; facts the agents cannot see reliably (do cited IDs exist,
  are their dates inside the window) are computed and injected; every loop,
  call count and request time is bounded.
- Extensibility: research agents come from a registry (`registry.py`); evidence
  kinds are registered (`evidence.py`); data sources are one protocol per
  domain (`providers/base.py`). A new research agent needs a source, an
  evidence kind, tools, a factory and one registry entry.
- Known limitation: all raw evidence goes to the writer and the critic, so
  their context grows with every added research agent. Fine for two or three
  agents; beyond that, evidence selection or per-domain critics are needed.
- Front ends go through `api.py` (`analyze_event`, `scan`); results are a
  structured `AnalysisResult`, serialised to `runs/<run>/artifacts.json`.

## Tools

- `search_news`, `get_financials`, `get_corporate_events` (read-only function
  tools over the data sources), `exit_loop` (ADK built-in).
- Tools clamp dates to the evidence window [window_start - 3 days,
  window_end], register every returned item under an evidence ID
  `<kind>:<TICKER>:<key>`, return errors as data, and allow at most 4 calls
  per research agent.

## Section 7: evaluation

- Event set: `data/eval/events.yaml`. Real events (6-10) with human labels are
  open decision D2; labels must be committed before the system is run on them.
  Currently only synthetic events SYN01-SYN04 (profit warning, earnings,
  market-wide move, control period).
- Automatic metrics (`summary.csv`): trigger correctness, evidence validity of
  delivered hypotheses (and before dropping), advice-pattern matches before
  removal, approval and approval round, LLM calls and wall-clock time.
- Human metric (`labels.csv`): cause identified yes / partly / no with a note.
- Results on real events: to be added after the evaluation run (DoD item).
- Offline test status: `python -m unittest discover -s tests -t .` runs 102
  tests (1 live test skipped without `LEHMUS_API_KEY`), all passing on
  2026-12-13. The scripted fake model runs the real ADK agent tree end to end
  for approve-on-first-round, reject-then-revise, max-iterations, LLM call
  cap and timeout cases.

## Section 11: safety and security

| Risk | Mitigation in the code |
|---|---|
| Prompt injection via news text | External text sits between `<<<BEGIN EXTERNAL DATA ...>>>` / `<<<END EXTERNAL DATA>>>` markers (markers stripped from the data itself) and is labelled as data in every instruction; tools are read-only; the critic checks claims against raw evidence; uncited or invalid claims are dropped. |
| Investment advice | Non-goal in every instruction; the critic checks it; a deterministic pattern list (English and Finnish) removes matching sentences and counts them for the evaluation. |
| Hallucinated causes | Mandatory evidence IDs; deterministic check that IDs exist and dates fall in the window; critic review; rejected and invalid hypotheses are dropped; "UNVERIFIED" prefix when the critic did not approve. |
| Look-ahead in evaluation | Every data source filters by `end` / `as_of`; tools clamp to the window; tested. |
| Leaked secrets | `.env` git-ignored; `.env.example` placeholders only; secrets redacted from run logs and artifacts; the Telegram token (part of the URL) is redacted from error messages and httpx request logging is kept at WARNING. Human check of git history before submission. |
| Telegram misuse | Send-only, only to `TELEGRAM_CHAT_ID`; incoming messages are not read. |
| Copyright | Fixtures contain no full texts. |
| Cost / runaway loops | Loop max 3 rounds; `MAX_LLM_CALLS_PER_RUN` (ADK RunConfig); per-request timeout with one retry; at most 4 tool calls per research agent. |

## AI use

- The implementation was written with Claude Code (Anthropic) from SPEC.md.
  The team declares this in the report.
