from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any, Iterator

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from app.agents.nodes import TriageNodes
from app.agents.state import TriageState
from app.config import Settings, get_settings
from app.llm.router import TieredLLMRouter
from app.models import ApprovalActionRequest, ApprovalStatus, TicketInput
from app.rag.store import HybridRAGStore


def _route_after_critic(state: TriageState) -> str:
    verdict = state.get("critic_verdict") or {}
    if verdict.get("approved", False):
        return "hitl_approval"
    if state.get("circuit_breaker_triggered", False):
        return "hitl_approval"
    return "triage_synthesizer"


class TriageSwarmOrchestrator:
    """Compiles and runs the LangGraph multi-agent triage workflow with SQLite HITL checkpoints."""

    def __init__(
        self,
        rag_store: HybridRAGStore,
        router: TieredLLMRouter | None = None,
        settings: Settings | None = None,
        checkpointer_path: str | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.rag_store = rag_store
        self.router = router or TieredLLMRouter(self.settings)
        self.nodes = TriageNodes(rag_store=self.rag_store, router=self.router, settings=self.settings)

        db_path = checkpointer_path or (
            ":memory:"
            if self.settings.environment == "test"
            else str(self.settings.data_dir / "langgraph_checkpoints.db")
        )
        if db_path != ":memory:":
            self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self.checkpointer = SqliteSaver(self._conn)
        self.graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(TriageState)
        builder.add_node("intake_parser", self.nodes.intake_parser)
        builder.add_node("code_investigator", self.nodes.code_investigator)
        builder.add_node("runbook_matcher", self.nodes.runbook_matcher)
        builder.add_node("triage_synthesizer", self.nodes.triage_synthesizer)
        builder.add_node("skeptic_critic", self.nodes.skeptic_critic)
        builder.add_node("hitl_approval", self.nodes.hitl_approval)

        # Parallel fan-out after intake_parser
        builder.add_edge(START, "intake_parser")
        builder.add_edge("intake_parser", "code_investigator")
        builder.add_edge("intake_parser", "runbook_matcher")

        # Fan-in to synthesizer -> critic loop -> HITL approval pause
        builder.add_edge(["code_investigator", "runbook_matcher"], "triage_synthesizer")
        builder.add_edge("triage_synthesizer", "skeptic_critic")
        builder.add_conditional_edges(
            "skeptic_critic",
            _route_after_critic,
            {
                "triage_synthesizer": "triage_synthesizer",
                "hitl_approval": "hitl_approval",
            },
        )
        builder.add_edge("hitl_approval", END)

        return builder.compile(
            checkpointer=self.checkpointer,
            interrupt_before=["hitl_approval"],
        )

    def start_triage(self, ticket: TicketInput, run_id: str | None = None) -> dict[str, Any]:
        rid = run_id or f"run_{uuid.uuid4().hex[:10]}"
        if not ticket.ticket_id:
            ticket.ticket_id = f"ZD-{uuid.uuid4().hex[:5].upper()}"

        config = {"configurable": {"thread_id": rid}}
        initial_state: TriageState = {
            "run_id": rid,
            "ticket": ticket.model_dump(mode="json"),
            "traces": [],
            "step_count": 0,
            "total_tokens": 0,
            "revision_count": 0,
            "circuit_breaker_triggered": False,
            "approval_status": ApprovalStatus.PENDING_REVIEW.value,
        }
        # Runs until interrupt_before=["hitl_approval"]
        self.graph.invoke(initial_state, config=config)
        snapshot = self.graph.get_state(config)
        return dict(snapshot.values)

    def stream_triage(self, ticket: TicketInput, run_id: str | None = None) -> Iterator[dict[str, Any]]:
        """Streams LangGraph node updates as structured events until the HITL interrupt."""
        rid = run_id or f"run_{uuid.uuid4().hex[:10]}"
        if not ticket.ticket_id:
            ticket.ticket_id = f"ZD-{uuid.uuid4().hex[:5].upper()}"

        config = {"configurable": {"thread_id": rid}}
        initial_state: TriageState = {
            "run_id": rid,
            "ticket": ticket.model_dump(mode="json"),
            "traces": [],
            "step_count": 0,
            "total_tokens": 0,
            "revision_count": 0,
            "circuit_breaker_triggered": False,
            "approval_status": ApprovalStatus.PENDING_REVIEW.value,
        }
        yield {"event": "started", "run_id": rid, "ticket_id": ticket.ticket_id}

        for chunk in self.graph.stream(initial_state, config=config, stream_mode="updates"):
            for node_name, update in chunk.items():
                if node_name == "__interrupt__":
                    continue
                traces = (update or {}).get("traces") or []
                yield {
                    "event": "node_update",
                    "run_id": rid,
                    "node": node_name,
                    "traces": traces,
                }

        snapshot = self.graph.get_state(config)
        yield {"event": "final_state", "run_id": rid, "state": dict(snapshot.values)}

    def resolve_hitl(self, run_id: str, req: ApprovalActionRequest) -> dict[str, Any]:
        config = {"configurable": {"thread_id": run_id}}
        snapshot = self.graph.get_state(config)
        if not snapshot or not snapshot.values:
            raise KeyError(f"Triage run '{run_id}' not found in LangGraph checkpoints")

        current = dict(snapshot.values)
        packet = dict(current.get("triage_packet") or {})
        if req.edited_reply_draft is not None:
            packet["customer_reply_draft"] = req.edited_reply_draft
        if req.edited_severity is not None:
            packet["severity"] = req.edited_severity.value
        if req.edited_decision is not None:
            packet["decision"] = req.edited_decision.value

        self.graph.update_state(
            config,
            {
                "triage_packet": packet,
                "approval_status": req.action.value,
                "human_reviewer": req.reviewer,
                "human_notes": req.notes,
            },
        )
        # Resume from hitl_approval -> END
        result = self.graph.invoke(None, config=config)
        return dict(result)

    def close(self) -> None:
        self._conn.close()
