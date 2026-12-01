"""README result tables with 95% bootstrap CIs, from the stored per-item metrics.

Usage: python eval/headline.py  -> eval/results/headline.md
No model or judge calls; the test split is only read, never run.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from metrics import boot_ci

R = Path(__file__).parent / "results"
TEST = [
    ("Fixed pipeline (no agent)", "baseline_fixed"),
    ("Agent, Qwen3.8-27B", "agent_qwen"),
    ("Agent, Qwen3-30B-A3B", "agent_small"),
    ("Agent, Mistral Small", "agent_mistral"),
    ("Agent, no claim check", "agent_qwen_noclaimcheck"),
    ("Agent, 3-tool budget", "agent_qwen_tight"),
]
FINAL = [("Mistral Small (live)", "agent_mistral_v10"), ("Qwen3.8-27B", "agent_qwen_v10")]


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


def main() -> None:
    """Write results/headline.md."""
    out = "### Original test split (n=54, run once, **earlier code**)\n\n" + HEAD
    out += "".join(row(label, "test", c) for label, c in TEST)
    out += "\n### Final code: dev + fresh + kyc (not the test split)\n\n" + HEAD
    for split in ("dev", "fresh", "kyc"):
        out += "".join(row(f"{split}: {label}", split, c) for label, c in FINAL)
    out += (
        "\n† Qwen3.8-27B was priced with a placeholder rate (`llm.py`), so these costs are not "
        "comparable with the others.\n"
    )
    (R / "headline.md").write_text(out)
    print(out)


if __name__ == "__main__":
    main()
