from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx

from app.models import KnowledgeDocument, SourceType
from app.rag.ingest import ingest_documents
from app.rag.store import HybridRAGStore

GITHUB_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
GITHUB_HTTPS_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)

IGNORED_DIRS = {
    ".git",
    ".github",
    ".venv",
    "venv",
    "node_modules",
    ".next",
    "dist",
    "build",
    "out",
    "__pycache__",
    ".pytest_cache",
    "coverage",
    "vendor",
}

CODE_EXTENSIONS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".rb",
    ".sql",
    ".yaml",
    ".yml",
    ".toml",
}
DOC_EXTENSIONS = {".md", ".mdx", ".rst"}
MAX_FILE_BYTES = 60_000


def parse_github_repo(repo_url: str) -> tuple[str, str]:
    """Validate and normalize a GitHub repo input into (owner/repo, clone_url)."""
    raw = repo_url.strip()
    if GITHUB_SLUG_RE.match(raw):
        slug = raw
    else:
        match = GITHUB_HTTPS_RE.match(raw)
        if not match:
            raise ValueError(
                "Invalid GitHub repository. Provide 'owner/repo' or 'https://github.com/owner/repo'."
            )
        slug = match.group(1)

    if ".." in slug:
        raise ValueError("Invalid repository path.")
    return slug, f"https://github.com/{slug}.git"


def _collect_repo_files(repo_root: Path, slug: str, max_files: int) -> list[KnowledgeDocument]:
    candidates: list[tuple[int, Path]] = []
    for root, dirs, files in os.walk(repo_root):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith("."))
        for fname in sorted(files):
            fpath = Path(root) / fname
            ext = fpath.suffix.lower()
            if ext not in CODE_EXTENSIONS and ext not in DOC_EXTENSIONS:
                continue
            if fname in {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "uv.lock"}:
                continue
            try:
                size = fpath.stat().st_size
            except OSError:
                continue
            if size == 0 or size > MAX_FILE_BYTES:
                continue
            # Prioritize source code files before markdown docs
            priority = 0 if ext in CODE_EXTENSIONS else 1
            candidates.append((priority, fpath))

    candidates.sort(key=lambda item: (item[0], str(item[1])))
    docs: list[KnowledgeDocument] = []
    for _, fpath in candidates[:max_files]:
        rel = fpath.relative_to(repo_root).as_posix()
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if not text:
            continue

        ext = fpath.suffix.lower()
        is_doc = ext in DOC_EXTENSIONS or "runbook" in rel.lower() or rel.lower().startswith("docs/")
        source_type = SourceType.RUNBOOK if is_doc else SourceType.CODE
        safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "-", f"{slug}:{rel}")
        docs.append(
            KnowledgeDocument(
                doc_id=f"gh-file-{safe_id}",
                source_type=source_type,
                title=f"{slug}: {rel}",
                file_path=rel,
                content=text,
                metadata={"repo": slug, "origin": "github"},
            )
        )
    return docs


def _collect_git_commits(repo_root: Path, slug: str, max_commits: int) -> list[KnowledgeDocument]:
    if max_commits <= 0:
        return []
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(repo_root),
            "log",
            f"-n{max_commits}",
            "--stat",
            "--pretty=format:===COMMIT===%H%nAuthor:%an%nDate:%ar%nSubject:%s%nBody:%b%nFiles:",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []

    docs: list[KnowledgeDocument] = []
    for block in proc.stdout.split("===COMMIT==="):
        block = block.strip()
        if not block:
            continue
        lines = block.splitlines()
        sha = lines[0].strip()
        subject_line = next((l for l in lines if l.startswith("Subject:")), "Subject: (no subject)")
        subject = subject_line.replace("Subject:", "", 1).strip()
        docs.append(
            KnowledgeDocument(
                doc_id=f"gh-commit-{slug.replace('/', '-')}-{sha[:7]}",
                source_type=SourceType.COMMIT,
                title=f"Commit {sha[:7]} ({slug}): {subject}",
                file_path=f"git/commits/{sha[:7]}",
                content="\n".join(lines[1:]),
                metadata={"repo": slug, "sha": sha[:7], "origin": "github"},
            )
        )
    return docs


def _fetch_github_prs(slug: str, max_prs: int) -> list[KnowledgeDocument]:
    if max_prs <= 0:
        return []
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "TriageSwarm/0.1",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        with httpx.Client(timeout=8.0) as client:
            resp = client.get(
                f"https://api.github.com/repos/{slug}/pulls",
                params={"state": "all", "sort": "updated", "direction": "desc", "per_page": max_prs},
                headers=headers,
            )
            if resp.status_code != 200:
                return []
            pulls = resp.json()
    except Exception:
        return []

    docs: list[KnowledgeDocument] = []
    for pr in pulls:
        num = pr.get("number")
        title = pr.get("title") or ""
        state = pr.get("state") or "open"
        body = (pr.get("body") or "")[:1200]
        user = (pr.get("user") or {}).get("login") or "unknown"
        url = pr.get("html_url") or ""
        docs.append(
            KnowledgeDocument(
                doc_id=f"gh-pr-{slug.replace('/', '-')}-{num}",
                source_type=SourceType.COMMIT,
                title=f"PR #{num} [{state}] ({slug}): {title}",
                file_path=f"github/pulls/{num}",
                content=f"Author: @{user} | State: {state} | URL: {url}\n\n{title}\n\n{body}".strip(),
                metadata={"repo": slug, "pr": str(num), "state": state, "origin": "github"},
            )
        )
    return docs


def ingest_local_git_repo(
    store: HybridRAGStore,
    repo_root: Path,
    slug: str,
    *,
    max_files: int = 40,
    max_commits: int = 15,
    pr_docs: list[KnowledgeDocument] | None = None,
    clear_existing: bool = False,
) -> dict[str, Any]:
    """Index files, git commits, and optional PR docs from a local git working tree."""
    if clear_existing:
        store.clear()

    file_docs = _collect_repo_files(repo_root, slug, max_files=max_files)
    commit_docs = _collect_git_commits(repo_root, slug, max_commits=max_commits)
    prs = pr_docs or []

    all_docs = file_docs + commit_docs + prs
    chunks_indexed = ingest_documents(store, all_docs)
    return {
        "repo": slug,
        "files_indexed": len(file_docs),
        "commits_indexed": len(commit_docs),
        "prs_indexed": len(prs),
        "chunks_indexed": chunks_indexed,
        "total_indexed": store.count(),
    }


def ingest_github_repo(
    store: HybridRAGStore,
    repo_url: str,
    *,
    branch: str | None = None,
    max_files: int = 40,
    max_commits: int = 15,
    max_prs: int = 10,
    clear_existing: bool = False,
) -> dict[str, Any]:
    """Shallow-clone a public GitHub repo, fetch recent PRs/commits, and index into Hybrid RAG."""
    slug, clone_url = parse_github_repo(repo_url)
    depth = max(1, min(max_commits, 50))

    with tempfile.TemporaryDirectory(prefix="triage_gh_") as tmp_dir:
        target = Path(tmp_dir) / "repo"
        cmd = ["git", "clone", "--depth", str(depth)]
        if branch and branch.strip():
            cmd.extend(["--branch", branch.strip()])
        cmd.extend([clone_url, str(target)])

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "git clone failed").strip()
            raise RuntimeError(f"Failed to clone '{slug}': {err[:300]}")

        pr_docs = _fetch_github_prs(slug, max_prs=max_prs)
        return ingest_local_git_repo(
            store=store,
            repo_root=target,
            slug=slug,
            max_files=max_files,
            max_commits=max_commits,
            pr_docs=pr_docs,
            clear_existing=clear_existing,
        )
