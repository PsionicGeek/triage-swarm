from __future__ import annotations

import uuid
from typing import Iterable, Sequence

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels
from rank_bm25 import BM25Okapi

from app.config import Settings, get_settings
from app.llm.embeddings import EmbeddingProvider, tokenize_for_code_and_text
from app.models import KnowledgeDocument, RetrievedChunk, SourceType


class HybridRAGStore:
    """Hybrid RAG engine combining Qdrant dense vector search, BM25 sparse search, RRF, and reranking."""

    COLLECTION_NAME = "triage_knowledge"

    def __init__(
        self,
        settings: Settings | None = None,
        in_memory: bool = False,
        embedder: EmbeddingProvider | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.embedder = embedder or EmbeddingProvider(self.settings)

        if in_memory:
            self.client = QdrantClient(":memory:")
        elif self.settings.qdrant_url:
            self.client = QdrantClient(url=self.settings.qdrant_url)
        else:
            self.client = QdrantClient(path=self.settings.resolved_qdrant_path())

        self._documents: dict[str, KnowledgeDocument] = {}
        self._bm25_doc_ids: list[str] = []
        self._bm25_corpus: list[list[str]] = []
        self._bm25: BM25Okapi | None = None
        self._ensure_collection()

    def _ensure_collection(self) -> None:
        existing = {c.name for c in self.client.get_collections().collections}
        if self.COLLECTION_NAME not in existing:
            self.client.create_collection(
                collection_name=self.COLLECTION_NAME,
                vectors_config=qmodels.VectorParams(
                    size=self.embedder.dim,
                    distance=qmodels.Distance.COSINE,
                ),
            )

    def count(self) -> int:
        return len(self._documents)

    def clear(self) -> None:
        """Reset all indexed documents in Qdrant and BM25."""
        self.client.delete_collection(collection_name=self.COLLECTION_NAME)
        self._documents.clear()
        self._bm25_doc_ids = []
        self._bm25_corpus = []
        self._bm25 = None
        self._ensure_collection()

    def index_documents(self, docs: Sequence[KnowledgeDocument]) -> int:
        if not docs:
            return 0

        texts = [f"{d.title}\n{d.file_path}\n{d.content}" for d in docs]
        vectors = self.embedder.embed_texts(texts)

        points: list[qmodels.PointStruct] = []
        for doc, vec in zip(docs, vectors):
            self._documents[doc.doc_id] = doc
            point_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, doc.doc_id))
            points.append(
                qmodels.PointStruct(
                    id=point_id,
                    vector=vec,
                    payload={
                        "doc_id": doc.doc_id,
                        "source_type": doc.source_type.value,
                        "title": doc.title,
                        "file_path": doc.file_path,
                        "content": doc.content,
                        "metadata": doc.metadata,
                    },
                )
            )

        self.client.upsert(collection_name=self.COLLECTION_NAME, points=points)
        self._rebuild_bm25()
        return len(docs)

    def _rebuild_bm25(self) -> None:
        self._bm25_doc_ids = list(self._documents.keys())
        self._bm25_corpus = [
            tokenize_for_code_and_text(
                f"{self._documents[did].title} {self._documents[did].file_path} {self._documents[did].content}"
            )
            for did in self._bm25_doc_ids
        ]
        self._bm25 = BM25Okapi(self._bm25_corpus) if self._bm25_corpus else None

    def hydrate_from_qdrant_if_needed(self, fallback_docs: Sequence[KnowledgeDocument]) -> int:
        """Restore in-process BM25 map from existing Qdrant points or seed if empty."""
        count_res = self.client.count(collection_name=self.COLLECTION_NAME)
        if count_res.count == 0:
            return self.index_documents(fallback_docs)

        scroll_points, _ = self.client.scroll(
            collection_name=self.COLLECTION_NAME,
            limit=1000,
            with_payload=True,
        )
        for pt in scroll_points:
            payload = pt.payload or {}
            doc_id = payload.get("doc_id")
            if doc_id:
                self._documents[doc_id] = KnowledgeDocument(
                    doc_id=doc_id,
                    source_type=SourceType(payload["source_type"]),
                    title=payload["title"],
                    file_path=payload["file_path"],
                    content=payload["content"],
                    metadata=payload.get("metadata", {}),
                )
        self._rebuild_bm25()
        return len(self._documents)

    def search(
        self,
        query: str,
        top_k: int = 5,
        source_types: Iterable[SourceType] | None = None,
        rrf_k: int = 60,
    ) -> list[RetrievedChunk]:
        if not self._documents or not query.strip():
            return []

        allowed_types = {st.value for st in source_types} if source_types else None
        candidate_limit = max(top_k * 4, 15)

        # 1. Dense Qdrant Vector Search
        q_filter = None
        if allowed_types:
            q_filter = qmodels.Filter(
                must=[
                    qmodels.FieldCondition(
                        key="source_type",
                        match=qmodels.MatchAny(any=list(allowed_types)),
                    )
                ]
            )

        query_vec = self.embedder.embed_query(query)
        dense_hits = self.client.query_points(
            collection_name=self.COLLECTION_NAME,
            query=query_vec,
            query_filter=q_filter,
            limit=candidate_limit,
            with_payload=True,
        ).points

        dense_ranks: dict[str, tuple[int, float]] = {}
        for rank, hit in enumerate(dense_hits, start=1):
            doc_id = (hit.payload or {}).get("doc_id")
            if doc_id:
                dense_ranks[doc_id] = (rank, float(hit.score))

        # 2. Sparse BM25 Search
        sparse_ranks: dict[str, tuple[int, float]] = {}
        query_tokens = tokenize_for_code_and_text(query)
        if self._bm25 and query_tokens:
            raw_scores = self._bm25.get_scores(query_tokens)
            scored_docs = []
            for did, score in zip(self._bm25_doc_ids, raw_scores):
                doc = self._documents[did]
                if allowed_types and doc.source_type.value not in allowed_types:
                    continue
                if score > 0:
                    scored_docs.append((did, float(score)))
            scored_docs.sort(key=lambda x: x[1], reverse=True)
            for rank, (did, score) in enumerate(scored_docs[:candidate_limit], start=1):
                sparse_ranks[did] = (rank, score)

        # 3. Reciprocal Rank Fusion (RRF) + Cross-Signal Reranker
        candidate_ids = set(dense_ranks.keys()) | set(sparse_ranks.keys())
        query_token_set = set(query_tokens)
        results: list[RetrievedChunk] = []

        for did in candidate_ids:
            doc = self._documents.get(did)
            if not doc:
                continue
            rrf_score = 0.0
            dense_score = 0.0
            sparse_score = 0.0

            if did in dense_ranks:
                d_rank, dense_score = dense_ranks[did]
                rrf_score += 1.0 / (rrf_k + d_rank)
            if did in sparse_ranks:
                s_rank, sparse_score = sparse_ranks[did]
                rrf_score += 1.0 / (rrf_k + s_rank)

            # Cross-signal reranking: term coverage + exact identifier / path match bonus
            doc_tokens = set(tokenize_for_code_and_text(f"{doc.title} {doc.file_path} {doc.content}"))
            overlap = len(query_token_set & doc_tokens) / max(len(query_token_set), 1)
            exact_code_bonus = sum(
                0.04
                for tok in query_token_set
                if (tok.isdigit() or "_" in tok) and tok in doc_tokens
            )
            rerank_score = round(rrf_score * 10.0 + overlap * 0.45 + min(exact_code_bonus, 0.25), 5)

            results.append(
                RetrievedChunk(
                    doc_id=doc.doc_id,
                    source_type=doc.source_type,
                    title=doc.title,
                    file_path=doc.file_path,
                    content=doc.content,
                    dense_score=round(dense_score, 4),
                    sparse_score=round(sparse_score, 4),
                    rrf_score=round(rrf_score, 5),
                    rerank_score=rerank_score,
                    metadata=doc.metadata,
                )
            )

        results.sort(key=lambda r: r.rerank_score, reverse=True)
        return results[:top_k]

    def get_document(self, doc_id: str) -> KnowledgeDocument | None:
        return self._documents.get(doc_id)

    def list_documents(self) -> list[KnowledgeDocument]:
        return list(self._documents.values())
