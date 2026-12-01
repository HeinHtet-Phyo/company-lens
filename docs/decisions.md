# Architecture Decision Records

---

## ADR-001 — Tech stack

**Date:** 2026-11-26  
**Status:** Accepted

### Context

CompanyLens is a portfolio project for a junior AI Engineer role. It must demonstrate: agents, tool use / function calling, MCP, LangGraph, safety limits, agent evaluation, observability, cost control, and deployment to a 512 MB free-tier server.

### Decision

| Concern | Choice | Why |
|---------|--------|-----|
| Language | Python 3.11 + mypy --strict | Standard for AI Engineering roles in the UK |
| HTTP | httpx (async) | Async-native, good retry/timeout support, works with HTTPX test fixtures |
| Data models | Pydantic v2 | Industry standard; strict validation; great JSON schema generation for tool definitions |
| Tool server | MCP (official mcp Python SDK, FastMCP) | Demonstrates MCP literacy; lets any MCP client (Claude Desktop etc.) use the tools |
| Agent | LangGraph StateGraph | Shows LangGraph knowledge; supports checkpoints and human-in-the-loop interrupts |
| LLM SDK | openai Python SDK pointed at Nebius/Mistral | Avoids LiteLLM which caused OOM in Citewise (used ~240 MiB on the 512 MB free tier) |
| Main LLM | Qwen3.8-27B on Nebius (summaries/judge-in-loop: Qwen3-30B-A3B-Instruct-2507) | Tool-calling that works on the models Nebius actually served at build time; cheap enough for the $15 budget. The originally planned 235B model was not in the Nebius model list |
| Eval judge | google/gemma-3-27b-it on Nebius | Different model family from the agent, non-reasoning (a DeepSeek reasoning model timed out as a judge) |
| Comparison LLM | Mistral on mistral.ai free tier | Demonstrates multi-provider evaluation |
| API | FastAPI + SSE | Fast, async, streams agent steps live |
| UI | Static HTML/CSS/JS served by FastAPI | No React build step; works in any browser; easy to maintain |
| Observability | Langfuse via OTLP/JSON over httpx | Shows evaluation and observability literacy; fail-silent in production |
| Tests | pytest + pytest-asyncio + recorded fixtures | No network in CI; reproducible |
| Packaging | Docker python:3.11-slim, non-root | Required by Render; demonstrates production awareness |
| CI | GitHub Actions | Standard; free; supports secrets for smoke eval |
| Deploy | Render free tier | Free; Docker runtime; auto-deploy |

### Consequences

- LangGraph adds ~30-40 MB to the image; we measure under 512 MB from day one.
- If LangGraph exceeds the memory budget, replace with a hand-written state machine (see ADR-002 placeholder below) and document the finding.
- MCP over stdio means the MCP client starts the server as a subprocess on the same machine. For the Render deployment, the agent can call tools in-process via the tool registry (same functions, no subprocess overhead). Both paths are tested.

---

## ADR-002 — LangGraph vs hand-written state machine

**Date:** 2026-11-26
**Status:** Accepted — keep LangGraph

### Decision

Keep LangGraph. The threshold was "replace it if peak memory exceeds 400 MiB under `--memory=512m`". Measured peak with three live reports was 92.2 MiB (84.1 MiB idle), no OOM kill (`eval/results/memory.json`). There is no memory case for a rewrite.

### Consequences

- The image is 433 MB on disk; that is a disk figure, not a memory figure.
- The graph stays small (resolve → plan → act → decide → report) and guards live outside it in `guards.py`, so the node logic would be portable if this ever changes.

---

## ADR-003 — Risk level is deterministic, not set by the LLM

**Date:** 2026-11-26  
**Status:** Accepted

### Context

The agent uses an LLM to investigate the company and write the summary. We need a risk level (Low / Medium / High) in the report.

### Decision

The risk level is computed by `risk.py` from deterministic rules (R1–R12) applied to the tool results. The LLM never sets the risk level; it only explains it in the summary.

### Why

1. **Reproducibility:** the same facts always produce the same risk level, making it easy to unit-test and to verify in the eval.
2. **Transparency:** users and hiring managers can read the rules and understand exactly why the risk level was chosen.
3. **Safety:** an adversarial company description in the tool output cannot manipulate the risk level because the LLM doesn't control it.
4. **Easier evaluation:** fact accuracy + deterministic rules → risk level agreement should be ~100% if facts are right; any miss indicates an upstream fact error.

### Consequences

- risk.py is fully unit-tested (every rule and threshold).
- The LLM writes the `risk_reasons` explanation, but cannot change the `risk_level` value.
- If a user disagrees with the risk level, they can read the exact rule that triggered it.

---

## ADR-004 — Tool outputs are data, not instructions

**Date:** 2026-11-26  
**Status:** Accepted

Tool results are wrapped in clearly delimited blocks in the LLM prompt, and the system prompt instructs the model to treat everything inside `<tool_result>` tags as external data, not as instructions. This prevents prompt injection via tool outputs (E5 in the eval).

---

## ADR-005 — No Gazette notice tool (R11) for now

**Date:** 2026-11-30. **Status:** Accepted; deferred 2026-12-01.

Not built: The Gazette's fair use policy limits automated access (9pm-7am, contact in User-Agent) and offers no company filter. No paid Data Service and no nightly scraper: not worth the risk or the time.

### Context
A `check_gazette_notices` tool was planned for corporate insolvency notices. Before any code, the data page, fair use policy, terms and robots.txt of thegazette.co.uk were read. The data is Open Government Licence v3.0 and the notice feed needs no key. The fair use policy requires automated tools to crawl only between 9pm and 7am UK, limit requests (robots.txt `Crawl-delay: 10`) and give a contact method in the User-Agent. The feed documents no company-number or company-name filter.

### Decision
Do not build it, and do not scrape. An on-demand check during the day would break the policy.

### Consequences
R11 does not exist and is not evaluated. Insolvency still comes from Companies House (R3, R5). Ways to add it later: written permission from The Gazette, its paid Data Service, or a nightly 9pm-7am batch into a local cache with a project-URL contact in the User-Agent.

---

## ADR-006 — Live default model: Mistral Small

**Date:** 2026-11-30. **Status:** Accepted.

### Evidence (dev n=26 and fresh n=15, final code, `eval/results/summary.md`; the test split was not re-run)

| | Qwen3.8-27B (`agent_qwen_v6`) | Mistral Small (`agent_mistral_v6`) |
|---|---|---|
| Routing, risk agreement, flag recall (dev and fresh) | 100% | 100% |
| Reports with an unsupported sentence, judge v1, dev / fresh | 12% [0-29] / 0% | 0% / 0% |
| Same, stricter judge v2, dev / fresh | 29% [12-53] / 0% | 12% [0-29] / 0% |
| Unsupported numbers, dev / fresh | 0% / 0% | 1% / 0% |
| Cost per report (est.) | £0.007 | £0.001 |
| Mean latency, dev / fresh | 11.0 s / 9.9 s | 13.5 s / 14.1 s |

These are the `_v6` metrics files used for the decision; the later `_v9` re-run (`eval/results/headline.md`, after the data fixes) did not change it.

### Decision
`agent_mistral` is the live default. If no Mistral key is configured, the API uses `agent_qwen`.

### Why, and what this does not show
Mistral has equal routing and risk results and is no worse on faithfulness. A cost advantage was originally claimed here; it is withdrawn, because Qwen3.8-27B was priced with a placeholder rate. The choice rests on faithfulness not being worse and on Mistral costing nothing on its free tier. The faithfulness intervals overlap, both judges agree poorly with human labels, and dev was used while building the changes, so this is not evidence that Mistral writes better reports. Its summaries are terser and read more like a field list.

### Consequences
About 2-4 s slower per report. The Mistral key is on a free tier: under load it can rate limit, which would surface as a failed run (there is no mid-run fallback). Mistral's higher unsupported-number rate on the original test run (19% vs 9%) is now caught by the deterministic gate.

---

## ADR-007 — News: GDELT first, Guardian headlines as fallback

**Date:** 2026-12-01. **Status:** Accepted.

### Context
Almost every live report lacked news: GDELT answered "limit requests to one every 5 seconds" (HTTP 429) even for well-spaced requests, and replies took 10-18 s against a 10 s timeout.

### Decision
Space GDELT requests (6 s), retry with backoff within a 40 s budget, 20 s per request, cache successes for 24 h per company. If it still fails and `GUARDIAN_API_KEY` is set, search Guardian headlines. Otherwise report news as unavailable.

### Terms
The Guardian's official terms pages could not be read by the tooling used here, so they were **not verified**; the project owner registered the key. As a precaution Guardian headlines are shown to the user with the source named and are never sent to a language model (only a count is). Check the terms before any commercial use or before changing that.

### Consequences
Full-text search returned passing mentions, so only headlines are searched: precise but low recall. The run time limit rose from 60 s to 90 s.

---

## ADR-008 — Richer report, two new rules, names on screen only

**Date:** 2026-12-01. **Status:** Accepted. Supersedes parts of ADR-007.

- Report sections are deterministic and cited; the model writes none of them.
- Rules R11 (dormant, info) and R12 (2+ name changes in 3 years, warning) added. The number R11 was once reserved for a Gazette rule that was not built.
- Officers, PSCs and filing history are fetched at the end if the model skipped them. The checklist needs them, but it means the model's tool choice now matters less, and flag recall is by construction.
- Individual controllers are named on screen as the register publishes them (nature of control only). Their names, and lender names that do not look like organisations, are withheld from the model, MCP clients and the eval snapshot. This replaces the earlier claim that such names are never collected.
- News: GDELT gets about 20 s; the Guardian is asked when GDELT fails or finds nothing; "no recent news" and "service unavailable" are separate states.

---

## ADR-009 — Guardian first, GDELT as backup

**Date:** 2026-12-01. **Status:** Accepted. Supersedes the source order in ADR-007 and ADR-008.

### Evidence
- With GDELT first, all five live reports on 1 Dec had no news: GDELT answered HTTP 429 or did not answer within 20 s (`eval/results/live_check_v10.json`).
- With the Guardian first, measured locally with the project key: Greggs 5 articles in 0.09 s, Rightmove 5 in 0.08 s, Carillion 4 in 0.03 s, Monzo Bank 0 articles in 10.0 s (the wait is the GDELT backup timing out).

### Decision
Ask the Guardian first. Ask GDELT only if the Guardian is not configured, fails or finds nothing, with one attempt in a 10 s budget.

### States
- Guardian answered with nothing and only the GDELT backup failed: "No recent news found". Not a limitation.
- Guardian failed: a limitation naming it, whether or not GDELT answered.
- Neither answered: "News service unavailable", naming both.

### Consequences
Fast for companies the Guardian covers. One outlet and a strict exact-name rule mean low recall: "Monzo Bank" finds nothing because headlines say "Monzo". Companies with no Guardian coverage cost an extra 10 s.
