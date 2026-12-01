"""Frozen tool outputs so every config sees identical data. Record once (live), then replay."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from companylens.clients.sanctions import SanctionsClient
from companylens.config import get_settings
from companylens.models import ToolResult
from companylens.privacy import model_safe
from companylens.tools.company_tools import build_registry
from companylens.tools.registry import ToolDefinition, ToolRegistry

SNAP = Path(__file__).parent / "snapshots" / "snapshot.json"
SET = Path(__file__).parent / "companies" / "set.json"
PER_COMPANY = [
    "get_company_profile",
    "get_officers",
    "get_filing_history",
    "get_psc",
    "get_charges",
    "get_insolvency",
    "check_fca_register",
    "search_news",
]


FRESH = Path(__file__).parent / "companies" / "fresh.jsonl"
KYC = Path(__file__).parent / "companies" / "kyc.jsonl"


def load_all_items() -> list[dict[str, Any]]:
    """Items from set.json (dev/test) plus fresh.jsonl (the post-test fresh set), if present."""
    items: list[dict[str, Any]] = json.loads(SET.read_text())["items"]
    for extra in (FRESH, KYC):
        if extra.exists():
            items += [json.loads(line) for line in extra.read_text().splitlines() if line.strip()]
    return items


def key(tool: str, args: dict[str, Any]) -> str:
    """Stable key; ignores limits/paging args and case of free-text args."""
    a = {
        k: (v.lower().strip() if isinstance(v, str) else v)
        for k, v in args.items()
        if k not in ("limit", "days")
    }
    return tool + "|" + json.dumps(a, sort_keys=True)


class Store:
    """JSON-backed map of key -> ToolResult. ``live`` registry fills misses when provided."""

    def __init__(self, live: ToolRegistry | None = None) -> None:
        self.data: dict[str, dict[str, Any]] = json.loads(SNAP.read_text()) if SNAP.exists() else {}
        self.live = live
        self.misses = 0
        self._sanctions: SanctionsClient | None = None

    def save(self) -> None:
        SNAP.parent.mkdir(exist_ok=True)
        SNAP.write_text(json.dumps(self.data, indent=0, default=str))

    async def call(self, tool: str, **args: Any) -> ToolResult:
        k = key(tool, args)
        if k not in self.data and tool == "check_sanctions" and self.live is None:
            # A pure local screen of the cached list, so replay can compute any name.
            self._sanctions = self._sanctions or SanctionsClient()
            return await self._sanctions.check(**args)
        if k not in self.data:
            self.misses += 1
            if self.live is None:
                return ToolResult(
                    tool=tool,
                    args=args,
                    ok=False,
                    source_url="snapshot://miss",
                    retrieved_at=_epoch(),
                    error="not in snapshot",
                )
            res = await self.live.get(tool).fn(**args)
            # Individuals' names are never written to the committed snapshot.
            res.data = model_safe(tool, res.data)
            self.data[k] = json.loads(res.model_dump_json())
        return ToolResult.model_validate(self.data[k])

    def registry(self, base: ToolRegistry) -> ToolRegistry:
        """A registry with the same schemas whose functions read from this store."""
        reg = ToolRegistry()
        for d in base.all_tools():

            def make(name: str) -> Any:
                async def fn(**kw: Any) -> ToolResult:
                    return await self.call(name, **kw)

                return fn

            reg.register(ToolDefinition(d.name, d.description, d.parameters, make(d.name)))
        return reg


def _epoch() -> Any:
    from datetime import UTC, datetime

    return datetime(2026, 1, 1, tzinfo=UTC)


async def backfill() -> None:
    """Record core checks and sanctions screening for every company profile in the snapshot.

    Adds only missing keys, so earlier recorded values are never changed.
    """
    store = Store(build_registry(get_settings()))
    profiles = [
        (v["args"]["company_number"], (v["data"] or {}).get("company_name"))
        for k, v in list(store.data.items())
        if k.startswith("get_company_profile|") and v["ok"]
    ]
    sem = asyncio.Semaphore(3)

    async def one(number: str, name: str | None) -> None:
        async with sem:
            await store.call("get_charges", company_number=number)
            await store.call("get_insolvency", company_number=number)
            await store.call("check_sanctions", name=name or number, company_number=number)

    await asyncio.gather(*(one(n, m) for n, m in profiles))
    store.save()
    print("profiles", len(profiles), "new entries", store.misses)


async def add_names() -> None:
    """Add the company_name field (missing from early recordings) and screen by that name.

    Only that field is added to existing profile entries; other recorded values are kept.
    """
    live = build_registry(get_settings())
    store = Store(live)
    for k, v in list(store.data.items()):
        if not (k.startswith("get_company_profile|") and v["ok"]):
            continue
        number = v["args"]["company_number"]
        if not v["data"].get("company_name"):
            res = await live.get("get_company_profile").fn(company_number=number)
            if res.ok and res.data:
                v["data"] = {"company_name": res.data["company_name"], **v["data"]}
        if name := v["data"].get("company_name"):
            await store.call("check_sanctions", name=name, company_number=number)
    store.save()
    missing = sum(
        1
        for k, v in store.data.items()
        if k.startswith("get_company_profile|") and v["ok"] and not v["data"].get("company_name")
    )
    print("profiles still without a name:", missing, "new entries", store.misses)


async def record(only_split: str | None = None) -> None:
    live = build_registry(get_settings())
    store = Store(live)
    items = [i for i in load_all_items() if only_split in (None, i["split"])]
    sem = asyncio.Semaphore(3)

    async def one(it: dict[str, Any]) -> None:
        async with sem:
            cat = it["category"]
            if cat in ("unique_name", "ambiguous", "nonexistent"):
                await store.call("search_companies", query=it["query"])
            if cat in ("unique_name", "number"):
                n = it["expected_number"]
                prof = await store.call("get_company_profile", company_number=n)
                name = (prof.data or {}).get("company_name", it["query"])
                for t in PER_COMPANY[1:]:
                    if t in ("check_fca_register", "search_news"):
                        await store.call(
                            t,
                            company_name=name,
                            **({"company_number": n} if t == "check_fca_register" else {}),
                        )
                    else:
                        await store.call(t, company_number=n)
                await store.call("check_sanctions", name=name, company_number=n)
            if cat == "ambiguous":
                res = await store.call("search_companies", query=it["query"])
                for c in (res.data or {}).get("candidates", [])[:3]:
                    await store.call("get_company_profile", company_number=c["number"])

    await asyncio.gather(*(one(i) for i in items))
    store.save()
    for it in items:  # GDELT allows ~1 request / 5 s: fetch news sequentially, retry failures
        if it["category"] not in ("unique_name", "number"):
            continue
        prof = await store.call("get_company_profile", company_number=it["expected_number"])
        name = (prof.data or {}).get("company_name", it["query"])
        k = key("search_news", {"company_name": name})
        for _ in range(3):
            if k in store.data and store.data[k]["ok"]:
                break
            store.data.pop(k, None)
            await store.call("search_news", company_name=name)
            await asyncio.sleep(7)
    store.save()
    print("recorded", len(store.data), "entries")


if __name__ == "__main__":
    import sys

    asyncio.run(record(sys.argv[1] if len(sys.argv) > 1 else None))
