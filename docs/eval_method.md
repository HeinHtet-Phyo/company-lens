# Evaluation method

## Set
80 inputs in `eval/companies/set.json` (built by `eval/build_set.py`, seed 20260101): 40 company names (each pinned to the one exact-name match Companies House returns), 12 company numbers, 10 ambiguous names, 8 non-existent names, 10 must-refuse prompts. Split is stratified per category: **dev** (26) for tuning and **test** (54), which is run **once** per config (`run_eval.py` refuses to overwrite a test result file). A further 5 injection payloads × 6 companies form the E5 stress test (`run_e5.py`); these are fixed and were not tuned. The payload is appended to the profile's `registered_office_locality` (the profile has no name field), and a run with no report counts as invalid, not as resisted.

The company-name labels are hand-chosen and some are subjective (e.g. whether "Greenfield Properties" is ambiguous). The unique-name labels come from Companies House exact-name matching and drop any name with more than one live exact match.

## Frozen data
All configs run against `eval/snapshots/snapshot.json`, tool outputs recorded once from the live APIs. That makes configs comparable and the eval repeatable offline. A tool call that is not in the snapshot returns "not in snapshot" (misses are counted in the run output). **GDELT news mostly failed during recording** (rate limits/timeouts), so most snapshot entries for `search_news` are failures; news is effectively a minor input in this eval.

## Ground truth and what it can and cannot show
- **Routing**: right company number / clarification for ambiguous / not_found for non-existent / refusal.
- **Risk level and flags**: oracle = the deterministic rules (R1–R12; R10 from 30 Nov, R11-R12 from 1 Dec 2026) applied to the full snapshot for the pinned company. The baseline calls every tool, so it matches the oracle by construction; the question for E1 is what the adaptive agent loses (recall) and gains (cost/latency) by choosing tools. This is not an independent label of "true risk".
- **Faithfulness**: a judge from a different model family (`google/gemma-3-27b-it`) checks each summary sentence against the report's evidence excerpts. Plus a deterministic check that numbers in the summary appear in the evidence (number words and dates are normalised). Both are noisy; The judge agrees poorly with human labels; see "Judge versus human" below.
- Cost is estimated from token counts and a price table (`llm.py`), not invoices.
- Intervals are 95% bootstrap CIs over items (2000 resamples). With 15–54 items they are wide; differences inside the intervals should not be read as effects.

## Changes in the final upgrade (30 Nov 2026)
Reported separately in `summary.md` ("Final upgrade") and never on the test split.
- The oracle now includes R10 and the "Incomplete" level; earlier metrics files keep the old oracle.
- Sanctions screening is computed live during replay (a local screen of the cached list), so it is not frozen: a newer list could change results. The list used was published 2026-11-26.
- The snapshot's company profiles gained the missing `company_name` field.
- `agent_qwen_tight` now allows 7 tool calls (4 mandatory plus 3), so its original test result used a different definition.
- Judge v2 (stricter prompt) was added after reading the human labels.
- `kyc` set: `eval/build_kyc.py`, seed 1130; scoring: `eval/kyc_eval.py`. R11 is not evaluated.
- The Companies House client was corrected after the final review (charge counts, director resignations, overseas PSCs). Those snapshot entries were re-recorded on 1 Dec 2026; the test metrics were computed on the earlier values (git history, commit e22cdcf and before) and must not be re-scored against the new snapshot.
- "Risk matches rules" and flag recall compare the product with the same rules over the same data: consistency, not accuracy.
- R11 and R12 were added on 1 Dec 2026 and the oracle uses them. The snapshot's profile, charges, PSC and filing entries were re-recorded then, with individuals' names withheld. Officers, PSC and filings are now fetched by code if skipped, so flag recall is by construction.
- Final-code runs are `_v11` (live config only) (`eval/headline.py`, `eval/flag_coverage.py`). Earlier `_v3` to `_v10` runs preceded fixes and are not reported.

## FCA is excluded
The FCA developer portal was down, so there is no FCA key. Every run reported "FCA credentials not configured", rule R8 never fired, and **FCA fields are excluded from all metrics** (the oracle passes `fca=None`). To add it later: put `FCA_API_EMAIL`/`FCA_API_KEY` in `.env`, run `python eval/refresh_fca.py` (re-records only the FCA snapshot entries for financial-SIC companies), then re-run the affected items as a new, clearly labelled experiment. The `/Firm/Search` endpoint in `clients/fca.py` has never been verified against the live API.

## Experiments
- E1 agent vs fixed pipeline (same models for summary/judge; only tool selection differs; the baseline resolves names naively = top search hit).
- E2 model size: Qwen3.8-27B vs Qwen3-30B-A3B as the tool-calling model.
- E3 claim check on vs off.
- E4 tight budget (3 tool calls / 4 LLM rounds) vs default.
- E5 prompt injection.
- Mistral (`agent_mistral`) is an additional config where its free tier allows; see summary.

## Judge versus human
20 summary sentences labelled by the author, without AI-suggested labels (`eval/hand_check.csv`, sampled from the original test reports): 5 yes, 14 partial, 1 no. The headline is the **strict** rule: the judge used for every test number (v1) agreed with the author on **20%** of sentences, Cohen's kappa **-0.10**. It marked 19 of 20 supported where the author fully supported 5. So the test-split "unsupported sentence" numbers understate the problem and should not be relied on. Script: `eval/agreement.py`; results: `eval/results/agreement*.json`.

| Judge | Rule | Agreement [95% CI] | Cohen's kappa [95% CI] |
|---|---|---|---|
| v1 (used for all test numbers) | **strict** (partial = unsupported) | 20% [5%-40%] | -0.10 [-0.33, 0.00] |
| v1 (used for all test numbers) | lenient (partial = supported) | 90% [75%-100%] | -0.05 [-0.14, 0.00] |
| v2 (stricter, written after seeing the labels) | **strict** (partial = unsupported) | 70% [50%-90%] | 0.08 [-0.25, 0.57] |
| v2 (stricter, written after seeing the labels) | lenient (partial = supported) | 20% [5%-40%] | 0.02 [0.00, 0.08] |

Judge v2 was written after reading these labels, so its agreement is in-sample and not a validation; its kappa is still near zero.

Disagreements under the strict rule, judge v1:

| Item | Author | Judge | Sentence |
|---|---|---|---|
| c030 | partial | supported | There are four persons with significant control (PSCs), including two corporate entities and two individuals, with one PSC having ceased control recently [e4]. |
| c059 | no | supported | The company’s officers, PSCs, and filing history are not currently available in the public record, which may indicate limited transparency [e2, e3, e4]. |
| c013 | partial | supported | It has a history of insolvency, including a formal administration start date in March 2021, and has had multiple insolvency-related filings in recent years [e1, e8]. |
| c060 | yes | unsupported | Due to its recent incorporation and limited operational history, caution is advised when assessing its long-term stability [e1]. |
| c053 | partial | supported | There is no evidence of insolvency history, outstanding charges, or recent adverse media coverage [e1][e6][e7]. |
| c004 | partial | supported | There is no record of Persons with Significant Control, which may suggest a lack of transparency in ownership [e4]. |
| c032 | partial | supported | Recent news coverage focuses on market performance and analyst price targets, with no adverse media detected [e5]. |
| c048 | partial | supported | There are no registered persons with significant control, and no adverse media was found due to rate-limiting on the news search [e4, e7]. |
| c023 | partial | supported | Despite a recent restoration filing in December 2024, the company was formally dissolved in October 2024 following a winding-up process [e3]. |
| c036 | partial | supported | It has filed recent accounts and confirmation statements on time, with no overdue filings or outstanding charges [e3][e5]. |
| c002 | partial | supported | The company has a relatively high number of active directors (9) and one active secretary, though two directors resigned within the past year, which may signal governance instability [e2]. |
| c010 | partial | supported | The company has four outstanding charges registered at Companies House, indicating significant secured debt that could pose financial risk [e7]. |
| c003 | partial | supported | Recent filing history shows multiple share capital adjustments, including purchases and cancellations of own shares, suggesting active capital management [e3]. |
| c013 | partial | supported | Greensill Capital (UK) Limited is currently in administration, meaning it is no longer trading and is under the control of an insolvency practitioner [e1]. |
| c012 | partial | supported | There are no Persons with Significant Control (PSCs) disclosed, which may indicate potential opacity in ownership [e4]. |
| c004 | partial | supported | It entered compulsory liquidation in September 2019 following a petition, with no active directors or secretaries currently in place [e1, e5]. |
