from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_api_end_to_end_triage_and_evals():
    settings = Settings(environment="test", llm_provider="mock")
    app = create_app(settings=settings, in_memory=True)

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["indexed_documents"] >= 15

        samples = client.get("/api/sample-tickets").json()
        assert len(samples) >= 5

        search_res = client.post(
            "/api/knowledge/search",
            json={"query": "EXPORT_STREAM_504 async_cursor", "top_k": 3},
        )
        assert search_res.status_code == 200
        assert len(search_res.json()["results"]) > 0

        triage_res = client.post("/api/triage", json=samples[1])
        assert triage_res.status_code == 200
        run_data = triage_res.json()
        run_id = run_data["run_id"]
        assert run_data["status"] == "pending_review"
        assert run_data["triage_packet"]["decision"] == "l1_workaround"

        resolve_res = client.post(
            f"/api/triage/runs/{run_id}/resolve",
            json={"action": "approved", "reviewer": "qa-lead", "notes": "LGTM"},
        )
        assert resolve_res.status_code == 200
        assert resolve_res.json()["status"] == "approved"

        metrics = client.get("/api/metrics").json()
        assert metrics["total_runs"] == 1
        assert metrics["approved"] == 1

        eval_res = client.post("/api/evals/run")
        assert eval_res.status_code == 200
        summary = eval_res.json()["summary"]
        assert summary["routing_accuracy"] == 1.0
        assert summary["mean_groundedness"] >= 0.85


def test_api_triage_sse_stream():
    settings = Settings(environment="test", llm_provider="mock")
    app = create_app(settings=settings, in_memory=True)

    with TestClient(app) as client:
        samples = client.get("/api/sample-tickets").json()
        with client.stream("POST", "/api/triage/stream", json=samples[0]) as resp:
            assert resp.status_code == 200
            events = []
            for line in resp.iter_lines():
                if line.startswith("data: "):
                    events.append(line[6:])

        assert any('"event": "started"' in e for e in events)
        assert any('"event": "node_update"' in e for e in events)
        assert any('"event": "completed"' in e for e in events)
