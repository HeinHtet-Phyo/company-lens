"""Compare the claims a sentence makes with the recorded field values.

Covers the facts reports state most: charges, officers, PSCs, status, overdue filings,
insolvency and sanctions screening. It is not a general faithfulness check: a false claim
phrased outside these patterns is not caught here.
"""

from __future__ import annotations

import re

from companylens.models import Evidence

_N = r"(\d+)"
# (claim pattern, tool, key). Sentences are normalised so "no"/"zero" and number words are digits.
_COUNTS: list[tuple[str, str, str]] = [
    (rf"{_N} outstanding\b", "get_charges", "outstanding"),
    (rf"{_N} (?:charges? )?(?:have been |are |were )?satisfied\b", "get_charges", "satisfied"),
    (rf"{_N} (?:registered )?charges?\b(?! (?:outstanding|satisfied))", "get_charges", "total"),
    (rf"{_N} active directors?\b", "get_officers", "active_directors"),
    (rf"{_N} (?:active )?secretar(?:y|ies)\b", "get_officers", "active_secretaries"),
    (
        rf"{_N} (?:director |officer )?resignations?\b",
        "get_officers",
        "resignations_last_12m",
    ),
    (
        rf"{_N} (?:directors?|officers?) (?:have |has )?resign",
        "get_officers",
        "resignations_last_12m",
    ),
    (
        rf"{_N} (?:registered |active )?(?:persons? with significant control|PSCs?\b)",
        "get_psc",
        "total_count",
    ),
]
_STATUS = re.compile(
    r"\b(?:status is|(?:company|it|which) is(?: currently)?(?: an?)?(?: in)?|has been)\s+"
    r"(active|dissolved|liquidation|administration|liquidated)\b",
    re.I,
)
_WORD_NUMBERS = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty"
).split()


def _normalise(text: str) -> str:
    out = re.sub(r"\b(?:no|zero)\b", "0", text, flags=re.I)
    for i, word in enumerate(_WORD_NUMBERS, 1):
        out = re.sub(rf"\b{word}\b", str(i), out, flags=re.I)
    return out


def _value(evidence: list[Evidence], tool: str, pattern: str) -> str | None:
    """First capture of *pattern* in a successful excerpt of *tool* (excerpts may be truncated)."""
    for ev in evidence:
        if ev.tool == tool and ev.excerpt.startswith("{") and (m := re.search(pattern, ev.excerpt)):
            return m.group(1)
    return None


def _field(evidence: list[Evidence], tool: str, key: str) -> str | None:
    return _value(evidence, tool, rf'"{key}":\s*("[^"]*"|\d+|true|false|\[\]|\[)')


def contradiction(text: str, evidence: list[Evidence]) -> str | None:
    """Return the name of the contradicted field, or None."""
    s = _normalise(text)
    for pattern, tool, key in _COUNTS:
        for m in re.finditer(pattern, s, re.I):
            have = _field(evidence, tool, key)
            if have is not None and have != m.group(1):
                return key
    status = _field(evidence, "get_company_profile", "status")
    if status:
        for m in _STATUS.finditer(s):
            claimed = m.group(1).lower().replace("liquidated", "liquidation")
            if claimed != status.strip('"').lower():
                return "status"
    for noun, key in (
        ("accounts", "accounts"),
        ("confirmation statement", "confirmation_statement"),
    ):
        have = _value(
            evidence, "get_company_profile", rf'"{key}":\s*\{{[^}}]*"overdue":\s*(true|false)'
        )
        if have is None or noun not in s.lower() or "overdue" not in s.lower():
            continue
        negated = bool(re.search(r"\bnot\b|\b0\b[^,]*overdue|overdue[^,]*:\s*False", s, re.I))
        if negated == (have == "true"):
            return f"{key} overdue"
    negated = bool(re.search(r"\b0\b(?![-\d])|\bnot\b|\bnone\b", s, re.I))
    if re.search(r"sanction", s, re.I) and re.search(r"match|listed|appears", s, re.I):
        found = [
            hit.group(1)
            for ev in evidence
            if ev.tool == "check_sanctions"
            and (hit := re.search(r'"possible_match":\s*(true|false)', ev.excerpt))
        ]
        have = ("true" if "true" in found else "false") if found else None
        if have is not None and negated == (have == "true"):
            return "possible_match"
    if re.search(r"insolvency (?:record|case|history|filing)|history of insolvency", s, re.I):
        cases = _field(evidence, "get_insolvency", "cases")
        history = _field(evidence, "get_company_profile", "has_insolvency_history")
        if not negated and cases == "[]" and history != "true":
            return "insolvency cases"
        if negated and (cases == "[" or history == "true"):
            return "insolvency cases"
    return None
