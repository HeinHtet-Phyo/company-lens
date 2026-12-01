"""README result tables with 95% bootstrap CIs, from the stored per-item metrics.

Usage: python eval/headline.py  -> eval/results/headline.md
No model or judge calls; the test split is only read, never run.
"""

from __future__ import annotations

import json
import random
import statistics
from pathlib import Path
from typing import Any

from metrics import boot_ci

from companylens.agent.flag_mentions import mentions

R = Path(__file__).parent / "results"
TEST = [
    ("Fixed pipeline (no agent)", "baseline_fixed"),
    ("Agent, Qwen3.8-27B", "agent_qwen"),
    ("Agent, Qwen3-30B-A3B", "agent_small"),
    ("Agent, Mistral Small", "agent_mistral"),
    ("Agent, no claim check", "agent_qwen_noclaimcheck"),
    ("Agent, 3-tool budget", "agent_qwen_tight"),
]
FINAL = "agent_mistral_v12"  # the live config


def items(split: str, config: str) -> list[dict[str, Any]]:
    """Per-item rows of one metrics file."""
    data = json.loads((R / f"metrics_{split}_{config}.json").read_text())
    return list(data["per_item"])


def recall_ci(rows: list[dict[str, Any]], n: int = 2000, seed: int = 7) -> tuple[float, ...]:
    """Flag recall (hits over expected flags) with a CI from resampling reports."""
    pairs = [(r["tp"], r["fn"]) for r in rows if "tp" in r]
    rng = random.Random(seed)

    def rate(sample: list[tuple[int, int]]) -> float:
        hit, miss = sum(t for t, _ in sample), sum(f for _, f in sample)
        return hit / (hit + miss) if hit + miss else 1.0

    draws = sorted(rate(rng.choices(pairs, k=len(pairs))) for _ in range(n))
    return rate(pairs), draws[int(0.025 * n)], draws[int(0.975 * n)]


def pct(v: tuple[float, ...]) -> str:
    """Format (mean, low, high) as a percentage with its interval."""
    return f"{v[0]:.0%} [{v[1]:.0%}–{v[2]:.0%}]"


def row(label: str, split: str, config: str) -> str:
    """One table row."""
    rows = items(split, config)
    route = boot_ci([float(r["route_ok"]) for r in rows])
    risk = boot_ci([float(r["risk_ok"]) for r in rows if r.get("risk_ok") is not None])
    unsup = boot_ci([float(r["sent_bad"] > 0) for r in rows if "sent_bad" in r])
    cost = boot_ci([r["cost"] for r in rows if "cost" in r])[0]
    scored = sum(1 for r in rows if "tp" in r)
    dagger = " †" if config.startswith("agent_qwen") else ""  # Qwen3.8-27B: placeholder price
    return (
        f"| {label} | {len(rows)} / {scored} | {pct(route)} | {pct(risk)} | "
        f"{pct(recall_ci(rows))} | {pct(unsup)} | £{cost:.4f}{dagger} |\n"
    )


HEAD = (
    "| Config | Items / scored reports | Routing | Risk matches rules | Flag recall | "
    "Reports with an unsupported sentence (judge v1) | Cost/report (est.) |\n"
    "|---|---|---|---|---|---|---|\n"
)


def median_ci(xs: list[float], n: int = 2000, seed: int = 7) -> tuple[float, float, float]:
    """Median with a bootstrap CI."""
    rng = random.Random(seed)
    draws = sorted(statistics.median(rng.choices(xs, k=len(xs))) for _ in range(n))
    return statistics.median(xs), draws[int(0.025 * n)], draws[int(0.975 * n)]


def flag_coverage(split: str) -> str:
    """Share of flagged reports whose summary mentions every flag."""
    reports = [
        rep
        for line in (R / "runs" / f"{split}_{FINAL}.jsonl").read_text().splitlines()
        if (rep := json.loads(line)["response"].get("report")) and rep["red_flags"]
    ]
    full = [
        float(all(mentions(r["summary"], f["rule_id"]) for f in r["red_flags"])) for r in reports
    ]
    return f"{pct(boot_ci(full))} of {len(full)}"


def final_row(split: str) -> str:
    """One row of the final-code table."""
    rows = items(split, FINAL)
    route = boot_ci([float(r["route_ok"]) for r in rows])
    risk = boot_ci([float(r["risk_ok"]) for r in rows if r.get("risk_ok") is not None])
    unsup = boot_ci([float(r["sent_bad"] > 0) for r in rows if "sent_bad" in r])
    secs = median_ci([r["latency"] for r in rows if "latency" in r])
    cost = boot_ci([r["cost"] for r in rows if "cost" in r])
    scored = sum(1 for r in rows if "tp" in r)
    return (
        f"| {split} | {len(rows)} / {scored} | {pct(route)} | {pct(risk)} | "
        f"{pct(recall_ci(rows))} | {pct(unsup)} | {flag_coverage(split)} | "
        f"{secs[0]:.1f} s [{secs[1]:.1f}–{secs[2]:.1f}] | "
        f"£{cost[0]:.4f} [{cost[1]:.4f}–{cost[2]:.4f}] |\n"
    )


def main() -> None:
    """Write results/headline.md."""
    out = "### Original test split (n=54, run once, **earlier code**)\n\n" + HEAD
    out += "".join(row(label, "test", c) for label, c in TEST)
    out += (
        "\n† Qwen3.8-27B was priced with a placeholder rate (`llm.py`), so these costs are not "
        "comparable with the others.\n"
    )
    out += (
        "\n### Final code, live config (Mistral Small): dev + fresh + kyc, not the test split\n\n"
        "| Set | Items / scored reports | Routing | Risk matches rules | Flag recall | Reports with "
        "an unsupported sentence (judge v1) | Summaries naming every flag | Median report time "
        "(replayed data) | Mean cost/report (est.) |\n|---|---|---|---|---|---|---|---|---|\n"
    )
    out += "".join(final_row(split) for split in ("dev", "fresh", "kyc"))
    (R / "headline.md").write_text(out)
    print(out)


if __name__ == "__main__":
    main()
