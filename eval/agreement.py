"""Judge-vs-human agreement on eval/hand_check.csv (20 sentences labelled by the author).

The original judge cache stores only counts per report, so the judge is asked again for the same
stored test reports (same model and prompt). The test split's agent runs are not re-run.
Verdicts are cached in results/hand_check_judge.json.
"""

from __future__ import annotations

import asyncio
import csv
import json
import random
import sys
from pathlib import Path

from judge import judge_client, judge_each, sentences

E = Path(__file__).parent
CACHE = E / "results/hand_check_judge.json"
OUT = E / "results/agreement.json"
LABEL = "human_supported (yes/no/partial)"


def kappa(a: list[bool], b: list[bool]) -> float | None:
    """Cohen's kappa for two binary raters; None when chance agreement is 1."""
    n = len(a)
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return None if pe == 1 else (po - pe) / (1 - pe)


def stats(human: list[bool], judge: list[bool], n: int = 2000, seed: int = 7) -> dict[str, object]:
    """Agreement, kappa, 95% bootstrap CIs and the 2x2 table."""
    rng = random.Random(seed)
    idx = range(len(human))
    ag, ks = [], []
    for _ in range(n):
        s = [rng.choice(idx) for _ in idx]
        h, j = [human[i] for i in s], [judge[i] for i in s]
        ag.append(sum(x == y for x, y in zip(h, j, strict=True)) / len(s))
        k = kappa(h, j)
        if k is not None:
            ks.append(k)

    def ci(v: list[float]) -> list[float]:
        v = sorted(v)
        return [v[int(0.025 * len(v))], v[int(0.975 * len(v)) - 1]]

    pairs = list(zip(human, judge, strict=True))
    return {
        "n": len(human),
        "agreement": sum(h == j for h, j in pairs) / len(pairs),
        "agreement_ci": ci(ag),
        "kappa": kappa(human, judge),
        "kappa_ci": ci(ks),
        "both_supported": sum(h and j for h, j in pairs),
        "both_unsupported": sum(not h and not j for h, j in pairs),
        "human_unsupported_judge_supported": sum(not h and j for h, j in pairs),
        "human_supported_judge_unsupported": sum(h and not j for h, j in pairs),
    }


async def main(version: str = "v1") -> None:
    """Judge the labelled sentences and write the agreement file for one judge version."""
    suffix = "" if version == "v1" else f"_{version}"
    cache_path = CACHE.with_stem(CACHE.stem + suffix)
    rows = list(csv.DictReader((E / "hand_check.csv").open(encoding="utf-8-sig")))
    runs = {
        r["id"]: r["response"]["report"]
        for r in map(
            json.loads, (E / "results/runs/test_agent_qwen.jsonl").read_text().splitlines()
        )
        if r["response"].get("report")
    }
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    llm = judge_client()
    for item in sorted({r["item_id"] for r in rows} - cache.keys()):
        verdicts, cost = await judge_each(runs[item], llm, version)
        cache[item] = {"verdicts": verdicts, "cost": cost}
        cache_path.write_text(json.dumps(cache, indent=1))
    labels = [r[LABEL].strip().lower() for r in rows]
    judge = [
        cache[r["item_id"]]["verdicts"][
            sentences(runs[r["item_id"]]["summary"]).index(r["sentence"])
        ]
        for r in rows
    ]
    strict = [x == "yes" for x in labels]
    lenient = [x in ("yes", "partial") for x in labels]
    out = {
        "labels": {k: labels.count(k) for k in ("yes", "partial", "no")},
        "judge_supported": sum(judge),
        "strict_partial_is_unsupported": stats(strict, judge),
        "lenient_partial_is_supported": stats(lenient, judge),
        "disagreements_strict": [
            {
                "item_id": r["item_id"],
                "sentence": r["sentence"],
                "human": lab,
                "judge": "supported" if j else "unsupported",
                "human_note": r["human_notes"],
            }
            for r, lab, h, j in zip(rows, labels, strict, judge, strict=True)
            if h != j
        ],
        "judge_cost_gbp": sum(v["cost"] for v in cache.values()),
    }
    OUT.with_stem(OUT.stem + suffix).write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in out.items() if k != "disagreements_strict"}, indent=1))
    for d in out["disagreements_strict"]:
        print(d["item_id"], d["human"], d["judge"], d["sentence"][:80])


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "v1"))
