"""Independent sentence-level faithfulness judge (different model family from the agent)."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from companylens.config import AgentConfig, get_settings
from companylens.llm import LLMClient

JUDGE_MODEL = "google/gemma-3-27b-it"
CACHE = Path(__file__).parent / "results" / "judge_cache.json"
_PROMPT = (
    "You are a strict fact-checker. Given EVIDENCE excerpts and numbered SENTENCES from a report, "
    "decide for each sentence whether every factual claim in it is directly supported by the "
    'evidence. Reply with JSON only: {"verdicts": [{"i": 0, "supported": true}, ...]}. '
    "A sentence with any claim not in the evidence is unsupported. Citations like [e1] are not claims."
)

# v2: stricter. Added after the hand check showed v1 marked 19 of 20 sentences supported while the
# author fully supported 5. Its agreement on those 20 labels is in-sample, not a validation.
_PROMPT_V2 = (
    "You are a strict fact-checker. Given EVIDENCE items and numbered SENTENCES from a report, "
    "mark a sentence supported ONLY if every part of it is directly stated by the evidence items "
    "it cites. Mark it unsupported if ANY of these apply: it adds an interpretation, opinion, "
    "hedge or consequence (for example 'may indicate', 'significant', 'stable', 'recently'); it "
    "says nothing was found or recorded where the evidence item is an error, is missing, or was "
    "not checked; any part of it comes only from an item it does not cite; it states a detail "
    "that is not visible in the evidence text; it uses general knowledge. An evidence item that "
    "is an error message supports only the statement that the check was unavailable. "
    'Reply with JSON only: {"verdicts": [{"i": 0, "supported": true}, ...]}. '
    "Citations like [e1] are not claims."
)
PROMPTS = {"v1": _PROMPT, "v2": _PROMPT_V2}


def sentences(summary: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\[])", summary.strip())
    return [p for p in parts if len(p.split()) >= 3]


def judge_client() -> LLMClient:
    cfg = AgentConfig(
        "judge", "nebius", JUDGE_MODEL, JUDGE_MODEL, JUDGE_MODEL, use_claim_check=False
    )
    return LLMClient(cfg, get_settings())


async def judge_report(
    report: dict[str, Any], llm: LLMClient, version: str = "v1"
) -> dict[str, Any]:
    sents = sentences(report["summary"])
    if not sents:
        return {"n": 0, "unsupported": 0, "cost": 0.0}
    ev = "\n".join(
        f"[{e['id']}] {e['tool']}: {e.get('model_excerpt') or e['excerpt']}"
        for e in report["evidence"]
    )
    num = "\n".join(f"{i}. {s}" for i, s in enumerate(sents))
    try:
        msg, _, _, cost = await llm.chat(
            messages=[
                {"role": "system", "content": PROMPTS[version]},
                {"role": "user", "content": f"EVIDENCE:\n{ev}\n\nSENTENCES:\n{num}"},
            ],
            temperature=0,
            model=JUDGE_MODEL,
            response_format={"type": "json_object"},
            max_tokens=600,
        )
    except Exception:
        return {"n": len(sents), "unsupported": 0, "cost": 0.0, "ok": False}
    try:
        text = re.sub(r"^```(?:json)?|```$", "", (msg.content or "").strip(), flags=re.M).strip()
        v = json.loads(text)["verdicts"]
        bad = sum(1 for x in v if not x.get("supported", True))
        return {"n": len(sents), "unsupported": bad, "cost": cost, "ok": True}
    except Exception:
        return {"n": len(sents), "unsupported": 0, "cost": cost, "ok": False}


async def judge_each(
    report: dict[str, Any], llm: LLMClient, version: str = "v1"
) -> tuple[list[bool], float]:
    """Per-sentence verdicts (True = supported) using the same prompt as ``judge_report``."""
    sents = sentences(report["summary"])
    ev = "\n".join(
        f"[{e['id']}] {e['tool']}: {e.get('model_excerpt') or e['excerpt']}"
        for e in report["evidence"]
    )
    num = "\n".join(f"{i}. {s}" for i, s in enumerate(sents))
    msg, _, _, cost = await llm.chat(
        messages=[
            {"role": "system", "content": PROMPTS[version]},
            {"role": "user", "content": f"EVIDENCE:\n{ev}\n\nSENTENCES:\n{num}"},
        ],
        temperature=0,
        model=JUDGE_MODEL,
        response_format={"type": "json_object"},
        max_tokens=600,
    )
    text = re.sub(r"^```(?:json)?|```$", "", (msg.content or "").strip(), flags=re.M).strip()
    by_i = {int(v["i"]): bool(v["supported"]) for v in json.loads(text)["verdicts"]}
    return [by_i[i] for i in range(len(sents))], cost


async def judge_rows(
    rows: list[dict[str, Any]], key: str, version: str = "v1"
) -> dict[str, dict[str, Any]]:
    if version != "v1":
        key = f"{version}:{key}"
    cache: dict[str, Any] = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    llm = judge_client()
    sem = asyncio.Semaphore(3)

    async def one(r: dict[str, Any]) -> None:
        k = f"{key}|{r['id']}"
        rep = r["response"].get("report")
        if rep is None or (k in cache and cache[k].get("ok")):
            return
        async with sem:
            cache[k] = await judge_report(rep, llm, version)

    await asyncio.gather(*(one(r) for r in rows))
    CACHE.write_text(json.dumps(cache))
    return {k: v for k, v in cache.items() if k.startswith(key + "|")}
