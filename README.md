# TriageSwarm L2

Multi-agent L2 technical support triage service built with **LangGraph**, **FastAPI**, **Qdrant**, **BM25**, and **Next.js**. It correlates incoming support tickets against source code, recent commits, runbooks, and known issues, verifies every claim with an adversarial critic, and pauses at a durable Human-in-the-Loop (HITL) approval gate before external dispatch.

---

## Architecture

```mermaid
flowchart TD
    T["Incoming L2 Support Ticket"] --> IP["IntakeParserAgent (Worker Tier)"]
    IP -->|"Parallel Fan-Out"| CI["CodeAndCommitInvestigator (Code + Git Commits)"]
    IP -->|"Parallel Fan-Out"| RM["RunbookAndKnownIssueMatcher (Runbooks + Linear Issues)"]
    CI -->|"Fan-In"| TS["TriagePacketSynthesizer (Reasoning Tier)"]
    RM -->|"Fan-In"| TS
    TS --> SC["SkepticCriticAgent (Groundedness & Citation Audit)"]
    SC -->|"Rejected & Within Budget"| TS
    SC -->|"Approved or Circuit Breaker"| HITL["HITL Approval Gate (SQLite Checkpoint Interrupt)"]
    HITL -->|"Approve / Edit / Reject"| END(["L1 Workaround or Engineering Escalation"])
```

### Core Components

- **LangGraph Orchestration (`backend/app/agents/`)**:
  - `intake_parser`: Extracts error codes, API endpoints, stack symbols, and flags missing diagnostic telemetry.
  - `code_investigator` & `runbook_matcher`: Run in parallel over namespace-filtered retrieval slices (`code`/`commit` vs. `runbook`/`known_issue`).
  - `triage_synthesizer` & `skeptic_critic`: Maker-checker loop enforcing programmatic citation validation (`doc_id` must exist in retrieved evidence) and routing ambiguous tickets to `needs_customer_info`.
  - `hitl_approval`: Pauses execution via LangGraph `SqliteSaver` (`interrupt_before=["hitl_approval"]`) for human review and state resumption.
- **Hybrid RAG (`backend/app/rag/`)**:
  - Combines Qdrant cosine similarity, code-aware BM25 lexical matching (camelCase/snake_case/error-code tokenization), Reciprocal Rank Fusion (`k=60`), and exact-identifier reranking.
- **Tiered Model Router (`backend/app/llm/router.py`)**:
  - Splits lightweight extraction (`worker` tier) from synthesis/auditing (`critic` tier), supporting **Groq** (`openai/gpt-oss-20b` / `openai/gpt-oss-120b`), **Gemini**, **OpenAI**, **Ollama**, and deterministic offline mode.
  - Enforces per-run `MAX_AGENT_STEPS`, `MAX_TOKEN_BUDGET`, and `MAX_CRITIC_REVISIONS` circuit breakers.
- **Streaming API & Control Plane (`backend/app/main.py`, `frontend/`)**:
  - `POST /api/triage/stream` streams per-node updates via Server-Sent Events (SSE) to the Next.js dashboard, alongside `POST /api/knowledge/ingest-repo` (live GitHub repository, commit, and PR ingestion), a Hybrid RAG fusion score inspector, and 1-click HITL resolution.

---

## Quickstart

### 1. Environment Configuration
Copy `.env.example` to `.env` and configure your provider (leave keys blank to run in deterministic offline mode):

```bash
cp .env.example .env
# Optional: set GROQ_API_KEY=gsk_... (or GEMINI_API_KEY / OPENAI_API_KEY)
```

> Local Qdrant runs in embedded disk mode (`QDRANT_PATH`) by default, so no external Qdrant server is required unless `QDRANT_URL` is set.

### 2. Backend

```bash
cd backend
uv venv && uv pip install -e ".[dev]"
.venv/bin/uvicorn app.main:app --reload --port 8000
```

### 3. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. Or run the full stack with Docker Compose:

```bash
docker compose up --build
```

---

## Testing & Evaluation

Run unit/integration tests and the golden evaluation benchmark:

```bash
cd backend
.venv/bin/pytest -v
.venv/bin/python -m evals.run_evals
# Or run live against your configured Groq/OpenAI/Gemini key:
.venv/bin/python -m evals.run_evals --live --pace-seconds 15
```

| Metric | Deterministic CI | Live Groq (`gpt-oss-20b` + `120b`) |
| :--- | :---: | :---: |
| Triage Routing Accuracy | `100%` | `100%` |
| Component Attribution Accuracy | `100%` | `100%` |
| Hybrid RAG Mean Recall@5 | `100%` | `100%` |
| Hybrid RAG Mean MRR | `0.833` | `0.833` |
| Mean Critic Groundedness | `0.95` | `0.908` |
| Zero Phantom Citations | `6 / 6` | `6 / 6` |
| Avg Tokens / Latency | — | `3,384` tok / `3.74 s` |
