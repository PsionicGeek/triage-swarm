from __future__ import annotations

from typing import Sequence

from app.data.seed_corpus import SEED_DOCUMENTS
from app.models import KnowledgeDocument, SourceType
from app.rag.store import HybridRAGStore


def chunk_text(text: str, max_chars: int = 1200, overlap: int = 150) -> list[str]:
    """Split long technical documents into overlapping chunks while preserving line boundaries."""
    if len(text) <= max_chars:
        return [text]

    lines = text.splitlines(keepends=True)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in lines:
        if current_len + len(line) > max_chars and current:
            chunk_str = "".join(current).strip()
            if chunk_str:
                chunks.append(chunk_str)
            # Keep tail lines up to overlap size
            tail: list[str] = []
            tail_len = 0
            for prev_line in reversed(current):
                if tail_len + len(prev_line) > overlap:
                    break
                tail.insert(0, prev_line)
                tail_len += len(prev_line)
            current = tail
            current_len = tail_len
        current.append(line)
        current_len += len(line)

    if current:
        chunk_str = "".join(current).strip()
        if chunk_str:
            chunks.append(chunk_str)

    return chunks


def ingest_documents(store: HybridRAGStore, docs: Sequence[KnowledgeDocument]) -> int:
    expanded: list[KnowledgeDocument] = []
    for doc in docs:
        parts = chunk_text(doc.content)
        if len(parts) == 1:
            expanded.append(doc)
        else:
            for idx, part in enumerate(parts):
                expanded.append(
                    KnowledgeDocument(
                        doc_id=f"{doc.doc_id}#chunk-{idx}",
                        source_type=doc.source_type,
                        title=f"{doc.title} (part {idx + 1}/{len(parts)})",
                        file_path=doc.file_path,
                        content=part,
                        metadata={**doc.metadata, "parent_doc_id": doc.doc_id, "chunk_index": idx},
                    )
                )
    return store.index_documents(expanded)


def ensure_seed_corpus(store: HybridRAGStore) -> int:
    return store.hydrate_from_qdrant_if_needed(SEED_DOCUMENTS)
