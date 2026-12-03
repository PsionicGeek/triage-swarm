from __future__ import annotations

from app.agents.graph import TriageSwarmOrchestrator
from app.config import Settings
from app.models import ApprovalActionRequest, ApprovalStatus, TicketInput, TriageDecision
from app.rag.ingest import ensure_seed_corpus
from app.rag.store import HybridRAGStore


def test_langgraph_parallel_investigators_and_hitl_resume():
    settings = Settings(environment="test", llm_provider="mock")
    store = HybridRAGStore(settings=settings, in_memory=True)
    ensure_seed_corpus(store)
    orchestrator = TriageSwarmOrchestrator(
        rag_store=store,
        settings=settings,
        checkpointer_path=":memory:",
    )

    try:
        ticket = TicketInput(
            ticket_id="ZD-TEST-1",
            subject="429 RATE_LIMIT_BURST_EXCEEDED on /v2/events/batch",
            body="Enterprise batch calls hitting 429 after last night.",
            customer_tier="enterprise",
            tenant_id="acme-fintech",
            error_logs="POST /v2/events/batch -> 429 RATE_LIMIT_BURST_EXCEEDED",
        )
        paused_state = orchestrator.start_triage(ticket, run_id="run_test_hitl")

        assert paused_state["approval_status"] == ApprovalStatus.PENDING_REVIEW.value
        assert paused_state["triage_packet"]["decision"] == TriageDecision.ENG_ESCALATION.value
        assert paused_state["critic_verdict"]["approved"] is True
        agent_names = {t["agent_name"] for t in paused_state["traces"]}
        assert "CodeAndCommitInvestigator" in agent_names
        assert "RunbookAndKnownIssueMatcher" in agent_names
        assert "SkepticCriticAgent" in agent_names
        assert "HITLGuardrailGate" not in agent_names

        # Resume at HITL gate with human approval + edit
        resumed = orchestrator.resolve_hitl(
            "run_test_hitl",
            ApprovalActionRequest(
                action=ApprovalStatus.EDITED_AND_APPROVED,
                reviewer="ravi-oncall",
                notes="Verified ENG-419 flag toggle needed",
                edited_reply_draft="Updated reply approved by on-call.",
            ),
        )
        assert resumed["approval_status"] == ApprovalStatus.EDITED_AND_APPROVED.value
        assert resumed["triage_packet"]["customer_reply_draft"] == "Updated reply approved by on-call."
        resumed_names = {t["agent_name"] for t in resumed["traces"]}
        assert "HITLGuardrailGate" in resumed_names
    finally:
        orchestrator.close()


def test_ambiguity_guardrail_requests_missing_info():
    settings = Settings(environment="test", llm_provider="mock")
    store = HybridRAGStore(settings=settings, in_memory=True)
    ensure_seed_corpus(store)
    orchestrator = TriageSwarmOrchestrator(
        rag_store=store,
        settings=settings,
        checkpointer_path=":memory:",
    )

    try:
        ticket = TicketInput(
            ticket_id="ZD-TEST-2",
            subject="Random logout issue",
            body="Users get logged out randomly. Please fix.",
            customer_tier="enterprise",
            tenant_id="cobalt-health",
            error_logs="",
        )
        state = orchestrator.start_triage(ticket, run_id="run_test_ambig")
        assert state["triage_packet"]["decision"] == TriageDecision.NEEDS_CUSTOMER_INFO.value
        assert state["critic_verdict"]["approved"] is True
    finally:
        orchestrator.close()
