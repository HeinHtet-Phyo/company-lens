"""Company details and the rule checklist, built from tool data. No model involved."""

from __future__ import annotations

import csv
import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from companylens.agent.risk import CORE_CHECKS, merge_screenings
from companylens.models import (
    Article,
    DetailItem,
    FactRow,
    Glance,
    NewsSection,
    PlainFlag,
    RedFlag,
    RedFlagSeverity,
    ReportDetails,
    RiskLevel,
    RuleCheck,
    ToolResult,
)
from companylens.privacy import is_organisation

_CH = "https://find-and-update.company-information.service.gov.uk/company"
_SANCTIONS = "https://www.gov.uk/government/publications/the-uk-sanctions-list"
_FCA = "https://register.fca.org.uk/"
_PROFILE = "get_company_profile"
DUE_SOON_DAYS = 30

# rule id: (title, plain meaning, tools it needs, what to check next, link)
RULES: dict[str, tuple[str, str, tuple[str, ...], str, str]] = {
    "R1": ("Accounts overdue", "Annual accounts were not filed by the legal deadline.",
           (_PROFILE,), "Open the filing history and see when accounts were last filed.",
           "{ch}/filing-history"),
    "R2": ("Confirmation statement overdue",
           "The yearly check of company details was not filed on time.", (_PROFILE,),
           "Check the filing history for the last confirmation statement.", "{ch}/filing-history"),
    "R3": ("Status not active", "The register does not show the company as active.", (_PROFILE,),
           "Read the status and any insolvency or dissolution filings.", "{ch}"),
    "R4": ("Outstanding charges", "Lenders hold security over some of the company's assets.",
           ("get_charges",), "View the charge documents to see what is secured and for whom.",
           "{ch}/charges"),
    "R5": ("Insolvency history", "The company has had insolvency proceedings recorded.",
           (_PROFILE, "get_insolvency"), "Read the insolvency cases and who was appointed.",
           "{ch}/insolvency"),
    "R6": ("Incorporated under 12 months ago", "There is little trading history to judge.",
           (_PROFILE,), "Ask for management accounts or references.", "{ch}"),
    "R7": ("2+ director resignations in a year", "The board changed noticeably.",
           ("get_officers",), "Look at who left and when, and whether replacements were appointed.",
           "{ch}/officers"),
    "R8": ("FCA authorisation concern", "A financial firm may lack current FCA permission.",
           ("check_fca_register",), "Search the FCA Register for the firm and its permissions.",
           _FCA),
    "R9": ("Overseas corporate controller", "A controlling company is registered outside the UK.",
           ("get_psc",), "Check who owns the overseas controller.",
           "{ch}/persons-with-significant-control"),
    "R10": ("Possible sanctions match",
            "A name resembles an entry on the UK Sanctions List. A person must confirm it.",
            ("check_sanctions",),
            "Compare addresses, numbers and other identifiers with the list entry before acting.",
            _SANCTIONS),
    "R11": ("Dormant or not trading", "The company's own filings say it is dormant.", (_PROFILE,),
            "Confirm what the company actually does before relying on it.",
            "{ch}/filing-history"),
    "R12": ("2+ name changes in 3 years", "Frequent renaming can make history harder to follow.",
            (_PROFILE,), "Search under the previous names too.", "{ch}"),
}  # fmt: skip

# Checklist wording when a rule did not trigger: (title, meaning). RULES holds the triggered
# wording; a passed rule must never read like the problem it checks for.
_PASSED: dict[str, tuple[str, str]] = {
    "R1": ("Accounts not overdue", "The annual accounts are not past their legal deadline."),
    "R2": ("Confirmation statement not overdue",
           "The yearly check of company details is not past its deadline."),
    "R3": ("Status is active", "The register shows the company as active."),
    "R4": ("No unpaid secured loans",
           "No lender holds outstanding security over the company's assets."),
    "R5": ("No insolvency recorded", "No insolvency proceedings are recorded for the company."),
    "R6": ("Over 12 months old", "The company has at least a year of history."),
    "R7": ("Board is stable", "Fewer than 2 directors resigned in the last 12 months."),
    "R8": ("No FCA authorisation concern", "No sign that the firm needs FCA permission it lacks."),
    "R9": ("No overseas corporate controller",
           "No controlling company is registered outside the UK."),
    "R10": ("No sanctions match", "The name does not resemble an entry on the UK Sanctions List."),
    "R11": ("No sign of dormancy", "The company's filings do not say it is dormant."),
    "R12": ("Fewer than 2 name changes in 3 years", "The company has not renamed itself often."),
}  # fmt: skip

# Checklist wording when a rule could not be checked: (title, meaning).
_UNCHECKED: dict[str, tuple[str, str]] = {
    "R1": ("Accounts deadline", "Not checked: the company profile was not available."),
    "R2": ("Confirmation statement deadline",
           "Not checked: the company profile was not available."),
    "R3": ("Company status", "Not checked: the company profile was not available."),
    "R4": ("Secured loans", "Not checked: the charges register was not available."),
    "R5": ("Insolvency history", "Not checked: the insolvency records were not available."),
    "R6": ("Company age", "Not checked: the company profile was not available."),
    "R7": ("Director resignations", "Not checked: the list of directors was not available."),
    "R8": ("FCA authorisation", "Not checked: the FCA Register was not available."),
    "R9": ("Overseas corporate controller", "Not checked: the list of owners was not available."),
    "R10": ("Sanctions screening", "Not checked: the UK Sanctions List screening did not run."),
    "R11": ("Dormancy", "Not checked: the company profile was not available."),
    "R12": ("Name changes", "Not checked: the list of previous names was not available."),
}  # fmt: skip

# Checklist wording for rules that do not apply once a company is closed: (title, meaning).
_NOT_APPLICABLE: dict[str, tuple[str, str]] = {
    "R1": ("Accounts deadline: not applicable",
           "The company is {state}, so filing deadlines no longer apply."),
    "R2": ("Confirmation statement: not applicable",
           "The company is {state}, so filing deadlines no longer apply."),
    "R7": ("Director resignations: not applicable",
           "The company is {state}, so it has no current board."),
}  # fmt: skip

# Statuses where the company no longer exists on the register as a going concern.
_CLOSED_STATUS = {
    "dissolved": "dissolved",
    "petition-to-restore-dissolved": "dissolved",
    "converted-closed": "closed",
    "closed": "closed",
}


def closed_state(status: str | None) -> str | None:
    """ "dissolved" or "closed" for a company that no longer exists, else None."""
    return _CLOSED_STATUS.get(str(status or "").strip().lower())


def _not_applicable(state: str) -> str:
    return f"Not applicable - the company is {state}"


_ACCOUNTS_TYPES = {
    "full": "Full accounts",
    "small": "Small company accounts",
    "medium": "Medium company accounts",
    "group": "Group accounts",
    "dormant": "Dormant company accounts",
    "micro-entity": "Micro-entity accounts",
    "total-exemption-full": "Total exemption full accounts",
    "total-exemption-small": "Total exemption small accounts",
    "audit-exemption-subsidiary": "Audit exemption subsidiary accounts",
    "unaudited-abridged": "Unaudited abridged accounts",
    "audited-abridged": "Audited abridged accounts",
    "initial": "Initial accounts",
    "interim": "Interim accounts",
    "null": "No accounts filed",
}


@lru_cache(maxsize=1)
def _sic() -> dict[str, str]:
    path = Path(__file__).parents[1] / "data" / "sic2007.csv"
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as f:
        rows = csv.reader(f)
        next(rows)
        return {r[0].strip(): r[1].strip() for r in rows if len(r) >= 2}


def sic_description(code: str) -> str:
    """Plain-English activity for a SIC 2007 code."""
    return _sic().get(code, "Not in the condensed SIC 2007 list")


def nature_of_control(code: str) -> str:
    """ "ownership-of-shares-75-to-100-percent" -> "Ownership of shares: 75-100%"."""
    text = code.replace("-as-trust", " (as trustee)").replace("-as-firm", " (as firm member)")
    for suffix in ("-limited-liability-partnership", "-registered-overseas-entity"):
        text = text.replace(suffix, "")
    for low, high in (("25-to-50", "25-50%"), ("50-to-75", "50-75%"), ("75-to-100", "75-100%")):
        if f"-{low}-percent" in text:
            head, tail = text.split(f"-{low}-percent", 1)
            return f"{head.replace('-', ' ').capitalize()}: {high}{tail}"
    return text.replace("-", " ").capitalize()


def _days_until(iso: str, today: date) -> int | None:
    try:
        return (date.fromisoformat(iso) - today).days
    except ValueError:
        return None


def _due_note(iso: str | None, today: date) -> str | None:
    days = _days_until(iso or "", today)
    if days is None:
        return None
    if days < 0:
        return f"Overdue by {-days} days"
    return f"Due in {days} days" if days <= DUE_SOON_DAYS else None


def company_age(incorporated: str, today: date) -> str | None:
    """Whole years and months since incorporation."""
    try:
        start = date.fromisoformat(incorporated)
    except ValueError:
        return None
    months = (today.year - start.year) * 12 + today.month - start.month
    months -= today.day < start.day
    return f"{months // 12} years, {months % 12} months"


def _news(results: list[ToolResult], evidence_ids: list[str]) -> NewsSection:
    searches = [r for r in results if r.tool == "search_news"]
    if not searches:
        return NewsSection(status="not_searched")
    ok = [r for r in searches if r.ok and r.data is not None]
    if not ok:
        error = searches[-1].error or "unknown error"
        entries = [e.strip() for e in error.split(";") if e.strip()]
        return NewsSection(status="unavailable", failed=entries, evidence_ids=evidence_ids)
    best = next((r for r in ok if (r.data or {}).get("articles")), ok[-1])
    data = best.data or {}
    articles = [
        Article(
            title=a.get("title") or "",
            url=a.get("url") or "",
            date=str(a.get("seendate") or "")[:10],
            domain=a.get("domain") or "",
        )
        for a in data.get("articles", [])
        if a.get("url")
    ]
    return NewsSection(
        status="found" if articles else "none",
        source=data.get("source") if articles else None,
        articles=articles,
        checked=data.get("checked", []),
        failed=[f"{k}: {v}" for k, v in (data.get("failed") or {}).items()],
        evidence_ids=evidence_ids,
    )


def news_limitations(news: NewsSection) -> list[str]:
    """A limitation only when a source could not be reached; "no news" is not one.

    A total outage is already listed from the failed tool result.
    """
    if news.status == "unavailable" or not news.failed:
        return []
    answered = " and ".join(_source(c) for c in news.checked)
    tail = f" {answered} answered." if answered else ""
    failures = "; ".join(
        plain_source_failure(*entry.split(":", 1)) for entry in news.failed if ":" in entry
    )
    return [f"News was only partly checked: {failures}.{tail}"]


def build_details(
    number: str,
    results: list[ToolResult],
    ev_by_tool: dict[str, str],
    flags: list[RedFlag],
    today: date | None = None,
) -> ReportDetails:
    """Assemble every deterministic section of the report."""
    today = today or datetime.now(UTC).date()
    ch = f"{_CH}/{number}"
    data = {r.tool: r.data for r in results if r.ok and r.data is not None}
    profile: dict[str, Any] = data.get(_PROFILE) or {}

    def ids(*tools: str) -> list[str]:
        return [ev_by_tool[t] for t in tools if t in ev_by_tool and t in data]

    def item(label: str, value: Any, tool: str = _PROFILE, note: str | None = None) -> DetailItem:
        return DetailItem(label=label, value=str(value), note=note, evidence_ids=ids(tool))

    by_rule = {f.rule_id: f for f in flags}
    closed = closed_state(profile.get("status"))
    checklist = []
    for rule_id, (title, meaning, needs, step, link) in RULES.items():
        flag = by_rule.get(rule_id)
        checked = all(t in data for t in needs)
        if rule_id == "R12":
            checked = checked and "previous_company_names" in profile
        status = "triggered" if flag else ("passed" if checked else "not_checked")
        if status != "triggered":
            if closed and rule_id in _NOT_APPLICABLE:
                status, checked = "not_checked", False
                title, meaning = _NOT_APPLICABLE[rule_id]
                meaning = meaning.format(state=closed)
            else:
                title, meaning = (_PASSED if checked else _UNCHECKED)[rule_id]
        checklist.append(
            RuleCheck(
                rule_id=rule_id,
                title=title,
                meaning=meaning,
                status=status,
                severity=str(flag.severity) if flag else None,
                next_step=step if flag else None,
                link=link.format(ch=ch) if flag else None,
                evidence_ids=flag.evidence_ids if flag else (ids(*needs) if checked else []),
            )
        )

    details = ReportDetails(companies_house_url=ch, checklist=checklist)
    details.activities = [
        item(code, sic_description(code)) for code in profile.get("sic_codes") or []
    ]
    created = profile.get("date_of_creation")
    if created:
        details.key_dates.append(item("Incorporated", format_date(created) or created))
        if age := company_age(created, today):
            details.key_dates.append(item("Company age", age))
    if made := profile.get("last_accounts_made_up_to"):
        details.key_dates.append(item("Last accounts made up to", format_date(made) or made))
    active = profile.get("status") == "active"
    for label, value in (
        ("Next accounts due", (profile.get("accounts") or {}).get("next_due")),
        ("Confirmation statement due", profile.get("confirmation_next_due")),
    ):
        if value:
            note = _due_note(value, today) if active else None
            details.key_dates.append(item(label, format_date(value) or value, note=note))

    kind = profile.get("last_accounts_type")
    if kind:
        details.accounts.append(
            item("Last accounts type", _ACCOUNTS_TYPES.get(kind, kind.replace("-", " ")))
        )
    if profile:
        dormant = "R11" in by_rule
        details.accounts.append(item("Dormant", "Yes" if dormant else "No sign of dormancy"))
    details.previous_names = [
        item(
            n.get("name") or "",
            f"{_date_or(n.get('effective_from'), '?')} to {_date_or(n.get('ceased_on'), '?')}",
        )
        for n in profile.get("previous_company_names") or []
    ]

    charges = data.get("get_charges") or {}
    shown = charges.get("outstanding_detail") or []
    details.charge_holders = [
        item(
            ", ".join(c.get("persons_entitled") or []) or "Holder not recorded",
            f"created {_date_or(c.get('created_on'), 'date not recorded')}",
            "get_charges",
        )
        for c in shown
    ]
    if (more := int(charges.get("outstanding") or 0) - len(shown)) > 0 and shown:
        details.charge_holders.append(
            item("More", f"{more} older charges not listed", "get_charges")
        )

    psc = data.get("get_psc") or {}
    details.owners = [
        item(
            c.get("name") or "Name protected or not published",
            "; ".join(nature_of_control(n) for n in c.get("natures") or []) or "Not stated",
            "get_psc",
            note=c.get("kind"),
        )
        for c in psc.get("controllers") or []
    ]
    filings = (data.get("get_filing_history") or {}).get("filings") or []
    details.filings = [
        item(
            _date_or(f.get("date"), ""), f.get("text") or f.get("type") or "", "get_filing_history"
        )
        for f in filings[:5]
    ]
    details.news = _news(
        results, [ev_by_tool["search_news"]] if "search_news" in ev_by_tool else []
    )

    ctx = _Ctx(results, data, profile, flags, ids, today)
    details.facts = _facts(ctx)
    details.flags = _plain_flags(ctx, ch)
    details.glossary = dict(GLOSSARY)
    missing = [t for t in (*CORE_CHECKS, "check_sanctions") if t not in data]
    severities = {f.severity for f in flags}
    if RedFlagSeverity.HIGH in severities:
        level = RiskLevel.HIGH
    elif missing:
        level = RiskLevel.INCOMPLETE
    elif RedFlagSeverity.WARNING in severities:
        level = RiskLevel.MEDIUM
    else:
        level = RiskLevel.LOW
    details.glance = _glance(details, level)
    return details


# ---------------------------------------------------------------------------
# Plain-English report: glance, fact rows, flags, glossary and limitations
# ---------------------------------------------------------------------------

DOT = " · "  # a middle dot between parts of one value

GLOSSARY: dict[str, str] = {
    "charge": "A secured loan: a lender has a legal claim over some of the company's assets "
    "and gets paid first from them if the company cannot repay.",
    "psc": "A person with significant control: someone (or a company) who owns more than a "
    "quarter of the shares or votes, or can otherwise control the company.",
    "confirmation_statement": "A yearly filing in which the company confirms that the details "
    "Companies House holds about it are correct.",
    "dormant": "A company that is not trading and has no significant money going in or out.",
    "sic": "Standard Industrial Classification: a code the company picks to describe what it does.",
    "sanctions_match": "The name looks like an entry on the UK Sanctions List. Only a person "
    "comparing the details can say whether it is the same organisation.",
    "insolvency": "When a company cannot pay its debts. Formal steps include administration, "
    "liquidation and voluntary arrangements with creditors.",
}

_TOOL_PLAIN = {
    _PROFILE: "the Companies House company profile",
    "get_charges": "the secured loans (charges) register",
    "get_insolvency": "the insolvency records",
    "check_sanctions": "the UK Sanctions List screening",
    "get_officers": "the list of directors",
    "get_psc": "the list of owners (people with significant control)",
    "get_filing_history": "the filing history",
    "check_fca_register": "the FCA Register",
    "search_news": "the news search",
    "search_companies": "the company search",
}

_STATUS_PLAIN = {
    "active": "active",
    "dissolved": "dissolved",
    "liquidation": "in liquidation",
    "in-liquidation": "in liquidation",
    "administration": "in administration",
    "in-administration": "in administration",
    "receivership": "in receivership",
    "in-receivership": "in receivership",
    "voluntary-arrangement": "under a voluntary arrangement with creditors",
    "converted-closed": "closed",
    "insolvency-proceedings": "in insolvency proceedings",
    "petition-to-restore-dissolved": "dissolved (a petition to restore it is pending)",
    "open": "open",
    "closed": "closed",
    "registered": "registered",
    "removed": "removed from the register",
    "dormant": "dormant",
}

_STOP_PLAIN = {
    "step_limit": "it reached its step limit",
    "time_limit": "it ran out of time",
    "cost_limit": "it reached its cost limit",
    "loop_detected": "it kept repeating the same lookup",
}

_SEVERITY_ORDER = {"high": 0, "warning": 1, "info": 2}
_FLAG_STATUS = {"high": "bad", "warning": "warn", "info": "info"}
_NOT_CHECKED = "Not checked"


def format_date(iso: str | None) -> str | None:
    """ "2015-02-03" -> "3 Feb 2015"; None when the date cannot be read."""
    try:
        d = date.fromisoformat(str(iso or "")[:10])
    except ValueError:
        return None
    return f"{d.day} {d:%b %Y}"


def _date_or(iso: Any, fallback: str) -> str:
    """A readable date, the raw text when it is not a date, or ``fallback`` when empty."""
    if not iso:
        return fallback
    return format_date(str(iso)) or str(iso)


def _month_year(iso: str | None) -> str | None:
    try:
        return f"{date.fromisoformat(str(iso or '')[:10]):%b %Y}"
    except ValueError:
        return None


def plain_status(status: str | None) -> str:
    """Companies House status code in plain words, e.g. "liquidation" -> "in liquidation"."""
    raw = str(status or "").strip().lower()
    return _STATUS_PLAIN.get(raw, raw.replace("-", " ") or "unknown")


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _age(incorporated: str | None, today: date) -> str | None:
    try:
        start = date.fromisoformat(str(incorporated or ""))
    except ValueError:
        return None
    months = (today.year - start.year) * 12 + today.month - start.month - (today.day < start.day)
    months = max(months, 0)
    if months < 12:
        return "under 1 month" if months == 0 else _plural(months, "month")
    return _plural(months // 12, "year")


def _reason(error: str) -> str:
    """A technical error in plain words, with no codes or class names."""
    e = error.lower()
    if "skipped by user" in e or "not approved" in e:
        return "you chose to skip it"
    if "not configured" in e or "credential" in e:
        return "it is not set up on this server"
    if "429" in e or "rate" in e or "too many" in e:
        return "the service was busy and asked us to slow down"
    if "timeout" in e or "timed out" in e:
        return "the service took too long to answer"
    if re.search(r"\b5\d\d\b", e):
        return "the service had a problem on its side"
    if re.search(r"\b40[13]\b", e):
        return "the service refused access"
    if "404" in e or "not found" in e:
        return "the record was not found"
    if "connect" in e or "network" in e or "dns" in e:
        return "the service could not be reached"
    return "the service did not answer"


def _source(name: str) -> str:
    return "the Guardian" if name.strip().lower() in ("the guardian", "guardian") else name.strip()


def plain_source_failure(source: str, error: str) -> str:
    """ "GDELT", "HTTP 429" -> "GDELT could not be used (the service was busy ...)"."""
    return f"{_source(source)} could not be used ({_reason(error)})"


def _tool_plain(tool: str) -> str:
    return _TOOL_PLAIN.get(tool, "one of the checks")


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def plain_limitation(text: str) -> str:
    """Rewrite one report limitation without error codes, class names or tool names."""
    text = text.strip()
    if m := re.match(r"Check not performed: (\w+)\.?$", text):
        return f"We did not check {_tool_plain(m[1])}."
    if m := re.match(r"News service unavailable \((.*)\)\.?$", text, re.S):
        parts = [p.split(":", 1) for p in m[1].split(";") if p.strip()]
        named = [plain_source_failure(p[0], p[1]) for p in parts if len(p) == 2]
        if not named:
            return f"News could not be checked: {_reason(m[1])}."
        return f"News could not be checked: {'; '.join(named)}."
    if text.startswith("FCA Register check not performed"):
        return (
            "The FCA Register was not checked because it is not set up on this server, so "
            "whether the firm has FCA permission was not assessed."
        )
    if m := re.match(r"(\w+) unavailable: (.*)$", text, re.S):
        tool, error = m[1], m[2]
        reason = _reason(error)
        if tool == "search_news" and reason == "you chose to skip it":
            return "News was not searched because you chose to skip it."
        return f"We could not check {_tool_plain(tool)}: {reason}."
    if m := re.match(r"Run stopped early: (\w+)\.?$", text):
        why = _STOP_PLAIN.get(m[1], "it hit a safety limit")
        return f"The research stopped early because {why}, so some checks may be missing."
    if m := re.match(
        r"Sanctions screening used an out-of-date copy of the list \(published (.*)\)", text
    ):
        when = format_date(m[1]) or m[1]
        return f"The sanctions screening used an out-of-date copy of the list (published {when})."
    if text.startswith("This is a baseline fixed-pipeline report"):
        return "This report used a fixed set of checks rather than adaptive research."
    if text.startswith("News search results depend on GDELT"):
        return "News results depend on GDELT being available."
    # Anything else: strip codes, exception class names and tool names.
    text = re.sub(r"\bHTTP \d{3}\b", "a service error", text)
    text = re.sub(r"\b[A-Z]\w*(?:Error|Exception|Timeout)\b:?", "", text)
    for tool, words in _TOOL_PLAIN.items():
        text = text.replace(tool, words)
    return re.sub(r"\s{2,}", " ", text).strip()


def plain_limitations(limitations: list[str]) -> list[str]:
    """Every limitation in plain words, without duplicates."""
    return list(dict.fromkeys(plain_limitation(t) for t in limitations if t.strip()))


class _Ctx:
    """What the fact and flag builders read."""

    def __init__(
        self,
        results: list[ToolResult],
        data: dict[str, Any],
        profile: dict[str, Any],
        flags: list[RedFlag],
        ids: Callable[..., list[str]],
        today: date,
    ) -> None:
        self.results = results
        self.data = data
        self.profile = profile
        self.flags = flags
        self.by_rule = {f.rule_id: f for f in flags}
        self.ids = ids
        self.today = today


def _unknown(key: str, label: str, term: str | None = None) -> FactRow:
    return FactRow(key=key, label=label, value=_NOT_CHECKED, status="unknown", term=term)


_LENDER_ROLE = re.compile(r"\s+(?:as\s|for itself\b|not in its individual\b).*$", re.I)


def _lenders(charges: dict[str, Any]) -> list[str]:
    """Organisation lenders by name; individuals are never named here."""
    names = [
        n for c in charges.get("outstanding_detail") or [] for n in c.get("persons_entitled") or []
    ]
    # "Bank X as Security Trustee" and "Bank X" are one lender in a short sentence; the full
    # entries stay in the charge holders list.
    short = (_LENDER_ROLE.sub("", n) for n in names if n and is_organisation(n))
    orgs = list(dict.fromkeys(short))
    people = len({n for n in names if n and not is_organisation(n)})
    if people:
        orgs.append(_plural(people, "individual lender"))
    return orgs


_OWNER_KINDS = (
    ("corporate", "company", "companies"),
    ("legal person", "other organisation", None),
    ("individual", "individual", None),
)


def _owner_counts(controllers: list[dict[str, Any]]) -> str:
    """ "1 company and 2 individuals": counts by kind, never a person's name."""
    kinds = [str(c.get("kind") or "") for c in controllers]
    parts = [
        _plural(kinds.count(kind), word, plural)
        for kind, word, plural in _OWNER_KINDS
        if kinds.count(kind)
    ]
    if protected := sum(k not in {kind for kind, _, _ in _OWNER_KINDS} for k in kinds):
        parts.append(_plural(protected, "owner") + " with protected details")
    return _join(parts)


def _due_row(
    ctx: _Ctx,
    key: str,
    label: str,
    overdue: bool,
    due: str | None,
    term: str | None,
    closed: str | None = None,
) -> FactRow:
    due_text = format_date(due)
    if closed and not overdue:
        return FactRow(
            key=key,
            label=label,
            value=_not_applicable(closed),
            status="info",
            term=term,
            evidence_ids=ctx.ids(_PROFILE),
        )
    if overdue:
        value = f"No, overdue since {due_text}" if due_text else "No, overdue"
        detail = None
        status = "warn"
    else:
        value = "Yes"
        detail = f"Next due {due_text}" if due_text else None
        status = "ok"
    return FactRow(
        key=key,
        label=label,
        value=value,
        status=status,
        detail=detail,
        term=term,
        evidence_ids=ctx.ids(_PROFILE),
    )


def _facts(ctx: _Ctx) -> list[FactRow]:
    """Human-labelled fact rows in a fixed order; a check that did not run is "Not checked"."""
    p, d, by_rule = ctx.profile, ctx.data, ctx.by_rule
    closed = closed_state(p.get("status"))
    rows: list[FactRow] = []
    prof_ids = ctx.ids(_PROFILE)

    # what they do
    if not p:
        rows.append(_unknown("what_they_do", "What they do", "sic"))
    else:
        codes = [str(c) for c in p.get("sic_codes") or []]
        rows.append(
            FactRow(
                key="what_they_do",
                label="What they do",
                value="; ".join(sic_description(c) for c in codes) or "Not stated",
                detail=f"SIC {', '.join(codes)}" if codes else None,
                status="info",
                term="sic",
                evidence_ids=prof_ids,
            )
        )

    # status and age
    if not p:
        rows.append(_unknown("status_age", "Status and age"))
    else:
        status = plain_status(p.get("status"))
        created = p.get("date_of_creation")
        age, since = _age(created, ctx.today), _month_year(created)
        value = _cap(status) + (f"{DOT}{age}, since {since}" if age and since else "")
        r3 = by_rule.get("R3")
        fact_status = "ok" if status == "active" else "info"
        if r3 is not None:
            fact_status = _FLAG_STATUS[str(r3.severity)]
        if "R6" in by_rule and fact_status == "ok":
            fact_status = "info"
        rows.append(
            FactRow(
                key="status_age",
                label="Status and age",
                value=value,
                status=fact_status,
                detail=f"Incorporated {format_date(created)}" if format_date(created) else None,
                term="insolvency"
                if r3 is not None and r3.severity == RedFlagSeverity.HIGH and status != "dissolved"
                else None,
                evidence_ids=prof_ids,
            )
        )

    # accounts and confirmation statement
    if not p:
        rows.append(_unknown("accounts", "Accounts filed on time"))
        rows.append(
            _unknown("confirmation", "Confirmation statement on time", "confirmation_statement")
        )
    else:
        acc = p.get("accounts") or {}
        row = _due_row(
            ctx,
            "accounts",
            "Accounts filed on time",
            acc.get("overdue") is True or "R1" in by_rule,
            acc.get("next_due"),
            None,
            closed,
        )
        if row.detail is None and (made := format_date(p.get("last_accounts_made_up_to"))):
            row.detail = f"Last made up to {made}"
        rows.append(row)
        cs = p.get("confirmation_statement") or {}
        rows.append(
            _due_row(
                ctx,
                "confirmation",
                "Confirmation statement on time",
                cs.get("overdue") is True or "R2" in by_rule,
                p.get("confirmation_next_due"),
                "confirmation_statement",
                closed,
            )
        )

    # secured loans
    if "get_charges" not in d:
        rows.append(_unknown("secured_loans", "Unpaid secured loans", "charge"))
    else:
        charges = d["get_charges"] or {}
        unpaid = int(charges.get("outstanding") or 0)
        total = max(int(charges.get("total") or 0), unpaid + int(charges.get("satisfied") or 0))
        if unpaid:
            lenders = _lenders(charges)
            value = f"{unpaid} unpaid" + (f" - {', '.join(lenders)}" if lenders else "")
        else:
            value = "None"
        detail: str | None = (
            f"{_plural(total, 'charge')} registered in total"
            if total
            else "No charges ever registered"
        )
        rows.append(
            FactRow(
                key="secured_loans",
                label="Unpaid secured loans",
                value=value,
                status="warn" if unpaid else "ok",
                detail=detail,
                term="charge",
                evidence_ids=ctx.ids("get_charges"),
            )
        )

    # directors
    if "get_officers" not in d:
        rows.append(_unknown("directors", "Directors"))
    else:
        off = d["get_officers"] or {}
        now = int(off.get("active_directors") or 0)
        left = int(off.get("resignations_last_12m") or 0)
        flagged = "R7" in by_rule
        rows.append(
            FactRow(
                key="directors",
                label="Directors",
                value=_not_applicable(closed)
                if closed and not flagged
                else f"{now} now{DOT}{left} left in the last 12 months",
                status="warn" if flagged else ("info" if closed else "ok"),
                evidence_ids=ctx.ids("get_officers"),
            )
        )

    # owners
    if "get_psc" not in d:
        rows.append(_unknown("owners", "Owners", "psc"))
    else:
        controllers = (d["get_psc"] or {}).get("controllers") or []
        corporate = [
            c
            for c in controllers
            if c.get("kind") in ("corporate", "legal person") and c.get("name")
        ]
        value = _owner_counts(controllers) if controllers else "None registered"
        detail = (
            "; ".join(
                f"{c['name']}: "
                + (
                    ", ".join(nature_of_control(n) for n in c.get("natures") or [])
                    or "control not stated"
                )
                for c in corporate
            )
            or None
        )
        rows.append(
            FactRow(
                key="owners",
                label="Owners",
                value=value,
                status="info" if "R9" in by_rule or not controllers else "ok",
                detail=detail,
                term="psc",
                evidence_ids=ctx.ids("get_psc"),
            )
        )

    # insolvency
    cases = (d.get("get_insolvency") or {}).get("cases") or []
    if cases:
        rows.append(
            FactRow(
                key="insolvency",
                label="Insolvency",
                value=f"Yes - {_plural(len(cases), 'case')} recorded",
                status="bad",
                term="insolvency",
                evidence_ids=ctx.ids("get_insolvency", _PROFILE),
            )
        )
    elif p.get("has_insolvency_history") is True:
        rows.append(
            FactRow(
                key="insolvency",
                label="Insolvency",
                value="Yes - history recorded on the company profile",
                status="bad",
                term="insolvency",
                evidence_ids=prof_ids,
            )
        )
    elif "get_insolvency" in d:
        rows.append(
            FactRow(
                key="insolvency",
                label="Insolvency",
                value="None recorded",
                status="ok",
                term="insolvency",
                evidence_ids=ctx.ids("get_insolvency"),
            )
        )
    else:
        rows.append(_unknown("insolvency", "Insolvency", "insolvency"))

    # sanctions
    if "check_sanctions" not in d:
        rows.append(_unknown("sanctions", "UK sanctions list", "sanctions_match"))
    else:
        screen = merge_screenings([r for r in ctx.results if r.tool == "check_sanctions"]) or {}
        hit = bool(screen.get("possible_match")) or "R10" in by_rule
        published = format_date(screen.get("list_published"))
        detail = f"List published {published}" if published else None
        if screen.get("stale"):
            detail = (detail + "; " if detail else "") + "an out-of-date copy of the list was used"
        rows.append(
            FactRow(
                key="sanctions",
                label="UK sanctions list",
                value="Possible match - needs human review" if hit else "No match",
                status="bad" if hit else "ok",
                detail=detail,
                term="sanctions_match",
                evidence_ids=by_rule["R10"].evidence_ids
                if "R10" in by_rule
                else ctx.ids("check_sanctions"),
            )
        )

    # previous names
    if not p or "previous_company_names" not in p:
        rows.append(_unknown("previous_names", "Previous names"))
    else:
        names = [str(n.get("name") or "") for n in p.get("previous_company_names") or []]
        names = [n for n in names if n]
        value = f"{len(names)} - {', '.join(names[:3])}" if names else "None"
        if len(names) > 3:
            value += f" and {len(names) - 3} more"
        rows.append(
            FactRow(
                key="previous_names",
                label="Previous names",
                value=value,
                status="warn" if "R12" in by_rule else "info",
                evidence_ids=prof_ids,
            )
        )

    # accounts type
    if not p:
        rows.append(_unknown("accounts_type", "Last accounts type", "dormant"))
    else:
        kind = p.get("last_accounts_type")
        value = (
            _ACCOUNTS_TYPES.get(kind, kind.replace("-", " ").capitalize())
            if kind
            else "No accounts filed yet"
        )
        dormant = "R11" in by_rule
        rows.append(
            FactRow(
                key="accounts_type",
                label="Last accounts type",
                value=value,
                status="info",
                detail="The company says it is dormant" if dormant else None,
                term="dormant" if dormant else None,
                evidence_ids=prof_ids,
            )
        )
    return rows


def _count(text: str) -> int | None:
    m = re.search(r"\d+", text)
    return int(m[0]) if m else None


def _flag_text(ctx: _Ctx, flag: RedFlag) -> tuple[str, str, str, str | None]:
    """(title, what, why, term) for one flag, written from the data, never from names."""
    p, d = ctx.profile, ctx.data
    rid = flag.rule_id
    if rid == "R1":
        due = format_date((p.get("accounts") or {}).get("next_due"))
        what = (
            f"The annual accounts were due by {due} and have not been filed."
            if due
            else "The annual accounts have not been filed by the legal deadline."
        )
        return (
            "Accounts are overdue",
            what,
            "Late accounts can point to money or management problems, and the company "
            "can be fined or struck off.",
            None,
        )
    if rid == "R2":
        due = format_date(p.get("confirmation_next_due"))
        what = "The yearly confirmation of the company's details is late" + (
            f" (it was due by {due})." if due else "."
        )
        return (
            "Confirmation statement is overdue",
            what,
            "Companies that stop filing can be struck off the register.",
            "confirmation_statement",
        )
    if rid == "R3":
        state = plain_status(p.get("status"))
        high = flag.severity == RedFlagSeverity.HIGH
        return (
            f"The company is {state}",
            f"Companies House lists the company as {state}.",
            f"A company that is {state} may not be able to trade, pay its debts or keep "
            "to contracts."
            if high
            else "A dormant company is not trading, so it may not be the business you expect.",
            ("insolvency" if state != "dissolved" else None) if high else "dormant",
        )
    if rid == "R4":
        charges = d.get("get_charges") or {}
        n = int(charges.get("outstanding") or 0) or _count(flag.explanation) or 0
        lenders = _lenders(charges)
        what = f"{_plural(n, 'secured loan')} (charges) {'is' if n == 1 else 'are'} still unpaid"
        what += f", held by {_join(lenders)}." if lenders else "."
        return (
            "Unpaid secured loans",
            what,
            "Lenders with security are paid first if the company fails, which leaves less "
            "for everyone else. It also shows the company relies on borrowing.",
            "charge",
        )
    if rid == "R5":
        cases = (d.get("get_insolvency") or {}).get("cases") or []
        what = (
            f"Companies House records {_plural(len(cases), 'insolvency case')}."
            if cases
            else "The company profile says the company has a history of insolvency."
        )
        return (
            "Insolvency history",
            what,
            "Past insolvency is a strong sign of serious money trouble.",
            "insolvency",
        )
    if rid == "R6":
        made = format_date(p.get("date_of_creation"))
        what = (
            f"The company was set up on {made}, less than a year ago."
            if made
            else "The company was set up less than a year ago."
        )
        return ("Very new company", what, "There is little track record to judge it by.", None)
    if rid == "R7":
        n = int((d.get("get_officers") or {}).get("resignations_last_12m") or 0)
        n = n or _count(flag.explanation) or 2
        return (
            "Several directors left recently",
            f"{n} directors resigned in the last 12 months.",
            "Many board changes in a short time can point to disagreements or problems "
            "inside the company.",
            None,
        )
    if rid == "R8":
        gone = "no longer authorised" in flag.explanation.lower()
        what = (
            "The FCA Register shows the firm as no longer authorised."
            if gone
            else "The company's business codes suggest financial services, but no FCA "
            "record was found."
        )
        return (
            "FCA permission concern",
            what,
            "Firms doing regulated financial work without permission break the law, and "
            "their customers have less protection.",
            None,
        )
    if rid == "R9":
        countries = sorted(
            {
                str(i.get("country_registered"))
                for i in (d.get("get_psc") or {}).get("items") or []
                if i.get("country_registered")
            }
        )
        where = f" ({_join(countries)})" if countries else ""
        return (
            "Owner registered overseas",
            f"A company that controls this company is registered outside the UK{where}.",
            "Overseas owners can be harder to look into, and their own owners may not be public.",
            "psc",
        )
    if rid == "R10":
        return (
            "Possible sanctions match",
            "The company's name looks similar to an entry on the UK Sanctions List. This is "
            "not proof that the company is sanctioned.",
            "Dealing with a sanctioned organisation can be a criminal offence, so a person "
            "must confirm or rule out the match.",
            "sanctions_match",
        )
    if rid == "R11":
        what = (
            "Its last accounts were filed as dormant."
            if p.get("last_accounts_type") == "dormant"
            else "Its business code is 99999, which means a dormant company."
        )
        return (
            "Looks dormant",
            what,
            "A dormant company is not trading, so it may not be the business you expect.",
            "dormant",
        )
    if rid == "R12":
        n = _count(flag.explanation) or 2
        return (
            "Changed its name often",
            f"The company changed its name {n} times in the last 3 years.",
            "Frequent renaming can make the company's history harder to follow.",
            None,
        )
    return (
        RULES[rid][0] if rid in RULES else "Warning sign",
        "A risk rule was triggered.",
        "It may affect how far you can rely on the company.",
        None,
    )


def _sorted_flags(flags: list[RedFlag]) -> list[RedFlag]:
    order = list(RULES)
    return sorted(
        flags,
        key=lambda f: (
            _SEVERITY_ORDER.get(str(f.severity), 3),
            order.index(f.rule_id) if f.rule_id in order else 99,
        ),
    )


def _plain_flags(ctx: _Ctx, ch: str) -> list[PlainFlag]:
    """One plain flag per triggered rule, most severe first."""
    out = []
    for flag in _sorted_flags(ctx.flags):
        title, what, why, term = _flag_text(ctx, flag)
        rule = RULES.get(flag.rule_id)
        out.append(
            PlainFlag(
                rule_id=flag.rule_id,
                title=title,
                status=_FLAG_STATUS.get(str(flag.severity), "info"),
                what=what,
                why=why,
                next_step=rule[3] if rule else "Read the source record.",
                link=rule[4].format(ch=ch) if rule else ch,
                term=term,
                evidence_ids=list(flag.evidence_ids),
            )
        )
    return out


_SHORT = {
    "R1": "overdue accounts",
    "R2": "an overdue confirmation statement",
    "R4": "unpaid secured loans",
    "R5": "insolvency history",
    "R6": "a very new company",
    "R7": "several director resignations",
    "R8": "an FCA permission concern",
    "R9": "an owner registered overseas",
    "R10": "a possible sanctions match",
    "R11": "it looks dormant",
    "R12": "frequent name changes",
}

_CORE_ROWS = {
    "status_age": "the company profile",
    "secured_loans": "secured loans",
    "insolvency": "insolvency records",
    "sanctions": "the sanctions screening",
}


def _phrase(flag: PlainFlag) -> str:
    if flag.rule_id == "R3":
        return flag.title[:1].lower() + flag.title[1:]
    return _SHORT.get(flag.rule_id, flag.title.lower())


def _named(phrases: list[str]) -> str:
    if len(phrases) > 3:
        return f"{', '.join(phrases[:3])} and {len(phrases) - 3} more"
    return _join(phrases)


def _verdict(level: RiskLevel, flags: list[PlainFlag], facts: list[FactRow]) -> str:
    phrases = [_phrase(f) for f in flags]
    if level == RiskLevel.INCOMPLETE:
        missing = [
            _CORE_ROWS[r.key] for r in facts if r.key in _CORE_ROWS and r.status == "unknown"
        ]
        tail = f" ({_join(missing)})" if missing else ""
        return f"Not rated: some essential checks did not complete{tail}"
    if level == RiskLevel.LOW:
        if not flags:
            return "Low risk: no warning signs found in the checks that ran"
        return f"Low risk: no warning signs, only {_plural(len(flags), 'note')} - {_named(phrases)}"
    count = _plural(len(flags), "thing") + " to check"
    return f"{level.value} risk: {count} - {_named(phrases)}" if flags else f"{level.value} risk"


def _top_facts(facts: list[FactRow]) -> list[str]:
    keys = [r.key for r in facts if r.status == "bad"]
    keys += [r.key for r in facts if r.status == "warn"]
    keys += ["status_age", "accounts", "secured_loans"]
    return list(dict.fromkeys(keys))[:3]


def _glance(details: ReportDetails, level: RiskLevel) -> Glance:
    return Glance(
        verdict=_verdict(level, details.flags, details.facts), facts=_top_facts(details.facts)
    )


def finalise_details(
    details: ReportDetails,
    company_name: str,
    risk_level: RiskLevel | str,
    limitations: list[str],
) -> None:
    """Set the verdict from the final risk level and add the report limitations in plain words.

    Call after :func:`build_details` and :func:`news_limitations`. ``company_name`` is accepted
    for the caller's convenience; the verdict never repeats it.
    """
    del company_name  # the verdict line names no one
    level = RiskLevel(str(risk_level))
    details.glance = _glance(details, level)
    details.limitations = plain_limitations(limitations)
    if details.news.status == "found" and _is_closed(details):
        details.limitations.append(_SUCCESSOR_NEWS)


_SUCCESSOR_NEWS = "News mentions of the name may be about a different or successor business."


def _is_closed(details: ReportDetails) -> bool:
    """True when :func:`build_details` saw a dissolved or closed company."""
    closed = {_cap(plain_status(s)) for s in _CLOSED_STATUS}
    return any(r.key == "status_age" and r.value.split(DOT)[0] in closed for r in details.facts)
