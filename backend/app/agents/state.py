from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class TriageState(TypedDict, total=False):
    run_id: str
    ticket: dict[str, Any]
    parsed_payload: dict[str, Any]
    code_evidence: list[dict[str, Any]]
    runbook_evidence: list[dict[str, Any]]
    triage_packet: dict[str, Any]
    critic_verdict: dict[str, Any]
    traces: Annotated[list[dict[str, Any]], operator.add]
    step_count: Annotated[int, operator.add]
    total_tokens: Annotated[int, operator.add]
    revision_count: int
    circuit_breaker_triggered: bool
    approval_status: str
    human_reviewer: str
    human_notes: str
