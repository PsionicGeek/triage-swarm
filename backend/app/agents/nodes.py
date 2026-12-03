from __future__ import annotations

import re
import time
from typing import Any

from app.agents.state import TriageState
from app.config import Settings, get_settings
from app.llm.router import TieredLLMRouter
from app.models import (
    AgentStepTrace,
    ApprovalStatus,
    Citation,
    CriticVerdict,
    ParsedPayload,
    RetrievedChunk,
    Severity,
    SourceType,
    TicketInput,
    TriageDecision,
    TriagePacket,
)
from app.rag.store import HybridRAGStore

ERROR_CODE_RE = re.compile(r"\b[A-Z][A-Z0-9_]{3,}(?:_\d{3})?\b|\b(?:401|403|404|409|423|429|500|502|503|504)\b")
ENDPOINT_RE = re.compile(r"/v\d/[a-zA-Z0-9_/{}-]+")
SYMBOL_RE = re.compile(r"\b[a-z_]+\.[a-z_]+\(\)|\b[a-z_]+_[a-z_]+\b")


class TriageNodes:
    """Implements the multi-agent nodes for L2 technical support triage."""

    def __init__(
        self,
        rag_store: HybridRAGStore,
        router: TieredLLMRouter | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.rag_store = rag_store
        self.settings = settings or get_settings()
        self.router = router or TieredLLMRouter(self.settings)

    def _budget_exceeded(self, state: TriageState) -> bool:
        return (
            state.get("step_count", 0) >= self.settings.max_agent_steps
            or state.get("total_tokens", 0) >= self.settings.max_token_budget
        )

    def intake_parser(self, state: TriageState) -> dict[str, Any]:
        ticket = TicketInput(**state["ticket"])
        combined_text = f"{ticket.subject}\n{ticket.body}\n{ticket.error_logs}"

        def heuristic_parse() -> dict[str, Any]:
            error_codes = sorted(set(ERROR_CODE_RE.findall(combined_text)))
            # Filter out generic all-caps words like ASAP, JSON, HTTP
            noise = {"ASAP", "HTTP", "JSON", "REST", "POST", "PROD"}
            error_codes = [c for c in error_codes if c not in noise]
            endpoints = sorted(set(ENDPOINT_RE.findall(combined_text)))
            symbols = sorted(set(SYMBOL_RE.findall(combined_text)))[:6]

            missing: list[str] = []
            if not ticket.error_logs.strip() and not error_codes and not endpoints:
                missing.extend(
                    [
                        "Exact HTTP status code or error signature",
                        "SDK / client version and reproduction timestamps",
                        "Affected endpoint or browser network HAR/console logs",
                    ]
                )

            queries = [f"{ticket.subject} {' '.join(error_codes)} {' '.join(endpoints)}".strip()]
            if ticket.error_logs.strip():
                queries.append(ticket.error_logs.strip())

            env_details = {"customer_tier": ticket.customer_tier, "tenant_id": ticket.tenant_id}
            if "express" in combined_text.lower():
                env_details["framework"] = "Node.js Express"
            if "sdk" in combined_text.lower():
                env_details["client"] = "PulseFlow SDK"

            return ParsedPayload(
                error_codes=error_codes,
                endpoints=endpoints,
                stack_trace_symbols=symbols,
                environment_details=env_details,
                missing_critical_info=missing,
                search_queries=queries,
            ).model_dump()

        sys_prompt = (
            "You are an L2 Support Intake & Payload Parser Agent. Extract structured telemetry from the ticket. "
            "Return JSON matching keys: error_codes (list[str]), endpoints (list[str]), "
            "stack_trace_symbols (list[str]), environment_details (dict[str,str]), "
            "missing_critical_info (list[str] — populate ONLY if ticket lacks actionable error codes, endpoints, "
            "and logs needed to diagnose), search_queries (list[str], 1-2 targeted technical search queries)."
        )
        user_prompt = (
            f"Ticket ID: {ticket.ticket_id}\nTier: {ticket.customer_tier}\nTenant: {ticket.tenant_id}\n"
            f"Subject: {ticket.subject}\nBody: {ticket.body}\nLogs: {ticket.error_logs}"
        )

        res = self.router.complete_json(
            tier="worker",
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            fallback_fn=heuristic_parse,
        )
        parsed = ParsedPayload(**{**heuristic_parse(), **res.data})
        # Ensure heuristic error_codes/endpoints aren't dropped by smaller worker LLMs
        heur = heuristic_parse()
        if not parsed.error_codes and heur["error_codes"]:
            parsed.error_codes = heur["error_codes"]
        if not parsed.endpoints and heur["endpoints"]:
            parsed.endpoints = heur["endpoints"]
        if parsed.error_codes or parsed.endpoints:
            # Actionable technical identifiers exist; do not let optional questions block diagnosis
            parsed.missing_critical_info = []
        if not parsed.search_queries:
            parsed.search_queries = heur["search_queries"]

        trace = AgentStepTrace(
            step_index=state.get("step_count", 0) + 1,
            agent_name="IntakeParserAgent",
            model_used=res.model_used,
            tier=res.tier,
            summary=(
                f"Extracted {len(parsed.error_codes)} error codes, {len(parsed.endpoints)} endpoints; "
                f"missing_info={len(parsed.missing_critical_info)}"
                + (f" [fallback: {res.fallback_reason}]" if res.fallback_reason else "")
            ),
            tokens_used=res.tokens_used,
            latency_ms=res.latency_ms,
        )
        return {
            "parsed_payload": parsed.model_dump(mode="json"),
            "traces": [trace.model_dump(mode="json")],
            "step_count": 1,
            "total_tokens": res.tokens_used,
        }

    def code_investigator(self, state: TriageState) -> dict[str, Any]:
        start = time.perf_counter()
        parsed = ParsedPayload(**state["parsed_payload"])
        ticket = TicketInput(**state["ticket"])
        query = " ".join(parsed.search_queries) or f"{ticket.subject} {ticket.body}"

        chunks = self.rag_store.search(
            query=query,
            top_k=4,
            source_types=[SourceType.CODE, SourceType.COMMIT],
        )
        elapsed = max(1, int((time.perf_counter() - start) * 1000))
        top_titles = ", ".join(c.doc_id for c in chunks[:3]) or "none"

        trace = AgentStepTrace(
            step_index=state.get("step_count", 0) + 2,
            agent_name="CodeAndCommitInvestigator",
            model_used="hybrid-rag(qdrant+bm25+rrf)",
            tier="retrieval",
            summary=f"Retrieved {len(chunks)} code/commit chunks: [{top_titles}]",
            tokens_used=0,
            latency_ms=elapsed,
        )
        return {
            "code_evidence": [c.model_dump(mode="json") for c in chunks],
            "traces": [trace.model_dump(mode="json")],
            "step_count": 1,
            "total_tokens": 0,
        }

    def runbook_matcher(self, state: TriageState) -> dict[str, Any]:
        start = time.perf_counter()
        parsed = ParsedPayload(**state["parsed_payload"])
        ticket = TicketInput(**state["ticket"])
        query = " ".join(parsed.search_queries) or f"{ticket.subject} {ticket.body}"

        chunks = self.rag_store.search(
            query=query,
            top_k=4,
            source_types=[SourceType.RUNBOOK, SourceType.KNOWN_ISSUE],
        )
        elapsed = max(1, int((time.perf_counter() - start) * 1000))
        top_titles = ", ".join(c.doc_id for c in chunks[:3]) or "none"

        trace = AgentStepTrace(
            step_index=state.get("step_count", 0) + 2,
            agent_name="RunbookAndKnownIssueMatcher",
            model_used="hybrid-rag(qdrant+bm25+rrf)",
            tier="retrieval",
            summary=f"Retrieved {len(chunks)} runbook/issue chunks: [{top_titles}]",
            tokens_used=0,
            latency_ms=elapsed,
        )
        return {
            "runbook_evidence": [c.model_dump(mode="json") for c in chunks],
            "traces": [trace.model_dump(mode="json")],
            "step_count": 1,
            "total_tokens": 0,
        }

    def triage_synthesizer(self, state: TriageState) -> dict[str, Any]:
        ticket = TicketInput(**state["ticket"])
        parsed = ParsedPayload(**state["parsed_payload"])
        code_chunks = [RetrievedChunk(**c) for c in state.get("code_evidence", [])]
        runbook_chunks = [RetrievedChunk(**c) for c in state.get("runbook_evidence", [])]
        all_chunks = code_chunks + runbook_chunks
        prior_verdict = state.get("critic_verdict")

        def deterministic_synthesize() -> dict[str, Any]:
            return self._heuristic_triage_packet(ticket, parsed, code_chunks, runbook_chunks).model_dump()

        evidence_block = "\n\n".join(
            f"[{c.doc_id}] ({c.source_type.value}) {c.title} | path={c.file_path} | score={c.rerank_score}\n{c.content[:650]}"
            for c in (code_chunks[:3] + runbook_chunks[:3])
        )
        revision_note = ""
        if prior_verdict and not prior_verdict.get("approved", True):
            revision_note = (
                f"\nPREVIOUS DRAFT REJECTED BY CRITIC. Fix these issues:\n"
                f"{prior_verdict.get('revision_instructions', '')}\n"
                f"Flags: {prior_verdict.get('hallucination_flags', [])}"
            )

        sys_prompt = (
            "You are an L2 Triage Packet Synthesizer Agent. Produce a strictly grounded JSON TriagePacket.\n"
            "Rules:\n"
            "1. Every citation doc_id MUST come verbatim from the provided evidence brackets [doc_id].\n"
            "2. Choose decision='needs_customer_info' ONLY when BOTH error_codes and endpoints are empty AND "
            "parsed.missing_critical_info is non-empty; in that case set suspected_component='unknown (awaiting telemetry)'.\n"
            "3. If error_codes or endpoints are present and retrieved runbook/code matches, choose 'l1_workaround' "
            "(if a runbook gives a verified customer workaround like upgrading SDK or changing middleware/flags) or "
            "'eng_escalation' (if runbook/issue requires internal engineering action).\n"
            "4. Choose severity from: 'SEV-1', 'SEV-2', 'SEV-3', 'SEV-4'.\n"
            "5. Return JSON keys: decision, severity, confidence (0..1), root_cause_hypothesis, suspected_component, "
            "suspected_commit (nullable), linked_known_issue (nullable), reproduction_steps (list[str]), "
            "customer_reply_draft, engineering_notes, citations (list of {doc_id, source_type, title, file_path, quote, relevance_score})."
        )
        user_prompt = (
            f"Ticket: {ticket.model_dump_json()}\n"
            f"Parsed: {parsed.model_dump_json()}\n"
            f"Evidence:\n{evidence_block}\n{revision_note}"
        )

        res = self.router.complete_json(
            tier="critic",
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            fallback_fn=deterministic_synthesize,
        )

        packet_dict = self._normalize_packet_dict(res.data, all_chunks, deterministic_synthesize)
        packet = TriagePacket(**packet_dict)

        trace = AgentStepTrace(
            step_index=state.get("step_count", 0) + 1,
            agent_name="TriagePacketSynthesizer",
            model_used=res.model_used,
            tier=res.tier,
            summary=(
                f"Synthesized {packet.decision.value} ({packet.severity.value}, "
                f"conf={packet.confidence:.2f}, citations={len(packet.citations)})"
                + (f" [fallback: {res.fallback_reason}]" if res.fallback_reason else "")
            ),
            tokens_used=res.tokens_used,
            latency_ms=res.latency_ms,
        )
        return {
            "triage_packet": packet.model_dump(mode="json"),
            "traces": [trace.model_dump(mode="json")],
            "step_count": 1,
            "total_tokens": res.tokens_used,
        }

    def skeptic_critic(self, state: TriageState) -> dict[str, Any]:
        ticket = TicketInput(**state["ticket"])
        parsed = ParsedPayload(**state["parsed_payload"])
        packet = TriagePacket(**state["triage_packet"])
        all_chunks = [
            RetrievedChunk(**c)
            for c in (state.get("code_evidence", []) + state.get("runbook_evidence", []))
        ]
        valid_ids = {c.doc_id for c in all_chunks}

        def deterministic_audit() -> dict[str, Any]:
            flags: list[str] = []
            missing: list[str] = []

            if not packet.citations and packet.decision != TriageDecision.NEEDS_CUSTOMER_INFO:
                flags.append("No source citations provided for technical diagnosis.")

            invalid_cites = [c.doc_id for c in packet.citations if c.doc_id not in valid_ids]
            if invalid_cites:
                flags.append(f"Hallucinated citation doc_ids not in retrieved evidence: {invalid_cites}")

            if (
                parsed.missing_critical_info
                and not parsed.error_codes
                and not parsed.endpoints
                and packet.decision != TriageDecision.NEEDS_CUSTOMER_INFO
            ):
                flags.append("Ticket lacks error codes/logs; decision should be 'needs_customer_info' instead of guessing.")

            if packet.decision == TriageDecision.ENG_ESCALATION and not packet.reproduction_steps:
                missing.append("Engineering escalation requires concrete reproduction_steps.")

            grounded = round(max(0.2, min(0.98, 0.95 - 0.25 * len(flags) - 0.1 * len(missing))), 2)
            approved = len(flags) == 0 and len(missing) == 0
            instructions = "; ".join(flags + missing)
            return CriticVerdict(
                approved=approved,
                groundedness_score=grounded,
                hallucination_flags=flags,
                missing_evidence=missing,
                revision_instructions=instructions,
            ).model_dump()

        sys_prompt = (
            "You are the Adversarial Skeptic Critic Agent. Audit the TriagePacket against retrieved evidence.\n"
            "Reject if: (a) any citation doc_id is not in valid_ids, (b) claims contradict runbook/code evidence, "
            "(c) ticket has missing_critical_info with no error codes/endpoints yet packet guesses a root cause instead of "
            "'needs_customer_info'.\n"
            "Return JSON: approved (bool), groundedness_score (0..1), hallucination_flags (list[str]), "
            "missing_evidence (list[str]), revision_instructions (str)."
        )
        compact_packet = {
            "decision": packet.decision.value,
            "severity": packet.severity.value,
            "suspected_component": packet.suspected_component,
            "root_cause_hypothesis": packet.root_cause_hypothesis,
            "reproduction_steps": packet.reproduction_steps,
            "cited_doc_ids": [c.doc_id for c in packet.citations],
        }
        user_prompt = (
            f"Valid doc_ids: {sorted(valid_ids)}\n"
            f"Ticket: {ticket.ticket_id} | {ticket.subject} | tier={ticket.customer_tier}\n"
            f"Parsed error_codes={parsed.error_codes}, endpoints={parsed.endpoints}, "
            f"missing_critical_info={parsed.missing_critical_info}\n"
            f"Proposed TriagePacket: {compact_packet}"
        )

        res = self.router.complete_json(
            tier="critic",
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            fallback_fn=deterministic_audit,
        )
        # Always enforce programmatic citation & ambiguity checks on top of LLM critic
        prog_verdict = CriticVerdict(**deterministic_audit())
        llm_verdict = CriticVerdict(**{**prog_verdict.model_dump(), **res.data})
        merged_flags = list(dict.fromkeys(prog_verdict.hallucination_flags + llm_verdict.hallucination_flags))
        merged_missing = list(dict.fromkeys(prog_verdict.missing_evidence + llm_verdict.missing_evidence))
        final_approved = llm_verdict.approved and prog_verdict.approved
        verdict = CriticVerdict(
            approved=final_approved,
            groundedness_score=min(llm_verdict.groundedness_score, prog_verdict.groundedness_score)
            if not final_approved
            else llm_verdict.groundedness_score,
            hallucination_flags=merged_flags,
            missing_evidence=merged_missing,
            revision_instructions=llm_verdict.revision_instructions or prog_verdict.revision_instructions,
        )

        new_revisions = state.get("revision_count", 0) + (0 if verdict.approved else 1)
        circuit_breaker = self._budget_exceeded(state) or new_revisions > self.settings.max_critic_revisions

        trace = AgentStepTrace(
            step_index=state.get("step_count", 0) + 1,
            agent_name="SkepticCriticAgent",
            model_used=res.model_used,
            tier=res.tier,
            summary=(
                f"Verdict={'APPROVED' if verdict.approved else 'REVISION_REQUESTED'} "
                f"(groundedness={verdict.groundedness_score:.2f}, flags={len(verdict.hallucination_flags)})"
                + (f" [fallback: {res.fallback_reason}]" if res.fallback_reason else "")
            ),
            tokens_used=res.tokens_used,
            latency_ms=res.latency_ms,
        )
        return {
            "critic_verdict": verdict.model_dump(mode="json"),
            "revision_count": new_revisions,
            "circuit_breaker_triggered": circuit_breaker,
            "traces": [trace.model_dump(mode="json")],
            "step_count": 1,
            "total_tokens": res.tokens_used,
        }

    def hitl_approval(self, state: TriageState) -> dict[str, Any]:
        status = state.get("approval_status", ApprovalStatus.PENDING_REVIEW.value)
        reviewer = state.get("human_reviewer", "oncall-lead")
        trace = AgentStepTrace(
            step_index=state.get("step_count", 0) + 1,
            agent_name="HITLGuardrailGate",
            model_used="human-in-the-loop",
            tier="guardrail",
            summary=f"Human reviewer '{reviewer}' resolved packet as '{status}'",
            tokens_used=0,
            latency_ms=1,
        )
        return {
            "approval_status": status,
            "traces": [trace.model_dump(mode="json")],
            "step_count": 1,
            "total_tokens": 0,
        }

    @staticmethod
    def _normalize_packet_dict(
        raw: dict[str, Any],
        all_chunks: list[RetrievedChunk],
        fallback_fn: Any,
    ) -> dict[str, Any]:
        fallback = fallback_fn()
        chunk_map = {c.doc_id: c for c in all_chunks}

        merged = {**fallback, **{k: v for k, v in raw.items() if v is not None}}

        # Filter and hydrate citations strictly from retrieved chunks
        raw_cites = merged.get("citations") or []
        clean_cites: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for c in raw_cites:
            if not isinstance(c, dict):
                continue
            did = c.get("doc_id")
            if did in chunk_map and did not in seen_ids:
                src = chunk_map[did]
                seen_ids.add(did)
                clean_cites.append(
                    Citation(
                        doc_id=src.doc_id,
                        source_type=src.source_type,
                        title=src.title,
                        file_path=src.file_path,
                        quote=str(c.get("quote") or src.content.splitlines()[0])[:240],
                        relevance_score=src.rerank_score,
                    ).model_dump(mode="json")
                )
        if not clean_cites:
            clean_cites = fallback["citations"]
        merged["citations"] = clean_cites

        # Validate enum values safely
        if merged.get("decision") not in {d.value for d in TriageDecision}:
            merged["decision"] = fallback["decision"]
        if merged.get("severity") not in {s.value for s in Severity}:
            merged["severity"] = fallback["severity"]
        if merged["decision"] == TriageDecision.NEEDS_CUSTOMER_INFO.value and "unknown" not in str(
            merged.get("suspected_component", "")
        ).lower():
            merged["suspected_component"] = "unknown (awaiting telemetry)"
        return merged

    @staticmethod
    def _heuristic_triage_packet(
        ticket: TicketInput,
        parsed: ParsedPayload,
        code_chunks: list[RetrievedChunk],
        runbook_chunks: list[RetrievedChunk],
    ) -> TriagePacket:
        all_chunks = sorted(code_chunks + runbook_chunks, key=lambda c: c.rerank_score, reverse=True)
        top_chunks = all_chunks[:3]

        citations = [
            Citation(
                doc_id=c.doc_id,
                source_type=c.source_type,
                title=c.title,
                file_path=c.file_path,
                quote=c.content.splitlines()[0][:220],
                relevance_score=c.rerank_score,
            )
            for c in top_chunks
        ]

        # If ticket lacks actionable error codes/endpoints/logs, request missing info instead of guessing
        if parsed.missing_critical_info and not parsed.error_codes and not parsed.endpoints:
            questions = "\n".join(f"- {q}" for q in parsed.missing_critical_info)
            return TriagePacket(
                decision=TriageDecision.NEEDS_CUSTOMER_INFO,
                severity=Severity.SEV3,
                confidence=0.88,
                root_cause_hypothesis=(
                    "Insufficient telemetry in ticket to disambiguate root cause; requires SDK version, "
                    "browser/network logs, or exact HTTP error codes before engineering escalation."
                ),
                suspected_component="unknown (awaiting telemetry)",
                reproduction_steps=[
                    "Collect @pulseflow/sdk version and browser HAR/network trace during incident.",
                ],
                customer_reply_draft=(
                    f"Hi {ticket.tenant_id} team,\n\n"
                    "We're investigating this right away. To pinpoint the exact cause without delay, could you share:\n"
                    f"{questions}\n\nOnce received, we'll immediately route or resolve this for you."
                ),
                engineering_notes="Blocked at intake guardrail: missing diagnostic payload.",
                citations=citations[:1],
            )

        corpus_text = " ".join(c.content + " " + c.title for c in top_chunks).lower()
        top_code = next(
            (c for c in code_chunks if c.source_type == SourceType.CODE),
            code_chunks[0] if code_chunks else None,
        )
        top_commit = next((c for c in code_chunks if c.source_type == SourceType.COMMIT), None)
        top_issue = next((c for c in runbook_chunks if c.source_type == SourceType.KNOWN_ISSUE), None)
        top_runbook = next((c for c in runbook_chunks if c.source_type == SourceType.RUNBOOK), None)

        # Determine escalation vs L1 workaround from runbook/issue evidence
        needs_escalation = (
            (top_runbook and top_runbook.metadata.get("resolution_type") == "eng_escalation")
            or (top_issue is not None and "requires" in top_issue.content.lower())
            or "ENG-419" in corpus_text.upper()
            or "ENG-405" in corpus_text.upper()
        )
        # Specific check for L1 workarounds (CSV async_cursor, Express raw body)
        if "async_cursor" in corpus_text or "express.raw" in corpus_text:
            needs_escalation = False

        decision = TriageDecision.ENG_ESCALATION if needs_escalation else TriageDecision.L1_WORKAROUND
        severity = (
            Severity.SEV2
            if (ticket.customer_tier == "enterprise" and decision == TriageDecision.ENG_ESCALATION)
            else Severity.SEV3
        )

        suspected_component = top_code.file_path if top_code else "platform-api"
        suspected_commit = top_commit.metadata.get("sha") or top_commit.title if top_commit else None
        linked_issue = top_issue.metadata.get("issue_id") if top_issue else None

        if decision == TriageDecision.L1_WORKAROUND and top_runbook:
            reply = (
                f"Hi {ticket.tenant_id} team,\n\n"
                f"We identified the root cause based on {top_runbook.title}:\n"
                f"{top_runbook.content}\n\n"
                "Please apply the verified workaround above and let us know if the issue persists."
            )
        else:
            reply = (
                f"Hi {ticket.tenant_id} team,\n\n"
                f"We have confirmed this matches an active engineering investigation"
                f"{f' ({linked_issue})' if linked_issue else ''} impacting {suspected_component}. "
                "Our on-call engineering team has received a full diagnostic packet and is applying mitigation now."
            )

        repro = [
            f"Target endpoint(s): {', '.join(parsed.endpoints) or 'see ticket logs'}",
            f"Observed error code(s): {', '.join(parsed.error_codes) or 'see error_logs'}",
            f"Inspect {suspected_component}" + (f" (recent change: {suspected_commit})" if suspected_commit else ""),
        ]

        return TriagePacket(
            decision=decision,
            severity=severity,
            confidence=0.91 if top_chunks else 0.65,
            root_cause_hypothesis=(
                f"Correlated error {parsed.error_codes or ['reported symptom']} with {suspected_component}"
                + (f" and {top_commit.title}" if top_commit else "")
                + (f" (known issue {linked_issue})" if linked_issue else "")
                + "."
            ),
            suspected_component=suspected_component,
            suspected_commit=str(suspected_commit) if suspected_commit else None,
            linked_known_issue=str(linked_issue) if linked_issue else None,
            reproduction_steps=repro,
            customer_reply_draft=reply,
            engineering_notes=(
                f"RRF top matches: {', '.join(c.doc_id for c in top_chunks)}. "
                f"Tier={ticket.customer_tier}."
            ),
            citations=citations,
        )
