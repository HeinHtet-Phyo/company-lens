"""Core Pydantic v2 data models for CompanyLens."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class RiskLevel(StrEnum):
    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"
    INCOMPLETE = "Incomplete"  # a mandatory core check is missing and nothing is High


class ToolResult(BaseModel):
    """Raw result from one tool call."""

    tool: str
    args: dict[str, Any]
    ok: bool
    data: dict[str, Any] | None = None
    source_url: str
    retrieved_at: datetime
    error: str | None = None


class Evidence(BaseModel):
    """A single piece of source evidence cited in a report."""

    id: str  # e.g. "e1", "e2"
    tool: str
    source_url: str
    retrieved_at: datetime
    excerpt: str  # brief human-readable summary of the relevant data
    model_excerpt: str | None = None  # what a model may see, if less than the excerpt

    @property
    def for_model(self) -> str:
        """The text that may be sent to a language model."""
        return self.model_excerpt if self.model_excerpt is not None else self.excerpt


class Fact(BaseModel):
    """A verified fact about the company."""

    field: str  # e.g. "status", "accounts_overdue"
    value: str
    evidence_ids: list[str]


class RedFlagSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    HIGH = "high"


class RedFlag(BaseModel):
    """A risk signal with its evidence."""

    rule_id: str  # e.g. "R1"
    severity: RedFlagSeverity
    explanation: str
    evidence_ids: list[str]


class CompanyHeader(BaseModel):
    """Key identifying fields for the company."""

    name: str
    number: str
    status: str
    company_type: str
    incorporated: str | None = None
    sic_codes: list[str] = Field(default_factory=list)
    sic_descriptions: list[str] = Field(default_factory=list)
    registered_office_locality: str | None = None


class RunStats(BaseModel):
    """Operational metadata for a report run."""

    steps: int
    tool_calls: int
    llm_rounds: int
    input_tokens: int
    output_tokens: int
    cost_gbp: float
    latency_ms: int
    model: str
    config_name: str
    stop_reason: str  # "complete" | "step_limit" | "time_limit" | "cost_limit" | "loop_detected"
    claim_check_path: str | None = None  # "passed" | "repaired" | "dropped"; None = not run
    claim_check_failed_sentences: int = 0


class RuleCheck(BaseModel):
    """One rule in the "why this risk level" checklist."""

    rule_id: str
    title: str
    meaning: str
    status: str  # "triggered" | "passed" | "not_checked"
    severity: str | None = None  # set when triggered
    next_step: str | None = None  # set when triggered
    link: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class DetailItem(BaseModel):
    """One line of company detail, tied to its evidence."""

    label: str
    value: str
    note: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class Article(BaseModel):
    """A news item, shown exactly as the source published its headline."""

    title: str
    url: str
    date: str = ""
    domain: str = ""


class NewsSection(BaseModel):
    """What the news search found."""

    status: str  # "found" | "none" | "unavailable" | "not_searched"
    source: str | None = None
    articles: list[Article] = Field(default_factory=list)
    checked: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)  # "source: error"
    evidence_ids: list[str] = Field(default_factory=list)


class Glance(BaseModel):
    """The "At a glance" card."""

    verdict: str  # one plain sentence built from the triggered rules
    facts: list[str] = Field(default_factory=list)  # keys of the three most important FactRows


class FactRow(BaseModel):
    """One human-labelled fact."""

    key: str  # stable id, e.g. "accounts"
    label: str
    value: str
    status: str = "info"  # "ok" | "warn" | "bad" | "info" | "unknown"
    detail: str | None = None  # small grey text, e.g. a SIC code or a due date
    term: str | None = None  # glossary key for a tooltip
    evidence_ids: list[str] = Field(default_factory=list)


class PlainFlag(BaseModel):
    """A red flag in plain English."""

    rule_id: str
    title: str
    status: str  # "bad" (high) | "warn" (warning) | "info"
    what: str  # what was found
    why: str  # why it matters
    next_step: str
    link: str
    term: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class ReportDetails(BaseModel):
    """Deterministic company details; nothing here is written by a model."""

    companies_house_url: str
    glance: Glance | None = None
    facts: list[FactRow] = Field(default_factory=list)
    flags: list[PlainFlag] = Field(default_factory=list)
    glossary: dict[str, str] = Field(default_factory=dict)  # term key -> plain definition
    limitations: list[str] = Field(default_factory=list)  # plain words, no error codes
    checklist: list[RuleCheck] = Field(default_factory=list)
    activities: list[DetailItem] = Field(default_factory=list)
    key_dates: list[DetailItem] = Field(default_factory=list)
    accounts: list[DetailItem] = Field(default_factory=list)
    previous_names: list[DetailItem] = Field(default_factory=list)
    charge_holders: list[DetailItem] = Field(default_factory=list)
    owners: list[DetailItem] = Field(default_factory=list)
    filings: list[DetailItem] = Field(default_factory=list)
    news: NewsSection = Field(default_factory=lambda: NewsSection(status="not_searched"))


class Report(BaseModel):
    """Full due-diligence report for one company."""

    company: CompanyHeader
    facts: list[Fact]
    red_flags: list[RedFlag]
    risk_level: RiskLevel
    risk_reasons: list[str]
    summary: str
    evidence: list[Evidence]
    stats: RunStats
    limitations: list[str] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=datetime.utcnow)
    details: ReportDetails | None = None


class ClarificationOption(BaseModel):
    """One candidate when the company name is ambiguous."""

    company_number: str
    company_name: str
    status: str
    incorporated: str | None = None
    address_locality: str | None = None


class AgentResponse(BaseModel):
    """Top-level API response — either a report or a clarification request."""

    type: (
        str  # "report" | "clarification" | "not_found" | "refused" | "error" | "approval_required"
    )
    report: Report | None = None
    clarification_options: list[ClarificationOption] | None = None
    message: str | None = None
    pending_actions: list[dict[str, Any]] | None = None
