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

| Set | Items / scored reports | Routing | Risk matches rules | Flag recall | Reports with an unsupported sentence (judge v1) | Summaries naming every flag | Median report time (replayed data) | Mean cost/report (est.) |
|---|---|---|---|---|---|---|---|---|
| dev | 26 / 17 | 100% [100%–100%] | 100% [100%–100%] | 100% [100%–100%] | 0% [0%–0%] | 100% [100%–100%] of 12 | 12.2 s [10.7–13.5] | £0.0014 [0.0013–0.0014] |
| fresh | 15 / 5 | 100% [100%–100%] | 100% [100%–100%] | 100% [100%–100%] | 0% [0%–0%] | 100% [100%–100%] of 1 | 11.1 s [10.4–12.5] | £0.0013 [0.0013–0.0014] |
| kyc | 16 / 16 | 100% [100%–100%] | 100% [100%–100%] | 100% [100%–100%] | 0% [0%–0%] | 100% [100%–100%] of 12 | 11.5 s [10.2–12.6] | £0.0013 [0.0013–0.0014] |
