"""Report details: checklist, plain-English sections, privacy and news states."""

from __future__ import annotations

import json
import re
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
    assert d.charge_holders[0].value == "created 5 Jan 2024"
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
    assert partial.failed == ["GDELT: HTTP 429"]  # the page shows the name, the log all of it
    assert "GDELT could not be used" in news_limitations(partial)[0]
    assert "429" not in news_limitations(partial)[0]
    down = _res("search_news", None, "GDELT: HTTP 429; The Guardian: HTTP 500")
    assert _news(down).status == "unavailable" and news_limitations(_news(down)) == []
    assert _news(down).failed == ["GDELT: HTTP 429", "The Guardian: HTTP 500"]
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


# ---------------------------------------------------------------------------
# Plain-English report: glance, fact rows, flags, glossary, limitations
# ---------------------------------------------------------------------------

OFFICERS: dict[str, Any] = {"active_directors": 3, "resignations_last_12m": 2}
SANCTIONS_CLEAR: dict[str, Any] = {
    "possible_match": False,
    "matches": [],
    "list_published": "2026-11-20",
    "stale": False,
}
CLEAN_PROFILE: dict[str, Any] = {
    "status": "active",
    "date_of_creation": "2015-02-03",
    "sic_codes": ["62012"],
    "accounts": {"next_due": "2027-06-30", "overdue": False},
    "confirmation_statement": {"overdue": False},
    "confirmation_next_due": "2027-02-17",
    "last_accounts_type": "small",
    "previous_company_names": [],
}


def _plain(
    profile: dict[str, Any] | None = None,
    officers: dict[str, Any] | None = None,
    psc: dict[str, Any] | None = None,
    charges: dict[str, Any] | None = None,
    insolvency: dict[str, Any] | None = None,
    sanctions: dict[str, Any] | None = None,
    extra: list[ToolResult] | None = None,
) -> Any:
    pairs = [
        ("get_company_profile", profile),
        ("get_officers", officers),
        ("get_psc", psc),
        ("get_charges", charges),
        ("get_insolvency", insolvency),
        ("check_sanctions", sanctions),
    ]
    results = [_res(t, d) for t, d in pairs if d is not None] + (extra or [])
    ids = {r.tool: f"e{i}" for i, r in enumerate(results, 1)}
    rule_ids = {
        "R1": "e1", "R2": "e1", "R3": "e1", "R4": ids.get("get_charges", ""),
        "R7": ids.get("get_officers", ""), "R11": "e1", "R12": "e1",
        "R10": ids.get("check_sanctions", ""),
    }  # fmt: skip
    risk = assess_risk(
        profile, officers, psc, charges, insolvency, None,
        {k: v for k, v in rule_ids.items() if v}, sanctions_data=sanctions,
        missing_core=[t for t, d in pairs if d is None and t in
                      ("get_company_profile", "get_charges", "get_insolvency", "check_sanctions")],
    )  # fmt: skip
    details = build_details("01234567", results, ids, risk.red_flags, today=TODAY)
    return details, risk


def _rows(details: Any) -> dict[str, Any]:
    return {r.key: r for r in details.facts}


def _all_text(details: Any) -> str:
    parts = [details.glance.verdict]
    for r in details.facts:
        parts += [r.label, r.value, r.detail or ""]
    for f in details.flags:
        parts += [f.title, f.what, f.why, f.next_step]
    return "\n".join(parts)


def _full(**over: Any) -> tuple[Any, Any]:
    base: dict[str, Any] = {
        "profile": CLEAN_PROFILE,
        "officers": {"active_directors": 2, "resignations_last_12m": 0},
        "psc": {"controllers": []},
        "charges": {"total": 0, "outstanding": 0, "satisfied": 0, "outstanding_detail": []},
        "insolvency": {"cases": []},
        "sanctions": SANCTIONS_CLEAR,
    }
    return _plain(**{**base, **over})  # type: ignore[no-any-return]


def test_format_date_and_status_words() -> None:
    from companylens.agent.details import format_date, plain_status

    assert format_date("2015-02-03") == "3 Feb 2015"
    assert format_date("2026-11-20T10:00:00") == "20 Nov 2026"
    assert format_date("") is None and format_date(None) is None and format_date("x") is None
    assert plain_status("liquidation") == "in liquidation"
    assert plain_status("administration") == "in administration"
    assert plain_status("dissolved") == "dissolved"
    assert plain_status("some-new-status") == "some new status"


def test_fact_rows_order_labels_and_formatting() -> None:
    d, _ = _full()
    rows = _rows(d)
    assert list(rows) == [
        "what_they_do", "status_age", "accounts", "confirmation", "secured_loans", "directors",
        "owners", "insolvency", "sanctions", "previous_names", "accounts_type",
    ]  # fmt: skip
    assert rows["what_they_do"].value == "Business and domestic software development"
    assert rows["what_they_do"].detail == "SIC 62012" and rows["what_they_do"].term == "sic"
    assert rows["status_age"].value == "Active · 11 years, since Feb 2015"
    assert rows["status_age"].detail == "Incorporated 3 Feb 2015"
    assert rows["accounts"].value == "Yes" and rows["accounts"].detail == "Next due 30 Jun 2027"
    assert rows["confirmation"].value == "Yes"
    assert rows["confirmation"].term == "confirmation_statement"
    assert rows["secured_loans"].value == "None"
    assert rows["secured_loans"].detail == "No charges ever registered"
    assert rows["directors"].value == "2 now · 0 left in the last 12 months"
    assert rows["owners"].value == "None registered"
    assert rows["insolvency"].value == "None recorded" and rows["insolvency"].status == "ok"
    assert rows["sanctions"].value == "No match" and rows["sanctions"].status == "ok"
    assert rows["sanctions"].detail == "List published 20 Nov 2026"
    assert rows["previous_names"].value == "None"
    assert rows["accounts_type"].value == "Small company accounts"
    assert all(r.evidence_ids for r in d.facts)
    assert all(r.status in {"ok", "warn", "bad", "info", "unknown"} for r in d.facts)


def test_clean_company_is_low_with_no_flags() -> None:
    d, risk = _full()
    assert str(risk.risk_level) == "Low" and d.flags == []
    assert d.glance.verdict == "Low risk: no warning signs found in the checks that ran"
    assert d.glance.facts == ["status_age", "accounts", "secured_loans"]


def test_low_with_only_info_flags_names_them() -> None:
    d, risk = _full(profile={**CLEAN_PROFILE, "last_accounts_type": "dormant"})
    assert str(risk.risk_level) == "Low"
    assert d.glance.verdict == "Low risk: no warning signs, only 1 note - it looks dormant"
    assert _rows(d)["accounts_type"].term == "dormant"


def test_medium_verdict_orders_by_severity_and_names_things() -> None:
    charges = {"total": 3, "outstanding": 1, "satisfied": 2,
               "outstanding_detail": [{"created_on": "2024-01-05",
                                       "persons_entitled": ["Example Bank PLC"]}]}  # fmt: skip
    d, risk = _full(charges=charges, officers=OFFICERS)
    assert str(risk.risk_level) == "Medium"
    assert d.glance.verdict == (
        "Medium risk: 2 things to check - unpaid secured loans and several director resignations"
    )
    rows = _rows(d)
    assert rows["secured_loans"].value == "1 unpaid - Example Bank PLC"
    assert rows["secured_loans"].detail == "3 charges registered in total"
    assert rows["secured_loans"].status == rows["directors"].status == "warn"
    assert d.glance.facts == ["secured_loans", "directors", "status_age"]
    assert [f.rule_id for f in d.flags] == ["R4", "R7"]


def test_more_than_three_flags_says_and_n_more() -> None:
    profile = {**CLEAN_PROFILE, "status": "liquidation", "last_accounts_type": "dormant",
               "accounts": {"next_due": "2025-06-30", "overdue": True},
               "confirmation_statement": {"overdue": True}}  # fmt: skip
    d, risk = _full(profile=profile, officers=OFFICERS)
    assert str(risk.risk_level) == "High"
    assert d.glance.verdict == (
        "High risk: 5 things to check - the company is in liquidation, overdue accounts, "
        "an overdue confirmation statement and 2 more"
    )
    assert d.flags[0].rule_id == "R3" and d.flags[0].status == "bad"
    assert d.flags[0].title == "The company is in liquidation"
    assert _rows(d)["accounts"].value == "No, overdue since 30 Jun 2025"
    assert _rows(d)["accounts"].status == "warn"
    assert d.glance.facts[0] == "status_age"


def test_r3_uses_the_real_status() -> None:
    for status, words in (("dissolved", "dissolved"), ("administration", "in administration")):
        d, _ = _full(profile={**CLEAN_PROFILE, "status": status})
        assert f"the company is {words}" in d.glance.verdict
        assert _rows(d)["status_age"].value.startswith(words[:1].upper() + words[1:])
        assert _rows(d)["status_age"].status == "bad"


def test_incomplete_names_missing_checks_in_plain_words() -> None:
    d, risk = _plain(profile=CLEAN_PROFILE, charges={"total": 0, "outstanding": 0})
    assert str(risk.risk_level) == "Incomplete"
    assert d.glance.verdict == (
        "Not rated: some essential checks did not complete "
        "(insolvency records and the sanctions screening)"
    )


def test_checks_that_did_not_run_are_not_checked_never_no_or_zero() -> None:
    d, _ = _plain()
    for row in d.facts:
        assert row.status == "unknown" and row.value == "Not checked", row.key
        assert row.evidence_ids == []
    assert d.flags == []
    assert d.glance.verdict.startswith("Not rated")


def test_empty_states_no_owners_no_charges() -> None:
    d, _ = _full(psc={"controllers": []}, charges={"total": 0, "outstanding": 0})
    rows = _rows(d)
    assert rows["owners"].value == "None registered" and rows["owners"].detail is None
    assert rows["secured_loans"].value == "None" and rows["secured_loans"].status == "ok"


def test_owners_row_names_companies_but_never_individuals() -> None:
    d, _ = _full(psc=PSC)
    row = _rows(d)["owners"]
    assert row.value == "1 company and 1 individual"
    assert row.detail == "Example Holdings Ltd: Voting rights: 25-50%"
    assert row.term == "psc"


def test_individual_names_never_in_glance_facts_or_flags() -> None:
    sanctions = {**SANCTIONS_CLEAR, "possible_match": True,
                 "matches": [{"listed_name": "Ms Example Person", "score": 0.95}]}  # fmt: skip
    d, _ = _full(psc=PSC, charges=CHARGES, sanctions=sanctions)
    text = _all_text(d)
    assert "Example Person" not in text and "Lender Person" not in text
    assert "Example Holdings Ltd" in text and "Example Bank PLC" in text


def test_sanctions_possible_match_is_bad_and_links_to_gov_uk() -> None:
    sanctions = {**SANCTIONS_CLEAR, "possible_match": True, "matches": [{"score": 0.95}]}
    d, risk = _full(sanctions=sanctions)
    assert str(risk.risk_level) == "High"
    row = _rows(d)["sanctions"]
    assert row.value == "Possible match - needs human review" and row.status == "bad"
    flag = d.flags[0]
    assert flag.rule_id == "R10" and flag.link.startswith("https://www.gov.uk/")
    assert flag.term == "sanctions_match" and "not proof" in flag.what
    assert d.glance.verdict == "High risk: 1 thing to check - a possible sanctions match"


def test_plain_flags_have_every_part_and_no_codes() -> None:
    profile = {**CLEAN_PROFILE, "accounts": {"next_due": "2025-06-30", "overdue": True}}
    d, _ = _full(profile=profile, charges=CHARGES, officers=OFFICERS)
    for f in d.flags:
        assert f.title and f.what and f.why and f.next_step and f.link
        assert f.evidence_ids
        for text in (f.title, f.what, f.why):
            assert not re.search(r"\bR\d+\b|HTTP|get_", text)
    assert d.flags[0].link.endswith("/01234567/filing-history")
    assert "30 Jun 2025" in d.flags[0].what
    assert {f.term for f in d.flags} <= set(d.glossary) | {None}


def test_glossary_covers_every_term_used() -> None:
    d, _ = _full(psc=PSC, charges=CHARGES)
    assert set(d.glossary) == {
        "charge", "psc", "confirmation_statement", "dormant", "sic", "sanctions_match",
        "insolvency",
    }  # fmt: skip
    used = {r.term for r in d.facts} | {f.term for f in d.flags}
    assert used - {None} <= set(d.glossary)


@pytest.mark.parametrize(
    ("raw", "plain"),
    [
        ("Check not performed: get_insolvency.", "We did not check the insolvency records."),
        ("get_charges unavailable: HTTP 429",
         "We could not check the secured loans (charges) register: the service was busy and "
         "asked us to slow down."),
        ("get_officers unavailable: ConnectTimeout: timed out",
         "We could not check the list of directors: the service took too long to answer."),
        ("News service unavailable (GDELT: HTTP 429; The Guardian: HTTP 500).",
         "News could not be checked: GDELT could not be used (the service was busy and asked us "
         "to slow down); the Guardian could not be used (the service had a problem on its "
         "side)."),
        ("search_news unavailable: skipped by user (not approved)",
         "News was not searched because you chose to skip it."),
        ("Run stopped early: step_limit.",
         "The research stopped early because it reached its step limit, so some checks may be "
         "missing."),
        ("Sanctions screening used an out-of-date copy of the list (published 2026-10-01).",
         "The sanctions screening used an out-of-date copy of the list (published 1 Oct 2026)."),
    ],
)  # fmt: skip
def test_limitations_are_plain(raw: str, plain: str) -> None:
    from companylens.agent.details import plain_limitation

    assert plain_limitation(raw) == plain


def test_finalise_sets_verdict_and_plain_limitations() -> None:
    from companylens.agent.details import finalise_details

    d, _ = _full()
    raw = [
        "Check not performed: check_sanctions.",
        "check_fca_register unavailable: RuntimeError: boom HTTP 503",
        "FCA Register check not performed: FCA API credentials are not configured, so "
        "regulatory standing (rule R8) is not assessed.",
        "Check not performed: check_sanctions.",
    ]
    finalise_details(d, "Example Ltd", "Incomplete", raw)
    assert d.glance.verdict.startswith("Not rated")
    assert len(d.limitations) == 3
    for text in d.limitations:
        assert not re.search(r"HTTP|\d{3}|Error|Timeout|check_|get_|search_|R8", text), text
    finalise_details(d, "Example Ltd", "Low", [])
    assert d.glance.verdict.startswith("Low risk") and d.limitations == []


def test_backup_failure_is_not_a_limitation() -> None:
    news = _news(
        _res("search_news",
             {"articles": [], "checked": ["The Guardian"], "failed": {},
              "backup_failed": {"GDELT": "HTTP 429"}})
    )  # fmt: skip
    assert news.status == "none" and news.failed == [] and news_limitations(news) == []
    partial = _news(
        _res("search_news",
             {"articles": [], "checked": ["GDELT"],
              "failed": {"The Guardian": "ConnectTimeout: x"}})
    )  # fmt: skip
    text = news_limitations(partial)[0]
    assert "the Guardian could not be used" in text and "Timeout" not in text


def test_same_lender_in_two_roles_is_named_once() -> None:
    from companylens.agent.details import _lenders

    charges = {
        "outstanding_detail": [
            {"persons_entitled": ["Example Bank PLC"]},
            {"persons_entitled": ["Example Bank PLC as Security Trustee"]},
        ]
    }
    assert _lenders(charges) == ["Example Bank PLC"]


def test_checklist_wording_matches_each_status() -> None:
    d, _ = _full()
    by_id = {c.rule_id: c for c in d.checklist}
    assert by_id["R3"].status == "passed" and by_id["R3"].title == "Status is active"
    assert "shows the company as active" in by_id["R3"].meaning
    assert by_id["R5"].title == "No insolvency recorded"
    assert by_id["R1"].title == "Accounts not overdue"
    assert by_id["R8"].status == "not_checked" and by_id["R8"].meaning.startswith("Not checked")
    for c in d.checklist:
        assert "overdue" not in c.title.lower() or "not overdue" in c.title.lower(), c.title
    flagged, _ = _full(profile={**CLEAN_PROFILE, "status": "liquidation"})
    r3 = next(c for c in flagged.checklist if c.rule_id == "R3")
    assert r3.status == "triggered" and r3.title == "Status not active"


@pytest.mark.parametrize(("status", "state"),
                         [("dissolved", "dissolved"), ("converted-closed", "closed"),
                          ("closed", "closed")])  # fmt: skip
def test_closed_company_gets_not_applicable_not_green(status: str, state: str) -> None:
    officers = {"active_directors": 0, "resignations_last_12m": 0}
    d, _ = _full(profile={**CLEAN_PROFILE, "status": status}, officers=officers)
    rows = _rows(d)
    for key in ("accounts", "confirmation", "directors"):
        assert rows[key].value == f"Not applicable - the company is {state}", key
        assert rows[key].status == "info", key
    by_id = {c.rule_id: c for c in d.checklist}
    for rid in ("R1", "R2", "R7"):
        assert by_id[rid].status == "not_checked", rid
        assert "not applicable" in by_id[rid].title.lower(), rid
        assert state in by_id[rid].meaning
    assert by_id["R3"].status == "triggered"


def test_section_dates_are_readable() -> None:
    profile = {
        **PROFILE,
        "previous_company_names": [
            {"name": "OLD ONE LTD", "effective_from": "2023-01-01", "ceased_on": "2024-02-01"}
        ],
    }
    filings = {"filings": [{"date": "2026-03-04", "text": "Annual accounts filed"}]}
    results = [
        _res("get_company_profile", profile),
        _res("get_filing_history", filings),
        _res(
            "get_charges",
            {
                "outstanding": 1,
                "outstanding_detail": [
                    {"created_on": "2006-11-07", "persons_entitled": ["Example Bank PLC"]}
                ],
            },
        ),
    ]
    ids = {r.tool: f"e{i}" for i, r in enumerate(results, 1)}
    d = build_details("01234567", results, ids, [], today=TODAY)
    dates = {i.label: i.value for i in d.key_dates}
    assert dates["Incorporated"] == "10 Mar 2015"
    assert dates["Last accounts made up to"] == "31 Mar 2025"
    assert dates["Next accounts due"] == "20 Dec 2026"
    assert d.previous_names[0].value == "1 Jan 2023 to 1 Feb 2024"
    assert d.charge_holders[0].value == "created 7 Nov 2006"
    assert d.filings[0].label == "4 Mar 2026"  # fmt: skip


def test_closed_company_with_news_warns_about_successor_businesses() -> None:
    from companylens.agent.details import finalise_details

    news = _res("search_news", {"articles": [{"title": "Example", "url": "https://t/1"}]})
    note = "News mentions of the name may be about a different or successor business."
    d, _ = _full(profile={**CLEAN_PROFILE, "status": "dissolved"}, extra=[news])
    finalise_details(d, "Example Ltd", "High", [])
    assert d.news.status == "found" and d.limitations == [note]
    live, _ = _full(extra=[news])
    finalise_details(live, "Example Ltd", "Low", [])
    assert live.limitations == []
    quiet, _ = _full(profile={**CLEAN_PROFILE, "status": "dissolved"})
    finalise_details(quiet, "Example Ltd", "High", [])
    assert quiet.limitations == []
