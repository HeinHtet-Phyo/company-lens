"""Company details and the rule checklist, built from tool data. No model involved."""

from __future__ import annotations

import csv
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from companylens.models import (
    Article,
    DetailItem,
    NewsSection,
    RedFlag,
    ReportDetails,
    RuleCheck,
    ToolResult,
)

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
        return NewsSection(status="unavailable", failed=[error], evidence_ids=evidence_ids)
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
    checked = ", ".join(news.checked) or "no source"
    return [f"News was only partly checked ({checked} answered; {'; '.join(news.failed)})."]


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
    checklist = []
    for rule_id, (title, meaning, needs, step, link) in RULES.items():
        flag = by_rule.get(rule_id)
        checked = all(t in data for t in needs)
        if rule_id == "R12":
            checked = checked and "previous_company_names" in profile
        status = "triggered" if flag else ("passed" if checked else "not_checked")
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
        details.key_dates.append(item("Incorporated", created))
        if age := company_age(created, today):
            details.key_dates.append(item("Company age", age))
    if made := profile.get("last_accounts_made_up_to"):
        details.key_dates.append(item("Last accounts made up to", made))
    active = profile.get("status") == "active"
    for label, value in (
        ("Next accounts due", (profile.get("accounts") or {}).get("next_due")),
        ("Confirmation statement due", profile.get("confirmation_next_due")),
    ):
        if value:
            note = _due_note(value, today) if active else None
            details.key_dates.append(item(label, value, note=note))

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
            f"{n.get('effective_from') or '?'} to {n.get('ceased_on') or '?'}",
        )
        for n in profile.get("previous_company_names") or []
    ]

    charges = data.get("get_charges") or {}
    shown = charges.get("outstanding_detail") or []
    details.charge_holders = [
        item(
            ", ".join(c.get("persons_entitled") or []) or "Holder not recorded",
            f"created {c.get('created_on') or 'date not recorded'}",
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
        item(f.get("date") or "", f.get("text") or f.get("type") or "", "get_filing_history")
        for f in filings[:5]
    ]
    details.news = _news(
        results, [ev_by_tool["search_news"]] if "search_news" in ev_by_tool else []
    )
    return details
