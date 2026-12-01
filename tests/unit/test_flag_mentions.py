"""Every red flag shown must appear in the summary."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from companylens.agent.flag_mentions import mentions, missing_flag_sentences
from companylens.agent.risk import assess_risk
from companylens.models import Evidence, RedFlag


def _flags() -> list[RedFlag]:
    """One flag for every rule that can fire together, built by the real rules."""
    return assess_risk(
        {
            "status": "liquidation",
            "accounts": {"overdue": True},
            "confirmation_statement": {"overdue": True},
            "has_insolvency_history": True,
            "date_of_creation": datetime.now(UTC).date().isoformat(),
        },
        {"resignations_last_12m": 3},
        {"items": [{"is_overseas_corporate": True}]},
        {"outstanding": 6},
        {"cases": []},
        None,
        dict.fromkeys(("R1", "R2", "R3", "R4", "R5", "R6", "R7", "R9", "R10"), "e1"),
        sanctions_data={
            "possible_match": True,
            "matches": [{"listed_name": "EXAMPLE MARINE LTD", "score": 1.0}],
            "list_published": "2026-11-26",
        },
    ).red_flags


def test_every_appended_sentence_counts_as_a_mention() -> None:
    flags = _flags()
    assert len(flags) == 9
    extra = missing_flag_sentences("", flags, [])
    for flag in flags:
        assert mentions(extra, flag.rule_id), flag.rule_id
    assert missing_flag_sentences(extra, flags, []) == ""


def test_sanctions_flag_is_added_and_hedged_when_summary_omits_it() -> None:
    flag = next(f for f in _flags() if f.rule_id == "R10")
    extra = missing_flag_sentences("There are 0 active directors [e6].", [flag], [])
    assert "possible match" in extra and "EXAMPLE MARINE LTD" in extra
    assert "not a finding" in extra and "[e1]" in extra


@pytest.mark.parametrize(
    ("summary", "rule"),
    [
        ("The accounts are not overdue [e1].", "R1"),
        ("There are 0 insolvency cases [e4].", "R5"),
        ("There are 0 outstanding charges [e2].", "R4"),
        ("No sanctions list match was found [e5].", "R10"),
        ("There is 1 resignation in the last 12 months [e3].", "R7"),
    ],
)
def test_negated_or_unrelated_wording_is_not_a_mention(summary: str, rule: str) -> None:
    assert not mentions(summary, rule)


def test_nothing_added_without_flags() -> None:
    assert missing_flag_sentences("The company is active [e1].", [], [Evidence(
        id="e1", tool="get_company_profile", source_url="", retrieved_at=datetime.now(UTC),
        excerpt="{}")]) == ""  # fmt: skip


def test_sentence_starting_with_a_digit_is_its_own_sentence() -> None:
    from companylens.agent.sentence_check import split_sentences

    text = "No insolvency cases are recorded [e4]. 3 director resignations are recorded [e6]."
    assert mentions(text, "R7")
    assert len(split_sentences(text)) == 2


def test_zero_satisfied_does_not_negate_outstanding_charges() -> None:
    assert mentions("There are 6 outstanding charges with 0 satisfied [e2].", "R4")
    assert not mentions("There are 0 outstanding charges [e2].", "R4")
