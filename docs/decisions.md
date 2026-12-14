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

## Open decisions: interim defaults in use

| ID | Interim default in the code |
|---|---|
| D1 | Decided (Helsinki, see above). Fixture sources only; `providers/live.py` still raises NotImplementedError. No scraping. |
| D2 | Only synthetic events in `data/eval/events.yaml` (SYN01-SYN04). |
| D3 | Model ids read from `MODEL_NEWS`, `MODEL_FUNDAMENTALS`, `MODEL_WRITER`, `MODEL_CRITIC`; nothing hard-coded. Initial choice recorded above. |
| D4 | Output language English. |
| D5 | No M6 item implemented. |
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
