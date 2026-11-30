"""R10 precision and recall on the kyc set.

Screening: every item is screened directly against today's UK Sanctions List (no LLM).
End to end: for items that were run through the agent, whether the report carries flag R10.

Usage: python eval/kyc_eval.py [run name]
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from metrics import boot_ci
from snapshot import KYC, Store

from companylens.clients.sanctions import SanctionsClient

R = Path(__file__).parent / "results"


def prf(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    """Precision and recall from (expected, got) pairs, each with a 95% bootstrap CI."""
    tp = [float(g) for e, g in pairs if e]
    pos = [float(e) for e, g in pairs if g]
    return {
        "n": len(pairs),
        "positives": len(tp),
        "flagged": len(pos),
        "recall": boot_ci(tp) if tp else None,
        "precision": boot_ci(pos) if pos else None,
    }


async def main(run: str | None) -> None:
    """Screen all items, score an optional agent run, write results/kyc.json."""
    items = [json.loads(x) for x in KYC.read_text().splitlines()]
    store = Store(None)
    client = SanctionsClient()
    rows = []
    for it in items:
        name, number = it["query"], it["expected_number"]
        if number:
            prof = next(
                v["data"]
                for k, v in store.data.items()
                if k.startswith("get_company_profile|") and f'"{number.lower()}"' in k and v["ok"]
            )
            name = str(prof["company_name"])
        res = await client.check(name, number)
        assert res.ok and res.data is not None, res.error
        rows.append(
            {
                "id": it["id"],
                "kind": it["kind"],
                "expected": it["expected_r10"],
                "got": res.data["possible_match"],
                "list_published": res.data["list_published"],
            }
        )
    await client.aclose()
    out: dict[str, Any] = {
        "screening": prf([(r["expected"], r["got"]) for r in rows]),
        "screening_by_kind": {
            k: f"{sum(r['got'] for r in rows if r['kind'] == k)}/"
            f"{sum(r['kind'] == k for r in rows)} flagged"
            for k in sorted({r["kind"] for r in rows})
        },
        "items": rows,
        "caveat": "listed_number and listed_name are plumbing checks: they are correct by "
        "construction (same number extractor; variants only change what normalisation removes). "
        "listed_typo is the informative positive group. Traps replace the distinctive word, so "
        "they are easy negatives.",
        "r11": "not evaluated: Gazette tool not built (terms of use)",
    }
    if run:
        expected = {i["id"]: i["expected_r10"] for i in items}
        pairs = []
        for line in (R / "runs" / f"{run}.jsonl").read_text().splitlines():
            r = json.loads(line)
            rep = r["response"].get("report")
            got = bool(rep) and any(f["rule_id"] == "R10" for f in rep["red_flags"])
            pairs.append((expected[r["id"]], got))
        out["end_to_end"] = {"run": run, **prf(pairs)}
    (R / "kyc.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "items"}, indent=1))
    for r in rows:
        if r["expected"] != r["got"]:
            print("MISS", r["id"], r["kind"], "expected", r["expected"])


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else None))
