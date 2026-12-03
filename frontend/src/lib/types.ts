export type ApprovalStatus =
  | "pending_review"
  | "approved"
  | "rejected"
  | "edited_and_approved";

export type TriageDecision =
  | "l1_workaround"
  | "eng_escalation"
  | "needs_customer_info";

export type SourceType = "code" | "commit" | "runbook" | "known_issue";

export interface TicketInput {
  ticket_id?: string;
  subject: string;
  body: string;
  customer_tier: string;
  tenant_id: string;
  error_logs: string;
}

export interface Citation {
  doc_id: string;
  source_type: SourceType;
  title: string;
  file_path: string;
  quote: string;
  relevance_score: number;
}

export interface CriticVerdict {
  approved: boolean;
  groundedness_score: number;
  hallucination_flags: string[];
  missing_evidence: string[];
  revision_instructions: string;
}

export interface TriagePacket {
  decision: TriageDecision;
  severity: string;
  confidence: number;
  root_cause_hypothesis: string;
  suspected_component: string;
  suspected_commit?: string | null;
  linked_known_issue?: string | null;
  reproduction_steps: string[];
  customer_reply_draft: string;
  engineering_notes: string;
  citations: Citation[];
}

export interface AgentStepTrace {
  step_index: number;
  agent_name: string;
  model_used: string;
  tier: string;
  summary: string;
  tokens_used: number;
  latency_ms: number;
  timestamp: string;
}

export interface TriageRunRecord {
  run_id: string;
  ticket: TicketInput;
  status: ApprovalStatus;
  provider_used: string;
  triage_packet?: TriagePacket | null;
  critic_verdict?: CriticVerdict | null;
  traces: AgentStepTrace[];
  total_tokens: number;
  step_count: number;
  revision_count: number;
  circuit_breaker_triggered: boolean;
  human_reviewer?: string | null;
  human_notes?: string | null;
  created_at: string;
  updated_at: string;
}

export interface HealthInfo {
  status: string;
  provider: string;
  worker_model: string;
  critic_model: string;
  indexed_documents: number;
}

export interface MetricsInfo {
  total_runs: number;
  pending_review: number;
  approved: number;
  rejected: number;
  avg_groundedness: number;
  avg_tokens: number;
  l1_deflection_rate: number;
}

export interface RetrievedChunk {
  doc_id: string;
  source_type: SourceType;
  title: string;
  file_path: string;
  content: string;
  dense_score: number;
  sparse_score: number;
  rrf_score: number;
  rerank_score: number;
}

export interface RepoIngestResult {
  repo: string;
  files_indexed: number;
  commits_indexed: number;
  prs_indexed: number;
  chunks_indexed: number;
  total_indexed: number;
}

export interface EvalReport {
  summary: {
    total_cases: number;
    routing_accuracy: number;
    component_accuracy: number;
    mean_recall_at_5: number;
    mean_mrr: number;
    mean_groundedness: number;
    avg_latency_ms: number;
  };
  cases: Array<{
    case_id: string;
    expected_decision: string;
    actual_decision: string;
    decision_match: boolean;
    component_match: boolean;
    recall_at_5: number;
    mrr: number;
    groundedness: number;
    zero_phantom_citations: boolean;
    latency_ms: number;
  }>;
}
