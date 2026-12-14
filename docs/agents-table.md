# Agents table

Content for the course pptx agents table. One row per LLM agent. The workflow
agents (SequentialAgent "pipeline", ParallelAgent "research", LoopAgent
"review_loop") are deterministic ADK containers, not LLM agents; they are
listed below the table.

| Agent | Purpose / responsibility | Inputs | Success / stop criteria | Capabilities (tools, skills, MCP) | External knowledge (e.g. RAG) | Memory | Guardrails |
|---|---|---|---|---|---|---|---|
| news_agent | Find news and company releases in the evidence window that could explain the price move. | Event facts computed in Python (ticker, window, % change, index change, evidence window). | Stops after its search(es) and one JSON findings reply (common Findings schema). At most 4 tool calls (enforced in the tool). "Nothing found" is a valid result. | Function tool `search_news(ticker, start_date, end_date)`; dates clamped to the evidence window; read-only. | Stored news and company releases (fixtures; title, date, source, URL, short team-written summary). No RAG. | None across runs. Within a run: its own tool calls (current turn only, `include_contents="none"`). Output to session state `news_findings`. | Cites only evidence IDs returned by the tool; no speculation; no advice or predictions; external text marked as untrusted data; no transfers to other agents. |
| fundamentals_agent | Report relevant quarterly figures and corporate events (earnings, guidance changes, profit warnings, insider transactions, dividends) in or just before the window. | Event facts computed in Python. | Same as news_agent. | Function tools `get_financials(ticker, as_of)`, `get_corporate_events(ticker, start_date, end_date)`; clamped to the evidence window; read-only. | Stored quarterly figures (with report dates) and corporate events (fixtures). No RAG. | As news_agent; output `fundamentals_findings`. | No own calculations, figures only as returned by tools; no valuation; cites only returned IDs; untrusted-data rule; no transfers. |
| writer_agent | Form at most 3 cause hypotheses, each citing evidence IDs, and revise them after the critic's review. | Event facts; findings of every registered research agent; all raw evidence items; in later rounds its previous report, the validator facts about it and the critic's review. | One JSON report per loop round. The loop ends when the critic approves (exit_loop) or after 3 rounds. "No company-specific cause found" is a valid, preferred answer when evidence is missing. | None (base version). | Only the evidence collected in this run. | Previous report and critic review are given in the instruction by the pipeline (per run only). Output `writer_report`. | Every claim must cite at least one evidence ID; IDs and dates are checked deterministically; no recommendations, valuations or predictions; must say so when the move matches the index; untrusted-data rule; no transfers. |
| critic_agent | Check each hypothesis against the raw evidence and decide whether the report can be delivered. | Event facts; the writer's report (not its reasoning); validator facts per hypothesis (IDs exist, dates in window, has citation); all raw evidence; research findings for reference; its own previous review. | Writes a checklist review (yes/partly/no, accept/reject per hypothesis). Calls `exit_loop` only when approve is true; approve only if every hypothesis is fully supported and valid and no advice is present, or no cause is claimed and the evidence has nothing relevant. | ADK built-in tool `exit_loop`. | Only the evidence collected in this run. | Its previous review is given in the instruction (per run only). | Checklist only, no scores; does not write the analysis; the final approval is re-checked in Python (approved only if its parsed review of the latest report approves); untrusted-data rule; no transfers. |

Workflow containers (no LLM): `pipeline` (SequentialAgent: research, then
review loop), `research` (ParallelAgent built from the research agent
registry; Concurrent pattern), `review_loop` (LoopAgent, max_iterations=3;
Reflection / generator-critic pattern).

Deterministic Python components around the agents: trigger (move detection),
EvidenceStore, validator (citations and dates), renderer with advice check,
delivery (stdout, Telegram).
