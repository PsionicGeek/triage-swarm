from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import SourceType
from app.rag.github_ingest import ingest_local_git_repo, parse_github_repo
from app.rag.store import HybridRAGStore


def test_parse_github_repo_validation():
    slug, url = parse_github_repo("tiangolo/fastapi")
    assert slug == "tiangolo/fastapi"
    assert url == "https://github.com/tiangolo/fastapi.git"

    slug2, url2 = parse_github_repo("https://github.com/langchain-ai/langgraph.git/")
    assert slug2 == "langchain-ai/langgraph"
    assert url2 == "https://github.com/langchain-ai/langgraph.git"

    for bad in ("file:///etc/passwd", "https://gitlab.com/a/b", "../secret/repo", "rm -rf /"):
        with pytest.raises(ValueError):
            parse_github_repo(bad)


def test_ingest_local_git_repo_indexes_files_and_commits(tmp_path: Path):
    repo_dir = tmp_path / "sample-repo"
    repo_dir.mkdir()
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo_dir, check=True)

    src_dir = repo_dir / "src"
    src_dir.mkdir()
    (src_dir / "payment_retry.py").write_text(
        "def retry_payment(tx_id: str):\n    # Fixes PAYMENT_GATEWAY_502 circuit reset\n    return True\n",
        encoding="utf-8",
    )
    (repo_dir / "RUNBOOK.md").write_text(
        "# Payment Retry Runbook\nWhen seeing PAYMENT_GATEWAY_502, verify circuit reset.\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "commit", "-m", "fix: handle PAYMENT_GATEWAY_502 retry backoff"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )

    store = HybridRAGStore(settings=Settings(environment="test"), in_memory=True)
    summary = ingest_local_git_repo(store, repo_dir, "acme/payments", max_files=10, max_commits=5)

    assert summary["files_indexed"] == 2
    assert summary["commits_indexed"] == 1
    assert summary["total_indexed"] == 3

    code_hits = store.search("PAYMENT_GATEWAY_502", top_k=3, source_types=[SourceType.CODE])
    assert any("payment_retry.py" in h.file_path for h in code_hits)

    commit_hits = store.search("PAYMENT_GATEWAY_502", top_k=3, source_types=[SourceType.COMMIT])
    assert any("PAYMENT_GATEWAY_502" in h.title for h in commit_hits)


def test_api_ingest_repo_endpoint(monkeypatch, tmp_path: Path):
    repo_dir = tmp_path / "api-repo"
    repo_dir.mkdir()
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo_dir, check=True)
    (repo_dir / "worker.py").write_text("def run_worker():\n    return 'QUEUE_STALL_901'\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "feat: add QUEUE_STALL_901 alert"], cwd=repo_dir, check=True, capture_output=True)

    def fake_ingest_github_repo(store, repo_url, **kwargs):
        parse_github_repo(repo_url)
        return ingest_local_git_repo(
            store,
            repo_dir,
            "acme/worker",
            max_files=kwargs.get("max_files", 40),
            max_commits=kwargs.get("max_commits", 15),
            clear_existing=kwargs.get("clear_existing", False),
        )

    import app.main as main_mod

    monkeypatch.setattr(main_mod, "ingest_github_repo", fake_ingest_github_repo)

    settings = Settings(environment="test", llm_provider="mock")
    app = create_app(settings=settings, in_memory=True)

    with TestClient(app) as client:
        bad_res = client.post(
            "/api/knowledge/ingest-repo",
            json={"repo_url": "file:///etc/passwd"},
        )
        assert bad_res.status_code == 400

        ok_res = client.post(
            "/api/knowledge/ingest-repo",
            json={"repo_url": "acme/worker", "clear_existing": True},
        )
        assert ok_res.status_code == 200
        body = ok_res.json()
        assert body["files_indexed"] == 1
        assert body["commits_indexed"] == 1
        assert body["total_indexed"] == 2
