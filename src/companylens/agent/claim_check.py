"""Deterministic + LLM-assisted claim verification for CompanyLens reports."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from companylens.agent.sentence_check import split_sentences
from companylens.models import Evidence, Fact, Report

# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass
class ClaimCheckResult:
    passed: bool  # overall pass/fail
    checked_facts: int
    failed_facts: list[str] = field(default_factory=list)  # field names that failed
    checked_sentences: int = 0
    failed_sentences: list[str] = field(default_factory=list)  # unsupported sentences
    path_taken: str = "passed"  # "passed" | "repaired" | "dropped"
    limitations_added: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Deterministic fact check
# ---------------------------------------------------------------------------


def _evidence_by_id(evidence: list[Evidence]) -> dict[str, Evidence]:
    return {ev.id: ev for ev in evidence}


def _value_in_excerpt(value: str, excerpt: str) -> bool:
    """Return True if *value* appears as a substring (case-insensitive) in *excerpt*."""
    return value.lower() in excerpt.lower()


def _date_partial_match(value: str, excerpt: str) -> bool:
    """Allow year-month match for dates: 'YYYY-MM' anywhere in excerpt."""
    # Extract YYYY-MM prefix from value like "2023-05-01" or "2023-05"
    m = re.match(r"(\d{4}-\d{2})", value)
    if m:
        return m.group(1) in excerpt
    return False


def check_facts_against_evidence(
    facts: list[Fact],
    evidence: list[Evidence],
) -> tuple[bool, list[str]]:
    """Exact-match check for each Fact.

    For each Fact, verify its value appears in the excerpts of the cited
    evidence items.  Returns ``(all_passed, failed_field_names)``.

    - Booleans and numbers: convert to string and check substring.
    - Dates: allow partial match (year-month is enough).
    """
    ev_map = _evidence_by_id(evidence)
    failed: list[str] = []

    for fact in facts:
        # Gather excerpts from cited evidence
        cited_excerpts: list[str] = []
        for ev_id in fact.evidence_ids:
            ev = ev_map.get(ev_id)
            if ev:
                cited_excerpts.append(ev.excerpt)

        if not cited_excerpts:
            # No evidence to verify against - mark as failed
            failed.append(fact.field)
            continue

        combined = " ".join(cited_excerpts)
        value = fact.value

        found = _value_in_excerpt(value, combined) or _date_partial_match(value, combined)

        if not found:
            failed.append(fact.field)

    all_passed = len(failed) == 0
    return all_passed, failed


# ---------------------------------------------------------------------------
# LLM sentence-level check
# ---------------------------------------------------------------------------

_SENTENCE_CHECK_SYSTEM = (
    "You are a fact-checking assistant. "
    "You will be given numbered summary sentences and evidence excerpts. "
    "For EVERY sentence, determine whether it is supported by the evidence. "
    'Respond with one JSON object: {"results": [{"index": <sentence number>, '
    '"verdict": "supported"|"unsupported"|"not_a_claim"}, ...]} with one entry per sentence. '
    "Only mark as 'not_a_claim' if the sentence is a boilerplate disclaimer or contains no factual claim."
)

_KEEP = ("supported", "not_a_claim")


def _norm(text: str) -> str:
    """Comparable form of a sentence: no bullet, citations, quotes, punctuation or case."""
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = re.sub(r"[^\w\s]", " ", text.lower())
    return " ".join(text.split())


def _split_sentences(text: str) -> list[str]:
    """Split text into sentences, the same way the deterministic gate does."""
    return split_sentences(text)


def _parse_items(raw: str) -> list[Any]:
    """Return the list of verdict objects in a checker reply, or ``[]`` if it is unreadable."""
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        parsed: Any = json.loads(text)
    except json.JSONDecodeError:
        # Salvage a JSON object or array embedded in prose.
        m = re.search(r"[\[{].*[\]}]", text, re.S)
        try:
            parsed = json.loads(m.group(0)) if m else []
        except json.JSONDecodeError:
            return []
    if isinstance(parsed, dict) and "verdict" in parsed:
        return [parsed]
    if isinstance(parsed, dict):
        for key in ("results", "sentences", "items", "verdicts"):
            if isinstance(parsed.get(key), list):
                return list(parsed[key])
        return next((list(v) for v in parsed.values() if isinstance(v, list)), [])
    return list(parsed) if isinstance(parsed, list) else []


def _match_verdicts(sentences: list[str], items: list[Any]) -> list[str | None]:
    """Give each sentence the checker's verdict, or ``None`` when the reply has none for it.

    Matching is by the 1-based ``index`` first, then by normalised sentence text, then by
    position when the reply has exactly one entry per sentence and no usable keys.
    """
    out: list[str | None] = [None] * len(sentences)
    by_text = {_norm(s): i for i, s in enumerate(sentences)}
    dicts = [it for it in items if isinstance(it, dict) and "verdict" in it]
    unmatched: list[str] = []
    for item in dicts:
        verdict = str(item.get("verdict", "")).strip().lower()
        idx = item.get("index", item.get("id"))
        pos: int | None = None
        if isinstance(idx, (int, str)) and str(idx).strip().isdigit():
            n = int(str(idx).strip()) - 1
            pos = n if 0 <= n < len(sentences) else None
        if pos is None:
            pos = by_text.get(_norm(str(item.get("sentence", ""))))
        if pos is None:
            unmatched.append(verdict)
        elif out[pos] is None:
            out[pos] = verdict
    if unmatched and len(dicts) == len(sentences) and len(unmatched) == len(dicts):
        out = list(unmatched)
    return out


async def check_summary_against_evidence(
    summary: str,
    evidence: list[Evidence],
    llm_client: Any,  # companylens.llm.LLMClient
    model: str,
) -> tuple[list[str], list[str]]:
    """Ask the checker model which summary sentences the evidence supports.

    Returns ``(supported_sentences, unsupported_sentences)``. Only a sentence the checker
    explicitly marks ``unsupported`` (or with an unknown verdict word) is unsupported. A
    sentence the reply does not cover, or a reply that cannot be read at all, leaves the
    sentence in place: the deterministic gate in ``sentence_check`` still checks every one.
    """
    sentences = _split_sentences(summary)
    if not sentences:
        return [], []

    evidence_text = "\n\n".join(f"[{ev.id}] ({ev.tool}) {ev.for_model}" for ev in evidence)
    sentences_block = "\n".join(f"{n}. {s}" for n, s in enumerate(sentences, 1))
    user_content = (
        f"Evidence:\n{evidence_text}\n\n"
        f"Sentences to check:\n{sentences_block}\n\n"
        "Return the JSON object with one result per sentence number."
    )

    message, *_ = await llm_client.chat(
        messages=[
            {"role": "system", "content": _SENTENCE_CHECK_SYSTEM},
            {"role": "user", "content": user_content},
        ],
        response_format={"type": "json_object"},
        temperature=0,
        model=model,
    )

    verdicts = _match_verdicts(sentences, _parse_items(message.content or ""))
    supported: list[str] = []
    unsupported: list[str] = []
    for sentence, verdict in zip(sentences, verdicts, strict=True):
        if verdict is None or verdict in _KEEP:
            supported.append(sentence)
        else:
            unsupported.append(sentence)
    return supported, unsupported


# ---------------------------------------------------------------------------
# Full claim-check pipeline
# ---------------------------------------------------------------------------

_REPAIR_SYSTEM = (
    "You are a report editor. "
    "You will be given a summary and a list of sentences that are NOT supported by evidence. "
    "Rewrite the summary removing or softening unsupported claims. "
    "Preserve factual, supported content. Return only the revised summary text."
)


async def run_claim_check(
    report: Report,
    llm_client: Any,
    model: str,
) -> tuple[Report, ClaimCheckResult]:
    """Run the full claim-check pipeline.

    1. check_facts_against_evidence
    2. check_summary_against_evidence
    3. If summary has unsupported sentences: regenerate once with feedback
    4. If still unsupported after regeneration: drop those sentences, add to limitations
    5. Return updated report and result
    """
    # Step 1 - fact check
    facts_passed, failed_facts = check_facts_against_evidence(report.facts, report.evidence)
    checked_facts = len(report.facts)

    # Step 2 - sentence check
    supported_sents, unsupported_sents = await check_summary_against_evidence(
        report.summary, report.evidence, llm_client, model
    )
    checked_sentences = len(supported_sents) + len(unsupported_sents)

    limitations_added: list[str] = []
    path_taken = "passed"

    if unsupported_sents:
        # Step 3 - attempt one repair
        path_taken = "repaired"
        repair_prompt = (
            f"Original summary:\n{report.summary}\n\n"
            f"Unsupported sentences to remove or soften:\n"
            + "\n".join(f"- {s}" for s in unsupported_sents)
        )
        repair_message, *_ = await llm_client.chat(
            messages=[
                {"role": "system", "content": _REPAIR_SYSTEM},
                {"role": "user", "content": repair_prompt},
            ],
            temperature=0,
            model=model,
        )
        repaired_summary: str = (repair_message.content or "").strip()
        if not _split_sentences(repaired_summary):
            # An empty repair must not wipe the summary: keep what the checker accepted.
            repaired_summary = " ".join(supported_sents)

        # Step 4 - check the repaired summary
        _, still_unsupported = await check_summary_against_evidence(
            repaired_summary, report.evidence, llm_client, model
        )

        if still_unsupported:
            # Drop remaining unsupported sentences
            path_taken = "dropped"
            all_sents = _split_sentences(repaired_summary)
            kept = [s for s in all_sents if s not in still_unsupported]
            final_summary = (
                " ".join(kept)
                if kept
                else "No claim in the generated summary could be verified against the evidence."
            )
            limitations_added = [
                f"{len(still_unsupported)} summary sentence(s) removed because they could not "
                "be verified against the evidence."
            ]
        else:
            final_summary = repaired_summary
            still_unsupported = []

        # Rebuild report with updated summary and limitations
        updated_limitations = list(report.limitations) + limitations_added
        updated_report = report.model_copy(
            update={"summary": final_summary, "limitations": updated_limitations}
        )
    else:
        updated_report = report
        still_unsupported = []

    overall_passed = facts_passed and len(still_unsupported) == 0

    result = ClaimCheckResult(
        passed=overall_passed,
        checked_facts=checked_facts,
        failed_facts=failed_facts,
        checked_sentences=checked_sentences,
        failed_sentences=still_unsupported if unsupported_sents else unsupported_sents,
        path_taken=path_taken,
        limitations_added=limitations_added,
    )

    return updated_report, result


class CountingLLM:
    """Proxy that sums token/cost usage of the calls made through it."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost = 0.0
        self.calls = 0

    async def chat(self, *args: Any, **kwargs: Any) -> Any:
        out = await self.inner.chat(*args, **kwargs)
        self.input_tokens += out[1]
        self.output_tokens += out[2]
        self.cost += out[3]
        self.calls += 1
        return out
