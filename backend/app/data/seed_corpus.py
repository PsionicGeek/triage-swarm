from __future__ import annotations

from app.models import KnowledgeDocument, SourceType, TicketInput


SEED_DOCUMENTS: list[KnowledgeDocument] = [
    # --- CODEBASE MODULES ---
    KnowledgeDocument(
        doc_id="code-webhooks-hmac",
        source_type=SourceType.CODE,
        title="Webhook HMAC Signature Verifier",
        file_path="src/webhooks/hmac_verifier.py",
        content=(
            "def verify_webhook_signature(raw_body: bytes, header_sig: str, timestamp: str, secret: str) -> bool:\n"
            "    # Validates X-Pulse-Signature (v1=<hex>) against raw request bytes + X-Pulse-Timestamp.\n"
            "    # Rejects requests with clock skew > 300 seconds with WEBHOOK_TIMESTAMP_SKEW.\n"
            "    # Strict UTF-8 raw bytes are hashed without JSON re-serialization; any middleware or\n"
            "    # proxy that parses and re-dumps JSON whitespace triggers WEBHOOK_SIG_MISMATCH (401).\n"
            "    if abs(now_ts() - int(timestamp)) > 300:\n"
            "        raise WebhookAuthError('WEBHOOK_TIMESTAMP_SKEW', status=401)\n"
            "    expected = hmac.new(secret.encode(), f'{timestamp}.'.encode() + raw_body, hashlib.sha256).hexdigest()\n"
            "    if not hmac.compare_digest(f'v1={expected}', header_sig):\n"
            "        raise WebhookAuthError('WEBHOOK_SIG_MISMATCH', status=401)\n"
            "    return True\n"
        ),
        metadata={"module": "webhooks", "owner": "team-integrations"},
    ),
    KnowledgeDocument(
        doc_id="code-rate-limiter",
        source_type=SourceType.CODE,
        title="Sliding Window Tenant Rate Limiter",
        file_path="src/rate_limiter/sliding_window.py",
        content=(
            "def consume_quota(tenant_id: str, endpoint: str, batch_items: int = 1) -> QuotaResult:\n"
            "    # Enforces per-tenant sliding window limits in Redis.\n"
            "    # Since PR #1842, /v2/events/batch multiplies token cost by len(events) (batch_items)\n"
            "    # unless tenant has feature flag 'enterprise_batch_legacy_metering'.\n"
            "    # Exceeding burst_limit (default 500 units/min) raises 429 RATE_LIMIT_BURST_EXCEEDED.\n"
            "    cost = batch_items if endpoint == '/v2/events/batch' and not has_flag(tenant_id, 'enterprise_batch_legacy_metering') else 1\n"
            "    remaining = redis_sliding_window_decr(tenant_id, cost)\n"
            "    if remaining < 0:\n"
            "        raise RateLimitError('RATE_LIMIT_BURST_EXCEEDED', status=429, retry_after=18)\n"
            "    return QuotaResult(allowed=True, remaining=remaining)\n"
        ),
        metadata={"module": "gateway", "owner": "team-platform"},
    ),
    KnowledgeDocument(
        doc_id="code-oauth-refresh",
        source_type=SourceType.CODE,
        title="OAuth2 Rotating Refresh Token Handler",
        file_path="src/auth/oauth_token_exchange.py",
        content=(
            "async def rotate_refresh_token(refresh_token: str, client_id: str) -> TokenPair:\n"
            "    # Single-use refresh token rotation enabled in PR #1831.\n"
            "    # Marks old refresh_token as consumed immediately before issuing new pair.\n"
            "    # If two concurrent requests use the same refresh_token within the same session\n"
            "    # (e.g., multi-tab SPA without client mutex), second call fails with 409 AUTH_REFRESH_RACE_409\n"
            "    # and revokes the token family for security.\n"
            "    consumed = await token_store.mark_consumed_if_unused(refresh_token)\n"
            "    if not consumed:\n"
            "        await token_store.revoke_family(refresh_token)\n"
            "        raise AuthConflictError('AUTH_REFRESH_RACE_409', status=409)\n"
            "    return await token_store.issue_new_pair(client_id)\n"
        ),
        metadata={"module": "auth", "owner": "team-identity"},
    ),
    KnowledgeDocument(
        doc_id="code-csv-exporter",
        source_type=SourceType.CODE,
        title="Async & Sync CSV Export Streamer",
        file_path="src/exports/csv_streamer.py",
        content=(
            "async def export_events_csv(tenant_id: str, row_count: int, async_cursor: bool = False) -> ExportResponse:\n"
            "    # Endpoint: POST /v2/exports/csv\n"
            "    # Synchronous mode enforces a strict 30s gateway timeout (PR #1820). Queries > 50,000 rows\n"
            "    # consistently exceed 30s and return 504 EXPORT_STREAM_504.\n"
            "    # Setting async_cursor=True enqueues a background worker and delivers signed S3 link via webhook.\n"
            "    if not async_cursor and row_count > 50000:\n"
            "        raise GatewayTimeoutError('EXPORT_STREAM_504', status=504)\n"
            "    if async_cursor:\n"
            "        job_id = await worker_queue.enqueue_export(tenant_id)\n"
            "        return ExportResponse(status='queued', job_id=job_id)\n"
            "    return await stream_sync_csv(tenant_id)\n"
        ),
        metadata={"module": "exports", "owner": "team-analytics"},
    ),
    KnowledgeDocument(
        doc_id="code-billing-idempotency",
        source_type=SourceType.CODE,
        title="Invoice & Stripe Idempotency Lock",
        file_path="src/billing/idempotency.py",
        content=(
            "async def charge_invoice(tenant_id: str, invoice_id: str, amount_cents: int) -> ChargeResult:\n"
            "    # Acquires distributed Redis lock billing_lock:{tenant_id}:{invoice_id} with 60s TTL.\n"
            "    # If Stripe call times out after Redis SET NX succeeds, exception handler skips UNLOCK\n"
            "    # when Redis pipeline raises PartialTimeoutError, leaving invoice stuck with\n"
            "    # 423 BILLING_DUP_CHARGE_LOCK for up to 60s or until manual key cleanup.\n"
            "    lock_key = f'billing_lock:{tenant_id}:{invoice_id}'\n"
            "    if not await redis.set(lock_key, '1', nx=True, ex=60):\n"
            "        raise BillingLockError('BILLING_DUP_CHARGE_LOCK', status=423)\n"
            "    return await stripe_client.create_charge(invoice_id, amount_cents)\n"
        ),
        metadata={"module": "billing", "owner": "team-payments"},
    ),
    # --- RECENT COMMITS / PRS ---
    KnowledgeDocument(
        doc_id="commit-pr-1842",
        source_type=SourceType.COMMIT,
        title="PR #1842: Count batch webhook/event payloads per item in rate limiter",
        file_path="git/commits/9a4f21c",
        content=(
            "Commit 9a4f21c (PR #1842) merged 14 hours ago by @alex-platform.\n"
            "Files changed: src/rate_limiter/sliding_window.py\n"
            "Summary: Changed /v2/events/batch metering from 1 unit/request to 1 unit per item in payload.\n"
            "Impact: High-throughput batch callers sending 100 events/request now consume 100x quota and may\n"
            "suddenly receive HTTP 429 RATE_LIMIT_BURST_EXCEEDED unless 'enterprise_batch_legacy_metering' flag is enabled."
        ),
        metadata={"pr": "1842", "sha": "9a4f21c", "hours_ago": 14},
    ),
    KnowledgeDocument(
        doc_id="commit-pr-1839",
        source_type=SourceType.COMMIT,
        title="PR #1839: Enforce strict raw UTF-8 byte hashing for webhook HMAC",
        file_path="git/commits/4e8b10a",
        content=(
            "Commit 4e8b10a (PR #1839) merged 2 days ago by @maya-integrations.\n"
            "Files changed: src/webhooks/hmac_verifier.py\n"
            "Summary: Removed fallback JSON canonicalization in verify_webhook_signature().\n"
            "Impact: Customers passing webhook payloads through Express bodyParser.json() or API gateways\n"
            "that alter whitespace/key order now fail with 401 WEBHOOK_SIG_MISMATCH."
        ),
        metadata={"pr": "1839", "sha": "4e8b10a", "hours_ago": 48},
    ),
    KnowledgeDocument(
        doc_id="commit-pr-1831",
        source_type=SourceType.COMMIT,
        title="PR #1831: Enable single-use rotating refresh tokens",
        file_path="git/commits/c71d09f",
        content=(
            "Commit c71d09f (PR #1831) merged 3 days ago by @sam-identity.\n"
            "Files changed: src/auth/oauth_token_exchange.py\n"
            "Summary: Enforced OAuth2 single-use refresh token rotation with family revocation on reuse.\n"
            "Impact: Older PulseFlow JS SDKs (< 2.4.1) without BroadcastChannel token-refresh lock trigger\n"
            "409 AUTH_REFRESH_RACE_409 when users open multiple browser tabs simultaneously."
        ),
        metadata={"pr": "1831", "sha": "c71d09f", "hours_ago": 72},
    ),
    KnowledgeDocument(
        doc_id="commit-pr-1820",
        source_type=SourceType.COMMIT,
        title="PR #1820: Enforce 30s gateway timeout on synchronous CSV exports",
        file_path="git/commits/1b2e44d",
        content=(
            "Commit 1b2e44d (PR #1820) merged 5 days ago by @priya-analytics.\n"
            "Files changed: src/exports/csv_streamer.py\n"
            "Summary: Capped synchronous POST /v2/exports/csv execution at 30 seconds to protect worker pool.\n"
            "Impact: Exports exceeding 50,000 rows require async_cursor=true; synchronous calls fail with 504 EXPORT_STREAM_504."
        ),
        metadata={"pr": "1820", "sha": "1b2e44d", "hours_ago": 120},
    ),
    # --- RUNBOOKS ---
    KnowledgeDocument(
        doc_id="runbook-webhook-401",
        source_type=SourceType.RUNBOOK,
        title="Runbook: Troubleshooting 401 WEBHOOK_SIG_MISMATCH",
        file_path="runbooks/webhook-signature-401.md",
        content=(
            "Symptom: Customer receives 401 WEBHOOK_SIG_MISMATCH or WEBHOOK_TIMESTAMP_SKEW.\n"
            "L1 Verified Workaround:\n"
            "1. Confirm the customer computes HMAC-SHA256 over '{X-Pulse-Timestamp}.{RAW_HTTP_BODY}' using raw bytes BEFORE JSON parsing.\n"
            "2. In Node/Express, mount `express.raw({ type: 'application/json' })` on the webhook route instead of `express.json()`.\n"
            "3. Verify server NTP clock drift is < 300s.\n"
            "Escalate to team-integrations ONLY if raw byte SHA256 matches locally and gateway still rejects."
        ),
        metadata={"category": "integrations", "resolution_type": "l1_workaround"},
    ),
    KnowledgeDocument(
        doc_id="runbook-rate-limit-429",
        source_type=SourceType.RUNBOOK,
        title="Runbook: Sudden 429 RATE_LIMIT_BURST_EXCEEDED on /v2/events/batch",
        file_path="runbooks/rate-limit-429-batch.md",
        content=(
            "Symptom: Enterprise tenant suddenly sees 429 RATE_LIMIT_BURST_EXCEEDED on /v2/events/batch after PR #1842.\n"
            "Action:\n"
            "1. Check if tenant uses /v2/events/batch with >25 events per call.\n"
            "2. Temporary L1 mitigation: advise reducing batch_size <= 25 and honoring Retry-After header.\n"
            "3. For Enterprise SLA tenants experiencing regression from PR #1842, ESCALATE to team-platform (ENG-419)\n"
            "   to enable feature flag 'enterprise_batch_legacy_metering' immediately."
        ),
        metadata={"category": "gateway", "resolution_type": "eng_escalation"},
    ),
    KnowledgeDocument(
        doc_id="runbook-csv-export-504",
        source_type=SourceType.RUNBOOK,
        title="Runbook: Resolving 504 EXPORT_STREAM_504 on Large CSV Exports",
        file_path="runbooks/csv-export-timeout.md",
        content=(
            "Symptom: POST /v2/exports/csv returns 504 EXPORT_STREAM_504 when exporting large date ranges (>50k rows).\n"
            "L1 Verified Workaround (No Engineering Escalation Needed):\n"
            "Instruct the customer to pass `async_cursor: true` in the request JSON payload and poll GET /v2/exports/jobs/{job_id}\n"
            "(or listen for `export.completed` webhook) to download the signed S3 CSV URL."
        ),
        metadata={"category": "exports", "resolution_type": "l1_workaround"},
    ),
    KnowledgeDocument(
        doc_id="runbook-oauth-409",
        source_type=SourceType.RUNBOOK,
        title="Runbook: 409 AUTH_REFRESH_RACE_409 Multi-Tab Logout",
        file_path="runbooks/oauth-concurrent-refresh.md",
        content=(
            "Symptom: Users randomly logged out with 409 AUTH_REFRESH_RACE_409 when opening multiple browser tabs.\n"
            "Diagnosis: Known interaction with PR #1831 single-use refresh tokens and PulseFlow JS SDK < 2.4.1.\n"
            "Resolution:\n"
            "1. If customer is on SDK < 2.4.1, L1 workaround is upgrading `@pulseflow/sdk` to >= 2.4.1 (adds BroadcastChannel lock).\n"
            "2. If customer is ALREADY on SDK >= 2.4.1, escalate to team-identity under ENG-412 with browser network HAR."
        ),
        metadata={"category": "auth", "resolution_type": "conditional"},
    ),
    # --- KNOWN ISSUES ---
    KnowledgeDocument(
        doc_id="issue-eng-419",
        source_type=SourceType.KNOWN_ISSUE,
        title="ENG-419: Batch endpoint metering regression breaks high-volume Enterprise callers",
        file_path="linear/ENG-419",
        content=(
            "Linear Issue ENG-419 | Status: In Progress | Priority: Urgent | Owner: team-platform.\n"
            "Caused by PR #1842 (9a4f21c). Enterprise tenants sending batch payloads on /v2/events/batch hit 429 RATE_LIMIT_BURST_EXCEEDED.\n"
            "Fix in review; immediate mitigation requires platform engineer to toggle 'enterprise_batch_legacy_metering' flag for affected tenant_id."
        ),
        metadata={"issue_id": "ENG-419", "severity": "SEV-2", "status": "In Progress"},
    ),
    KnowledgeDocument(
        doc_id="issue-eng-412",
        source_type=SourceType.KNOWN_ISSUE,
        title="ENG-412: Refresh token family revocation on concurrent SPA tab refresh",
        file_path="linear/ENG-412",
        content=(
            "Linear Issue ENG-412 | Status: Open | Priority: High | Owner: team-identity.\n"
            "Triggered by PR #1831 (c71d09f). Customers on @pulseflow/sdk < 2.4.1 hit 409 AUTH_REFRESH_RACE_409 across concurrent tabs.\n"
            "Workaround: Upgrade @pulseflow/sdk to >= 2.4.1. Escalate only if reproducible on >= 2.4.1."
        ),
        metadata={"issue_id": "ENG-412", "severity": "SEV-3", "status": "Open"},
    ),
    KnowledgeDocument(
        doc_id="issue-eng-405",
        source_type=SourceType.KNOWN_ISSUE,
        title="ENG-405: 423 BILLING_DUP_CHARGE_LOCK stuck after Stripe/Redis partial timeout",
        file_path="linear/ENG-405",
        content=(
            "Linear Issue ENG-405 | Status: Open | Priority: High | Owner: team-payments.\n"
            "In src/billing/idempotency.py, if Stripe charge times out and Redis pipeline fails during cleanup,\n"
            "invoice remains locked with HTTP 423 BILLING_DUP_CHARGE_LOCK. Requires team-payments verification before clearing lock key."
        ),
        metadata={"issue_id": "ENG-405", "severity": "SEV-2", "status": "Open"},
    ),
]


SAMPLE_TICKETS: list[TicketInput] = [
    TicketInput(
        ticket_id="ZD-9041",
        subject="Sudden 429 RATE_LIMIT_BURST_EXCEEDED errors on /v2/events/batch since last night",
        body=(
            "Our production ingestion pipeline has been sending 100 events per batch to POST /v2/events/batch "
            "every 15 seconds for months without issues. Starting ~12 hours ago, every request is failing with "
            "HTTP 429 RATE_LIMIT_BURST_EXCEEDED and Retry-After: 18. We are an Enterprise SLA customer and our "
            "webhook backlog is growing rapidly."
        ),
        customer_tier="enterprise",
        tenant_id="acme-fintech",
        error_logs="POST /v2/events/batch -> 429 {\"error\": \"RATE_LIMIT_BURST_EXCEEDED\", \"retry_after\": 18}",
    ),
    TicketInput(
        ticket_id="ZD-9042",
        subject="CSV export endpoint timing out with 504 on monthly audit report",
        body=(
            "When our finance team triggers POST /v2/exports/csv for the last 90 days (~120,000 event rows), "
            "the request hangs for 30 seconds and fails with 504 EXPORT_STREAM_504. Smaller 7-day exports work fine."
        ),
        customer_tier="pro",
        tenant_id="northstar-retail",
        error_logs="POST /v2/exports/csv -> 504 Gateway Timeout (EXPORT_STREAM_504)",
    ),
    TicketInput(
        ticket_id="ZD-9043",
        subject="Webhooks failing with 401 WEBHOOK_SIG_MISMATCH after upgrading our Express server",
        body=(
            "We verified our webhook secret in the dashboard, yet every incoming event verification returns "
            "401 WEBHOOK_SIG_MISMATCH. We are running Node.js Express with `app.use(express.json())` globally "
            "and passing `JSON.stringify(req.body)` into our HMAC verifier."
        ),
        customer_tier="growth",
        tenant_id="velocity-ops",
        error_logs="401 Unauthorized: WEBHOOK_SIG_MISMATCH on /webhooks/pulseflow",
    ),
    TicketInput(
        ticket_id="ZD-9044",
        subject="Dashboard keeps logging users out randomly",
        body=(
            "A few of our team members say the app kicks them back to the login screen while working in the dashboard. "
            "Can you fix this ASAP? Not sure which version or browser they are using."
        ),
        customer_tier="enterprise",
        tenant_id="cobalt-health",
        error_logs="",
    ),
    TicketInput(
        ticket_id="ZD-9045",
        subject="Customer invoice stuck with 423 BILLING_DUP_CHARGE_LOCK",
        body=(
            "Attempted to process monthly renewal invoice inv_88412 for tenant globex-corp. First attempt timed out "
            "waiting on payment gateway, and all subsequent retries over the last 45 seconds fail with HTTP 423 "
            "BILLING_DUP_CHARGE_LOCK."
        ),
        customer_tier="enterprise",
        tenant_id="globex-corp",
        error_logs="POST /v2/billing/charge -> 423 {\"code\": \"BILLING_DUP_CHARGE_LOCK\", \"invoice_id\": \"inv_88412\"}",
    ),
]
