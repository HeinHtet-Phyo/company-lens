"""Unit tests for check_facts_against_evidence (claim_check.py)."""

from __future__ import annotations

from datetime import datetime

import pytest

from companylens.agent.claim_check import check_facts_against_evidence, run_claim_check
from companylens.agent.sentence_check import apply_gate
from companylens.models import CompanyHeader, Evidence, Fact, Report, RiskLevel, RunStats


def _make_evidence(ev_id: str, excerpt: str) -> Evidence:
    return Evidence(
        id=ev_id,
        tool="test_tool",
        source_url="https://example.com",
        retrieved_at=datetime(2024, 1, 1),
        excerpt=excerpt,
    )


def _make_fact(field: str, value: str, evidence_ids: list[str]) -> Fact:
    return Fact(field=field, value=value, evidence_ids=evidence_ids)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestCheckFactsAgainstEvidence:
    def test_fact_value_present_in_excerpt_passes(self):
        evidence = [_make_evidence("e1", "The company status is active and trading normally.")]
        facts = [_make_fact("status", "active", ["e1"])]

        passed, failed = check_facts_against_evidence(facts, evidence)

        assert passed is True
        assert failed == []

    def test_fact_value_not_in_evidence_fails(self):
        evidence = [_make_evidence("e1", "The company status is dissolved.")]
        facts = [_make_fact("status", "active", ["e1"])]

        passed, failed = check_facts_against_evidence(facts, evidence)

        assert passed is False
        assert "status" in failed

    def test_no_matching_evidence_id_fails(self):
        evidence = [_make_evidence("e1", "active company")]
        facts = [_make_fact("status", "active", ["e99"])]  # e99 not in evidence

        passed, failed = check_facts_against_evidence(facts, evidence)

        assert passed is False
        assert "status" in failed

    def test_date_partial_match_year_month_passes(self):
        evidence = [_make_evidence("e1", "Incorporated on 2020-05-15 in England.")]
        # Value only has year-month → should still match via partial check
        facts = [_make_fact("incorporated", "2020-05", ["e1"])]

        passed, failed = check_facts_against_evidence(facts, evidence)

        assert passed is True
        assert failed == []

    def test_date_full_value_passes(self):
        evidence = [_make_evidence("e1", "Date of creation: 2020-05-15.")]
        facts = [_make_fact("date_of_creation", "2020-05-15", ["e1"])]

        passed, failed = check_facts_against_evidence(facts, evidence)

        assert passed is True
        assert failed == []

    def test_boolean_as_string_true_passes(self):
        evidence = [_make_evidence("e1", "Accounts overdue: True. Filing required.")]
        facts = [_make_fact("accounts_overdue", "True", ["e1"])]

        passed, failed = check_facts_against_evidence(facts, evidence)

        assert passed is True
        assert failed == []

    def test_boolean_as_string_false_passes(self):
        evidence = [_make_evidence("e1", "confirmation_statement overdue: False")]
        facts = [_make_fact("cs_overdue", "False", ["e1"])]

        passed, failed = check_facts_against_evidence(facts, evidence)

        assert passed is True
        assert failed == []

    def test_number_as_string_passes(self):
        evidence = [_make_evidence("e1", "Number of outstanding charges: 3")]
        facts = [_make_fact("outstanding_charges", "3", ["e1"])]

        passed, failed = check_facts_against_evidence(facts, evidence)

        assert passed is True
        assert failed == []

    def test_multiple_facts_mixed_results(self):
        evidence = [
            _make_evidence("e1", "status: active"),
            _make_evidence("e2", "charges: 0"),
        ]
        facts = [
            _make_fact("status", "active", ["e1"]),  # pass
            _make_fact("charges", "5", ["e2"]),  # fail - "5" not in excerpt
        ]

        passed, failed = check_facts_against_evidence(facts, evidence)

        assert passed is False
        assert "charges" in failed
        assert "status" not in failed

    def test_case_insensitive_match(self):
        evidence = [_make_evidence("e1", "Company Status: ACTIVE")]
        facts = [_make_fact("status", "active", ["e1"])]

        passed, _failed = check_facts_against_evidence(facts, evidence)

        assert passed is True

    def test_empty_facts_all_pass(self):
        evidence = [_make_evidence("e1", "some text")]
        passed, failed = check_facts_against_evidence([], evidence)

        assert passed is True
        assert failed == []

    def test_empty_evidence_all_fail(self):
        facts = [_make_fact("status", "active", ["e1"])]
        passed, failed = check_facts_against_evidence(facts, [])

        assert passed is False
        assert "status" in failed


class _J:
    def __init__(self, content: str) -> None:
        self.content = content

    async def chat(self, **kw):  # type: ignore[no-untyped-def]
        return _J(self.content), 1, 1, 0.0


async def _verdicts(content: str, summary: str):  # type: ignore[no-untyped-def]
    from companylens.agent.claim_check import check_summary_against_evidence

    return await check_summary_against_evidence(summary, [], _J(content), "m")


async def test_judge_results_wrapper_parsed() -> None:
    content = (
        '{"results": [{"sentence": "A is true.", "verdict": "supported"},'
        ' {"sentence": "B is made up.", "verdict": "unsupported"}]}'
    )
    ok, bad = await _verdicts(content, "A is true. B is made up.")
    assert ok == ["A is true."] and bad == ["B is made up."]


async def test_judge_single_object_parsed() -> None:
    ok, bad = await _verdicts('{"sentence": "A is true.", "verdict": "supported"}', "A is true.")
    assert ok == ["A is true."] and bad == []


_SUMMARY = "Example plc is active [e1]. It has 9 active directors [e5]."
_SENTS = ["Example plc is active [e1].", "It has 9 active directors [e5]."]


async def test_judge_matches_by_index() -> None:
    content = '{"results": [{"index": 1, "verdict": "supported"}, {"index": 2, "verdict": "unsupported"}]}'
    ok, bad = await _verdicts(content, _SUMMARY)
    assert ok == _SENTS[:1] and bad == _SENTS[1:]


async def test_judge_matches_text_without_citations_or_quotes() -> None:
    content = (
        '{"results": [{"sentence": "- Example plc is \\"active\\".", "verdict": "supported"},'
        ' {"sentence": "It has 9 active directors", "verdict": "unsupported"}]}'
    )
    ok, bad = await _verdicts(content, _SUMMARY)
    assert ok == _SENTS[:1] and bad == _SENTS[1:]


async def test_judge_matches_by_position_when_keys_are_unusable() -> None:
    content = '{"results": [{"verdict": "supported"}, {"verdict": "unsupported"}]}'
    ok, bad = await _verdicts(content, _SUMMARY)
    assert ok == _SENTS[:1] and bad == _SENTS[1:]


@pytest.mark.parametrize(
    "content",
    [
        "",
        "not json at all",
        '{"results": [{"sentence": "Example plc',  # truncated
        '{"results": []}',
        '{"results": [{"sentence": "Something else entirely.", "verdict": "unsupported"}]}',
        '{"results": [{"index": 7, "verdict": "unsupported"}]}',
    ],
)
async def test_unreadable_or_unmatched_reply_drops_nothing(content: str) -> None:
    ok, bad = await _verdicts(content, _SUMMARY)
    assert ok == _SENTS and bad == []


async def test_reply_in_code_fence_or_prose_is_parsed() -> None:
    content = 'Here you go:\n```json\n{"results": [{"index": 2, "verdict": "unsupported"}]}\n```'
    ok, bad = await _verdicts(content, _SUMMARY)
    assert ok == _SENTS[:1] and bad == _SENTS[1:]


async def test_bullet_summary_is_checked_per_sentence() -> None:
    content = (
        '{"results": [{"index": 1, "verdict": "supported"}, {"index": 2, "verdict": "supported"}]}'
    )
    ok, bad = await _verdicts(
        content, "- Example plc is active [e1].\n- It has 9 active directors [e5]."
    )
    assert ok == _SENTS and bad == []


class _Seq:
    """Fake LLM returning a fixed sequence of replies."""

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)

    async def chat(self, **kw):  # type: ignore[no-untyped-def]
        return _J(self.replies.pop(0)), 1, 1, 0.0


def _report(summary: str) -> Report:
    ev = [
        Evidence(
            id="e1",
            tool="get_company_profile",
            source_url="",
            retrieved_at=datetime(2024, 1, 1),
            excerpt='{"status": "active"}',
        ),
        Evidence(
            id="e5",
            tool="get_officers",
            source_url="",
            retrieved_at=datetime(2024, 1, 1),
            excerpt='{"active_directors": 9}',
        ),
    ]
    return Report(
        company=CompanyHeader(
            number="00000001", name="Example plc", status="active", company_type="plc"
        ),
        facts=[
            Fact(field="status", value="active", evidence_ids=["e1"]),
            Fact(field="active_directors", value="9", evidence_ids=["e5"]),
        ],
        red_flags=[],
        risk_level=RiskLevel.LOW,
        risk_reasons=[],
        summary=summary,
        evidence=ev,
        stats=RunStats(
            steps=0,
            tool_calls=0,
            llm_rounds=0,
            input_tokens=0,
            output_tokens=0,
            cost_gbp=0.0,
            latency_ms=0,
            model="m",
            config_name="c",
            stop_reason="complete",
        ),
        limitations=[],
        generated_at=datetime(2024, 1, 1),
    )


@pytest.mark.parametrize(
    "reply",
    [
        '{"results": [{"sentence": "Example plc',  # truncated
        '{"results": [{"sentence": "Example plc is active.", "verdict": "supported"}]}',
        '{"results": [{"index": 1, "verdict": "supported"}, {"index": 2, "verdict": "supported"}]}',
    ],
)
async def test_malformed_checker_reply_keeps_the_summary(reply: str) -> None:
    """Reproduces the live fallback: the checker reply alone must not empty the summary."""
    report, result = await run_claim_check(
        _report("- " + _SENTS[0] + "\n- " + _SENTS[1]), _Seq(reply), "m"
    )
    assert result.path_taken == "passed" and result.failed_sentences == []
    gated = apply_gate(report)
    assert gated.summary == " ".join(_SENTS)
    assert gated.limitations == []


async def test_explicitly_unsupported_sentence_is_still_dropped() -> None:
    bad = '{"results": [{"index": 1, "verdict": "supported"}, {"index": 2, "verdict": "unsupported"}]}'
    report, result = await run_claim_check(_report(_SUMMARY), _Seq(bad, _SUMMARY, bad), "m")
    assert result.path_taken == "dropped" and result.failed_sentences == _SENTS[1:]
    assert report.summary == _SENTS[0]


async def test_empty_repair_keeps_the_supported_sentences() -> None:
    bad = '{"results": [{"index": 1, "verdict": "supported"}, {"index": 2, "verdict": "unsupported"}]}'
    report, result = await run_claim_check(_report(_SUMMARY), _Seq(bad, "", "{}"), "m")
    assert report.summary == _SENTS[0]
    assert result.path_taken == "repaired"


async def test_gate_still_applies_after_unreadable_reply() -> None:
    summary = _SUMMARY + " It looks healthy [e1]. There are 12 active directors [e5]."
    report, _ = await run_claim_check(_report(summary), _Seq("garbage"), "m")
    gated = apply_gate(report)
    assert gated.summary == " ".join(_SENTS)
    assert gated.limitations == [
        "2 summary sentence(s) removed because they could not be verified against the evidence."
    ]


async def test_fallback_is_natural_when_everything_is_rejected() -> None:
    bad = '{"results": [{"index": 1, "verdict": "unsupported"}, {"index": 2, "verdict": "unsupported"}]}'
    report, _ = await run_claim_check(_report(_SUMMARY), _Seq(bad, _SUMMARY, bad), "m")
    gated = apply_gate(report)
    assert gated.summary == "Example plc is active [e1]. It has 9 active directors [e5]."
    assert "The summary lists recorded values only." in gated.limitations
