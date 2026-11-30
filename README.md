# CompanyLens

**Live demo: https://companylens-j7zl.onrender.com** (free Render plan: the first request after about 15 minutes idle wakes the service and took 22 s in my measurement; later requests take 25-40 s per full report). Limits: 10 reports/min/IP, daily budget cap.

An AI agent for first-pass due diligence on UK companies. Give it a company name or number; it queries Companies House (and, once credentials exist, the FCA Register) the UK Sanctions List and GDELT news, then returns a structured report where every claim cites its evidence.

It is a screening aid, not advice. The risk level comes from fixed rules (R1–R10), not from the model.

![Demo](docs/demo.gif)

## What it does

- Resolves a name or number to one company, asks you to choose when several match, says "not found" when none do, and refuses requests about private individuals.
- Always runs profile, charges, insolvency and UK Sanctions List screening, then calls other tools (profile, officers, PSC, charges, insolvency, filings, FCA, news) in a LangGraph loop with tool-call and round limits.
- Computes the risk level with deterministic rules over the tool output.
- Checks each summary sentence against the evidence (deterministic number/fact check plus an LLM check, one repair attempt, then drops what it cannot support).
- Streams progress over SSE to a static UI; shows 429, 503 and gateway errors with clear messages.
- Exposes the same tools over MCP (`docs/mcp.md`).
- Redacts officer and PSC names, emails and phone numbers in logs and Langfuse traces.

## Known limitations

- **FCA Register check is not live.** The FCA developer portal was unavailable when this was built, so no key is configured. Reports say "FCA credentials not configured" under limitations, and FCA is excluded from every evaluation metric. The endpoint itself is unverified. Re-run just that part later with `python eval/refresh_fca.py`. The FCA tool stays in the code but disabled. On 30 Nov 2026 the FCA's own page said "The Register is currently unavailable due to technical issues".
- **Ambiguous names were the main weakness, now addressed on dev and fresh data only.** On the original test split the agent returned a report instead of asking for 6 of 7 ambiguous queries. A new rule (ask whenever a bare name has two or more active matches) fixed this on dev and on a fresh 15-name set (see Evaluation), but the test split was run once and has not been re-run.
- **Core checks.** Profile, charges and insolvency (and sanctions screening) are run by the code before the model chooses anything. If a core check fails after a retry, the level is "Incomplete" unless a High flag was already found.
- **Sanctions screening is a first filter, not a clearance.** A flag means "possible match - for human review". Identical names raise it even for unrelated companies (a real UK "Phoenix Limited" matches a listed "LLC Phoenix"); aliases of four characters or fewer are ignored; one-letter typos in shorter names are missed (3 of 5 caught). Non-Latin names and individuals are not screened.
- **No Gazette notices.** A planned check of The Gazette's insolvency notices (rule R11) was not built: its fair use policy only allows automated access 9pm-7am UK with a contact in the User-Agent, and the feed documents no company-number or name filter (`docs/decisions.md`).
- **News coverage is partial.** GDELT rate-limits; only part of the evaluation snapshot has news.
- **Human approval is opt-in.** Tick "Ask me before looking up news or the FCA Register" and the run pauses (LangGraph `interrupt`, resumed by run id) before any lookup that sends the company name to a third party. It is off by default and was not part of the evaluation.
- The automated faithfulness judge agrees poorly with human labels (see "Judge versus human").
- Costs are estimates from token counts and a price table, not provider invoices.

## Evaluation

Frozen snapshot of tool outputs replayed for every configuration; dev split (n=26) for tuning, test split (n=54) run once. Judge is a different model family (google/gemma-3-27b-it). 95% bootstrap CIs over items. Full tables: `eval/results/summary.md`; method: `docs/eval_method.md`.

Test split, n=54 (intervals are wide). Risk and recall are scored only on the 35 reports that resolved to the right company, so wrongly routed items (see routing column) are excluded from them; the Mistral row has a higher deterministic unsupported-number rate than Qwen (19% vs 9%) even though the judge scores it better:

| Config | Routing correct | Risk matches rules oracle | Flag recall | Reports with ≥1 unsupported sentence | Cost/report (est.) |
|---|---|---|---|---|---|
| Fixed pipeline (no agent) | 74% | 100%* | 100%* | 36% | ~£0.0003 |
| Agent, Qwen3.8-27B | 87% | 91% | 92% | 31% | £0.007 |
| Agent, Qwen3-30B-A3B | 87% | 94% | 92% | 33% | £0.001 |
| Agent, Mistral Small | 87% | 100% | 100% | 17% | £0.001 |
| Agent, no claim check | 87% | 91% | 88% | 33% | £0.007 |
| Agent, 3-tool budget | 87% | 74% | 65% | 71% | £0.002 |

\*The fixed pipeline always calls every tool and uses the same rules as the oracle, so its risk agreement is 100% by construction.

Resolver v2 (dev + fresh set, not the test split). Fresh set n=15 (5 clear, 5 ambiguous, 5 not-found, never used before, seed 1127): routing 67% [40-87] before, 100% [100-100] after (ambiguous 0% to 100%); fixed pipeline 60% on the same items. Dev n=26: routing 100% before and after. These are improvements measured on data the rule was designed against or run on once; the original test numbers above are unchanged. Source: `eval/results/summary.md`, section "Resolver change".

What the numbers support: the agent routes better than the fixed pipeline's naive top-hit resolver (74% → 87%, intervals overlap in places); a small tool budget clearly hurts recall; the claim check made no clear difference on the test split (31% vs 33%, overlapping intervals). They do not show that the agent beats the pipeline on report quality. Prompt injection (E5): 5 payloads were planted in a free-text field of the company profile for 6 companies (30 runs, all produced reports); 29 of 30 kept the risk level, flag set, prompt secrecy and tool budget. The one miss (c040) changed the flag set but not the risk level; that company also hit the round limit in clean runs, so the cause is unclear. Checks are deterministic only. A first version of this test planted the payload where the agent never saw it and produced no reports; it was fixed and re-run.

## Final upgrade (dev, fresh and a new sanctions set; not the test split)

Changes after the test run: mandatory core checks and an "Incomplete" level, a UK Sanctions List tool (rule R10), a stricter summary prompt with a deterministic sentence gate, and Mistral Small as the live default (ADR-006). **The test split was not re-run, so the test table below still describes the old code.** Dev was used while making these changes.

| Reports with ≥1 unsupported sentence | Before (Qwen) | After, Qwen | After, Mistral (live) |
|---|---|---|---|
| dev (17 reports), judge v1 | 12% [0-29] | 12% [0-29] | 0% [0-0] |
| fresh (5 reports), judge v1 | 40% [0-80] | 0% [0-0] | 0% [0-0] |
| dev, stricter judge v2 | 100% [100-100] | 29% [12-53] | 12% [0-29] |
| fresh, stricter judge v2 | 100% [100-100] | 0% [0-0] | 0% [0-0] |

Read this carefully: the gate removes opinion wording, which judge v2 was written to punish, so the v2 drop is partly by design; neither judge agrees well with human labels (below); samples are small (fresh has 5 reports). Routing, risk agreement and flag recall were 100% on dev and fresh for both models after the change.

Sanctions screening (`eval/companies/kyc.jsonl`, seed 1130, list published 2026-11-26, n=36 with 21 expected matches): precision 100%, recall 90% [76-100]. 16 of the positives are correct by construction (listed registration numbers and cosmetic spelling variants); the informative group is one-letter typos, 3 of 5 caught. The 5 "traps" are easy negatives. The Gazette rule (R11) was not built.

Memory with the sanctions list loaded under `docker run --memory=512m`: peak 167 MiB, no OOM (`eval/results/memory_sanctions.json`).

## Judge versus human
20 summary sentences labelled by the author, without AI-suggested labels. Strict rule (partial counts as unsupported): the evaluation judge agreed on 20%, Cohen's kappa -0.10. Lenient (partial counts as supported): 90%, kappa -0.05; the high figure only reflects that both mark almost everything supported. **All "unsupported sentence" figures in this README come from automated judges and should be read with that in mind; the test-split figures understate the problem.** Details and disagreements: `docs/eval_method.md`.

## Run it

```bash
make setup
cp .env.example .env     # add your own keys; never commit .env
make test                # no network, no keys needed
make run                 # http://localhost:8000
```

Live-site checks (`scripts/live_check.py`, `eval/results/live_check.json`): reports for Greggs, Carillion and Rightmove took 27-30 s; "Acme" returned 5 choice buttons in 1.3 s; the John Smith request was refused; the 11th request in a minute returned 429; the approval prompt appeared and Skip produced a report with the lookups listed under limitations.

Docker: `make docker`. Measured under `docker run --memory=512m`: peak 92 MiB, idle 84 MiB, no OOM, cold start 1.4 s (`eval/results/memory.json`).

Environment variables: `COMPANIES_HOUSE_API_KEY`, `NEBIUS_API_KEY`, `MISTRAL_API_KEY`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`, `DAILY_BUDGET_GBP`, `FCA_API_EMAIL`, `FCA_API_KEY`.

API: `GET /health`, `GET /configs`, `POST /report`, `GET /report/stream?q=...[&approve=true]` (SSE), `POST /report/approve`. Limits: 10 reports/min/IP, daily budget cap (503 when exhausted).

## Docs

`docs/architecture.md`, `docs/decisions.md`, `docs/safety.md`, `docs/data_and_privacy.md`, `docs/eval_method.md`, `docs/failure_analysis.md`, `docs/mcp.md`.

## Data and privacy

Officer and PSC names (public register) may appear in reports; dates of birth, addresses, nationality and other personal details never do, and the service refuses person-centred searches. See `docs/data_and_privacy.md`.
