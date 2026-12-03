from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from app.config import Settings, get_settings
from app.models import (
    ApprovalStatus,
    CriticVerdict,
    ParsedPayload,
    TicketInput,
    TriagePacket,
    TriageRunRecord,
)


class TriageRepository:
    """SQLite persistence layer for triage runs, traces, and HITL audit history."""

    def __init__(self, db_path: str | None = None, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        path = db_path or self.settings.resolved_sqlite_path()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS triage_runs (
                run_id TEXT PRIMARY KEY,
                ticket_id TEXT NOT NULL,
                status TEXT NOT NULL,
                provider_used TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self.conn.commit()

    def save_run(self, record: TriageRunRecord) -> TriageRunRecord:
        record.updated_at = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """
            INSERT INTO triage_runs (run_id, ticket_id, status, provider_used, payload_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                status=excluded.status,
                provider_used=excluded.provider_used,
                payload_json=excluded.payload_json,
                updated_at=excluded.updated_at
            """,
            (
                record.run_id,
                record.ticket.ticket_id or "",
                record.status.value,
                record.provider_used,
                record.model_dump_json(),
                record.created_at,
                record.updated_at,
            ),
        )
        self.conn.commit()
        return record

    def get_run(self, run_id: str) -> TriageRunRecord | None:
        row = self.conn.execute(
            "SELECT payload_json FROM triage_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if not row:
            return None
        return TriageRunRecord.model_validate_json(row["payload_json"])

    def list_runs(self, limit: int = 50) -> list[TriageRunRecord]:
        rows = self.conn.execute(
            "SELECT payload_json FROM triage_runs ORDER BY updated_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [TriageRunRecord.model_validate_json(r["payload_json"]) for r in rows]

    def metrics(self) -> dict[str, Any]:
        runs = self.list_runs(limit=500)
        total = len(runs)
        if total == 0:
            return {
                "total_runs": 0,
                "pending_review": 0,
                "approved": 0,
                "rejected": 0,
                "avg_groundedness": 0.0,
                "avg_tokens": 0,
                "l1_deflection_rate": 0.0,
            }
        pending = sum(1 for r in runs if r.status == ApprovalStatus.PENDING_REVIEW)
        approved = sum(
            1 for r in runs if r.status in (ApprovalStatus.APPROVED, ApprovalStatus.EDITED_AND_APPROVED)
        )
        rejected = sum(1 for r in runs if r.status == ApprovalStatus.REJECTED)
        grounded_scores = [r.critic_verdict.groundedness_score for r in runs if r.critic_verdict]
        l1_count = sum(
            1
            for r in runs
            if r.triage_packet and r.triage_packet.decision.value == "l1_workaround"
        )
        return {
            "total_runs": total,
            "pending_review": pending,
            "approved": approved,
            "rejected": rejected,
            "avg_groundedness": round(sum(grounded_scores) / max(len(grounded_scores), 1), 3),
            "avg_tokens": int(sum(r.total_tokens for r in runs) / total),
            "l1_deflection_rate": round(l1_count / total, 3),
        }

    @staticmethod
    def record_from_state(state: dict[str, Any], provider_used: str) -> TriageRunRecord:
        return TriageRunRecord(
            run_id=state["run_id"],
            ticket=TicketInput(**state["ticket"]),
            status=ApprovalStatus(state.get("approval_status", ApprovalStatus.PENDING_REVIEW.value)),
            provider_used=provider_used,
            parsed_payload=ParsedPayload(**state["parsed_payload"]) if state.get("parsed_payload") else None,
            triage_packet=TriagePacket(**state["triage_packet"]) if state.get("triage_packet") else None,
            critic_verdict=CriticVerdict(**state["critic_verdict"]) if state.get("critic_verdict") else None,
            traces=state.get("traces", []),
            total_tokens=state.get("total_tokens", 0),
            step_count=state.get("step_count", 0),
            revision_count=state.get("revision_count", 0),
            circuit_breaker_triggered=state.get("circuit_breaker_triggered", False),
            human_reviewer=state.get("human_reviewer"),
            human_notes=state.get("human_notes"),
        )

    def close(self) -> None:
        self.conn.close()
