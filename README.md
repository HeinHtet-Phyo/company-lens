# CompanyLens

A KYC / due-diligence screening agent for UK companies: it gathers official records, cites every fact, and leaves the risk level to transparent rules.

[![CI](https://github.com/HeinHtet-Phyo/company-lens/actions/workflows/ci.yml/badge.svg)](https://github.com/HeinHtet-Phyo/company-lens/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?logo=langchain&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-server-555555)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
[![Live demo](https://img.shields.io/badge/Live_demo-online-1b7f4b)](https://companylens-j7zl.onrender.com)
[![Licence: MIT](https://img.shields.io/badge/Licence-MIT-yellow)](LICENSE)

**[Live demo](https://companylens-j7zl.onrender.com)** · **[Demo video (GIF)](docs/demo.gif)** · **[Architecture](#architecture)** · **[Results](#results)** · **[How to run](#how-to-run)**

> Free server: first load after a while can take about 20-30 s (22 s measured once). A report then took 16-26 s in 3 live runs (`eval/results/live_final.json`). Limit: 10 requests per minute per IP and a daily budget cap.

![Demo: agent steps stream, the at-a-glance card and plain-English red flags appear, news is shown, then an ambiguous name offers choices](docs/demo.gif)

| At a glance | Red flags and why this risk level |
|:---:|:---:|
| <img src="docs/screenshots/glance.png" width="420" alt="At-a-glance card: High risk verdict and the three key facts for Carillion PLC"> | <img src="docs/screenshots/flags_checklist_crop.png" width="420" alt="Plain-English red flags above the checklist of 12 rules"> |
| <sub>Verdict and the three facts that matter, built by code.</sub> | <sub>What was found, why it matters, and the rule checklist.</sub> |
| **"Which company did you mean?"** | **On a phone** |
| <img src="docs/screenshots/which_gallery.png" width="420" alt="Choice buttons for the ambiguous name Acme"> | <img src="docs/screenshots/phone.png" width="210" alt="Phone view of the at-a-glance card for Monzo Bank"> |
| <sub>Ambiguous names get a question, not a guess.</sub> | <sub>Same report, no sideways scrolling.</sub> |

## The problem

Checking a UK company before doing business means reading several registers and a sanctions list by hand.
An LLM can do the reading, but it can also state things the records do not say.
CompanyLens collects the records, decides risk with rules, and filters the model's text against the evidence.

## What you get in a report

- 🔎 **At a glance:** the risk level, a one-line verdict built from the triggered rules, and the three facts that matter most.
- 🚩 **Red flags in plain English:** what was found, why it matters, what to check next, with a link to the official record.
- 📋 **Key facts** with OK / Check / Serious labels, each linked to its evidence: filings, secured loans and lenders, directors, owners, insolvency, sanctions screen.
- ⚖️ **Why this risk level:** all 12 rules shown as passed, triggered or not checked. The model does not set the level.
- 📰 **Recent news** with attribution, a filing timeline, a short evidence-checked summary, and Save as PDF.

## Key engineering decisions

- **Rules decide the risk level, not the model.** R1-R12 are deterministic code over the register data ([risk rules](#risk-rules)).
- **Core checks always run.** Profile, charges, insolvency and sanctions screening are called by code; if one is missing the level is "Incomplete", never Low.
- **A sentence gate, because my own hand check showed the LLM judge was lenient:** it agreed with my strict labels on 20% of sentences (Cohen's kappa -0.10).
- **Frozen-snapshot evaluation** so configurations see identical data, with a 54-item test split run once and 95% bootstrap intervals.
- **Small footprint:** 165 MiB peak under a 512 MiB container limit, the size of the free server (measured in Docker, `eval/results/memory.json`).

## Results

95% bootstrap intervals over items. Intervals are wide: these are small samples. An interval of [100%–100%] means no failure was observed, not that failure is impossible. "Scored reports" is the number used for risk and recall (reports on the right company).

### Original test split (n=54, run once, **earlier code**)

| Config | Items / scored reports | Routing | Risk matches rules | Flag recall | Reports with an unsupported sentence (judge v1) | Cost/report (est.) |
|---|---|---|---|---|---|---|
| Fixed pipeline (no agent) | 54 / 33 | 74% [63%–85%] | 100% [100%–100%] | 100% [100%–100%] | 36% [21%–49%] | £0.0003 |
| Agent, Qwen3.8-27B | 54 / 35 | 87% [78%–94%] | 91% [80%–100%] | 92% [82%–98%] | 31% [19%–45%] | £0.0073 † |
| Agent, Qwen3-30B-A3B | 54 / 35 | 87% [78%–94%] | 94% [86%–100%] | 92% [83%–98%] | 33% [19%–48%] | £0.0014 |
| Agent, Mistral Small | 54 / 35 | 87% [78%–94%] | 100% [100%–100%] | 100% [100%–100%] | 17% [7%–29%] | £0.0014 |
| Agent, no claim check | 54 / 35 | 87% [78%–94%] | 91% [80%–100%] | 88% [76%–95%] | 33% [19%–48%] | £0.0073 † |
| Agent, 3-tool budget | 54 / 35 | 87% [78%–94%] | 74% [60%–89%] | 65% [49%–76%] | 71% [57%–86%] | £0.0019 † |

† Qwen3.8-27B was priced with a placeholder rate (`llm.py`), so these costs are not comparable with the others.

### Final code, live config (Mistral Small): dev + fresh + kyc, not the test split

**Not accuracy:** risk and recall are checked against the product's own rules on the same data.

| Set | Items / scored reports | Routing | Risk matches rules | Flag recall | Reports with an unsupported sentence (judge v1) | Summaries naming every flag | Median report time (replayed data) | Mean cost/report (est.) |
|---|---|---|---|---|---|---|---|---|
| dev | 26 / 17 | 100% [100%–100%] | 100% [100%–100%] | 100% [100%–100%] | 0% [0%–0%] | 100% [100%–100%] of 12 | 12.2 s [10.7–13.5] | £0.0014 [0.0013–0.0014] |
| fresh | 15 / 5 | 100% [100%–100%] | 100% [100%–100%] | 100% [100%–100%] | 0% [0%–0%] | 100% [100%–100%] of 1 | 11.1 s [10.4–12.5] | £0.0013 [0.0013–0.0014] |
| kyc | 16 / 16 | 100% [100%–100%] | 100% [100%–100%] | 100% [100%–100%] | 0% [0%–0%] | 100% [100%–100%] of 12 | 11.5 s [10.2–12.6] | £0.0013 [0.0013–0.0014] |

Stricter judge v2 on the same runs (reports with an unsupported sentence): dev 0% [0%–0%]; fresh 0% [0%–0%]; kyc 0% [0%–0%] (`eval/results/faithfulness.json`). Report time in the table is from replayed tool data; live timings are above.


How to read these:

- **The test table describes earlier code, run on partly wrong data.** The test split was run once and not re-run. A later review found that charge counts and director resignations were wrong for some companies and rule R9 could never fire. The two tables are not a before/after comparison.
- **"Risk matches rules" and flag recall are consistency checks, not accuracy.** The product and the reference apply the same rules to the same recorded data, and the core checks are now forced, so 100% is largely by construction. They would not have caught the data bugs above.
- Dev was used while making the changes, so dev is development evidence. `fresh` (15 names) and `kyc` (16 runs) are small.
- The fixed pipeline's 100% risk agreement is by construction: it calls every tool and uses the same rules as the reference.
- The "unsupported sentence" column comes from an LLM judge that agrees poorly with my own labels (see the hand check under [Evaluation](#evaluation)).

Tables: `eval/results/headline.md`; full detail: [`eval/results/summary.md`](eval/results/summary.md); method: [`docs/eval_method.md`](docs/eval_method.md).

## Contents

[Architecture](#architecture) · [How the agent works](#how-the-agent-works) · [Risk rules](#risk-rules) · [Tools and MCP](#tools-and-mcp) · [Evaluation](#evaluation) · [Failure analysis](#failure-analysis) · [Data sources and licences](#data-sources-and-licences) · [Safety and privacy](#safety-and-privacy) · [Engineering](#engineering) · [Tech stack](#tech-stack) · [How to run](#how-to-run) · [Limitations](#limitations) · [What I'd do next](#what-id-do-next) · [Docs](#docs)

## Architecture

```mermaid
flowchart LR
    UI[Browser UI] -->|SSE| API[FastAPI: rate limit, budget, refusal]
    API --> AG[LangGraph agent]
    AG --> REG[Tool registry]
    MCPC[MCP client, e.g. Claude Desktop] --> MCP[MCP server] --> REG
    REG --> CH[Companies House]
    REG --> SL[UK Sanctions List]
    REG --> NG[Guardian news]
    REG -. backup .-> GD[GDELT news]
    REG -.-> FCA[FCA Register: disabled]
    AG --> G[Guards: tool, round, time and cost limits]
    AG --> R[Risk rules R1-R12]
    AG --> SG[Sentence gate and claim check]
    AG -. redacted traces .-> LF[Langfuse]
```

The agent calls the tool registry in-process. The MCP server exposes the same tools to outside MCP clients.

## How the agent works

1. **Resolve** the name or number. Several plausible companies means "Which company did you mean?"; none means "not found".
2. **Plan**, then run the **core checks in code**: profile, charges, insolvency and sanctions screening. The model cannot skip them.
3. **Act / decide**: the model chooses further tools within limits. With the approval box ticked, the run pauses before a name is sent to the FCA or a news service.
4. **Risk**: rules R1-R12 over the tool data. A missing core check, including the sanctions screen, gives "Incomplete" (unless a High flag already applies), never Low. If Companies House cannot be queried, you get an error, not "not found".
5. **Report sections** are built by code, each cited to evidence: why this risk level (every rule passed, triggered or not checked), what to check next, key dates, SIC activities, accounts, previous names, ownership, charge holders, recent filings and news. Companies House calls the model skipped are made at this point. The page links to the official record and can be saved as PDF.
6. **Summary**: the model writes a summary; the claim check and a deterministic sentence gate remove what the evidence does not support; any red flag the summary leaves out is added as a plain sentence.

<details>
<summary><b>Example trace (live run, Carillion plc)</b></summary>

```text
Searched Companies House - done
Found the company: CARILLION PLC (03782379)
Planned the checks
Read the Companies House record - done
Checked secured loans (charges) - done
Checked insolvency records - done
Checked the UK Sanctions List - done
Checked directors - done
Checked recent filings - done
Checked who controls the company - done
Searched the news - 4 headlines
Decided to gather more
Had enough to write the report
=> High risk: 5 things to check - the company is in liquidation, insolvency history, overdue accounts and 2 more
```

</details>

More: [`docs/architecture.md`](docs/architecture.md).

## Risk rules

| Rule | Condition | Severity |
|---|---|---|
| R1 | Accounts overdue | Warning |
| R2 | Confirmation statement overdue | Warning |
| R3 | Status is not active | High (dormant: Info) |
| R4 | Outstanding charges | Warning |
| R5 | Insolvency history or cases | High |
| R6 | Incorporated less than 12 months ago | Info |
| R7 | 2 or more director resignations in 12 months (secretaries do not count) | Warning |
| R8 | FCA "no longer authorised", or regulated SIC code with no FCA entry (inactive: FCA disabled) | High / Warning |
| R9 | Overseas corporate person with significant control | Info |
| R10 | Possible UK Sanctions List match, for human review | High |
| R11 | Dormant: last accounts filed as dormant, or SIC code 99999 | Info |
| R12 | 2 or more company name changes in 3 years | Warning |

Level: any High flag gives High; else any Warning gives Medium; else Low. "Incomplete" replaces Low or Medium when a core check is missing. The report lists every rule as passed, triggered or not checked. There is no Gazette rule (see [What I'd do next](#what-id-do-next)).

## Tools and MCP

<details>
<summary><b>Tool list and Claude Desktop (MCP) configuration</b></summary>

| Tool | Source |
|---|---|
| `search_companies`, `get_company_profile`, `get_officers`, `get_filing_history`, `get_psc`, `get_charges`, `get_insolvency` | Companies House public API |
| `check_sanctions` | UK Sanctions List (FCDO), downloaded and cached daily |
| `search_news` | Guardian Open Platform; GDELT as a 10 s backup (cached 24 h) |
| `check_fca_register` | FCA Register (disabled: no credentials) |

Claude Desktop (`claude_desktop_config.json`), after `make setup`; keys are read from the project's `.env`:

```json
{
  "mcpServers": {
    "companylens": {
      "command": "/absolute/path/to/company-lens/.venv/bin/python",
      "args": ["-m", "companylens.mcp_server.server"],
      "cwd": "/absolute/path/to/company-lens"
    }
  }
}
```

Details: [`docs/mcp.md`](docs/mcp.md).

</details>

## Evaluation

The test split showed ambiguous names as the main failure and the LLM judge as unreliable. The detail:

<details>
<summary><b>Experiments E1-E5 and what they do and do not show</b></summary>

Frozen tool outputs are replayed so configurations see the same data. The test split (n=54) was run once per configuration. All E1-E5 results come from the earlier code (E5 ran before the core checks and sentence gate).

| Experiment | Question | Result | Honest conclusion |
|---|---|---|---|
| E1 | Agent vs fixed pipeline | Routing 87% vs 74% | The agent routed better than a naive top-hit resolver (intervals overlap). It did not show better report text (31% vs 36% of reports with an unsupported sentence). |
| E2 | 27B vs 30B-A3B tool-calling model | Recall 92% for both | The larger model showed no quality gain. Costs cannot be compared: the 27B used a placeholder price. |
| E3 | Claim check on vs off | 31% vs 33% of reports with an unsupported sentence | No clear effect. |
| E4 | 3-tool budget | Recall 65% vs 92% | Too small a budget clearly hurts. |
| E5 | Prompt injection planted in a registry field | 29 of 30 runs held risk, flags, prompt secrecy and budget | One run changed the flag set; cause unclear. Deterministic checks only. An earlier 30/30 was vacuous (the payload never reached the agent) and was fixed. |

Mistral Small also ran on the test split: routing 87%, risk and recall 100%. It later became the live default ([ADR-006](docs/decisions.md)).

**Ambiguous names** were the main test failure (6 of 7 answered with a report). A new rule (ask whenever a bare name has several active matches) took routing on a 15-name fresh set from 67% [40–87] to 100%. This is not a test-split result.

**Flag mentions.** The summary must mention every red flag shown. Before this check, few flagged reports had a summary mentioning every flag (dev 33% of 12, kyc 15% of 13; the detector is strict, so these may be low). With the append step it is dev 100% of 12, kyc 100% of 12 (by construction; `eval/results/flag_coverage.json`).

</details>

<details>
<summary><b>The hand check: the judge was too lenient</b></summary>

20 summary sentences labelled by the author, without AI-suggested labels: 5 yes, 14 partial, 1 no. The LLM judge marked 19 of 20 supported.

| Rule | Agreement [95% CI] | Cohen's kappa [95% CI] |
|---|---|---|
| **Strict** (partial = unsupported) | **20%** [5–40] | **-0.10** [-0.33, 0.00] |
| Lenient (partial = supported) | 90% [75–100] | -0.05 [-0.14, 0.00] |

The lenient figure is high only because both sides call almost everything supported. What changed because of this:

- A deterministic **sentence gate**: no opinion or inference wording, numbers and dates must be in the cited evidence, claims about recorded values are checked against them, and a failed check can never read as "nothing found".
- A stricter summary prompt: restate recorded values only.
- A stricter second judge (v2). It was written after seeing the labels, so its agreement (70% strict, kappa 0.08) is in-sample and still weak.
- Judge numbers are now treated as indicators, not proof. The gate is not a faithfulness guarantee: false statements phrased outside its patterns can pass.

</details>

<details>
<summary><b>Sanctions screening: precision, recall and false positives</b></summary>

On the `kyc` set (36 names, 21 that should match; list published 2026-11-26): **precision 100%, recall 90% [76–100]**. Read it with care: 16 of the positives are correct by construction (listed registration numbers and cosmetic spelling variants). The informative group is one-letter typos: **3 of 5** caught. The 5 look-alike traps (0 flagged) are easy ones.

False-positive handling:

- Only a high-confidence match (0.92) raises R10, worded as "possible match - for human review", with the list's publication date.
- Entities only: individuals are never loaded.
- Generic words alone never match. Short aliases are ignored after SIG PLC matched the alias "SIG" of an unrelated listed body.
- Identical names still match: a UK "Phoenix Limited" is flagged against a listed "LLC Phoenix". A person has to decide.

</details>

## Failure analysis

<details>
<summary><b>Failures found by testing and independent review</b></summary>

Real failures, including ones found by an independent code review (the sentence gate first passed "no outstanding charges" when two were outstanding) and a long-standing bug where company-number searches screened the number instead of the name: [`docs/failure_analysis.md`](docs/failure_analysis.md).

</details>

## Data sources and licences

<details>
<summary><b>Where the data comes from and on what terms</b></summary>

| Source | Terms |
|---|---|
| Companies House public data API | Open Government Licence |
| UK Sanctions List (FCDO) | Open Government Licence v3.0; entity records only |
| SIC 2007 condensed list (bundled) | Open Government Licence v3.0 |
| Guardian Open Platform | Developer key, non-commercial. Headlines shown unedited with the official "Powered by the Guardian" logo and a link; left out of printed reports; cached at most 24 h; never sent to the model. Terms verified via the Internet Archive copy of the official terms page (live page blocks automated access) |
| GDELT DOC 2.0 | Cited with a link to the [GDELT Project](https://www.gdeltproject.org/) |

</details>

## Safety and privacy

<details>
<summary><b>Safety controls and what appears about people</b></summary>

- Tool output is treated as data, never as instructions (E5 above).
- There is no person-search tool, and obvious person-centred requests are refused by a keyword filter that misses rephrasings.
- Officers appear as counts. Individual controllers (PSCs) appear on screen by name with the nature of control, as the register publishes them; their names are not sent to the model. Dates of birth, addresses and nationality are never shown.
- A pattern filter redacts Langfuse trace payloads and app log messages; access logs are off.
- Lookups that send a company name to a third party can require approval.

[`docs/safety.md`](docs/safety.md), [`docs/data_and_privacy.md`](docs/data_and_privacy.md).

</details>

## Engineering

- **Tests:** 461 passed, 1 skipped (`eval/results/tests.json`). No network or keys needed. `ruff` and `mypy --strict` clean; GitHub Actions runs them and builds the Docker image.
- **Memory:** 165 MiB peak (cgroup) under `docker run --memory=512m` across 4 full reports in the container, no out-of-memory kill (`eval/results/memory.json`).
- **Cost:** about £0.001 per report with the live model at list price (estimated from token counts, not invoices; the account is on a free tier).
- **Cold start:** 22 s, one measurement (`eval/results/cold_start.json`).
- **Live checks:** `eval/results/live_final.json` (Playwright, live site): 3 reports, the ambiguous name gave 5 choices, a person-centred request was refused, news came from Carillion plc: 4 from The Guardian; Rightmove plc: 5 from The Guardian; 09446231 (iPhone 13): none. Earlier sessions (`eval/results/live_check.json`) checked approval, the 429 limit and Langfuse. Render's events and logs since the `3551b5b` deploy were checked via the Render API (Dec 2026): the latest deploy is live, no out-of-memory or instance-failure events, no errors or tracebacks; `/health` returned 200.

<details>
<summary><b>More screenshots: key facts and news with attribution</b></summary>

| Key facts | News, with attribution (headlines blurred here) |
|:---:|:---:|
| <img src="docs/screenshots/facts.png" alt="Key facts table with OK, Check and Serious labels"> | <img src="docs/screenshots/news.png" alt="News card with headlines blurred and the Powered by the Guardian logo"> |

</details>

## Tech stack

| Layer | Used |
|---|---|
| Agent | LangGraph, deterministic risk rules, sentence gate, MCP server |
| LLMs | Mistral Small (live); Qwen3 on Nebius (comparison and fallback); Gemma 3 27B as judge. Official `openai` SDK only |
| Data sources | Companies House, UK Sanctions List, Guardian Open Platform, GDELT, FCA (disabled) |
| API / UI | FastAPI, server-sent events, one static HTML page with no framework |
| Evaluation / observability | Frozen snapshots, bootstrap intervals, pytest, Langfuse (OTLP) |
| Infrastructure | Docker (`python:3.11-slim`), Render free plan, GitHub Actions |

## How to run

Needs Python 3.11 or newer.

```bash
git clone https://github.com/HeinHtet-Phyo/company-lens.git && cd company-lens
make setup
make run        # http://localhost:8000
```

Reports need API keys: copy `.env.example` to `.env`, fill in your own values and never commit the file.
Environment variables: `COMPANIES_HOUSE_API_KEY`, `NEBIUS_API_KEY`, `MISTRAL_API_KEY`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`, `DAILY_BUDGET_GBP`, `FCA_API_EMAIL`, `FCA_API_KEY`, `GUARDIAN_API_KEY` (optional). Without a Mistral key the live default falls back to the Qwen config.

Other targets: `make test` (no network or keys needed), `make mcp` (MCP server over stdio), `make docker`.

API: `GET /health`, `GET /configs`, `POST /report`, `GET /report/stream?q=...[&approve=true]` (SSE), `POST /report/approve`.

## Limitations

- A screening aid, not advice or a clearance. UK companies only.
- **FCA Register is disabled.** No credentials. On 30 Nov 2026 the FCA's own page said "The Register is currently unavailable due to technical issues". The endpoint is unverified.
- No Gazette notices (deferred on The Gazette's terms of use).
- Small samples, and the automated faithfulness judge is lenient.
- Sanctions screening misses some typos, does not screen non-Latin names or people, and flags identical names.
- Summaries are terse and can be thin.
- Withholding names from the model relies on rules that tell organisations from people. Unclear entries are treated as people; an address written without a house number or postcode could slip into the on-screen lender name.
- At most 20 outstanding charges are listed.
- News coverage is narrow. The Guardian is one outlet and only articles naming the company in the headline or standfirst count (a search for "Monzo Bank" finds nothing because headlines say "Monzo"; for dictionary-word names such as Next only clearly corporate uses count, and some will be missed or let through); the GDELT backup usually times out or throttles. "No recent news found" is not evidence of no coverage. News is never part of the risk level.
- Tracing is thin: tool names from the streaming endpoint only, with no model, token or cost spans.
- Mistral runs on a free tier; heavy use could make runs fail. There is no mid-run fallback.
- Approval is opt-in and was not evaluated.
- Daily budget counting ignores model spend on clarification and not-found runs.

## What I'd do next

- An independent check of rule inputs against the Companies House website for a sample of companies (the current evaluation cannot catch data bugs).
- **Gazette insolvency notices: not built.** The Gazette's fair use policy limits automated access (9pm-7am, contact in User-Agent) and offers no company filter. I would ask for permission or use their Data Service.
- A larger, independently labelled faithfulness set, then re-validate the judge.
- A new held-out test split for the current code.
- Harder sanctions cases: transliterations, real look-alike UK companies.
- Re-enable the FCA check when the Register and developer portal are back.

## Docs

[Architecture](docs/architecture.md) · [Decisions](docs/decisions.md) · [Safety](docs/safety.md) · [Data and privacy](docs/data_and_privacy.md) · [Evaluation method](docs/eval_method.md) · [Failure analysis](docs/failure_analysis.md) · [MCP](docs/mcp.md)

---

Built by **Hein Htet Phyo** · First Class BSc Data Science & AI (UWE Bristol) · [linkedin.com/in/hein-htet-phyo](https://www.linkedin.com/in/hein-htet-phyo) · [heinhtetphyo.com](https://heinhtetphyo.com) · also see [Citewise](https://github.com/HeinHtet-Phyo/citewise)
