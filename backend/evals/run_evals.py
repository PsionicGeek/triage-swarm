from __future__ import annotations

import argparse
import time
from typing import Any

from app.agents.graph import TriageSwarmOrchestrator
from app.config import Settings
from app.rag.ingest import ensure_seed_corpus
from app.rag.store import HybridRAGStore
from evals.dataset import GOLDEN_EVAL_DATASET


def run_evaluation_suite(
    rag_store: HybridRAGStore | None = None,
    orchestrator: TriageSwarmOrchestrator | None = None,
    live: bool = False,
    pace_seconds: float = 0.0,
) -> dict[str, Any]:
    """Runs automated RAG Recall@K, MRR, Groundedness, and Triage Routing evaluation."""
    owns_resources = False
    if rag_store is None or orchestrator is None:
        owns_resources = True
        settings = (
            Settings(environment="test")
            if live
            else Settings(environment="test", llm_provider="mock")
        )
        rag_store = HybridRAGStore(settings=settings, in_memory=True)
        ensure_seed_corpus(rag_store)
        orchestrator = TriageSwarmOrchestrator(
            rag_store=rag_store,
            settings=settings,
            checkpointer_path=":memory:",
        )
    active_provider = orchestrator.settings.active_provider()

    try:
        results: list[dict[str, Any]] = []
        recall_scores: list[float] = []
        mrr_scores: list[float] = []
        groundedness_scores: list[float] = []
        routing_correct = 0
        component_correct = 0
        total_latency_ms = 0
        total_tokens = 0
        fallback_errors: list[str] = []

        for idx, case in enumerate(GOLDEN_EVAL_DATASET):
            if pace_seconds > 0 and idx > 0:
                time.sleep(pace_seconds)
            t0 = time.perf_counter()
            query = f"{case.ticket.subject} {case.ticket.body} {case.ticket.error_logs}"
            retrieved = rag_store.search(query=query, top_k=5)
            retrieved_ids = [r.doc_id for r in retrieved]

            if case.expected_doc_ids:
                hits = sum(1 for did in case.expected_doc_ids if did in retrieved_ids)
                recall = hits / len(case.expected_doc_ids)
                rr = 0.0
                for rank, did in enumerate(retrieved_ids, start=1):
                    if did in case.expected_doc_ids:
                        rr = 1.0 / rank
                        break
            else:
                recall = 1.0
                rr = 1.0

            state = orchestrator.start_triage(case.ticket, run_id=f"eval_{case.case_id}")
            elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
            total_latency_ms += elapsed_ms

            packet = state["triage_packet"]
            verdict = state["critic_verdict"]

            decision_match = packet["decision"] == case.expected_decision.value
            component_match = case.expected_component_substr.lower() in packet["suspected_component"].lower()
            if decision_match:
                routing_correct += 1
            if component_match:
                component_correct += 1

            # Verify zero phantom citations
            valid_evidence_ids = {
                c["doc_id"]
                for c in (state.get("code_evidence", []) + state.get("runbook_evidence", []))
            }
            cited_ids = [c["doc_id"] for c in packet.get("citations", [])]
            zero_phantom_citations = all(cid in valid_evidence_ids for cid in cited_ids)

            recall_scores.append(recall)
            mrr_scores.append(rr)
            groundedness_scores.append(float(verdict["groundedness_score"]))
            case_tokens = int(state.get("total_tokens", 0))
            total_tokens += case_tokens
            case_traces = state.get("traces", [])
            case_fallbacks = [t for t in case_traces if "(fallback)" in str(t.get("model_used", ""))]
            for fb in case_fallbacks:
                fallback_errors.append(fb.get("summary", "fallback"))

            results.append(
                {
                    "case_id": case.case_id,
                    "expected_decision": case.expected_decision.value,
                    "actual_decision": packet["decision"],
                    "decision_match": decision_match,
                    "component_match": component_match,
                    "recall_at_5": round(recall, 3),
                    "mrr": round(rr, 3),
                    "groundedness": verdict["groundedness_score"],
                    "zero_phantom_citations": zero_phantom_citations,
                    "fallback_count": len(case_fallbacks),
                    "tokens_used": case_tokens,
                    "latency_ms": elapsed_ms,
                }
            )

        n = len(GOLDEN_EVAL_DATASET)
        return {
            "summary": {
                "provider": active_provider,
                "total_cases": n,
                "routing_accuracy": round(routing_correct / n, 3),
                "component_accuracy": round(component_correct / n, 3),
                "mean_recall_at_5": round(sum(recall_scores) / n, 3),
                "mean_mrr": round(sum(mrr_scores) / n, 3),
                "mean_groundedness": round(sum(groundedness_scores) / n, 3),
                "fallback_calls": len(fallback_errors),
                "sample_fallback_error": fallback_errors[0] if fallback_errors else None,
                "avg_tokens": round(total_tokens / n, 1),
                "avg_latency_ms": round(total_latency_ms / n, 1),
            },
            "cases": results,
        }
    finally:
        if owns_resources:
            orchestrator.close()


if __name__ == "__main__":
    import json

    parser = argparse.ArgumentParser(description="Run TriageSwarm L2 evaluation harness.")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Use configured LLM provider from .env (e.g. Groq) instead of deterministic mock mode.",
    )
    parser.add_argument(
        "--pace-seconds",
        type=float,
        default=0.0,
        help="Optional sleep between eval cases to respect free-tier TPM rate limits (e.g. 12).",
    )
    args = parser.parse_args()
    report = run_evaluation_suite(live=args.live, pace_seconds=args.pace_seconds)
    print(json.dumps(report, indent=2))
