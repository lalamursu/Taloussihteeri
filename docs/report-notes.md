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
- The agents find the evidence themselves with web search (RAG): Tavily,
  restricted to Finnish financial media and release sites and to the
  evidence window. Hand-collected data is used only as evaluation ground
  truth.
- Out of scope: macroeconomic and peer analysis, email, asset classes other
  than stocks, running as a server, a live price source.

## Section 2: running the system and data

- Run instructions: see README.md (setup, `.env`, every command, offline run,
  tests, output location).
- Sample data in the repository: `data/fixtures/synthetic/` (fictional
  tickers TESTCO, TESTCO2, index TESTIDX; prices, news, quarterly figures,
  corporate events) and `config/watchlist.example.yaml`. It lets the whole
  system run offline from any data source.
- Real data: Nasdaq Helsinki prices in `data/fixtures/real/prices/`
  (trigger input; the team checked that Nasdaq's terms allow publishing
  them). The hand-found key evidence per event (title, date, URL only) is in
  `data/eval/events.yaml` and is never given to the agents.
- Web search: Tavily Search API (`TAVILY_API_KEY`), allowlist in
  `config/web_domains.yaml`. Page texts are read at run time and kept only
  in `runs/` (git-ignored).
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

- Web mode (real events): `search_web_news` (news_agent) and
  `search_releases` (fundamentals_agent), async function tools over the
  Tavily Search API. The agent writes the query; the tool fixes the date
  range to the evidence window and the sites to the allowlist, checks each
  result's publish date again (Tavily's date is an estimate of publication
  or last update) and drops undated, out-of-window and off-list results
  before the agent sees them. Kept results come with the full page text.
- Offline mode (tests, demo): `search_news`, `get_financials`,
  `get_corporate_events` (read-only function tools over the fixture files).
- `exit_loop` (ADK built-in).
- Tools clamp dates to the evidence window [window_start - 3 days,
  window_end], register every returned item under an evidence ID
  `<kind>:<TICKER>:<key>`, return errors as data, and allow at most 4 calls
  per research agent.

## Section 7: evaluation

- Event set: `data/eval/events.yaml`. Real events (6-10) with human labels are
  open decision D2; labels must be committed before the system is run on them.
  Currently only synthetic events SYN01-SYN04 (profit warning, earnings,
  market-wide move, control period).
- Real events are run once each with web search. Each has `key_evidence`
  (the release or article that shows the cause, found by hand). The metric
  "key evidence found" (yes / dropped / no, automatic URL or title match,
  confirmed by humans in `labels.csv`) separates search failures from
  reasoning failures without a second set of runs; "key evidence cited"
  shows whether the delivered report used it.
- Automatic metrics (`summary.csv`): trigger correctness, evidence validity of
  delivered hypotheses (and before dropping), advice-pattern matches before
  removal, approval and approval round, LLM calls and wall-clock time; in
  web mode also searches, results kept and dropped per reason (no date,
  after window, before window, off-list site), key evidence found and cited.
- Human metric (`labels.csv`): cause identified yes / partly / no with a note.
- First live check on a real event (2026-12-15, Tokmanni profit warning
  on 2026-11-05, case 1 of the team's list; not yet the labelled evaluation):
  the agents found the release on Cision and Inderes and news on HS and
  Iltalehti by themselves and named the guidance cut and its reasons; the
  critic approved in round 1; 6 LLM calls, 2 searches, 52 s.
- Second live check (2026-12-15, Componenta +8.55 % over 8.-15.12., move
  given by hand, no price file): the first run missed the STT Info release;
  after the fixes (short queries, STT Info on the allowlist, date from a
  publication stamp, advice check that keeps attributed analyst actions)
  the agents cited the 10.12.2026 release confirming the EUR 155 million
  Finnish Defence Forces order (high confidence) and OP's pick list
  (medium). The order itself had been announced as inside information on
  19.11.2026, outside the evidence window, so the confirmation is a
  doubtful cause of this move, and the critic accepted it anyway (see
  docs/decisions.md, correction of 15.12). Lessons for the report: web
  search coverage of small companies' releases is uneven; checks built for
  safety (date rule, advice check) need tuning against real cases; and the
  critic did not catch a cited release that repeats older news before the
  novelty rule (next item) was added. Tokmanni and Componenta were used to tune the system, so both are reported as
  development cases, separately from the headline evaluation numbers
  (docs/decisions.md, 15.12).
- Novelty rule (2026-12-15, before any evaluation run): in the Componenta
  check the critic had accepted the 10.12 confirmation with high confidence,
  although the order was first announced on 19.11. First version of the rule
  (only explicit repeat wording such as "as previously communicated") did not
  change the result: the release says the deal was "confirmed today" and
  dates the authorisation to 19 November. Second version (the text dates the
  same event before the window, or only confirms an earlier announcement):
  the claim named the 19.11 date and the 10.12 confirmation with medium
  confidence; OP's pick list, new in the window, stayed high. Tokmanni
  regression check: unchanged, high confidence, round 1. Componenta case 10
  of the evaluation set (19.11) stays in, with the note that the company was
  seen during development.
- Limitation of the novelty rule: the writer and critic can only see that
  news was known earlier when the cited text shows it (a publication date
  before the window, an earlier date for the same event, or wording such as
  "as previously communicated"). A follow-up release that does not mention
  the earlier announcement is treated as new. Both roles use the same test
  text (`NOVELTY_TEST` in `instructions.py`; idea from Juuso's
  `critic-repeat-check` branch, which proposed rejecting repeats outright).
- Limitation: Tavily's index does not hold every release; Nasdaq offers no
  public feed of company announcements with history (checked 15.12.).
- Limitation: run-to-run variation. The models run at Lehmus's default
  sampling settings and each evaluation event is run once. A probe on
  16.12.2026 (same short prompt sent several times) showed that Lehmus
  varies its answers at the default, ignores the `temperature` parameter
  (0 and 2 behaved like the default) and returns identical answers when a
  fixed `seed` is sent. A fixed seed was not adopted, so one run per event
  shows one possible outcome; web search results can also change between
  days.
- Results on real events: to be added after the evaluation run (DoD item).
- Offline test status: `python -m unittest discover -s tests -t .` runs 135
  tests (1 live test skipped without `LEHMUS_API_KEY`), all passing on
  2026-12-15. Web search is tested with a mocked HTTP transport and a fake
  search source, including an end-to-end run in which a result dated after
  the window never reaches any model. The scripted fake model runs the real ADK agent tree end to end
  for approve-on-first-round, reject-then-revise, max-iterations, LLM call
  cap and timeout cases.

## Section 11: safety and security

| Risk | Mitigation in the code |
|---|---|
| Prompt injection via news and web text | Web results only from allowlisted sites; agents cannot open URLs of their own choosing. External text sits between `<<<BEGIN EXTERNAL DATA ...>>>` / `<<<END EXTERNAL DATA>>>` markers (markers stripped from the data itself) and is labelled as data in every instruction; tools are read-only; the critic checks claims against raw evidence; uncited or invalid claims are dropped. |
| Investment advice | Non-goal in every instruction; the critic checks it; deterministic pattern lists (English and Finnish) remove advice sentences and count them for the evaluation. Direct advice and predictions are always removed; advice words attributed to an analyst or broker (a reported rating change) are kept, because such changes are real causes of moves. |
| Hallucinated causes | Mandatory evidence IDs; deterministic check that IDs exist and dates fall in the window; critic review; rejected and invalid hypotheses are dropped; "UNVERIFIED" prefix when the critic did not approve. |
| Look-ahead in evaluation | Every data source filters by `end` / `as_of`; tools clamp to the window; web results without a parseable publish date or dated after the window are dropped (dates converted to Helsinki time) and counted; tested. Residual risk: a page dated inside the window but edited later, and models that remember the event; reported as limitations. |
| Leaked secrets | `.env` git-ignored; the Tavily key is sent only in a request header and redacted like the others; `.env.example` placeholders only; secrets redacted from run logs and artifacts; the Telegram token (part of the URL) is redacted from error messages and httpx request logging is kept at WARNING. Human check of git history before submission. |
| Telegram misuse | Send-only, only to `TELEGRAM_CHAT_ID`; incoming messages are not read. |
| Copyright | Fixtures and `events.yaml` contain no full texts (title, date, URL only). Web page texts are read at run time and kept only in the git-ignored `runs/`. |
| Cost / runaway loops | Loop max 3 rounds; `MAX_LLM_CALLS_PER_RUN` (ADK RunConfig); per-request timeout with one retry; at most 4 tool calls per research agent (at most 8 Tavily searches, about 16 credits, per analysis). |

## Future work (after the course)

- Telegram bot with user management (own branch `telegram-bot`; decisions in the
  bot branch).
- Company website suggested automatically when a stock is added to the
  watchlist: one web search ("<company> investors"), the system proposes the
  domain and the user confirms it before it enters the watchlist. Not automatic
  without confirmation, because the domain list is a safety boundary: a domain
  taken straight from search results would let the web decide what is trusted,
  and the top result is often a media or broker page, not the company's own
  site. A natural place is the bot's "add stock" dialogue. The evaluation's key
  evidence metric shows how much a missing company domain matters.

## AI use

- The implementation was written with Claude Code (Anthropic) from SPEC.md.
  The team declares this in the report.
