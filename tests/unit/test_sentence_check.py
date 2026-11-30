"""Deterministic sentence gate."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from companylens.agent.sentence_check import check_sentence, gate_summary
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
        ("No adverse media was found [e4].", "check not run"),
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
    assert res.used_fallback and res.summary == "Company status is active [e1]."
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
