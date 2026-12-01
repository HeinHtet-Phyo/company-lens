"""Deterministic gate on summary sentences: repair what can be repaired, drop the rest.

A sentence survives only if it has no opinion or inference wording, cites evidence from a check
that actually ran, cites the check that covers each topic it mentions, and every number and date
in it appears in the evidence it cites.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from companylens.agent.contradictions import contradiction
from companylens.agent.flag_mentions import missing_flag_sentences
from companylens.models import Evidence, Fact, Report

_CITE = re.compile(r"\[\s*e\d+(?:\s*,\s*e\d+)*\s*\]")
_ID = re.compile(r"e\d+")
_OPINION = re.compile(
    r"\b(may|might|could|likely|possibly|potential(?:ly)?|suggest\w*|indicat\w*|signal\w*|"
    r"impl(?:y|ies|ying)|concern\w*|caution\w*|advis\w*|significant(?:ly)?|stable|stability|"
    r"instability|healthy|sound|strong|weak|transparen\w*|opacity|opaque|risks?|despite|"
    r"adverse|however|recent(?:ly)?|notabl[ey]|typical\w*|reflect\w*|support\w*|meaning)\b",
    re.I,
)
# Trailing clauses that only interpret the fact before them.
_TAIL = re.compile(
    r",\s*(?:which|indicating|suggesting|signal\w*|reflecting|supporting|meaning|reducing|"
    r"raising|implying|typical|though\s+this|potentially)\b.*$",
    re.I,
)
# The one fixed phrase from rule R10, and wording that reports a check as not run.
# Also terms of art: "significant control" (PSC) and the month May.
_ALLOWED = re.compile(
    r"possible match[^.]*?for human review|significant control|most recent|\bMay\s+(?=\d)|(?<=\d )May\b",
    re.I,
)
_NOT_RUN = re.compile(
    r"unavailable|not (?:be |currently |yet )?(?:checked|performed|available)|did not run", re.I
)
_TOPICS: list[tuple[re.Pattern[str], tuple[str, ...]]] = [
    (re.compile(r"news|media|press\b", re.I), ("search_news",)),
    (re.compile(r"\bFCA\b|regulat|authoris", re.I), ("check_fca_register",)),
    (re.compile(r"sanction", re.I), ("check_sanctions",)),
    (
        re.compile(r"insolven|liquidat|winding|administrat(?:ion|or)", re.I),
        ("get_insolvency", "get_company_profile", "get_filing_history"),
    ),
    (
        re.compile(r"\bcharges?\b|mortgage|debenture|secured", re.I),
        ("get_charges", "get_company_profile"),
    ),
    (re.compile(r"\bPSCs?\b|significant control", re.I), ("get_psc",)),
    (re.compile(r"director|secretar|officer|resign", re.I), ("get_officers", "get_filing_history")),
    (
        re.compile(r"overdue|confirmation statement|\baccounts\b|incorporat|\bSIC\b", re.I),
        ("get_company_profile", "get_filing_history"),
    ),
    (re.compile(r"filing|\bfiled\b", re.I), ("get_filing_history", "get_company_profile")),
]
_MONTHS = "january february march april may june july august september october november december"
_MONTH_NO = {m: f"{i:02d}" for i, m in enumerate(_MONTHS.split(), 1)}
_DATE = re.compile(
    r"\b(?:(\d{1,2})(?:st|nd|rd|th)?\s+)?(" + "|".join(_MONTH_NO) + r")\s+(?:(\d{1,2}),?\s+)?"
    r"(\d{4})\b",
    re.I,
)
_ISO = re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b")
_WINDOW = re.compile(r"\b(?:past|last|previous)\s+(?:12|twelve)\s+months\b|\bpast year\b", re.I)
_NUMBER_WORDS = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty"
).split()
_WORDS = {w: str(i) for i, w in enumerate(_NUMBER_WORDS, 1)}
_NUM = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?![\w])")
_ZERO = re.compile(r'(?::\s*0\b|:\s*\[\]|"total(?:_count)?":\s*0)')


@dataclass
class GateResult:
    """Outcome of the gate."""

    summary: str
    removed: list[tuple[str, str]] = field(default_factory=list)  # (sentence, reason)
    repaired: int = 0
    used_fallback: bool = False


_ABBREVIATION = re.compile(r"(?:\b(?:Co|Ltd|Inc|No|St|Plc)|\b[A-Z])\.$", re.I)
_CLAIM_CHECK_FALLBACK = "No claim in the generated summary could be verified"


_BULLET = re.compile(r"^\s*(?:[-*\u2022\u2013\u2014]+|\d{1,2}[.)])\s+")


def split_sentences(text: str) -> list[str]:
    """Split a summary into sentences, keeping trailing citations with their sentence.

    Each line is split on its own (bullet markers such as ``-`` or ``1.`` are dropped), so a
    summary written one sentence per line or as a list never turns into one long sentence.
    """
    out: list[str] = []
    for line in text.splitlines():
        line = _BULLET.sub("", line).strip()
        if not line:
            continue
        parts = re.split(r"(?<=[.!?\]])\s+(?=[A-Z0-9\"\u201c])", line)
        start = len(out)
        for part in (p.strip() for p in parts if p.strip()):
            if len(out) > start and _ABBREVIATION.search(out[-1]):
                out[-1] = f"{out[-1]} {part}"
            else:
                out.append(part)
    return out


def _ran(ev: Evidence) -> bool:
    return ev.excerpt.startswith("{")


def _numbers_ok(text: str, cited: str) -> bool:
    """Every date and number in *text* must appear in the cited excerpts."""
    body = _WINDOW.sub(" ", _CITE.sub(" ", text))
    for m in _DATE.finditer(body):
        day = m.group(1) or m.group(3)
        iso = f"{m.group(4)}-{_MONTH_NO[m.group(2).lower()]}"
        if day:
            iso += f"-{int(day):02d}"
        if iso not in cited:
            return False
    body = _DATE.sub(" ", body)
    for iso in _ISO.findall(body):
        if iso not in cited:
            return False
    body = _ISO.sub(" ", body)
    body = re.sub(
        r"\b(" + "|".join(_WORDS) + r")\b", lambda m: _WORDS[m.group(1).lower()], body, flags=re.I
    )
    have = {n.replace(",", "") for n in _NUM.findall(cited)}
    have |= {y for d in _ISO.findall(cited) for y in (d[:4],)}
    for n in _NUM.findall(body):
        value = n.replace(",", "")
        # "no X" is written as 0 in the data; a stated zero needs a zero or an empty list.
        if value == "0" and _ZERO.search(cited):
            continue
        if value not in have:
            return False
    return True


def check_sentence(
    sentence: str, evidence: dict[str, Evidence], company: str = ""
) -> tuple[str | None, str]:
    """Return (sentence to keep, "") or (None, reason). The kept text may be repaired."""
    cites = [i for group in _CITE.findall(sentence) for i in _ID.findall(group)]
    cites = list(dict.fromkeys(i for i in cites if i in evidence))
    text = _CITE.sub("", sentence).strip().rstrip(".").strip()
    # Words inside the company's own name are not opinions ("Strong Foundations Ltd").
    name = re.compile(re.escape(company), re.I) if company else None
    probe = _ALLOWED.sub(" ", name.sub(" ", text) if name else text)
    if _OPINION.search(probe):
        text = _TAIL.sub("", text).strip()
        left = _ALLOWED.sub(" ", name.sub(" ", text) if name else text)
        if _OPINION.search(left) or len(text.split()) < 4:
            return None, "opinion or inference"
    not_run = bool(_NOT_RUN.search(text))
    if not_run:
        # "X was unavailable" is only true if a check covering X actually failed.
        topics = [tools for pattern, tools in _TOPICS if pattern.search(text)]
        failed = {e.tool for e in evidence.values() if not _ran(e)}
        ran = {e.tool for e in evidence.values() if _ran(e)}
        if any(tools[0] in ran and tools[0] not in failed for tools in topics):
            return None, "says unavailable but the check ran"
    for pattern, tools in _TOPICS:
        if not pattern.search(text):
            continue
        if any(evidence[i].tool in tools and (_ran(evidence[i]) or not_run) for i in cites):
            continue
        # Repair a missing citation when a covering check did run.
        fix = next(
            (e.id for t in tools for e in evidence.values() if e.tool == t and _ran(e)), None
        )
        if fix is None or not_run:
            return None, "check not run"
        cites.append(fix)
    if not cites:
        return None, "no valid citation"
    if not not_run:
        cites = [i for i in cites if _ran(evidence[i])]
        if not cites:
            return None, "check not run"
    if not _numbers_ok(text, " ".join(evidence[i].excerpt for i in cites)):
        return None, "number or date not in cited evidence"
    if not not_run and (field_name := contradiction(text, list(evidence.values()))):
        return None, f"contradicts recorded {field_name}"
    return f"{text} {''.join(f'[{i}]' for i in cites)}.", ""


_IN_STATUS = {"liquidation", "administration", "receivership", "insolvency proceedings"}


def _count(n: int, one: str, many: str) -> str:
    return f"{'no' if n == 0 else n} {one if n == 1 else many}"


def _fact_sentence(f: Fact, subject: str) -> str | None:
    """One plain sentence for a structured fact, or None if the field has no wording."""
    value = f.value.strip()
    if f.field == "status":
        status = value.replace("-", " ").lower()
        if status in _IN_STATUS:
            return f"{subject} is in {status}"
        if status in {"active", "dissolved", "closed"}:
            return f"{subject} is {status}"
        return f'{subject} has status "{value}"'
    if f.field == "accounts_overdue" and value.lower() in {"true", "false"}:
        return "Its accounts are " + ("overdue" if value.lower() == "true" else "not overdue")
    if not value.isdigit():
        return None
    n = int(value)
    if f.field == "active_directors":
        return f"It has {_count(n, 'active director', 'active directors')}"
    if f.field == "resignations_last_12m":
        if n == 0:
            return "No director has resigned in the last 12 months"
        return f"{_count(n, 'director', 'directors')} resigned in the last 12 months"
    if f.field == "psc_count":
        who = _count(n, "person", "people")
        return f"It has {who} with significant control recorded"
    if f.field == "outstanding_charges":
        return f"It has {_count(n, 'outstanding charge', 'outstanding charges')}"
    return None


def fallback_summary(
    facts: list[Fact], company: str = "", evidence: dict[str, Evidence] | None = None
) -> str:
    """Plain sentences restating the structured facts, used when no sentence survives.

    When *evidence* is given each sentence must also pass :func:`check_sentence`.
    """
    subject = company.strip() or "The company"
    out: list[str] = []
    for f in facts:
        body = _fact_sentence(f, subject) if f.evidence_ids else None
        if body is None:
            continue
        sentence = f"{body} {''.join(f'[{i}]' for i in f.evidence_ids)}."
        if evidence is not None:
            checked = check_sentence(sentence, evidence, company)[0]
            if checked is None:
                continue
            sentence = checked
        out.append(sentence)
    return " ".join(out[:6]) or "No summary sentence could be verified against the evidence."


def gate_summary(
    summary: str, evidence: list[Evidence], facts: list[Fact], company: str = ""
) -> GateResult:
    """Apply :func:`check_sentence` to every sentence; fall back to the facts if none survive."""
    by_id = {e.id: e for e in evidence}
    kept: list[str] = []
    removed: list[tuple[str, str]] = []
    repaired = 0
    for sentence in split_sentences(summary):
        if sentence.startswith(_CLAIM_CHECK_FALLBACK):
            continue  # already counted by the claim check
        out, reason = check_sentence(sentence, by_id, company)
        if out is None:
            removed.append((sentence, reason))
        else:
            kept.append(out)
            repaired += _CITE.sub("", out).split() != _CITE.sub("", sentence).split()
    if kept:
        return GateResult(" ".join(kept), removed, repaired)
    fallback = fallback_summary(facts, company, by_id)
    return GateResult(fallback, removed, repaired, used_fallback=True)


def apply_gate(report: Report) -> Report:
    """Gate the summary, then add a sentence for any red flag it does not mention.

    The limitations say how many sentences were removed (without repeating them).
    """
    result = gate_summary(report.summary, report.evidence, report.facts, report.company.name)
    notes = list(report.limitations)
    if result.removed:
        notes.append(
            f"{len(result.removed)} summary sentence(s) removed because they could not be "
            "verified against the evidence."
        )
    if result.used_fallback:
        notes.append("The summary lists recorded values only.")
    summary = result.summary
    if extra := missing_flag_sentences(summary, report.red_flags, report.evidence):
        summary = f"{summary} {extra}"
    stats = report.stats.model_copy(
        update={
            "claim_check_failed_sentences": (report.stats.claim_check_failed_sentences or 0)
            + len(result.removed)
        }
    )
    return report.model_copy(update={"summary": summary, "limitations": notes, "stats": stats})
