"""Report details: checklist, plain-English sections, privacy and news states."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

import pytest

from companylens.agent.baseline import _build_evidence, limitation_for
from companylens.agent.details import (
    build_details,
    company_age,
    nature_of_control,
    news_limitations,
    sic_description,
)
from companylens.agent.graph import _wrap
from companylens.agent.risk import assess_risk
from companylens.clients.companies_house import _name_only
from companylens.clients.filings import describe
from companylens.models import ToolResult
from companylens.privacy import model_safe

TODAY = date(2026, 12, 1)


def _res(tool: str, data: dict[str, Any] | None, error: str | None = None) -> ToolResult:
    return ToolResult(
        tool=tool,
        args={},
        ok=data is not None,
        data=data,
        error=error,
        source_url="https://x",
        retrieved_at=datetime.now(UTC),
    )


PROFILE: dict[str, Any] = {
    "status": "active",
    "date_of_creation": "2015-03-10",
    "sic_codes": ["62012", "99999"],
    "accounts": {"next_due": "2026-12-20", "overdue": False},
    "confirmation_statement": {"overdue": False},
    "confirmation_next_due": "2027-06-01",
    "last_accounts_made_up_to": "2025-03-31",
    "last_accounts_type": "dormant",
    "previous_company_names": [
        {"name": "OLD ONE LTD", "effective_from": "2023-01-01", "ceased_on": "2024-02-01"},
        {"name": "OLD TWO LTD", "effective_from": "2024-02-01", "ceased_on": "2025-02-01"},
    ],
}
PSC: dict[str, Any] = {
    "controllers": [
        {"name": "Ms Example Person", "kind": "individual",
         "natures": ["ownership-of-shares-75-to-100-percent"]},
        {"name": "Example Holdings Ltd", "kind": "corporate",
         "natures": ["voting-rights-25-to-50-percent"]},
    ]
}  # fmt: skip
CHARGES: dict[str, Any] = {
    "outstanding": 2,
    "outstanding_detail": [
        {"created_on": "2024-01-05", "persons_entitled": ["Example Bank PLC", "Mr Lender Person"]}
    ],
}


def _details() -> Any:
    results = [
        _res("get_company_profile", PROFILE),
        _res("get_psc", PSC),
        _res("get_charges", CHARGES),
    ]
    flags = assess_risk(PROFILE, None, PSC, CHARGES, None, None, {"R11": "e1"}).red_flags
    ids = {r.tool: f"e{i}" for i, r in enumerate(results, 1)}
    return build_details("01234567", results, ids, flags, today=TODAY)


def test_checklist_covers_every_rule_with_three_states() -> None:
    status = {c.rule_id: c.status for c in _details().checklist}
    assert list(status) == [f"R{i}" for i in range(1, 13)]
    assert status["R4"] == status["R11"] == status["R12"] == "triggered"
    assert status["R1"] == "passed"
    assert status["R7"] == status["R8"] == status["R10"] == "not_checked"
    assert status["R5"] == "not_checked"  # insolvency endpoint not fetched
    r4 = next(c for c in _details().checklist if c.rule_id == "R4")
    assert r4.next_step and r4.link and r4.link.endswith("/01234567/charges")


def test_sections_are_plain_english_and_cite_evidence() -> None:
    d = _details()
    assert d.activities[0].value == "Business and domestic software development"
    dates = {i.label: i for i in d.key_dates}
    assert dates["Company age"].value == "11 years, 8 months"
    assert dates["Next accounts due"].note == "Due in 19 days"
    assert dates["Confirmation statement due"].note is None
    assert d.accounts[0].value == "Dormant company accounts" and d.accounts[1].value == "Yes"
    assert d.previous_names[0].label == "OLD ONE LTD"
    assert d.charge_holders[0].value == "created 2024-01-05"
    assert d.charge_holders[-1].value == "1 older charges not listed"
    assert d.owners[0].value == "Ownership of shares: 75-100%"
    every = d.activities + d.key_dates + d.accounts + d.previous_names + d.charge_holders + d.owners
    assert all(i.evidence_ids for i in every)
    assert d.companies_house_url.endswith("/company/01234567")


def test_individual_names_are_on_screen_but_never_for_a_model() -> None:
    d = _details()
    assert d.owners[0].label == "Ms Example Person"
    results = [("get_psc", _res("get_psc", PSC)), ("get_charges", _res("get_charges", CHARGES))]
    for (_, res), ev in zip(results, _build_evidence(results), strict=True):
        for text in (ev.for_model, _wrap(res), json.dumps(model_safe(res.tool, res.data))):
            assert "Example Person" not in text and "Lender Person" not in text
    assert "Example Holdings Ltd" in _wrap(results[0][1])
    assert "Example Bank PLC" in _wrap(results[1][1])


@pytest.mark.parametrize(
    ("entry", "name"),
    [
        ("Jane Example, 4 Acacia Road, Leeds", "Jane Example"),
        ("Jane Example of 4 Acacia Road", "Jane Example"),
        ("Jane Example 4 Acacia Road", "Jane Example"),
        ("Example Trust Corporation Limited, 45 Hill, London", "Example Trust Corporation Limited"),
        ("The Governor and Company of the Bank of England",
         "The Governor and Company of the Bank of England"),
    ],
)  # fmt: skip
def test_lender_entry_keeps_the_name_and_drops_any_address(entry: str, name: str) -> None:
    assert _name_only(entry) == name


def test_filing_descriptions_never_use_officer_names() -> None:
    values = {"officer_name": "Jane Example", "appointment_date": "2026-01-01"}
    assert describe("AP01", "appoint-person-director-company-with-name-date", values) == (
        "Director appointed"
    )
    assert describe("AA", "accounts-with-accounts-type-group", {"made_up_date": "2025-12-27"}) == (
        "Annual accounts filed (made up to 2025-12-27)"
    )
    assert describe("ZZ9", "some-new-filing-with-date", None) == "Some new filing"


def test_small_helpers() -> None:
    assert sic_description("00000").startswith("Not in")
    assert company_age("2026-12-01", TODAY) == "0 years, 0 months"
    assert nature_of_control("right-to-appoint-and-remove-directors") == (
        "Right to appoint and remove directors"
    )


def _news(*results: ToolResult) -> Any:
    return build_details("1", list(results), {"search_news": "e9"}, [], today=TODAY).news


def test_no_news_is_not_a_limitation() -> None:
    news = _news(_res("search_news", {"articles": [], "checked": ["GDELT", "The Guardian"]}))
    assert news.status == "none" and news_limitations(news) == []


def test_partial_check_and_outage_are_named() -> None:
    partial = _news(
        _res("search_news",
             {"articles": [], "checked": ["The Guardian"], "failed": {"GDELT": "HTTP 429"}})
    )  # fmt: skip
    assert partial.status == "none"
    assert "GDELT: HTTP 429" in news_limitations(partial)[0]
    down = _res("search_news", None, "GDELT: HTTP 429; The Guardian: HTTP 500")
    assert _news(down).status == "unavailable" and news_limitations(_news(down)) == []
    assert limitation_for(down).startswith("News service unavailable (GDELT: HTTP 429")


def test_found_news_keeps_headlines_unedited() -> None:
    title = "Example Ltd opens a very long headline " * 5
    news = _news(
        _res("search_news",
             {"source": "The Guardian", "articles": [{"title": title, "url": "https://t/1"}]})
    )  # fmt: skip
    assert news.status == "found" and news.articles[0].title == title


def test_r12_needs_two_changes_within_three_years() -> None:
    old = {**PROFILE, "previous_company_names": [{"ceased_on": "2025-01-01"},
                                                 {"ceased_on": "2019-01-01"}]}  # fmt: skip
    flags = assess_risk(old, None, None, None, None, None, {}).red_flags
    assert "R12" not in [f.rule_id for f in flags]
    both = assess_risk(PROFILE, None, None, None, None, None, {}).red_flags
    levels = {f.rule_id: str(f.severity) for f in both}
    assert levels == {"R11": "info", "R12": "warning"}
