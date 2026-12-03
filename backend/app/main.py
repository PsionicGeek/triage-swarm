from __future__ import annotations

from contextlib import asynccontextmanager
import json
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agents.graph import TriageSwarmOrchestrator
from app.config import Settings, get_settings
from app.data.seed_corpus import SAMPLE_TICKETS
from app.db.repository import TriageRepository
from app.llm.router import TieredLLMRouter
from app.models import (
    ApprovalActionRequest,
    KnowledgeDocument,
    SourceType,
    TicketInput,
    TriageRunRecord,
)
from app.rag.github_ingest import ingest_github_repo
from app.rag.ingest import ensure_seed_corpus, ingest_documents
from app.rag.store import HybridRAGStore


class SearchRequest(BaseModel):
    query: str
    top_k: int = 5
    source_types: list[SourceType] | None = None


class IngestRequest(BaseModel):
    documents: list[KnowledgeDocument]


class RepoIngestRequest(BaseModel):
    repo_url: str = Field(min_length=3, max_length=256)
    branch: str | None = None
    max_files: int = Field(default=40, ge=1, le=150)
    max_commits: int = Field(default=15, ge=0, le=50)
    max_prs: int = Field(default=10, ge=0, le=30)
    clear_existing: bool = False


class AppContainer:
    def __init__(
        self,
        settings: Settings | None = None,
        in_memory: bool = False,
    ) -> None:
        self.settings = settings or get_settings()
        self.rag_store = HybridRAGStore(settings=self.settings, in_memory=in_memory)
        ensure_seed_corpus(self.rag_store)
        self.router = TieredLLMRouter(self.settings)
        self.orchestrator = TriageSwarmOrchestrator(
            rag_store=self.rag_store,
            router=self.router,
            settings=self.settings,
            checkpointer_path=":memory:" if in_memory else None,
        )
        self.repo = TriageRepository(
            db_path=":memory:" if in_memory else None,
            settings=self.settings,
        )

    def close(self) -> None:
        self.orchestrator.close()
        self.repo.close()


def create_app(settings: Settings | None = None, in_memory: bool = False) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.container = AppContainer(settings=settings, in_memory=in_memory)
        try:
            yield
        finally:
            app.state.container.close()

    app = FastAPI(
        title="TriageSwarm L2 API",
        description="Multi-Agent L2 Support-to-Engineering Triage Swarm with Hybrid RAG & HITL Guardrails",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def get_container() -> AppContainer:
        return app.state.container

    @app.get("/health")
    def health() -> dict[str, Any]:
        c = get_container()
        provider, _, _, worker_model = c.router.resolve_provider_and_model("worker")
        _, _, _, critic_model = c.router.resolve_provider_and_model("critic")
        return {
            "status": "ok",
            "provider": provider,
            "worker_model": worker_model,
            "critic_model": critic_model,
            "indexed_documents": c.rag_store.count(),
        }

    @app.get("/api/sample-tickets", response_model=list[TicketInput])
    def sample_tickets() -> list[TicketInput]:
        return SAMPLE_TICKETS

    @app.get("/api/knowledge", response_model=list[KnowledgeDocument])
    def list_knowledge() -> list[KnowledgeDocument]:
        return get_container().rag_store.list_documents()

    @app.post("/api/knowledge/ingest")
    def ingest_knowledge(req: IngestRequest) -> dict[str, int]:
        c = get_container()
        count = ingest_documents(c.rag_store, req.documents)
        return {"ingested": count, "total_indexed": c.rag_store.count()}

    @app.post("/api/knowledge/ingest-repo")
    def ingest_repo(req: RepoIngestRequest) -> dict[str, Any]:
        c = get_container()
        try:
            return ingest_github_repo(
                store=c.rag_store,
                repo_url=req.repo_url,
                branch=req.branch,
                max_files=req.max_files,
                max_commits=req.max_commits,
                max_prs=req.max_prs,
                clear_existing=req.clear_existing,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/knowledge/search")
    def search_knowledge(req: SearchRequest) -> dict[str, Any]:
        c = get_container()
        results = c.rag_store.search(
            query=req.query,
            top_k=req.top_k,
            source_types=req.source_types,
        )
        return {"query": req.query, "results": [r.model_dump() for r in results]}

    @app.post("/api/triage", response_model=TriageRunRecord)
    def run_triage(ticket: TicketInput) -> TriageRunRecord:
        c = get_container()
        state = c.orchestrator.start_triage(ticket)
        provider = c.settings.active_provider()
        record = c.repo.record_from_state(state, provider_used=provider)
        return c.repo.save_run(record)

    @app.post("/api/triage/stream")
    def stream_triage(ticket: TicketInput) -> StreamingResponse:
        c = get_container()
        provider = c.settings.active_provider()

        def event_generator():
            try:
                for item in c.orchestrator.stream_triage(ticket):
                    if item["event"] == "final_state":
                        record = c.repo.record_from_state(item["state"], provider_used=provider)
                        saved = c.repo.save_run(record)
                        payload = {"event": "completed", "record": saved.model_dump(mode="json")}
                    else:
                        payload = item
                    yield f"data: {json.dumps(payload)}\n\n"
            except Exception as exc:
                yield f"data: {json.dumps({'event': 'error', 'detail': str(exc)})}\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @app.get("/api/triage/runs", response_model=list[TriageRunRecord])
    def list_runs(limit: int = 50) -> list[TriageRunRecord]:
        return get_container().repo.list_runs(limit=limit)

    @app.get("/api/triage/runs/{run_id}", response_model=TriageRunRecord)
    def get_run(run_id: str) -> TriageRunRecord:
        rec = get_container().repo.get_run(run_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Triage run not found")
        return rec

    @app.post("/api/triage/runs/{run_id}/resolve", response_model=TriageRunRecord)
    def resolve_run(run_id: str, req: ApprovalActionRequest) -> TriageRunRecord:
        c = get_container()
        existing = c.repo.get_run(run_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Triage run not found")
        try:
            state = c.orchestrator.resolve_hitl(run_id, req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        record = c.repo.record_from_state(state, provider_used=existing.provider_used)
        return c.repo.save_run(record)

    @app.get("/api/metrics")
    def get_metrics() -> dict[str, Any]:
        return get_container().repo.metrics()

    @app.post("/api/evals/run")
    def trigger_evals() -> dict[str, Any]:
        from evals.run_evals import run_evaluation_suite

        c = get_container()
        return run_evaluation_suite(rag_store=c.rag_store, orchestrator=c.orchestrator)

    return app


app = create_app()
