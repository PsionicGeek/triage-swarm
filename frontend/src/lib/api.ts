import type {
  AgentStepTrace,
  ApprovalStatus,
  EvalReport,
  HealthInfo,
  MetricsInfo,
  RepoIngestResult,
  RetrievedChunk,
  SourceType,
  TicketInput,
  TriageRunRecord,
} from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000";

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`API ${resp.status}: ${text}`);
  }
  return resp.json() as Promise<T>;
}

export const triageApi = {
  health: () => apiFetch<HealthInfo>("/health"),
  metrics: () => apiFetch<MetricsInfo>("/api/metrics"),
  sampleTickets: () => apiFetch<TicketInput[]>("/api/sample-tickets"),
  listRuns: () => apiFetch<TriageRunRecord[]>("/api/triage/runs"),
  runTriage: (ticket: TicketInput) =>
    apiFetch<TriageRunRecord>("/api/triage", {
      method: "POST",
      body: JSON.stringify(ticket),
    }),
  streamTriage: async (
    ticket: TicketInput,
    onNodeUpdate: (node: string, traces: AgentStepTrace[]) => void
  ): Promise<TriageRunRecord> => {
    const resp = await fetch(`${API_BASE}/api/triage/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(ticket),
    });
    if (!resp.ok || !resp.body) {
      const text = await resp.text();
      throw new Error(`Stream API ${resp.status}: ${text}`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalRecord: TriageRunRecord | null = null;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";

      for (const block of parts) {
        const line = block.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        const payload = JSON.parse(line.slice(6)) as {
          event: string;
          node?: string;
          traces?: AgentStepTrace[];
          record?: TriageRunRecord;
        };
        if (payload.event === "node_update" && payload.node) {
          onNodeUpdate(payload.node, payload.traces || []);
        } else if (payload.event === "completed" && payload.record) {
          finalRecord = payload.record;
        }
      }
    }

    if (!finalRecord) {
      throw new Error("SSE stream ended without a completed triage record");
    }
    return finalRecord;
  },
  resolveRun: (
    runId: string,
    payload: {
      action: ApprovalStatus;
      reviewer: string;
      notes: string;
      edited_reply_draft?: string;
    }
  ) =>
    apiFetch<TriageRunRecord>(`/api/triage/runs/${runId}/resolve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  searchKnowledge: (query: string, top_k = 6, source_types?: SourceType[]) =>
    apiFetch<{ query: string; results: RetrievedChunk[] }>("/api/knowledge/search", {
      method: "POST",
      body: JSON.stringify({ query, top_k, source_types: source_types?.length ? source_types : null }),
    }),
  ingestDocument: (doc: {
    doc_id: string;
    source_type: SourceType;
    title: string;
    file_path: string;
    content: string;
  }) =>
    apiFetch<{ ingested: number; total_indexed: number }>("/api/knowledge/ingest", {
      method: "POST",
      body: JSON.stringify({ documents: [doc] }),
    }),
  ingestRepo: (payload: {
    repo_url: string;
    branch?: string;
    max_files: number;
    max_commits: number;
    clear_existing: boolean;
  }) =>
    apiFetch<RepoIngestResult>("/api/knowledge/ingest-repo", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  runEvals: () => apiFetch<EvalReport>("/api/evals/run", { method: "POST" }),
};
