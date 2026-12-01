# Architecture

CompanyLens turns a company name or number into a cited first-pass due-diligence report.

```
Browser (static UI, SSE) ──► FastAPI ──► gate ──► LangGraph agent ──► tools ──► Companies House / FCA / sanctions list / GDELT
                                          │            │                 ▲
                                          │            ├─ claim check    └─ same tools exposed over MCP
                                          │            └─ risk rules R1–R12 (deterministic)
                                          └─ rate limit · daily budget · refusal · config check
Langfuse (OTLP) ◄── tool-name traces from the streaming endpoint (no model or token spans)
```

## Request path

1. **Gate** (`api/main.py`, `api/safety.py`): unknown config → 400, per-IP limit (first `X-Forwarded-For` entry, 10/min) → 429, person-centred request → refusal, daily budget spent → 503. A global handler turns any exception into JSON with the exception class, never an empty 500.
2. **Resolve**: search Companies House, pick a unique live exact match, otherwise ask for clarification or return `not_found`. An overlap guard stops the agent from picking an unrelated company for a nonexistent name.
3. **Plan / act / decide**: the LLM chooses tools (profile, officers, PSC, charges, insolvency, FCA, sanctions, news) within `max_tool_calls` and `max_llm_rounds`. Tool outputs are treated as data, never as instructions (ADR-004).
**Core checks** run in code between plan and act: profile, charges, insolvency and sanctions screening, each retried once. A missing core check gives "Incomplete" unless a High flag applies. If Companies House cannot be queried during resolution the API returns an error, not "not found".
4. **Risk**: `agent/risk.py` applies rules R1–R12 to tool output. The LLM does not decide the risk level (ADR-003).
5. **Report**: the LLM writes a summary from the evidence only.
6. **Sentence gate** (`agent/sentence_check.py`, `agent/contradictions.py`): always on; drops opinion wording, unsupported numbers and contradictions of recorded values.
6b. **Claim check** (`agent/claim_check.py`): a deterministic number/fact check plus an LLM sentence check; one repair attempt, then unsupported sentences are dropped.
7. **Approval (optional)**: with `approve=true` the `tools` node calls LangGraph `interrupt()` before `search_news` / `check_fca_register`. The API emits `approval_required` with a `run_id`; `POST /report/approve {run_id, approve}` resumes the run (checkpointer: in-memory, thread id = run id). No answer within 120 s counts as Skip. A skipped lookup appears under limitations.
8. **Stream**: events (`resolve`, `plan`, `tool_call`, `tool_result`, `decision`, `report`, `error`) go to the UI over SSE.

**Report sections** (`agent/details.py`) are built by code from the same tool data: rule checklist, next steps, dates, SIC activities, accounts, previous names, owners, charge holders, filings and news, each with evidence ids. `privacy.model_safe` removes individuals' names and Guardian headlines from anything a model or MCP client receives.

## Components

| Area | Files |
|---|---|
| Clients with token-bucket (Companies House under 600 per 5 min), cache | `clients/` |
| Tools and registry, MCP server | `tools/`, `mcp_server/` (see `docs/mcp.md`) |
| Agent graph, guards, risk, claim check, baseline | `agent/` |
| LLM calls via the official `openai` SDK (Nebius, Mistral) | `llm.py`, `config.py` (named configs) |
| Redacting tracer, Langfuse OTLP export | `observability.py` |
| API, rate limit, budget, UI | `api/` |
| Evaluation | `eval/` (see `docs/eval_method.md`) |

## Runtime constraints

One uvicorn worker, `OMP_NUM_THREADS=1`, no LangChain or LiteLLM model wrappers. Measured peak memory under `docker run --memory=512m` is in `eval/results/memory_sanctions.json` (no full report was run in that container).

## Known gaps

- FCA lookups need credentials that are not configured; reports say so under limitations.
- GDELT is rate limited and often returns nothing; news coverage is partial.
