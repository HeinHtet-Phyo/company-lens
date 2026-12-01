"""Make sure the summary mentions every red flag shown next to it.

A flag counts as mentioned when a summary sentence states it affirmatively. Otherwise a plain
factual sentence is appended, built from the flag and cited to the flag's evidence. Detection
is deliberately strict: a missed mention only repeats a fact, it never hides one.
"""

from __future__ import annotations

import re

from companylens.models import Evidence, RedFlag

_NEGATED = re.compile(r"\b(?:no|not|none|zero|0)\b", re.I)
# Removed before matching: the look-back window's own "12", and the R10 hedge's "not".
_BOILERPLATE = re.compile(
    r"(?:past|last|previous) (?:12|twelve) months|not a finding that the company is sanctioned"
    r"|\[[^\]]*\]",
    re.I,
)
_MENTION: dict[str, str] = {
    "R1": r"accounts?\b.*\boverdue|overdue\b.*\baccounts?\b",
    "R2": r"confirmation statement.*\boverdue|overdue.*confirmation statement",
    "R3": r"\b(?:liquidation|liquidated|dissolved|administration|receivership|dormant|closed|"
    r"voluntary arrangement)\b",
    "R4": r"[1-9]\d* outstanding|outstanding charges?:? [1-9]",
    "R5": r"insolvency|liquidation|administration|winding",
    "R6": r"less than 12 months",
    "R7": r"\b(?:[2-9]|[1-9]\d+|two|three|four|five|six|seven|eight|nine|ten)\b[^.]*resign|"
    r"resignations?[^.]*\b(?:[2-9]|[1-9]\d+)\b",
    "R8": r"\bFCA\b",
    "R9": r"overseas",
    "R11": r"dormant",
    "R12": r"changed its name|name changes?",
    "R10": r"sanctions? list.*match|match.*sanctions? list|possible[^.]*sanctions? match",
}


def mentions(summary: str, rule_id: str) -> bool:
    """True if some sentence of *summary* states the rule's fact (and does not negate it)."""
    pattern = _MENTION.get(rule_id)
    if pattern is None:
        return False
    for sentence in re.split(r"(?<=[.!?\]])\s+(?=[A-Z0-9])", summary):
        text = _BOILERPLATE.sub(" ", sentence)
        # R4's pattern already requires a non-zero count, so "6 outstanding and 0 satisfied"
        # is a mention.
        negated = rule_id != "R4" and _NEGATED.search(text)
        if re.search(pattern, text, re.I) and not negated:
            return True
    return False


def _plain(flag: RedFlag) -> str:
    """The flag's fact alone, without the interpretation the flag card adds."""
    text = flag.explanation
    number = re.search(r"\d{4}-\d{2}-\d{2}|\d+", text)
    value = number.group(0) if number else ""
    quoted = re.search(r"'([^']+)'", text)
    name = quoted.group(1) if quoted else ""
    if flag.rule_id == "R1":
        return "Companies House shows the accounts as overdue"
    if flag.rule_id == "R2":
        return "Companies House shows the confirmation statement as overdue"
    if flag.rule_id == "R3":
        return f"The recorded company status is '{name}'"
    if flag.rule_id == "R4":
        return (
            f"There is {value} outstanding charge registered"
            if value == "1"
            else f"There are {value} outstanding charges registered"
        )
    if flag.rule_id == "R5":
        return "Insolvency history is recorded for the company"
    if flag.rule_id == "R6":
        return f"The company was incorporated on {value}, less than 12 months ago"
    if flag.rule_id == "R7":
        return f"There are {value} director resignations recorded in the past 12 months"
    if flag.rule_id == "R9":
        return "A corporate person with significant control is registered overseas"
    if flag.rule_id == "R11":
        return "The company appears to be dormant according to its own filings"
    if flag.rule_id == "R12":
        return f"The company changed its name {value} times in the last 3 years"
    if flag.rule_id == "R10":
        listed = re.search(r"Listed name '(.*?)', match score", text)
        return (
            "There is a possible match on the UK Sanctions List"
            + (f" with the listed name '{listed.group(1)}'" if listed else "")
            + ", for human review; this is not a finding that the company is sanctioned"
        )
    return f"The FCA Register check raised rule {flag.rule_id}"


def missing_flag_sentences(summary: str, flags: list[RedFlag], evidence: list[Evidence]) -> str:
    """Sentences for the flags the summary does not mention, most severe first."""
    order = {"high": 0, "warning": 1, "info": 2}
    profile = next((e.id for e in evidence if e.tool == "get_company_profile"), None)
    out: list[str] = []
    for flag in sorted(flags, key=lambda f: order.get(str(f.severity), 3)):
        if mentions(summary, flag.rule_id):
            continue
        ids = flag.evidence_ids
        # The profile's insolvency-history field raises R5 even when the case list is empty.
        if flag.rule_id == "R5" and "Companies House records" in flag.explanation and profile:
            ids = [profile]
        cites = "".join(f"[{i}]" for i in ids)
        out.append(f"{_plain(flag)}{' ' + cites if cites else ''}.")
    return " ".join(out)
