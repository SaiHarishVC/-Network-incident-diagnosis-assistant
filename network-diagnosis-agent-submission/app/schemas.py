"""Structured output contract (Pydantic v2).

The JSON the agent returns matches the blueprint contract:
affected path, correlated timeline, fault_domain, confidence, alternatives,
evidence references, next_checks (device, command, purpose), escalation,
plus a narrative. The L3/L4/architect extension adds hypotheses, change
references, split-evidence flag, escalation packet and architect insights.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

Tier = Literal["L1", "L2", "L3", "L4"]


class AffectedHop(BaseModel):
    device: str
    interface: Optional[str] = None
    role: str = Field(description="e.g. branch uplink | WAN provider | data-centre core")
    status: str


class TimelineEvent(BaseModel):
    ts: str = Field(description="ISO timestamp of the event")
    device: str
    event: str
    severity: Literal["info", "warning", "critical"] = "info"
    evidence_ids: list[str] = Field(default_factory=list)


class EvidenceRef(BaseModel):
    id: str                       # e.g. "E-3"
    tool: str
    arguments: dict = Field(default_factory=dict)
    summary: str
    retrieved_at: str


class NextCheck(BaseModel):
    device: str
    command: str
    purpose: str
    tier_min: Tier = "L1"
    expected_result: str = ""
    evidence_ids: list[str] = Field(default_factory=list)

    @field_validator("command")
    @classmethod
    def command_must_be_readonly(cls, v: str) -> str:
        # Enforced again by safety.py before assembly; belt and braces.
        from app.safety import assert_read_only_command
        assert_read_only_command(v)
        return v.strip()


class Hypothesis(BaseModel):
    domain: str
    score: float
    reasoning: str
    supporting_evidence: list[str] = Field(default_factory=list)
    contradicting_evidence: list[str] = Field(default_factory=list)


class ChangeRef(BaseModel):
    change_id: str
    title: str
    window_start: str
    window_end: str
    scope: str
    relevance: str


class EscalationPacket(BaseModel):
    summary: str
    suggested_owner_tier: Tier
    severity: Literal["P1", "P2", "P3", "P4"]
    timeline: list[TimelineEvent] = Field(default_factory=list)
    ruled_out_domains: list[str] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    verification_steps: list[str] = Field(default_factory=list)
    requires_human_approval: bool = True


class ArchitectInsight(BaseModel):
    finding: str
    detail: str
    evidence_ids: list[str] = Field(default_factory=list)
    recommendation: str


class Escalation(BaseModel):
    escalate_to: str
    tier: Tier
    rationale: str
    packet: EscalationPacket


class Diagnosis(BaseModel):
    """Final validated agent output."""
    run_id: str
    incident_summary: str
    playbook_id: str
    affected_path: list[AffectedHop]
    correlated_timeline: list[TimelineEvent]
    fault_domain: str
    confidence: float = Field(ge=0.0, le=1.0)
    alternatives: list[Hypothesis] = Field(default_factory=list)
    split_evidence: bool = False
    evidence_references: list[EvidenceRef]
    next_checks: list[NextCheck]
    escalation: Escalation
    change_references: list[ChangeRef] = Field(default_factory=list)
    architect_insights: list[ArchitectInsight] = Field(default_factory=list)
    narrative: str
    narrative_mode: Literal["llm", "deterministic_fallback"] = "llm"
    disclaimers: list[str] = Field(default_factory=list)

    @field_validator("confidence")
    @classmethod
    def round_confidence(cls, v: float) -> float:
        return round(float(v), 3)
