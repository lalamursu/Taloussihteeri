# Decision log

Short entries: date, decision, reason. Human decisions go in the first
table. Open decisions are in SPEC.md section 13.

## Human decisions

| Date | Decision | Reason |
|---|---|---|
| 2026-12-14 | D1: market is Nasdaq Helsinki. Data is collected by hand into `data/fixtures/real/`; no live data source is implemented. | Material events are mandatory stock exchange releases (MAR), the team can judge Finnish news, and models are less likely to remember Helsinki companies than large US companies. Sources may be in Finnish; English release versions are preferred where they exist. |
| 2026-12-14 | Price data downloaded from Nasdaq may be committed to the public repository under `data/fixtures/real/`. | The team checked the terms of use. |
| 2026-12-14 | D3 (initial): all four agents use Gemma4 31B (`openai/jwwqblcgkizlhxjjbkcp`). May be revisited, e.g. a different model for the critic. | Worked with tool calling in the team's earlier assignment; passed the live smoke check and three live analyses on 2026-12-14. |
| 2026-12-14 | Add a GitHub Actions workflow that runs the offline tests on Python 3.11 and 3.12 (`.github/workflows/tests.yml`). | Catches breakage on every push; needs no secrets because the live test skips itself. |
| 2026-12-15 | Agents get their evidence from external web search (retrieval-augmented generation). Hand-collected real data is evaluation ground truth only and is never given to the agents. Prices for the trigger still come from the Nasdaq CSV files. | Finding the evidence is part of the task; agents that read the team's own curated material would only be tested on reasoning. Decided by Lauri. |
| 2026-12-15 | D1 (data source): Tavily Search API for news and stock exchange releases, behind a new provider. Comparison in `docs/data-sources.md`. | Publish-date range filter, hard domain filter, 1,000 free searches a month. |
| 2026-12-15 | Web search is limited to a domain allowlist in a config file (Finnish financial media, release distributors) plus the company's own domain(s) per watchlist item. | Less noise and a smaller prompt-injection surface. |
| 2026-12-15 | Search results without a parseable publish date, or dated after the window end, are dropped; drops are logged with the reason and counted in evaluation. | Prevents look-ahead: a later article could reveal the answer. Same rule as the fixture provider. |
| 2026-12-15 | fundamentals_agent also uses web search (releases: interim reports, profit warnings, guidance, insider transactions, dividends) instead of hand-collected figures. | Keeps hand-collected data out of the agents' input. |
| 2026-12-15 | Evaluation: each real event is run once with web search. An extra metric records whether the search found the key evidence the team labelled (automatic URL/title match, humans confirm unclear cases). | Separates search failures from reasoning failures without a second set of Lehmus runs. |
| 2026-12-15 | D5: M6 d approved in this limited form (web search for evidence only; no live price source, no scheduling). Cut-off: if it does not work by Wednesday 16.12 evening, it is left out and described in the report as future work. Feature freeze Thursday 17.12 stands. | Four days to the deadline. |
| 2026-12-15 | Agents read the full text of the web results (Tavily `include_raw_content`), not only snippets. Texts are kept only in `runs/`. If runs are too slow, a setting limits the text length or lets the agent choose what to read. | Releases are short and the cause is often only in the body text; runs are stored locally, so copyright is not a concern. Decided by Lauri. |
| 2026-12-15 | SPEC updated to version 1.2 for the above. Work happens on branch `web-search`, created from `main`; the Telegram bot stays post-course work on `telegram-bot`. | SPEC stays the single source of truth; unfinished work stays out of the submission branch. |
| 2026-12-15 | Development cases: the Tokmanni (5.11) and Componenta (8.-15.12) live checks were used to tune the system. Tokmanni stays in the evaluation set but is reported separately as a development case and left out of the headline numbers; the same applies to the Componenta 8.-15.12 run. | SPEC 14.1 requires labels before any run; these were run and tuned on first. Decided by the team. |
| 2026-12-15 | Case 10 (Componenta 19.11) is kept. Case 10 has not been run. The report notes that the company was seen during development: the live test on 8.-15.12 read the 10.12 release that refers to the 19.11 order, and adding `sttinfo.fi` to the allowlist and the date-from-text change came from that test. | The test was a different event and the tuning was general, but the overlap is disclosed. STT Info is a general Finnish release distributor and belongs on the list anyway. Decided by the team. |
| 2026-12-15 | Type C (market-wide): for each day pick a large stock whose relative move is under half of its own move, and set a lower `threshold_pct` (e.g. 2.5 %) for that event. If none is found by 16.12, type C is dropped and listed as a limitation. | The original candidates moved 2-5x the index. The threshold is chosen after seeing the move; it only decides whether the agents run, and the report says so. Decided by the team. |
| 2026-12-15 | Cases 4 and 18 (Hiab) are merged into one event. The buyback announcement (22.10, 18:35) is named in `expected_cause` and judged by hand in the `labels.csv` note; no new field before the feature freeze. | Each entry is a separate analysis, so the same move would be counted twice. Decided by the team. |
| 2026-12-15 | Exel Composites: only case 8 (4.11) is kept; case 11 is dropped. | One case per company; follows the checked case list. Decided by Juuso. Replaces an earlier entry of the same day that kept case 11 (24.9) instead. |
| 2026-12-15 | Case 19 (Nokia 13.11) is dropped. | The cause is inferred, not stated by a source. Decided by the team. |
| 2026-12-15 | Type C stocks: Neste (NESTE) for 20.11 (-5.87 %, OMXH25 -3.04 %, relative -2.84 pp; default threshold 5.0) and Elisa (ELISA) for 26.11 (+2.10 %, OMXH25 +2.18 %, relative -0.09 pp; `threshold_pct` 2.0). Closes the type C decision above. | Both pass the relative-move rule on Nasdaq closes; team members found no company news in the evidence windows (Neste 16.-20.11, Elisa November). Neste fell about twice as much as the index and drifted lower all week, so it is a weak market-wide case; the report says so. Elisa is also control case 16 (31.7-14.8). Rejected: Nokia and Bittium (moved far more than the index), Metso (fails the rule on 20.11; release on 18.11; tender offer running on 26.11), Wärtsilä for 26.11 (press release on 25.11 inside the window). The 2.0 threshold is set after seeing the move; it only decides whether the agents run. Decided by the team. |
| 2026-12-15 | Novelty rule for writer and critic: if the cited news was published before the price window, its text dates the same event before the window, or it only confirms an earlier announcement ("as previously communicated", "authorised on ..."), the claim says so and confidence is at most "medium"; otherwise the critic marks evidence support at most "partly". Added before any evaluation run; the instructions are not changed after the first run. | In the Componenta live test (8.-15.12.) the critic accepted, with high confidence, a release that only confirmed an order announced on 19.11. A repeat is still reported, not rejected, because a follow-up release can be real news. Decided by Lauri. |
| 2026-12-16 | The alternative rule on branch `critic-repeat-check` (reject a claim that rests on repeated news) is not merged; the soft novelty rule above stays. Its shared-constant structure (`NOVELTY_TEST`) and the limitation note are taken over; the rendered prompts are unchanged. | A confirmation can still move the price, and a rule based only on explicit repeat wording did not change the Componenta result in the live check. Decided by Lauri. |
| 2026-12-16 | Key evidence title match widened before the first evaluation run: a key title of at least four words also matches inside a longer result title ("<title> | Kauppalehti", "Company Oyj: <title>"), and a result title cut with "..." matches when the key title starts with its words (at least four). SPEC 14.2 updated. | With exact matching, three of the six copies of the Tokmanni release kept in the live run (Kauppalehti and Cision, which add a suffix) did not match; after the change all six do, and the truncated STT Info title of the Componenta release matches too. Humans still confirm unclear cases in `labels.csv`. Decided by Lauri. |
| 2026-12-16 | Evaluation results are kept in the repository under `docs/eval/<run>/`: `summary.csv`, `labels.csv` (filled in by the team) and each event's delivered message. `artifacts.json` and `run_log.jsonl` stay in the git-ignored `runs/`, because they hold full web page texts. Prompts and settings are not changed after the first evaluation run (16.12.2026); only bugs are fixed, recorded here, and the affected events re-run. | The team labels the results through GitHub, and readers of the report can check the figures. Decided by Lauri. |

## Open decisions: interim defaults in use

| ID | Interim default in the code |
|---|---|
| D1 | Decided (Helsinki; Tavily web search, see above). Implemented as `--evidence web` (offline-tested; live run pending the Tavily key). Default stays `--evidence fixture`. No live price source; no scraping. |
| D2 | Only synthetic events in `data/eval/events.yaml` (SYN01-SYN04). Real cases are being checked; decisions on the case list are recorded above (15.12). |
| D3 | Model ids read from `MODEL_NEWS`, `MODEL_FUNDAMENTALS`, `MODEL_WRITER`, `MODEL_CRITIC`; nothing hard-coded. Initial choice recorded above. |
| D4 | Output language English. |
| D5 | M6 d approved in limited form (see above); no other M6 item. |
| D6 | Pattern named "Reflection (generator-critic)". |

## Technical verification notes (2026-12-13)

Checked against the installed packages (google-adk 2.14.1, litellm 1.109.1,
the versions that worked in the team's earlier assignment), by reading their
source under `.venv/lib/python3.12/site-packages/`.

- **Instruction providers.** `LlmAgent.canonical_instruction` returns
  `bypass_state_injection=True` when `instruction` is a callable, so
  `{...}` in our instructions (JSON examples) is not treated as state
  templating. String instructions would be templated. All agents use
  callables (`talossihteeri/instructions.py`).
- **Transfers disabled.** `disallow_transfer_to_parent=True` and
  `disallow_transfer_to_peers=True` on every LlmAgent. The fake-model test
  confirms no `transfer_to_agent` tool is offered to any agent.
- **output_schema not used.** Agents return JSON text that is parsed
  tolerantly (`validation.py`).
- **exit_loop.** `google.adk.tools.exit_loop` (module
  `google/adk/tools/exit_loop_tool.py`) sets `actions.escalate`, which ends the
  LoopAgent.
- **output_key with exit_loop.** ADK saves `output_key` only for a final
  text-only response. A critic reply that contains both the review JSON and
  the `exit_loop` call is therefore not stored under `critic_review`. The
  pipeline captures each agent's text with a plugin (`RunTracker` in
  `pipeline.py`) and does not rely on `output_key` for the critic.
- **include_contents="none".** All four agents get their inputs through the
  instruction. With this setting ADK still adds the last message of the
  previous agent as quoted context: the critic sees the writer's report text
  (only the report; the writer has no tools and no reasoning turns), and the
  writer sees the last research agent's findings, which are also in its
  instruction. This matches SPEC 9.4.
- **Workflow agents deprecated.** `SequentialAgent`, `ParallelAgent` and
  `LoopAgent` are marked deprecated in ADK 2.x in favour of `Workflow`, but
  work. They are required by the design (SPEC 4.1), so the
  DeprecationWarning is filtered where they are created.
- **Plugins.** The Runner `plugins=` argument is deprecated in 2.x; the plugin
  is passed through `google.adk.apps.App`.
- **LLM call cap.** `RunConfig.max_llm_calls` exists and raises
  `LlmCallsLimitExceededError`; it is set from `MAX_LLM_CALLS_PER_RUN`. The
  plugin also counts calls for the result.
- **Retry policy.** LiteLLM's own retries are turned off (`num_retries=0`);
  `RetryingLlm` (`talossihteeri/llm.py`) retries once on timeout or HTTP 5xx.
  LiteLLM reports a refused connection as `InternalServerError` (500), so it
  is also retried once.
- **Transitive dependencies.** PyYAML, httpx, pydantic and python-dotenv are
  already required by google-adk/litellm (checked with `pip show`); they are
  pinned in `requirements.txt` because the code imports them directly. No new
  dependency was added.
- **LiteLLM model string.** `openai/<model-id>` with
  `LEHMUS_API_BASE=https://api.lehmus-ai.oulu.fi/v1`, the format used in the
  team's earlier assignment configuration. Verified live on 2026-12-14:
  `smoke` passed (text and tool call), and `analyze` on the three synthetic
  events (TESTCO-20260113, TESTCO-20260205, TESTCO2-20260217) was approved
  by the critic in the first round, 6 LLM calls and 20-52 s each. The critic
  returned the review text and the `exit_loop` call in one response, as
  the instruction asks. The reject-then-revise path has only been exercised
  with the fake model so far.

## Web search verification notes (2026-12-15)

- **Tavily API.** Read from Tavily's documentation on 2026-12-15
  (docs.tavily.com: search endpoint, API credits): `POST
  https://api.tavily.com/search`, bearer key; `start_date`/`end_date`
  (YYYY-MM-DD) filter by publish date; `include_published_date` adds
  `published_date` (Tavily's estimate of publication or last update, RFC 822
  form, may be null); `include_domains` is a hard filter by default (max
  300); `include_raw_content` returns the page text in the same request, no
  extra credit documented; basic search costs 1 credit; `max_results` 0-20.
  Verified live on 2026-12-15 (see below).
- **Own date check.** `filter_by_published_date` is not used: the provider
  drops undated and out-of-window results itself, so the drops can be
  counted per reason. Publish times with a zone are converted to
  Europe/Helsinki before taking the date (a release at 00:30 Helsinki time
  is 22:30 UTC the previous day).
- **Async tools.** The web tools are `async def`: ADK 2.14.1 awaits
  coroutine functions (`google/adk/tools/function_tool.py`), so a slow
  search in one research agent does not block the other.
- **Dropped results are never shown to agents**, only counted; a title
  dated after the window could reveal the answer. Tested end to end.
- **Full texts to writer and critic.** They get the full text of web
  results cited in the research findings or in the current report, and the
  title, date, URL and snippet of the rest (`EvidenceKind.brief_fn`), to keep
  prompts bounded without hiding the cited sources.

- **Live verification (2026-12-15).** `smoke` passed for the model and
  for one web search. Probing real Helsinki cases showed: `topic: news`
  finds almost no Finnish sources (so `general` is used); with
  `include_domains`, many allowlisted pages come back without
  `published_date` and `raw_content` although an unrestricted search
  returns both for the same pages; `include_domains_mode: prefer` behaves
  the same. Tavily's extract endpoint returned the date and text for all
  six such pages in a test, so the provider now completes missing dates
  and texts with one extract call per search; pages it cannot date are
  still dropped. One page dated a day after the event was correctly
  dropped. A full `--evidence web` analysis of the synthetic TESTCO event
  (no such company exists) found nothing relevant and said so; one of a
  real profit warning (Tokmanni, 2026-11-05) found the release and news
  coverage and named the cause correctly.
- **CLI log noise.** ADK logs a full traceback at ERROR level when a model
  call fails although the pipeline reports the error in one line; the CLI
  shows ADK's own logs only with `--log-level DEBUG` (SPEC 9.5).
- **Allowlist.** `salkunrakentaja.fi` added (cited in the team's case
  list). STT stories also appear in regional papers (for example sss.fi,
  aamulehti.fi, kaleva.fi), and releases on `inderes.dk`; the team decides
  whether to add them.

## Changes after live tests (2026-12-15, night)

Tested on two real cases: Tokmanni 2026-11-05 (profit warning) and
Componenta 2026-12-08..15 (+8.55 %, move given by Lauri, no price file).

- **Short queries.** The agents first stuffed six keywords into one query
  and got other companies' profit warnings. The instructions now ask for
  the company name alone first, then the name plus one or two words, and to
  ignore other companies; the name is used without its legal form
  ("Componenta Oyj" -> "Componenta").
- **`sttinfo.fi` added** to the release allowlist: Componenta publishes
  through STT Info, and its key release was found only after this.
- **Date from a publication stamp (SPEC 7.6 amended).** STT Info release
  pages have no date metadata even after extract, but print the stamp under
  the title ("10.12.2026 14:00:00 EET"). Undated allowlisted pages now take
  the date from a stamp with a time in the first 600 characters of the text
  (`date_from_text`); dates without a time (often dates mentioned in the
  text) are not used. Look-ahead risk: a page whose first timed stamp is
  not its publication time; the share of such results is reported in
  evaluation (`web_kept_dated_from_text`). The team should review this.
- **Advice check and analyst actions (SPEC 8.5 amended).** The check
  removed "OP analysts included Componenta in their list of recommended
  stocks" because of the word "recommended", so the only cause found was
  dropped. Analyst rating and target price changes are common causes of
  moves in Helsinki. Advice words are now kept when the sentence attributes
  them to an analyst, broker or rating change; direct advice in the
  system's voice and predictions are always removed. Writer and critic
  instructions say the same. The team should review the pattern lists in
  `render.py`.
- **Result.** Componenta: the agents cited the STT Info release of
  10.12.2026 confirming a EUR 155 million order from the Finnish Defence
  Forces (high confidence) and OP's small-cap pick list (medium). Tokmanni
  still correct after the changes.
- **Correction (2026-12-15, evening).** The order was first announced as
  inside information on 19.11.2026 (case 10 in the team's case list),
  outside the 8.-15.12 evidence window; the 10.12 release only confirmed
  the deal. A confirmation of news that had been public for three weeks is
  a doubtful cause of the 8.-15.12 move, yet the critic accepted it with
  high confidence. Confirmed against the run's `artifacts.json`
  (`runs/analyze_20261215_012113/`, kept locally by a team member): the
  cited release itself says the Defence Forces were authorised to place
  the order on 19 November 2026 and "As previously communicated". The move
  was given by hand (no price file), so the trigger was not exercised
  either.
- **Nasdaq feed (not done).** Nasdaq's public RSS feeds carry exchange
  notices and Nasdaq's own news, not company announcements, with no history
  or documented terms (details in `docs/data-sources.md` 2.2). Reading
  releases from Nasdaq would need the undocumented backend of its news
  pages or a licensed product; neither is used without permission.

## Implementation choices within the spec

- `--sequential-research` is not implemented (SPEC 9.5: only if Lehmus rate
  limits are observed).
- Approval is decided deterministically from the last critic review: the
  analysis is "approved" only if the critic's parsed review of the latest
  writer report has `approve: true` and the run had no error. Calling
  `exit_loop` alone does not count as approval.
- The advice check runs on model-written text only (summary, claims, market
  context), not on source titles, which are external data.
- `get_financials` returns only figures whose report date is inside the
  evidence window (SPEC 8.2: tools only query within the window).
- A small module `talossihteeri/llm.py` (retry wrapper) was added beside the
  layout of SPEC 5.
