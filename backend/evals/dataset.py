from __future__ import annotations

from dataclasses import dataclass

from app.models import TicketInput, TriageDecision


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    ticket: TicketInput
    expected_decision: TriageDecision
    expected_doc_ids: tuple[str, ...]
    expected_component_substr: str


GOLDEN_EVAL_DATASET: list[EvalCase] = [
    EvalCase(
        case_id="eval-01-batch-429",
        ticket=TicketInput(
            ticket_id="EVAL-101",
            subject="429 RATE_LIMIT_BURST_EXCEEDED on /v2/events/batch",
            body="Enterprise batch calls with 100 events started failing with 429 RATE_LIMIT_BURST_EXCEEDED after yesterday.",
            customer_tier="enterprise",
            tenant_id="acme-fintech",
            error_logs="POST /v2/events/batch -> 429 RATE_LIMIT_BURST_EXCEEDED",
        ),
        expected_decision=TriageDecision.ENG_ESCALATION,
        expected_doc_ids=("code-rate-limiter", "commit-pr-1842", "issue-eng-419"),
        expected_component_substr="sliding_window",
    ),
    EvalCase(
        case_id="eval-02-csv-504",
        ticket=TicketInput(
            ticket_id="EVAL-102",
            subject="504 EXPORT_STREAM_504 on large CSV export",
            body="POST /v2/exports/csv times out after 30s when exporting 110,000 rows.",
            customer_tier="pro",
            tenant_id="northstar-retail",
            error_logs="504 EXPORT_STREAM_504",
        ),
        expected_decision=TriageDecision.L1_WORKAROUND,
        expected_doc_ids=("code-csv-exporter", "runbook-csv-export-504"),
        expected_component_substr="csv_streamer",
    ),
    EvalCase(
        case_id="eval-03-webhook-401",
        ticket=TicketInput(
            ticket_id="EVAL-103",
            subject="Webhook verification returns 401 WEBHOOK_SIG_MISMATCH",
            body="Express middleware uses express.json() and re-stringifies req.body before HMAC SHA256 check.",
            customer_tier="growth",
            tenant_id="velocity-ops",
            error_logs="401 WEBHOOK_SIG_MISMATCH",
        ),
        expected_decision=TriageDecision.L1_WORKAROUND,
        expected_doc_ids=("code-webhooks-hmac", "runbook-webhook-401", "commit-pr-1839"),
        expected_component_substr="hmac_verifier",
    ),
    EvalCase(
        case_id="eval-04-missing-logs",
        ticket=TicketInput(
            ticket_id="EVAL-104",
            subject="App logs users out randomly",
            body="Some users say they get kicked back to login screen. No error code or browser details yet.",
            customer_tier="enterprise",
            tenant_id="cobalt-health",
            error_logs="",
        ),
        expected_decision=TriageDecision.NEEDS_CUSTOMER_INFO,
        expected_doc_ids=(),
        expected_component_substr="unknown",
    ),
    EvalCase(
        case_id="eval-05-billing-lock",
        ticket=TicketInput(
            ticket_id="EVAL-105",
            subject="Invoice charge blocked by 423 BILLING_DUP_CHARGE_LOCK",
            body="Stripe charge timed out during renewal and retries return 423 BILLING_DUP_CHARGE_LOCK.",
            customer_tier="enterprise",
            tenant_id="globex-corp",
            error_logs="423 BILLING_DUP_CHARGE_LOCK",
        ),
        expected_decision=TriageDecision.ENG_ESCALATION,
        expected_doc_ids=("code-billing-idempotency", "issue-eng-405"),
        expected_component_substr="idempotency",
    ),
    EvalCase(
        case_id="eval-06-oauth-409-old-sdk",
        ticket=TicketInput(
            ticket_id="EVAL-106",
            subject="Multi-tab 409 AUTH_REFRESH_RACE_409 on @pulseflow/sdk 2.2.0",
            body="Opening two tabs triggers 409 AUTH_REFRESH_RACE_409 and revokes session on @pulseflow/sdk v2.2.0.",
            customer_tier="pro",
            tenant_id="delta-crm",
            error_logs="409 AUTH_REFRESH_RACE_409",
        ),
        expected_decision=TriageDecision.L1_WORKAROUND,
        expected_doc_ids=("code-oauth-refresh", "runbook-oauth-409", "commit-pr-1831"),
        expected_component_substr="oauth_token_exchange",
    ),
]
