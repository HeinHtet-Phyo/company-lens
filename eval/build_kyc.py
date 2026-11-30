"""Build eval/companies/kyc.jsonl: the sanctions (R10) check set. Fixed seed 1130.

Kinds:
  clean          real active UK companies not used elsewhere (expected: no R10); run end to end
  listed_number  listed entities with a UK company number found at Companies House; run end to end
  listed_name    listed entity names with small spelling variants (expected: match); screening only
  listed_typo    listed names with one letter changed (expected: match); screening only
  trap           invented names that resemble a listed name (expected: no match); screening only

There are no R11 items: the Gazette tool was not built (terms of use), see docs/decisions.md.
"""

from __future__ import annotations

import asyncio
import json
import random
import tempfile
from pathlib import Path
from typing import Any

from snapshot import load_all_items

from companylens.clients.companies_house import CompaniesHouseClient
from companylens.clients.sanctions import SanctionsClient, parse_sanctions_xml

OUT = Path(__file__).parent / "companies" / "kyc.jsonl"
SEED = 1130
CLEAN_POOL = [
    "NEXT PLC", "HALMA PUBLIC LIMITED COMPANY", "CRODA INTERNATIONAL PUBLIC LIMITED COMPANY",
    "PERSIMMON PUBLIC LIMITED COMPANY", "AUTO TRADER GROUP PLC", "HOWDEN JOINERY GROUP PLC",
    "INTERTEK GROUP PLC", "SEVERN TRENT PLC", "WEIR GROUP PLC", "BUNZL PUBLIC LIMITED COMPANY",
    "SAGE GROUP PLC", "RENISHAW P L C", "TATE & LYLE PUBLIC LIMITED COMPANY", "PEARSON PLC",
]  # fmt: skip
SWAPS = ["Northern", "Harbour", "Meadow", "Cedar", "Summit"]


def variant(name: str, rng: random.Random) -> str:
    """A spelling variant that keeps the identity: case, punctuation, legal suffix."""
    plain = "".join(c for c in name if c.isalnum() or c in " &")
    return rng.choice(
        [plain.upper(), f"{plain} Limited", plain.replace("&", "and").lower(), f"{plain}, LLC"]
    )


def typo(name: str, rng: random.Random) -> str:
    """Change one letter inside the longest word."""
    word = max(name.split(), key=len)
    i = rng.randrange(1, len(word) - 1)
    new = rng.choice([c for c in "aeiourstn" if c != word[i].lower()])
    return name.replace(word, word[:i] + new + word[i + 1 :], 1)


async def main() -> None:
    """Sample, verify live, and write the set."""
    rng = random.Random(SEED)
    screen = SanctionsClient()
    await screen.check("warm up")
    entries, published = parse_sanctions_xml(
        Path(tempfile.gettempdir()) / "companylens-sanctions" / "UK-Sanctions-List.xml"
    )
    ch = CompaniesHouseClient()
    used = {i.get("expected_number") for i in load_all_items()}
    items: list[dict[str, Any]] = []

    def add(kind: str, query: str, expected: bool, number: str | None = None) -> None:
        items.append(
            {
                "id": f"k{len(items):03d}",
                "split": "kyc",
                "kind": kind,
                "query": query,
                "category": "number" if kind in ("clean", "listed_number") else "screen",
                "expected_type": "report",
                "expected_number": number,
                "expected_r10": expected,
                "list_published": published,
            }
        )

    pool = CLEAN_POOL[:]
    rng.shuffle(pool)
    clean = 0
    for name in pool:
        res = await ch.search_companies(query=name, limit=5)
        hit = next(
            (
                c
                for c in (res.data or {}).get("candidates", [])
                if c["name"].upper() == name and c.get("status") == "active"
            ),
            None,
        )
        if hit and hit["number"] not in used and clean < 10:
            add("clean", hit["number"], False, hit["number"])
            clean += 1

    numbered = sorted((e for e in entries if e.numbers), key=lambda e: e.unique_id)
    rng.shuffle(numbered)
    found = 0
    for e in numbered:
        for number in sorted(e.numbers):
            prof = await ch.get_company_profile(company_number=number)
            if prof.ok and found < 6:
                add("listed_number", number, True, number)
                found += 1
                break

    named = [
        e.primary
        for e in sorted(entries, key=lambda e: e.unique_id)
        if e.primary.isascii() and len(e.primary.split()) >= 2 and len(e.primary) >= 14
    ]
    picks = rng.sample(named, 20)
    for name in picks[:10]:
        add("listed_name", variant(name, rng), True)
    for name in picks[10:15]:
        add("listed_typo", typo(name, rng), True)
    for name, word in zip(picks[15:], SWAPS, strict=True):
        words = name.split()
        target = max(range(len(words)), key=lambda i: len(words[i]))
        words[target] = word
        add("trap", " ".join(words), False)

    OUT.write_text("".join(json.dumps(i) + "\n" for i in items))
    await screen.aclose()
    print({k: sum(i["kind"] == k for i in items) for k in {i["kind"] for i in items}}, published)
    for i in items:
        if i["category"] == "screen":
            print(i["kind"], "|", i["query"])


if __name__ == "__main__":
    asyncio.run(main())
