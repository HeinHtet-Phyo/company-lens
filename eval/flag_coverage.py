"""Share of reports whose summary mentions every red flag shown.

Usage: python eval/flag_coverage.py <run name> [...]
Uses the same detector the product uses to decide what to append, so for runs made with the
append step the figure shows the step ran; the "before" runs are the informative ones.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from metrics import boot_ci

from companylens.agent.flag_mentions import mentions

R = Path(__file__).parent / "results"
OUT = R / "flag_coverage.json"


def main(names: list[str]) -> None:
    """Merge coverage for each run into results/flag_coverage.json."""
    data = json.loads(OUT.read_text()) if OUT.exists() else {}
    for name in names:
        reports = [
            rep
            for line in (R / "runs" / f"{name}.jsonl").read_text().splitlines()
            if (rep := json.loads(line)["response"].get("report")) and rep["red_flags"]
        ]
        full = [
            float(all(mentions(r["summary"], f["rule_id"]) for f in r["red_flags"]))
            for r in reports
        ]
        data[name] = {"flagged_reports": len(full), "all_flags_mentioned": boot_ci(full)}
        print(name, len(full), [round(x, 2) for x in boot_ci(full)])
    OUT.write_text(json.dumps(data, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
