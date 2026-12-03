from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class SourceType(str, Enum):
    CODE = "code"
    COMMIT = "commit"
    RUNBOOK = "runbook"
    KNOWN_ISSUE = "known_issue"


class Severity(str, Enum):
    SEV1 = "SEV-1"
    SEV2 = "SEV-2"
    SEV3 = "SEV-3"
    SEV4 = "SEV-4"


class TriageDecision(str, Enum):
    L1_WORKAROUND = "l1_workaround"
    ENG_ESCALATION = "eng_escalation"
    NEEDS_CUSTOMER_INFO = "needs_customer_info"


class ApprovalStatus(str, Enum):
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    EDITED_AND_APPROVED = "edited_and_approved"


class KnowledgeDocument(BaseModel):
    doc_id: str
    source_type: SourceType
    title: str
    file_path: str
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class RetrievedChunk(BaseModel):
    doc_id: str
    source_type: SourceType
    title: str
    file_path: str
    content: str
    dense_score: float = 0.0
    sparse_score: float = 0.0
    rrf_score: float = 0.0
    rerank_score: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)


class TicketInput(BaseModel):
    ticket_id: Optional[str] = None
    subject: str
    body: str
    customer_tier: str = "enterprise"
    tenant_id: str = "acme-corp"
    error_logs: str = ""


class ParsedPayload(BaseModel):
    error_codes: list[str] = Field(default_factory=list)
    endpoints: list[str] = Field(default_factory=list)
    stack_trace_symbols: list[str] = Field(default_factory=list)
    environment_details: dict[str, str] = Field(default_factory=dict)
    missing_critical_info: list[str] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)


class Citation(BaseModel):
    doc_id: str
    source_type: SourceType
    title: str
    file_path: str
    quote: str
    relevance_score: float = 0.0


class CriticVerdict(BaseModel):
    approved: bool
    groundedness_score: float = Field(ge=0.0, le=1.0)
    hallucination_flags: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    revision_instructions: str = ""


class TriagePacket(BaseModel):
    decision: TriageDecision
    severity: Severity
    confidence: float = Field(ge=0.0, le=1.0)
    root_cause_hypothesis: str
    suspected_component: str
    suspected_commit: Optional[str] = None
    linked_known_issue: Optional[str] = None
    reproduction_steps: list[str] = Field(default_factory=list)
    customer_reply_draft: str
    engineering_notes: str
    citations: list[Citation] = Field(default_factory=list)


class AgentStepTrace(BaseModel):
    step_index: int
    agent_name: str
    model_used: str
    tier: str
    summary: str
    tokens_used: int = 0
    latency_ms: int = 0
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class TriageRunRecord(BaseModel):
    run_id: str
    ticket: TicketInput
    status: ApprovalStatus = ApprovalStatus.PENDING_REVIEW
    provider_used: str = "mock"
    parsed_payload: Optional[ParsedPayload] = None
    triage_packet: Optional[TriagePacket] = None
    critic_verdict: Optional[CriticVerdict] = None
    traces: list[AgentStepTrace] = Field(default_factory=list)
    total_tokens: int = 0
    step_count: int = 0
    revision_count: int = 0
    circuit_breaker_triggered: bool = False
    human_reviewer: Optional[str] = None
    human_notes: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ApprovalActionRequest(BaseModel):
    action: ApprovalStatus
    reviewer: str = "oncall-lead"
    notes: str = ""
    edited_reply_draft: Optional[str] = None
    edited_severity: Optional[Severity] = None
    edited_decision: Optional[TriageDecision] = None
