"""Deterministic sentence gate."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from companylens.agent.sentence_check import (
    check_sentence,
    fallback_summary,
    gate_summary,
    split_sentences,
)
from companylens.models import Evidence, Fact


def _ev(i: str, tool: str, excerpt: str) -> Evidence:
    return Evidence(id=i, tool=tool, source_url="", retrieved_at=datetime.now(UTC), excerpt=excerpt)


EV = {
    e.id: e
    for e in [
        _ev(
            "e1",
            "get_company_profile",
            '{"status": "active", "date_of_creation": "2013-07-03", "has_insolvency_history": false}',
        ),
        _ev("e2", "get_officers", '{"active_directors": 9, "resignations_last_12m": 2}'),
        _ev("e3", "get_psc", '{"total_count": 0}'),
        _ev("e4", "search_news", "HTTP 429"),
        _ev("e5", "get_charges", '{"total": 0, "outstanding": 0}'),
        _ev("e6", "get_insolvency", '{"cases": [], "from": "2021-03-08"}'),
    ]
}


@pytest.mark.parametrize(
    "sentence",
    [
        "The company status is active [e1].",
        "The company was incorporated on 3 July 2013 [e1].",
        "There are nine active directors [e2].",
        "Two directors resigned in the past 12 months [e2].",
        "There are no outstanding charges [e5].",
        "The news check was unavailable [e4].",
    ],
)
def test_supported_sentences_are_kept(sentence: str) -> None:
    assert check_sentence(sentence, EV)[0] is not None


@pytest.mark.parametrize(
    ("sentence", "reason"),
    [
        ("This may signal governance instability [e2].", "opinion or inference"),
        ("The company has significant secured debt [e5].", "opinion or inference"),
        ("No news was found [e4].", "check not run"),
        ("No sanctions matches were found [e1].", "check not run"),
        ("There are 11 active directors [e2].", "number or date not in cited evidence"),
        ("It was incorporated in May 2014 [e1].", "number or date not in cited evidence"),
        ("The company is a Spanish bank.", "no valid citation"),
    ],
)
def test_unsupported_sentences_are_dropped(sentence: str, reason: str) -> None:
    assert check_sentence(sentence, EV) == (None, reason)


def test_interpretive_tail_is_cut() -> None:
    out, _ = check_sentence(
        "There are 0 persons with significant control, which may suggest opacity [e3].", EV
    )
    assert out == "There are 0 persons with significant control [e3]."


def test_missing_covering_citation_is_added() -> None:
    out, _ = check_sentence("The company is active and has 9 active directors [e1].", EV)
    assert out is not None and "[e2]" in out


def test_fallback_uses_facts_when_nothing_survives() -> None:
    facts = [Fact(field="status", value="active", evidence_ids=["e1"])]
    res = gate_summary("It looks healthy [e1].", list(EV.values()), facts)
    assert res.used_fallback and res.summary == "The company is active [e1]."
    assert len(res.removed) == 1


def test_unavailable_claim_is_dropped_when_the_check_ran() -> None:
    out = check_sentence("Information on significant control is not currently available [e3].", EV)
    assert out == (None, "says unavailable but the check ran")


_VALUES = {
    e.id: e
    for e in [
        _ev("e1", "get_company_profile",
            '{"status": "active", "accounts": {"overdue": false}, "has_insolvency_history": false}'),
        _ev("e2", "get_officers", '{"active_directors": 9, "total_results": 14}'),
        _ev("e3", "get_charges", '{"total": 2, "outstanding": 2, "satisfied": 0}'),
        _ev("e5", "check_sanctions", '{"possible_match": false, "matches": []}'),
        _ev("e6", "get_insolvency", '{"cases": [], "from": "2021-03-08"}'),
    ]
}  # fmt: skip


@pytest.mark.parametrize(
    "sentence",
    [
        "There are no outstanding charges [e3].",
        "The company has 0 outstanding charges [e3].",
        "Two charges have been satisfied [e3].",
        "There are 14 active directors [e2].",
        "The company is in liquidation [e1].",
        "The company accounts are overdue [e1].",
        "The company has been dissolved [e5].",
        "The company matched the UK Sanctions List [e5].",
        "An insolvency record is dated March 2021 [e6].",
    ],
)
def test_sentences_contradicting_recorded_values_are_dropped(sentence: str) -> None:
    out, reason = check_sentence(sentence, _VALUES)
    assert out is None, out
    assert reason.startswith("contradicts")


@pytest.mark.parametrize(
    "sentence",
    [
        "The company status is active [e1].",
        "There are 2 outstanding charges [e3].",
        "There are 2 charges, 2 outstanding, and 0 satisfied [e3].",
        "There are nine active directors [e2].",
        "The accounts are not overdue [e1].",
        "No sanctions match was found [e5].",
        "There are no insolvency cases recorded [e6].",
    ],
)
def test_sentences_agreeing_with_recorded_values_are_kept(sentence: str) -> None:
    assert check_sentence(sentence, _VALUES)[0] is not None


def test_company_name_words_and_abbreviations_are_not_penalised() -> None:
    assert check_sentence(
        "Healthy Planet Ltd is an active company [e1].", _VALUES, "Healthy Planet Ltd"
    )[0]
    res = gate_summary("Smith & Co. Ltd is active [e1].", list(_VALUES.values()), [])
    assert res.summary == "Smith & Co. Ltd is active [e1]."


_GREGGS = [
    _ev("e1", "get_company_profile", '{"status": "active", "accounts": {"overdue": false}}'),
    _ev("e2", "get_charges", '{"total": 40, "outstanding": 0, "satisfied": 40}'),
    _ev("e5", "get_officers", '{"active_directors": 9, "resignations_last_12m": 1}'),
    _ev("e7", "get_psc", '{"total_count": 0, "items": []}'),
]
_GREGGS_FACTS = [
    Fact(field="status", value="active", evidence_ids=["e1"]),
    Fact(field="accounts_overdue", value="False", evidence_ids=["e1"]),
    Fact(field="active_directors", value="9", evidence_ids=["e5"]),
    Fact(field="resignations_last_12m", value="1", evidence_ids=["e5"]),
    Fact(field="psc_count", value="0", evidence_ids=["e7"]),
    Fact(field="outstanding_charges", value="0", evidence_ids=["e2"]),
]


def test_fallback_reads_as_natural_sentences() -> None:
    res = gate_summary("It looks healthy [e1].", _GREGGS, _GREGGS_FACTS, "Example Bakers plc")
    assert res.used_fallback
    assert res.summary == (
        "Example Bakers plc is active [e1]. Its accounts are not overdue [e1]. "
        "It has 9 active directors [e5]. 1 director resigned in the last 12 months [e5]. "
        "It has no people with significant control recorded [e7]. "
        "It has no outstanding charges [e2]."
    )
    assert ":" not in res.summary


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("active_directors", "1", "It has 1 active director [e9]."),
        ("active_directors", "0", "It has no active directors [e9]."),
        ("resignations_last_12m", "0", "No director has resigned in the last 12 months [e9]."),
        ("resignations_last_12m", "3", "3 directors resigned in the last 12 months [e9]."),
        ("psc_count", "1", "It has 1 person with significant control recorded [e9]."),
        ("outstanding_charges", "2", "It has 2 outstanding charges [e9]."),
        ("outstanding_charges", "1", "It has 1 outstanding charge [e9]."),
        ("status", "liquidation", "X Ltd is in liquidation [e9]."),
        ("status", "voluntary-arrangement", 'X Ltd has status "voluntary-arrangement" [e9].'),
        ("accounts_overdue", "True", "Its accounts are overdue [e9]."),
    ],
)
def test_fallback_wording_and_plurals(field: str, value: str, expected: str) -> None:
    facts = [Fact(field=field, value=value, evidence_ids=["e9"])]
    assert fallback_summary(facts, "X Ltd") == expected


def test_fallback_sentences_still_pass_the_gate() -> None:
    # A fact whose value is not in its cited evidence is left out of the fallback.
    facts = [Fact(field="active_directors", value="12", evidence_ids=["e5"]), *_GREGGS_FACTS[:1]]
    by_id = {e.id: e for e in _GREGGS}
    assert (
        fallback_summary(facts, "Example Bakers plc", by_id) == "Example Bakers plc is active [e1]."
    )


@pytest.mark.parametrize(
    "text",
    [
        "- Example plc is active [e1].\n- It has 9 active directors [e5].",
        "* Example plc is active [e1].\n* It has 9 active directors [e5].",
        "1. Example plc is active [e1].\n2. It has 9 active directors [e5].",
        "Example plc is active [e1].\nIt has 9 active directors [e5].",
        "Example plc is active. [e1] It has 9 active directors. [e5]",
    ],
)
def test_split_handles_lines_bullets_and_citations_after_the_stop(text: str) -> None:
    parts = split_sentences(text)
    assert len(parts) == 2
    assert parts[0].startswith("Example plc is active") and "[e1]" in parts[0]
    assert parts[1].startswith("It has 9") and "[e5]" in parts[1]


def test_bullet_summary_is_gated_per_sentence() -> None:
    summary = (
        "- Example plc is active [e1].\n- It has 9 active directors [e5].\n- It looks healthy [e1]."
    )
    res = gate_summary(summary, _GREGGS, _GREGGS_FACTS, "Example plc")
    assert not res.used_fallback
    assert res.summary == "Example plc is active [e1]. It has 9 active directors [e5]."
    assert res.removed == [("It looks healthy [e1].", "opinion or inference")]


@pytest.mark.parametrize(
    "sentence",
    [
        "There was recent adverse press coverage [e1].",
        "Accounts were recently filed [e1].",
        "The company appears stable [e1].",
    ],
)
def test_opinion_words_still_drop_the_sentence(sentence: str) -> None:
    assert check_sentence(sentence, EV)[0] is None
