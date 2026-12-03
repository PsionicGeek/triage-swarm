"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  Activity,
  Bot,
  CheckCircle2,
  Cpu,
  Database,
  FileCode2,
  FlaskConical,
  Search,
  Send,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { triageApi } from "@/lib/api";
import type {
  AgentStepTrace,
  EvalReport,
  HealthInfo,
  MetricsInfo,
  RepoIngestResult,
  RetrievedChunk,
  SourceType,
  TicketInput,
  TriageRunRecord,
} from "@/lib/types";

type TabKey = "triage" | "rag" | "evals";

const TAB_ITEMS: Array<{ key: TabKey; label: string }> = [
  { key: "triage", label: "Triage Swarm & HITL Queue" },
  { key: "rag", label: "Hybrid RAG Inspector" },
  { key: "evals", label: "Automated Eval Suite" },
];

export default function HomePage() {
  const [activeTab, setActiveTab] = useState<TabKey>("triage");
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [metrics, setMetrics] = useState<MetricsInfo | null>(null);
  const [samples, setSamples] = useState<TicketInput[]>([]);
  const [runs, setRuns] = useState<TriageRunRecord[]>([]);
  const [selectedRun, setSelectedRun] = useState<TriageRunRecord | null>(null);

  const [ticketForm, setTicketForm] = useState<TicketInput>({
    ticket_id: "",
    subject: "",
    body: "",
    customer_tier: "enterprise",
    tenant_id: "acme-fintech",
    error_logs: "",
  });

  const [editedReply, setEditedReply] = useState("");
  const [reviewer, setReviewer] = useState("oncall-eng-lead");
  const [reviewNotes, setReviewNotes] = useState("");

  const [loadingTriage, setLoadingTriage] = useState(false);
  const [liveNodes, setLiveNodes] = useState<Array<{ node: string; traces: AgentStepTrace[] }>>([]);
  const [loadingResolve, setLoadingResolve] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  // RAG Inspector state
  const [ragQuery, setRagQuery] = useState("429 RATE_LIMIT_BURST_EXCEEDED /v2/events/batch");
  const [ragFilter, setRagFilter] = useState<SourceType | "all">("all");
  const [ragResults, setRagResults] = useState<RetrievedChunk[]>([]);
  const [loadingRag, setLoadingRag] = useState(false);

  // Custom ingestion state
  const [ingestDocId, setIngestDocId] = useState("runbook-custom-1");
  const [ingestType, setIngestType] = useState<SourceType>("runbook");
  const [ingestTitle, setIngestTitle] = useState("Runbook: Redis Connection Pool Exhaustion");
  const [ingestPath, setIngestPath] = useState("runbooks/redis-pool.md");
  const [ingestContent, setIngestContent] = useState(
    "Symptom: 503 REDIS_POOL_TIMEOUT under burst load. L1 Workaround: verify max_connections >= 200."
  );

  // GitHub Repo ingestion state
  const [repoUrl, setRepoUrl] = useState("tiangolo/fastapi");
  const [repoMaxFiles, setRepoMaxFiles] = useState(25);
  const [repoMaxCommits, setRepoMaxCommits] = useState(10);
  const [repoClearExisting, setRepoClearExisting] = useState(false);
  const [loadingRepoIngest, setLoadingRepoIngest] = useState(false);
  const [repoIngestResult, setRepoIngestResult] = useState<RepoIngestResult | null>(null);

  // Evals state
  const [evalReport, setEvalReport] = useState<EvalReport | null>(null);
  const [loadingEvals, setLoadingEvals] = useState(false);

  async function refreshDashboard() {
    try {
      const [h, m, s, r] = await Promise.all([
        triageApi.health(),
        triageApi.metrics(),
        triageApi.sampleTickets(),
        triageApi.listRuns(),
      ]);
      setHealth(h);
      setMetrics(m);
      setSamples(s);
      setRuns(r);
      if (s.length > 0 && !ticketForm.subject) {
        setTicketForm(s[0]);
      }
      if (r.length > 0 && !selectedRun) {
        setSelectedRun(r[0]);
        setEditedReply(r[0].triage_packet?.customer_reply_draft || "");
      }
      setErrorBanner(null);
    } catch (err) {
      setErrorBanner(
        err instanceof Error
          ? `Backend unreachable (${err.message}). Start FastAPI on port 8000.`
          : "Failed to connect to backend."
      );
    }
  }

  useEffect(() => {
    void refreshDashboard();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function selectRun(run: TriageRunRecord) {
    setSelectedRun(run);
    setEditedReply(run.triage_packet?.customer_reply_draft || "");
    setReviewNotes(run.human_notes || "");
  }

  async function handleRunTriage(e: React.FormEvent) {
    e.preventDefault();
    setLoadingTriage(true);
    setLiveNodes([]);
    setErrorBanner(null);
    try {
      const created = await triageApi.streamTriage(ticketForm, (node, traces) => {
        setLiveNodes((prev) => [...prev, { node, traces }]);
      });
      const [updatedRuns, updatedMetrics] = await Promise.all([
        triageApi.listRuns(),
        triageApi.metrics(),
      ]);
      setRuns(updatedRuns);
      setMetrics(updatedMetrics);
      selectRun(created);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to run triage");
    } finally {
      setLoadingTriage(false);
    }
  }

  async function handleResolve(action: "approved" | "edited_and_approved" | "rejected") {
    if (!selectedRun) return;
    setLoadingResolve(true);
    setErrorBanner(null);
    try {
      const updated = await triageApi.resolveRun(selectedRun.run_id, {
        action,
        reviewer,
        notes: reviewNotes,
        edited_reply_draft: action === "edited_and_approved" ? editedReply : undefined,
      });
      const [updatedRuns, updatedMetrics] = await Promise.all([
        triageApi.listRuns(),
        triageApi.metrics(),
      ]);
      setRuns(updatedRuns);
      setMetrics(updatedMetrics);
      selectRun(updated);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to resolve HITL gate");
    } finally {
      setLoadingResolve(false);
    }
  }

  async function handleSearchRag(e?: React.FormEvent) {
    if (e) e.preventDefault();
    setLoadingRag(true);
    try {
      const res = await triageApi.searchKnowledge(
        ragQuery,
        6,
        ragFilter === "all" ? undefined : [ragFilter]
      );
      setRagResults(res.results);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "RAG search failed");
    } finally {
      setLoadingRag(false);
    }
  }

  async function handleIngest(e: React.FormEvent) {
    e.preventDefault();
    try {
      await triageApi.ingestDocument({
        doc_id: ingestDocId,
        source_type: ingestType,
        title: ingestTitle,
        file_path: ingestPath,
        content: ingestContent,
      });
      const h = await triageApi.health();
      setHealth(h);
      await handleSearchRag();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Ingestion failed");
    }
  }

  async function handleIngestRepo(e: React.FormEvent) {
    e.preventDefault();
    setLoadingRepoIngest(true);
    setErrorBanner(null);
    try {
      const res = await triageApi.ingestRepo({
        repo_url: repoUrl,
        max_files: repoMaxFiles,
        max_commits: repoMaxCommits,
        clear_existing: repoClearExisting,
      });
      setRepoIngestResult(res);
      const h = await triageApi.health();
      setHealth(h);
      await handleSearchRag();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "GitHub repo ingestion failed");
    } finally {
      setLoadingRepoIngest(false);
    }
  }

  async function handleRunEvals() {
    setLoadingEvals(true);
    try {
      const report = await triageApi.runEvals();
      setEvalReport(report);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to run evals");
    } finally {
      setLoadingEvals(false);
    }
  }

  function handleTabKeyDown(e: React.KeyboardEvent, idx: number) {
    if (e.key === "ArrowRight") {
      const next = (idx + 1) % TAB_ITEMS.length;
      setActiveTab(TAB_ITEMS[next].key);
      tabRefs.current[next]?.focus();
    } else if (e.key === "ArrowLeft") {
      const prev = (idx - 1 + TAB_ITEMS.length) % TAB_ITEMS.length;
      setActiveTab(TAB_ITEMS[prev].key);
      tabRefs.current[prev]?.focus();
    }
  }

  const packet = selectedRun?.triage_packet;
  const verdict = selectedRun?.critic_verdict;

  return (
    <main className="app-shell">
      <header className="header-bar">
        <div>
          <h1 className="brand-title">
            <Bot size={24} />
            TriageSwarm L2
          </h1>
          <p className="brand-subtitle">
            Multi-Agent Support-to-Engineering Triage • Hybrid RAG (Qdrant + BM25 + RRF) • Adversarial Critic • HITL
          </p>
        </div>

        <div className="status-pills">
          <span className="pill">
            <Cpu size={14} />
            Provider: <strong>{health?.provider ?? "..."}</strong>
          </span>
          <span className="pill">
            Worker: <strong>{health?.worker_model ?? "..."}</strong>
          </span>
          <span className="pill">
            Critic: <strong>{health?.critic_model ?? "..."}</strong>
          </span>
          <span className="pill">
            <Database size={14} />
            Indexed Docs: <strong>{health?.indexed_documents ?? 0}</strong>
          </span>
        </div>
      </header>

      {errorBanner && (
        <div
          role="alert"
          className="card"
          style={{ marginTop: "1rem", borderColor: "var(--danger)", color: "var(--danger)" }}
        >
          <strong>Connection / Runtime Notice:</strong> {errorBanner}
        </div>
      )}

      {/* KPI Row */}
      <section className="kpi-grid" style={{ marginTop: "1rem" }} aria-label="Swarm metrics">
        <div className="kpi-card">
          <div className="kpi-label">Total Triaged</div>
          <div className="kpi-value">{metrics?.total_runs ?? 0}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Pending HITL</div>
          <div className="kpi-value">{metrics?.pending_review ?? 0}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Avg Groundedness</div>
          <div className="kpi-value">
            {metrics ? `${Math.round(metrics.avg_groundedness * 100)}%` : "0%"}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">L1 Deflection Rate</div>
          <div className="kpi-value">
            {metrics ? `${Math.round(metrics.l1_deflection_rate * 100)}%` : "0%"}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Avg Tokens / Run</div>
          <div className="kpi-value">{metrics?.avg_tokens ?? 0}</div>
        </div>
      </section>

      {/* Accessible Tablist */}
      <div className="tablist" role="tablist" aria-label="Workspace Views">
        {TAB_ITEMS.map((tab, idx) => {
          const selected = activeTab === tab.key;
          return (
            <button
              key={tab.key}
              ref={(el) => {
                tabRefs.current[idx] = el;
              }}
              type="button"
              role="tab"
              id={`tab-${tab.key}`}
              aria-selected={selected}
              tabIndex={selected ? 0 : -1}
              className="tab-btn"
              onClick={() => {
                setActiveTab(tab.key);
                if (tab.key === "rag" && ragResults.length === 0) {
                  void handleSearchRag();
                }
              }}
              onKeyDown={(e) => handleTabKeyDown(e, idx)}
            >
              {tab.key === "triage" && <Activity size={16} />}
              {tab.key === "rag" && <Search size={16} />}
              {tab.key === "evals" && <FlaskConical size={16} />}
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* PANEL 1: TRIAGE & HITL */}
      <section
        role="tabpanel"
        aria-labelledby="tab-triage"
        hidden={activeTab !== "triage"}
        className="panel-inner"
      >
        <div className="split-grid">
          {/* Left Column: Ticket Intake & Queue */}
          <div>
            <div className="card">
              <h2 className="card-title">
                <span>Submit Support Ticket</span>
                <span className="badge">LangGraph + Groq</span>
              </h2>

              {samples.length > 0 && (
                <div className="field-group">
                  <span className="field-label">Load Realistic Preset</span>
                  <div className="btn-row">
                    {samples.map((s) => (
                      <button
                        key={s.ticket_id}
                        type="button"
                        className="sample-chip"
                        onClick={() => setTicketForm(s)}
                      >
                        {s.ticket_id}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <form onSubmit={handleRunTriage}>
                <div className="field-group">
                  <label className="field-label" htmlFor="ticket-subject">
                    Subject
                  </label>
                  <input
                    id="ticket-subject"
                    className="input"
                    required
                    value={ticketForm.subject}
                    onChange={(e) => setTicketForm({ ...ticketForm, subject: e.target.value })}
                  />
                </div>

                <div className="btn-row" style={{ marginBottom: "0.75rem" }}>
                  <div className="field-group" style={{ flex: 1, marginBottom: 0 }}>
                    <label className="field-label" htmlFor="ticket-tenant">
                      Tenant ID
                    </label>
                    <input
                      id="ticket-tenant"
                      className="input"
                      value={ticketForm.tenant_id}
                      onChange={(e) => setTicketForm({ ...ticketForm, tenant_id: e.target.value })}
                    />
                  </div>
                  <div className="field-group" style={{ flex: 1, marginBottom: 0 }}>
                    <label className="field-label" htmlFor="ticket-tier">
                      Customer Tier
                    </label>
                    <select
                      id="ticket-tier"
                      className="select"
                      value={ticketForm.customer_tier}
                      onChange={(e) =>
                        setTicketForm({ ...ticketForm, customer_tier: e.target.value })
                      }
                    >
                      <option value="enterprise">Enterprise SLA</option>
                      <option value="pro">Pro</option>
                      <option value="growth">Growth</option>
                    </select>
                  </div>
                </div>

                <div className="field-group">
                  <label className="field-label" htmlFor="ticket-body">
                    Customer Description
                  </label>
                  <textarea
                    id="ticket-body"
                    className="textarea"
                    required
                    value={ticketForm.body}
                    onChange={(e) => setTicketForm({ ...ticketForm, body: e.target.value })}
                  />
                </div>

                <div className="field-group">
                  <label className="field-label" htmlFor="ticket-logs">
                    Error Logs / Payloads (optional)
                  </label>
                  <textarea
                    id="ticket-logs"
                    className="textarea mono"
                    style={{ minHeight: "62px" }}
                    value={ticketForm.error_logs}
                    onChange={(e) => setTicketForm({ ...ticketForm, error_logs: e.target.value })}
                  />
                </div>

                <button type="submit" className="btn btn-primary" disabled={loadingTriage}>
                  <Send size={15} />
                  {loadingTriage ? "Streaming Swarm..." : "Run Multi-Agent Triage"}
                </button>
              </form>

              {liveNodes.length > 0 && (
                <div style={{ marginTop: "0.85rem" }} aria-live="polite">
                  <div className="field-label" style={{ marginBottom: "0.35rem" }}>
                    Live SSE Node Stream
                  </div>
                  <div className="trace-list">
                    {liveNodes.map((item, i) => (
                      <div key={i} className="trace-item">
                        <div className="trace-meta">
                          <span className="mono">{item.node}</span>
                          <span className="badge badge-ok">completed</span>
                        </div>
                        {item.traces[0] && (
                          <div style={{ color: "var(--text-secondary)", marginTop: "0.2rem" }}>
                            {item.traces[0].summary}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div className="card">
              <h2 className="card-title">
                <span>Recent Triage Queue</span>
                <span className="badge">{runs.length} runs</span>
              </h2>
              {runs.length === 0 ? (
                <p style={{ color: "var(--text-secondary)", fontSize: "0.86rem", margin: 0 }}>
                  No runs yet. Pick a preset ticket and launch the swarm.
                </p>
              ) : (
                <div className="trace-list">
                  {runs.map((run) => (
                    <button
                      key={run.run_id}
                      type="button"
                      className="trace-item"
                      style={{
                        textAlign: "left",
                        cursor: "pointer",
                        borderColor:
                          selectedRun?.run_id === run.run_id
                            ? "var(--accent)"
                            : "var(--border-color)",
                      }}
                      onClick={() => selectRun(run)}
                    >
                      <div className="trace-meta">
                        <span>
                          {run.ticket.ticket_id} • {run.triage_packet?.severity || "N/A"}
                        </span>
                        <span
                          className={`badge ${
                            run.status === "pending_review"
                              ? "badge-warn"
                              : run.status === "rejected"
                              ? "badge-danger"
                              : "badge-ok"
                          }`}
                        >
                          {run.status}
                        </span>
                      </div>
                      <div style={{ marginTop: "0.25rem", color: "var(--text-secondary)" }}>
                        {run.ticket.subject}
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Right Column: Triage Packet + Trace + HITL Approval */}
          <div>
            {!selectedRun || !packet ? (
              <div className="card">
                <h2 className="card-title">Triage Packet Inspector</h2>
                <p style={{ color: "var(--text-secondary)", margin: 0 }}>
                  Submit a ticket or select a run from the queue to inspect the parallel agent
                  investigation, Skeptic Critic verdict, source citations, and HITL approval gate.
                </p>
              </div>
            ) : (
              <>
                <div className="card">
                  <div className="card-title">
                    <span>
                      {selectedRun.ticket.ticket_id} — Triage Packet
                    </span>
                    <div className="btn-row">
                      <span className="badge">{packet.decision}</span>
                      <span className="badge">{packet.severity}</span>
                      <span
                        className={`badge ${
                          verdict?.approved ? "badge-ok" : "badge-warn"
                        }`}
                      >
                        Grounded: {Math.round((verdict?.groundedness_score || 0) * 100)}%
                      </span>
                    </div>
                  </div>

                  <p style={{ marginTop: 0 }}>
                    <strong>Root Cause Hypothesis:</strong> {packet.root_cause_hypothesis}
                  </p>

                  <div className="btn-row" style={{ marginBottom: "0.85rem" }}>
                    <span className="pill">
                      <FileCode2 size={14} />
                      Component: <strong className="mono">{packet.suspected_component}</strong>
                    </span>
                    {packet.suspected_commit && (
                      <span className="pill">
                        Commit: <strong className="mono">{packet.suspected_commit}</strong>
                      </span>
                    )}
                    {packet.linked_known_issue && (
                      <span className="pill">
                        Issue: <strong>{packet.linked_known_issue}</strong>
                      </span>
                    )}
                    <span className="pill">
                      Confidence: <strong>{Math.round(packet.confidence * 100)}%</strong>
                    </span>
                  </div>

                  <div style={{ marginBottom: "0.9rem" }}>
                    <div className="field-label" style={{ marginBottom: "0.35rem" }}>
                      Reproduction & Verification Steps
                    </div>
                    <ul style={{ margin: 0, paddingLeft: "1.25rem", fontSize: "0.86rem" }}>
                      {packet.reproduction_steps.map((step, i) => (
                        <li key={i}>{step}</li>
                      ))}
                    </ul>
                  </div>

                  <div style={{ marginBottom: "0.9rem" }}>
                    <div className="field-label" style={{ marginBottom: "0.35rem" }}>
                      Skeptic Critic Audit
                    </div>
                    <div className="trace-item">
                      <div className="trace-meta">
                        <span>
                          {verdict?.approved ? (
                            <span style={{ color: "var(--success)" }}>
                              <ShieldCheck size={14} style={{ verticalAlign: "text-bottom" }} />{" "}
                              Critic Approved
                            </span>
                          ) : (
                            <span style={{ color: "var(--warning)" }}>
                              <ShieldAlert size={14} style={{ verticalAlign: "text-bottom" }} />{" "}
                              Flagged / Circuit Breaker
                            </span>
                          )}
                        </span>
                        <span className="mono">
                          Revisions: {selectedRun.revision_count} | Tokens: {selectedRun.total_tokens}
                        </span>
                      </div>
                      {verdict?.hallucination_flags?.length ? (
                        <ul style={{ margin: "0.4rem 0 0", color: "var(--danger)" }}>
                          {verdict.hallucination_flags.map((f, idx) => (
                            <li key={idx}>{f}</li>
                          ))}
                        </ul>
                      ) : (
                        <div style={{ color: "var(--text-secondary)", marginTop: "0.25rem" }}>
                          Zero phantom citations. All claims grounded in retrieved repository and runbook chunks.
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Citations */}
                  <div>
                    <div className="field-label" style={{ marginBottom: "0.35rem" }}>
                      Verified Evidence Citations ({packet.citations.length})
                    </div>
                    <div className="trace-list">
                      {packet.citations.map((c) => (
                        <div key={c.doc_id} className="trace-item">
                          <div className="trace-meta">
                            <span>
                              [{c.source_type}] {c.title}
                            </span>
                            <span className="mono">
                              {c.file_path} • score {c.relevance_score}
                            </span>
                          </div>
                          <pre className="code-block">{c.quote}</pre>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>

                {/* HITL Guardrail Card */}
                <div className="card">
                  <h2 className="card-title">
                    <span>1-Click HITL Approval Gate</span>
                    <span
                      className={`badge ${
                        selectedRun.status === "pending_review"
                          ? "badge-warn"
                          : selectedRun.status === "rejected"
                          ? "badge-danger"
                          : "badge-ok"
                      }`}
                    >
                      {selectedRun.status}
                    </span>
                  </h2>

                  <div className="field-group">
                    <label className="field-label" htmlFor="reply-draft">
                      Proposed External Customer Reply (Editable)
                    </label>
                    <textarea
                      id="reply-draft"
                      className="textarea"
                      style={{ minHeight: "110px" }}
                      value={editedReply}
                      onChange={(e) => setEditedReply(e.target.value)}
                    />
                  </div>

                  <div className="btn-row" style={{ marginBottom: "0.75rem" }}>
                    <div className="field-group" style={{ flex: 1, marginBottom: 0 }}>
                      <label className="field-label" htmlFor="reviewer-name">
                        Reviewer
                      </label>
                      <input
                        id="reviewer-name"
                        className="input"
                        value={reviewer}
                        onChange={(e) => setReviewer(e.target.value)}
                      />
                    </div>
                    <div className="field-group" style={{ flex: 2, marginBottom: 0 }}>
                      <label className="field-label" htmlFor="review-notes">
                        Audit Notes
                      </label>
                      <input
                        id="review-notes"
                        className="input"
                        placeholder="Optional engineer note..."
                        value={reviewNotes}
                        onChange={(e) => setReviewNotes(e.target.value)}
                      />
                    </div>
                  </div>

                  <div className="btn-row">
                    <button
                      type="button"
                      className="btn btn-success"
                      disabled={loadingResolve || selectedRun.status !== "pending_review"}
                      onClick={() => handleResolve("approved")}
                    >
                      <CheckCircle2 size={15} />
                      Approve & Dispatch
                    </button>
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={loadingResolve || selectedRun.status !== "pending_review"}
                      onClick={() => handleResolve("edited_and_approved")}
                    >
                      Save Edit & Approve
                    </button>
                    <button
                      type="button"
                      className="btn btn-danger"
                      disabled={loadingResolve || selectedRun.status !== "pending_review"}
                      onClick={() => handleResolve("rejected")}
                    >
                      <XCircle size={15} />
                      Reject Escalation
                    </button>
                  </div>
                </div>

                {/* Multi-Agent Execution Trace */}
                <div className="card">
                  <h2 className="card-title">
                    <span>Multi-Agent Execution Trace</span>
                    <span className="mono">{selectedRun.step_count} steps</span>
                  </h2>
                  <div className="trace-list">
                    {selectedRun.traces.map((t, idx) => (
                      <div key={idx} className="trace-item">
                        <div className="trace-meta">
                          <span>
                            {t.agent_name} <span className="badge">{t.tier}</span>
                          </span>
                          <span className="mono">
                            {t.model_used} • {t.latency_ms}ms • {t.tokens_used} tok
                          </span>
                        </div>
                        <div style={{ marginTop: "0.25rem", color: "var(--text-secondary)" }}>
                          {t.summary}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      </section>

      {/* PANEL 2: HYBRID RAG INSPECTOR */}
      <section
        role="tabpanel"
        aria-labelledby="tab-rag"
        hidden={activeTab !== "rag"}
        className="panel-inner"
      >
        <div className="card">
          <h2 className="card-title">
            <span>Hybrid RAG Search Inspector (Qdrant Dense + BM25 + RRF + Reranker)</span>
          </h2>
          <form onSubmit={handleSearchRag} className="btn-row" style={{ marginBottom: "1rem" }}>
            <input
              aria-label="Search query"
              className="input"
              style={{ flex: 3, minWidth: "240px" }}
              value={ragQuery}
              onChange={(e) => setRagQuery(e.target.value)}
            />
            <select
              aria-label="Source type filter"
              className="select"
              style={{ flex: 1, minWidth: "140px" }}
              value={ragFilter}
              onChange={(e) => setRagFilter(e.target.value as SourceType | "all")}
            >
              <option value="all">All Sources</option>
              <option value="code">Codebase</option>
              <option value="commit">Recent Commits</option>
              <option value="runbook">Runbooks</option>
              <option value="known_issue">Known Issues</option>
            </select>
            <button type="submit" className="btn btn-primary" disabled={loadingRag}>
              <Search size={15} />
              {loadingRag ? "Searching..." : "Run Hybrid Search"}
            </button>
          </form>

          <div
            tabIndex={0}
            role="region"
            aria-labelledby="rag-table-caption"
            className="table-wrapper"
          >
            <table className="data-table">
              <caption id="rag-table-caption" style={{ textAlign: "left", padding: "0.6rem 0.8rem", fontWeight: 600 }}>
                Hybrid Retrieval Fusion Scores
              </caption>
              <thead>
                <tr>
                  <th>Document</th>
                  <th>Type</th>
                  <th>Dense</th>
                  <th>BM25</th>
                  <th>RRF</th>
                  <th>Rerank</th>
                </tr>
              </thead>
              <tbody>
                {ragResults.map((r) => (
                  <tr key={r.doc_id}>
                    <th scope="row">
                      <div>{r.title}</div>
                      <div className="mono" style={{ color: "var(--text-secondary)" }}>
                        {r.file_path}
                      </div>
                    </th>
                    <td data-label="Type">
                      <span className="badge">{r.source_type}</span>
                    </td>
                    <td data-label="Dense" className="mono">
                      {r.dense_score.toFixed(4)}
                    </td>
                    <td data-label="BM25" className="mono">
                      {r.sparse_score.toFixed(2)}
                    </td>
                    <td data-label="RRF" className="mono">
                      {r.rrf_score.toFixed(5)}
                    </td>
                    <td data-label="Rerank" className="mono">
                      <strong>{r.rerank_score.toFixed(4)}</strong>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <h2 className="card-title">
            <span>Ingest Live GitHub Repository (Source Files, Commits & PRs)</span>
            <span className="badge">git clone + GitHub API</span>
          </h2>
          <form onSubmit={handleIngestRepo}>
            <div className="btn-row" style={{ marginBottom: "0.75rem" }}>
              <input
                aria-label="GitHub Repository URL or owner/repo"
                className="input"
                style={{ flex: 3, minWidth: "220px" }}
                value={repoUrl}
                onChange={(e) => setRepoUrl(e.target.value)}
                placeholder="owner/repo or https://github.com/owner/repo"
              />
              <input
                aria-label="Max Source Files"
                type="number"
                min={1}
                max={150}
                className="input"
                style={{ flex: 1, minWidth: "90px" }}
                value={repoMaxFiles}
                onChange={(e) => setRepoMaxFiles(Number(e.target.value) || 25)}
              />
              <input
                aria-label="Max Recent Commits"
                type="number"
                min={0}
                max={50}
                className="input"
                style={{ flex: 1, minWidth: "90px" }}
                value={repoMaxCommits}
                onChange={(e) => setRepoMaxCommits(Number(e.target.value) || 10)}
              />
            </div>
            <div className="btn-row" style={{ marginBottom: "0.75rem" }}>
              <label style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", fontSize: "0.85rem" }}>
                <input
                  type="checkbox"
                  checked={repoClearExisting}
                  onChange={(e) => setRepoClearExisting(e.target.checked)}
                />
                Replace existing corpus before indexing
              </label>
              <button type="submit" className="btn btn-primary" disabled={loadingRepoIngest}>
                {loadingRepoIngest ? "Cloning & Indexing..." : "Clone & Index GitHub Repo"}
              </button>
            </div>
          </form>
          {repoIngestResult && (
            <div className="trace-item" aria-live="polite">
              <div className="trace-meta">
                <span>Indexed {repoIngestResult.repo}</span>
                <span className="badge badge-ok">total_indexed: {repoIngestResult.total_indexed}</span>
              </div>
              <div style={{ marginTop: "0.25rem", color: "var(--text-secondary)" }}>
                Files: {repoIngestResult.files_indexed} • Commits: {repoIngestResult.commits_indexed} • PRs:{" "}
                {repoIngestResult.prs_indexed} • Chunks: {repoIngestResult.chunks_indexed}
              </div>
            </div>
          )}
        </div>

        <div className="card">
          <h2 className="card-title">Ingest Custom Code / Runbook Document</h2>
          <form onSubmit={handleIngest}>
            <div className="btn-row" style={{ marginBottom: "0.75rem" }}>
              <input
                aria-label="Document ID"
                className="input"
                style={{ flex: 1 }}
                value={ingestDocId}
                onChange={(e) => setIngestDocId(e.target.value)}
                placeholder="doc_id"
              />
              <select
                aria-label="Document Source Type"
                className="select"
                style={{ flex: 1 }}
                value={ingestType}
                onChange={(e) => setIngestType(e.target.value as SourceType)}
              >
                <option value="runbook">runbook</option>
                <option value="code">code</option>
                <option value="commit">commit</option>
                <option value="known_issue">known_issue</option>
              </select>
              <input
                aria-label="File Path"
                className="input"
                style={{ flex: 2 }}
                value={ingestPath}
                onChange={(e) => setIngestPath(e.target.value)}
                placeholder="file_path"
              />
            </div>
            <div className="field-group">
              <input
                aria-label="Document Title"
                className="input"
                value={ingestTitle}
                onChange={(e) => setIngestTitle(e.target.value)}
                placeholder="Title"
              />
            </div>
            <div className="field-group">
              <textarea
                aria-label="Document Content"
                className="textarea mono"
                value={ingestContent}
                onChange={(e) => setIngestContent(e.target.value)}
              />
            </div>
            <button type="submit" className="btn btn-primary">
              Index into Qdrant + BM25
            </button>
          </form>
        </div>
      </section>

      {/* PANEL 3: AUTOMATED EVAL SUITE */}
      <section
        role="tabpanel"
        aria-labelledby="tab-evals"
        hidden={activeTab !== "evals"}
        className="panel-inner"
      >
        <div className="card">
          <div className="card-title">
            <span>RAG & Agent Evaluation Benchmark (Golden Dataset)</span>
            <button
              type="button"
              className="btn btn-primary"
              disabled={loadingEvals}
              onClick={handleRunEvals}
            >
              <FlaskConical size={15} />
              {loadingEvals ? "Running Eval Suite..." : "Run Evaluation Suite"}
            </button>
          </div>

          {!evalReport ? (
            <p style={{ color: "var(--text-secondary)", margin: 0 }}>
              Click &ldquo;Run Evaluation Suite&rdquo; to measure Hybrid RAG Recall@5, MRR,
              Skeptic Critic Groundedness, Zero-Phantom-Citation compliance, and Triage Routing Accuracy.
            </p>
          ) : (
            <>
              <div className="kpi-grid">
                <div className="kpi-card">
                  <div className="kpi-label">Routing Accuracy</div>
                  <div className="kpi-value">
                    {Math.round(evalReport.summary.routing_accuracy * 100)}%
                  </div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label">Component Accuracy</div>
                  <div className="kpi-value">
                    {Math.round(evalReport.summary.component_accuracy * 100)}%
                  </div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label">Mean Recall@5</div>
                  <div className="kpi-value">
                    {Math.round(evalReport.summary.mean_recall_at_5 * 100)}%
                  </div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label">Mean MRR</div>
                  <div className="kpi-value">{evalReport.summary.mean_mrr.toFixed(3)}</div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label">Mean Groundedness</div>
                  <div className="kpi-value">
                    {Math.round(evalReport.summary.mean_groundedness * 100)}%
                  </div>
                </div>
              </div>

              <div
                tabIndex={0}
                role="region"
                aria-labelledby="eval-table-caption"
                className="table-wrapper"
              >
                <table className="data-table">
                  <caption
                    id="eval-table-caption"
                    style={{ textAlign: "left", padding: "0.6rem 0.8rem", fontWeight: 600 }}
                  >
                    Per-Case Evaluation Results
                  </caption>
                  <thead>
                    <tr>
                      <th>Case ID</th>
                      <th>Expected</th>
                      <th>Actual</th>
                      <th>Recall@5</th>
                      <th>MRR</th>
                      <th>Groundedness</th>
                      <th>Zero Phantom Citations</th>
                    </tr>
                  </thead>
                  <tbody>
                    {evalReport.cases.map((c) => (
                      <tr key={c.case_id}>
                        <th scope="row" className="mono">
                          {c.case_id}
                        </th>
                        <td data-label="Expected" className="mono">
                          {c.expected_decision}
                        </td>
                        <td data-label="Actual" className="mono">
                          <span className={`badge ${c.decision_match ? "badge-ok" : "badge-danger"}`}>
                            {c.actual_decision}
                          </span>
                        </td>
                        <td data-label="Recall@5" className="mono">
                          {c.recall_at_5}
                        </td>
                        <td data-label="MRR" className="mono">
                          {c.mrr}
                        </td>
                        <td data-label="Groundedness" className="mono">
                          {c.groundedness}
                        </td>
                        <td data-label="Zero Phantom Citations">
                          {c.zero_phantom_citations ? "PASS" : "FAIL"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </section>
    </main>
  );
}
