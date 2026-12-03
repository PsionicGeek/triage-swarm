from __future__ import annotations

from app.config import Settings
from app.models import SourceType
from app.rag.ingest import ensure_seed_corpus
from app.rag.store import HybridRAGStore


def test_hybrid_rag_indexes_and_retrieves_exact_error_code():
    store = HybridRAGStore(settings=Settings(environment="test"), in_memory=True)
    count = ensure_seed_corpus(store)
    assert count >= 15

    results = store.search("429 RATE_LIMIT_BURST_EXCEEDED /v2/events/batch", top_k=5)
    assert len(results) > 0
    doc_ids = [r.doc_id for r in results]
    assert "code-rate-limiter" in doc_ids
    assert any(r.rrf_score > 0 and r.rerank_score > 0 for r in results)


def test_hybrid_rag_source_type_filtering():
    store = HybridRAGStore(settings=Settings(environment="test"), in_memory=True)
    ensure_seed_corpus(store)

    code_only = store.search(
        "WEBHOOK_SIG_MISMATCH 401",
        top_k=5,
        source_types=[SourceType.CODE, SourceType.COMMIT],
    )
    assert code_only
    assert all(r.source_type in (SourceType.CODE, SourceType.COMMIT) for r in code_only)

    runbook_only = store.search(
        "WEBHOOK_SIG_MISMATCH 401",
        top_k=5,
        source_types=[SourceType.RUNBOOK, SourceType.KNOWN_ISSUE],
    )
    assert runbook_only
    assert all(r.source_type in (SourceType.RUNBOOK, SourceType.KNOWN_ISSUE) for r in runbook_only)
