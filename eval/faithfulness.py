"""Sentence faithfulness of stored runs under both judges, with 95% bootstrap CIs over reports.

Usage: python eval/faithfulness.py <run name> [...]   (file names under results/runs, no .jsonl)

Neither judge agrees well with the author's labels (results/agreement*.json), so read these as
indicators. "opinion" and the number-mismatch rate measure gate compliance: both are zero or near
zero by construction for runs that used the sentence gate, so they are not faithfulness evidence.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

from judge import judge_rows, sentences
from metrics import boot_ci, unsupported_numbers

from companylens.agent.sentence_check import _ALLOWED, _OPINION

R = Path(__file__).parent / "results"
OUT = R / "faithfulness.json"


async def one(name: str) -> dict[str, object]:
    """Score one run file."""
    rows = [json.loads(x) for x in (R / "runs" / f"{name}.jsonl").read_text().splitlines()]
    reports = [r for r in rows if r["response"].get("report")]
    out: dict[str, object] = {"reports": len(reports)}
    for version in ("v1", "v2"):
        verdicts = await judge_rows(rows, name, version)
        key = name if version == "v1" else f"{version}:{name}"
        got = [v for r in reports if (v := verdicts.get(f"{key}|{r['id']}")) and v.get("ok", True)]
        got = [v for v in got if v["n"]]
        out[f"judge_{version}_reports_with_unsupported"] = boot_ci(
            [float(v["unsupported"] > 0) for v in got]
        )
        out[f"judge_{version}_sentence_rate"] = sum(v["unsupported"] for v in got) / max(
            1, sum(v["n"] for v in got)
        )
        out[f"judge_{version}_n"] = len(got)
    nums = [unsupported_numbers(r["response"]["report"]) for r in reports]
    out["number_mismatch_rate"] = sum(b for b, _ in nums) / max(1, sum(t for _, t in nums))
    sents = [s for r in reports for s in sentences(r["response"]["report"]["summary"])]
    out["sentences_per_report"] = len(sents) / max(1, len(reports))
    out["opinion_sentence_rate"] = sum(
        bool(_OPINION.search(_ALLOWED.sub(" ", re.sub(r"\[[^\]]*\]", "", s)))) for s in sents
    ) / max(1, len(sents))
    removed = [
        r["response"]["report"]["stats"].get("claim_check_failed_sentences") for r in reports
    ]
    out["sentences_removed_total"] = sum(x or 0 for x in removed)
    out["fallback_reports"] = sum(
        any("recorded values only" in x for x in r["response"]["report"]["limitations"])
        for r in reports
    )
    return out


async def main(names: list[str]) -> None:
    """Score each run and merge into results/faithfulness.json."""
    data = json.loads(OUT.read_text()) if OUT.exists() else {}
    for name in names:
        data[name] = await one(name)
        print(name, json.dumps(data[name], default=lambda x: round(x, 3)))
    OUT.write_text(json.dumps(data, indent=1))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
