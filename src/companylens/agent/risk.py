"""Deterministic risk rules for CompanyLens. No LLM involved."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from companylens.models import RedFlag, RedFlagSeverity, RiskLevel, ToolResult

# ---------------------------------------------------------------------------
# Rule identifiers
# ---------------------------------------------------------------------------
R1 = "R1"  # accounts overdue
R2 = "R2"  # confirmation statement overdue
R3 = "R3"  # status not "active"
R4 = "R4"  # outstanding charges
R5 = "R5"  # insolvency history
R6 = "R6"  # incorporated less than 12 months ago
R7 = "R7"  # 2+ director resignations in last 12 months
R8 = "R8"  # FCA "no longer authorised" or missing when regulated SIC
R9 = "R9"  # corporate PSC registered overseas
R10 = "R10"  # possible match on the UK Sanctions List (for human review)

R11 = "R11"  # dormant / not trading, from the company's own filings
R12 = "R12"  # 2+ name changes in the last 3 years

# Without all of these a company cannot be rated Low or Medium.
CORE_CHECKS = ("get_company_profile", "get_charges", "get_insolvency")

# ---------------------------------------------------------------------------
# SIC helpers
# ---------------------------------------------------------------------------

REGULATED_SIC_PREFIXES = [
    "6411",
    "6419",
    "6420",
    "6430",
    "6491",
    "6499",
    "6511",
    "6512",
    "6519",
    "6520",
    "6530",
    "6611",
    "6612",
    "6619",
    "6621",
    "6622",
    "6629",
    "6630",
]


def is_financial_services_sic(sic_codes: list[str]) -> bool:
    """Return True if any SIC code has a prefix in REGULATED_SIC_PREFIXES."""
    for code in sic_codes:
        for prefix in REGULATED_SIC_PREFIXES:
            if code.startswith(prefix):
                return True
    return False


# ---------------------------------------------------------------------------
# Assessment result
# ---------------------------------------------------------------------------


@dataclass
class RiskAssessment:
    risk_level: RiskLevel
    red_flags: list[RedFlag] = field(default_factory=list)
    risk_reasons: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_HIGH_STATUS_KEYWORDS = {
    "dissolved",
    "liquidation",
    "administration",
    "receivership",
    "in-administration",
    "in-liquidation",
    "in-receivership",
    "voluntary-arrangement",
    "converted-closed",
    "petition-to-restore-dissolved",
}

_INFO_STATUS_KEYWORDS = {"dormant"}


def _months_since(date_str: str, now: date | None = None) -> float:
    """Return approximate months between *date_str* (YYYY-MM-DD) and *now*."""
    if now is None:
        now = datetime.now(tz=UTC).date()
    try:
        inc = date.fromisoformat(date_str)
    except (ValueError, TypeError):
        return float("inf")
    delta = now - inc
    return delta.days / 30.44


def _derive_risk_level(flags: list[RedFlag]) -> RiskLevel:
    severities = {f.severity for f in flags}
    if RedFlagSeverity.HIGH in severities:
        return RiskLevel.HIGH
    if RedFlagSeverity.WARNING in severities:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def _ev(rule_id: str, evidence_map: dict[str, str]) -> list[str]:
    """Return evidence ids for a rule, or empty list."""
    ev_id = evidence_map.get(rule_id)
    return [ev_id] if ev_id else []


def merge_screenings(results: list[ToolResult]) -> dict[str, Any] | None:
    """Combine every successful sanctions screening: a match in any of them counts."""
    ok = [r for r in results if r.ok and r.data is not None]
    if not ok:
        return None
    matches = [
        {**m, "screened_name": r.args.get("name")}
        for r in ok
        for m in (r.data or {}).get("matches", [])
    ]
    first = ok[0].data or {}
    return {
        **first,
        "possible_match": any((r.data or {}).get("possible_match") for r in ok),
        "matches": matches or first.get("matches", []),
        "stale": any((r.data or {}).get("stale") for r in ok),
    }


# ---------------------------------------------------------------------------
# Main assess_risk function
# ---------------------------------------------------------------------------


def assess_risk(
    profile_data: dict[str, Any] | None,
    officers_data: dict[str, Any] | None,
    psc_data: dict[str, Any] | None,
    charges_data: dict[str, Any] | None,
    insolvency_data: dict[str, Any] | None,
    fca_data: dict[str, Any] | None,
    evidence_map: dict[str, str],  # rule_id → evidence_id
    sanctions_data: dict[str, Any] | None = None,
    missing_core: list[str] | None = None,
) -> RiskAssessment:
    """Apply the deterministic risk rules and return a RiskAssessment.

    ``missing_core`` lists core checks that did not complete. In that case the level is
    "Incomplete" unless a High flag was already found, since missing data cannot lower High.
    """

    flags: list[RedFlag] = []

    # ------------------------------------------------------------------
    # R1 - Accounts overdue
    # ------------------------------------------------------------------
    if profile_data:
        accounts = profile_data.get("accounts") or {}
        if accounts.get("overdue") is True:
            flags.append(
                RedFlag(
                    rule_id=R1,
                    severity=RedFlagSeverity.WARNING,
                    explanation="Company accounts are overdue at Companies House.",
                    evidence_ids=_ev(R1, evidence_map),
                )
            )

        # ------------------------------------------------------------------
        # R2 - Confirmation statement overdue
        # ------------------------------------------------------------------
        cs = profile_data.get("confirmation_statement") or {}
        if cs.get("overdue") is True:
            flags.append(
                RedFlag(
                    rule_id=R2,
                    severity=RedFlagSeverity.WARNING,
                    explanation="Confirmation statement is overdue at Companies House.",
                    evidence_ids=_ev(R2, evidence_map),
                )
            )

        # ------------------------------------------------------------------
        # R3 - Status not "active"
        # ------------------------------------------------------------------
        raw_status: str = str(profile_data.get("status") or "").lower()
        if raw_status and raw_status != "active":
            if raw_status in _INFO_STATUS_KEYWORDS:
                severity = RedFlagSeverity.INFO
                explanation = f"Company status is '{raw_status}' (dormant)."
            else:
                severity = RedFlagSeverity.HIGH
                explanation = (
                    f"Company status is '{raw_status}', indicating it may no longer be trading."
                )
            flags.append(
                RedFlag(
                    rule_id=R3,
                    severity=severity,
                    explanation=explanation,
                    evidence_ids=_ev(R3, evidence_map),
                )
            )

        # ------------------------------------------------------------------
        # R5 - Insolvency history (from profile)
        # ------------------------------------------------------------------
        if profile_data.get("has_insolvency_history") is True:
            flags.append(
                RedFlag(
                    rule_id=R5,
                    severity=RedFlagSeverity.HIGH,
                    explanation="Companies House records indicate a history of insolvency.",
                    evidence_ids=_ev(R5, evidence_map),
                )
            )

        # ------------------------------------------------------------------
        # R6 - Incorporated less than 12 months ago
        # ------------------------------------------------------------------
        incorporated: str | None = profile_data.get("date_of_creation") or profile_data.get(
            "incorporated"
        )
        if incorporated and _months_since(incorporated) < 12:
            flags.append(
                RedFlag(
                    rule_id=R6,
                    severity=RedFlagSeverity.INFO,
                    explanation=(
                        f"Company was incorporated on {incorporated}, "
                        f"less than 12 months ago. Limited trading history available."
                    ),
                    evidence_ids=_ev(R6, evidence_map),
                )
            )

    if profile_data:
        # ------------------------------------------------------------------
        # R11 - Dormant / not trading (information only)
        # ------------------------------------------------------------------
        sics = profile_data.get("sic_codes") or []
        if profile_data.get("last_accounts_type") == "dormant" or "99999" in sics:
            basis = (
                "the last accounts were filed as dormant"
                if profile_data.get("last_accounts_type") == "dormant"
                else "its SIC code is 99999 (dormant company)"
            )
            flags.append(
                RedFlag(
                    rule_id=R11,
                    severity=RedFlagSeverity.INFO,
                    explanation=f"The company appears dormant: {basis}.",
                    evidence_ids=_ev(R11, evidence_map),
                )
            )

        # ------------------------------------------------------------------
        # R12 - Frequent name changes
        # ------------------------------------------------------------------
        changes = [
            n
            for n in profile_data.get("previous_company_names") or []
            if _months_since(n.get("ceased_on") or "") < 36
        ]
        if len(changes) >= 2:
            flags.append(
                RedFlag(
                    rule_id=R12,
                    severity=RedFlagSeverity.WARNING,
                    explanation=f"The company changed its name {len(changes)} times in 3 years.",
                    evidence_ids=_ev(R12, evidence_map),
                )
            )

    # ------------------------------------------------------------------
    # R4 - Outstanding charges
    # ------------------------------------------------------------------
    if charges_data:
        outstanding = charges_data.get("outstanding", 0) or 0
        if outstanding > 0:
            flags.append(
                RedFlag(
                    rule_id=R4,
                    severity=RedFlagSeverity.WARNING,
                    explanation=f"Company has {outstanding} outstanding charge(s) registered at Companies House.",
                    evidence_ids=_ev(R4, evidence_map),
                )
            )

    # ------------------------------------------------------------------
    # R5 - Insolvency cases (from insolvency endpoint)
    # ------------------------------------------------------------------
    if insolvency_data:
        cases = insolvency_data.get("cases") or []
        if cases:
            # Only add if not already added from profile_data
            already = any(f.rule_id == R5 for f in flags)
            if not already:
                flags.append(
                    RedFlag(
                        rule_id=R5,
                        severity=RedFlagSeverity.HIGH,
                        explanation=f"Insolvency data records {len(cases)} insolvency case(s).",
                        evidence_ids=_ev(R5, evidence_map),
                    )
                )

    # ------------------------------------------------------------------
    # R7 - 2+ director resignations in last 12 months
    # ------------------------------------------------------------------
    if officers_data:
        resignations = officers_data.get("resignations_last_12m", 0) or 0
        if resignations >= 2:
            flags.append(
                RedFlag(
                    rule_id=R7,
                    severity=RedFlagSeverity.WARNING,
                    explanation=(f"{resignations} director(s) resigned in the past 12 months."),
                    evidence_ids=_ev(R7, evidence_map),
                )
            )

    # ------------------------------------------------------------------
    # R8 - FCA status
    # ------------------------------------------------------------------
    sic_codes: list[str] = []
    if profile_data:
        sic_codes = profile_data.get("sic_codes") or []

    if fca_data:
        fca_status: str = str(fca_data.get("status") or "").lower()
        fca_confident: bool = fca_data.get("match_confidence") == "high"
        fca_not_found: bool = fca_data.get("found") is False

        if "no longer authorised" in fca_status and fca_confident:
            flags.append(
                RedFlag(
                    rule_id=R8,
                    severity=RedFlagSeverity.HIGH,
                    explanation=(
                        "FCA register shows this firm is 'No longer authorised'. "
                        "It may not currently hold the permissions it previously had."
                    ),
                    evidence_ids=_ev(R8, evidence_map),
                )
            )
        elif fca_not_found and is_financial_services_sic(sic_codes):
            flags.append(
                RedFlag(
                    rule_id=R8,
                    severity=RedFlagSeverity.WARNING,
                    explanation=(
                        "Company has a financial-services SIC code but no FCA registration was found. "
                        "It may require FCA authorisation."
                    ),
                    evidence_ids=_ev(R8, evidence_map),
                )
            )

    # ------------------------------------------------------------------
    # R9 - Corporate PSC registered overseas
    # ------------------------------------------------------------------
    if psc_data:
        persons = psc_data.get("items") or []
        for psc in persons:
            if psc.get("is_overseas_corporate") is True:
                flags.append(
                    RedFlag(
                        rule_id=R9,
                        severity=RedFlagSeverity.INFO,
                        explanation=(
                            "One or more persons with significant control (PSC) are "
                            "overseas-incorporated corporate entities."
                        ),
                        evidence_ids=_ev(R9, evidence_map),
                    )
                )
                break  # one flag per rule is enough

    # ------------------------------------------------------------------
    # R10 - Possible sanctions match (never stated as a fact)
    # ------------------------------------------------------------------
    if sanctions_data and sanctions_data.get("possible_match"):
        best = (sanctions_data.get("matches") or [{}])[0]
        screened = f"Screened name '{best['screened_name']}'. " if best.get("screened_name") else ""
        flags.append(
            RedFlag(
                rule_id=R10,
                severity=RedFlagSeverity.HIGH,
                explanation=(
                    "Possible match on the UK Sanctions List - for human review. "
                    f"{screened}"
                    f"Listed name '{best.get('listed_name')}', match score {best.get('score')}, "
                    f"list published {sanctions_data.get('list_published')}. "
                    "This is not a finding that the company is sanctioned."
                ),
                evidence_ids=_ev(R10, evidence_map),
            )
        )

    # ------------------------------------------------------------------
    # Derive overall risk level and reasons
    # ------------------------------------------------------------------
    risk_level = _derive_risk_level(flags)
    risk_reasons = [f.explanation for f in flags]
    if missing_core and risk_level != RiskLevel.HIGH:
        risk_level = RiskLevel.INCOMPLETE
        risk_reasons.append(
            "Risk level not rated: core check(s) did not complete: " + ", ".join(missing_core) + "."
        )

    return RiskAssessment(
        risk_level=risk_level,
        red_flags=flags,
        risk_reasons=risk_reasons,
    )
