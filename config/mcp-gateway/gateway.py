"""
MCP Gateway — HTTP bridge implementing Filesystem + GitHub MCP tool surfaces.
Compatible with Dify custom tools and orchestrator direct calls.
"""

from __future__ import annotations

import base64
import hashlib
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

MCP_ROOT = Path(os.getenv("MCP_ROOT", "/factory-data")).resolve()
MCP_WORKSPACE = Path(os.getenv("MCP_WORKSPACE", "/mcp-workspace")).resolve()
MCP_API_KEY = os.getenv("MCP_API_KEY", "")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_OWNER = os.getenv("GITHUB_OWNER", "")
GITHUB_REPO = os.getenv("GITHUB_REPO", "hackathon-factory-output")
GITHUB_BRANCH = os.getenv("GITHUB_DEFAULT_BRANCH", "main")
ALLOWED_EXT = set(
    os.getenv("ALLOWED_WRITE_EXTENSIONS", ".py,.pptx,.png,.csv,.json,.md,.txt,.xlsx").split(",")
)

app = FastAPI(title="Hackathon Factory MCP Gateway", version="3.0.0")

for p in (MCP_ROOT, MCP_WORKSPACE):
    p.mkdir(parents=True, exist_ok=True)


def verify_api_key(x_api_key: str = Header(default="", alias="X-Api-Key")) -> None:
    if MCP_API_KEY and x_api_key != MCP_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid MCP API key")


def _resolve_path(relative: str, workspace: str = "factory") -> Path:
    base = MCP_WORKSPACE if workspace == "workspace" else MCP_ROOT
    target = (base / relative.lstrip("/")).resolve()
    if not str(target).startswith(str(base)):
        raise HTTPException(status_code=403, detail="Path traversal denied")
    return target


def _check_write_ext(path: Path) -> None:
    if path.suffix and path.suffix not in ALLOWED_EXT:
        raise HTTPException(status_code=403, detail=f"Extension {path.suffix} not allowed")


# ---------------------------------------------------------------------------
# Filesystem MCP Tools
# ---------------------------------------------------------------------------

class FsReadRequest(BaseModel):
    path: str
    workspace: str = "factory"


class FsWriteRequest(BaseModel):
    path: str
    content: str
    workspace: str = "factory"
    encoding: str = "utf-8"


class FsListRequest(BaseModel):
    path: str = "."
    workspace: str = "factory"
    recursive: bool = False


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "mcp_root": str(MCP_ROOT),
        "mcp_workspace": str(MCP_WORKSPACE),
        "github_configured": bool(GITHUB_TOKEN and GITHUB_OWNER),
    }


@app.get("/mcp/servers")
async def list_servers(_: None = Depends(verify_api_key)):
    return {
        "servers": [
            {
                "name": "filesystem",
                "tools": ["read_file", "write_file", "list_directory", "create_directory", "move_file"],
            },
            {
                "name": "github",
                "tools": ["create_branch", "push_files", "create_pull_request", "get_file_contents"],
                "enabled": bool(GITHUB_TOKEN),
            },
        ]
    }


@app.post("/mcp/filesystem/read_file")
async def fs_read_file(req: FsReadRequest, _: None = Depends(verify_api_key)):
    path = _resolve_path(req.path, req.workspace)
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {req.path}")
    content = path.read_text(encoding="utf-8", errors="replace")
    return {"path": str(path), "content": content, "size_bytes": path.stat().st_size}


@app.post("/mcp/filesystem/write_file")
async def fs_write_file(req: FsWriteRequest, _: None = Depends(verify_api_key)):
    path = _resolve_path(req.path, req.workspace)
    _check_write_ext(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(req.content, encoding=req.encoding)
    return {"path": str(path), "written_bytes": path.stat().st_size, "success": True}


@app.post("/mcp/filesystem/list_directory")
async def fs_list_directory(req: FsListRequest, _: None = Depends(verify_api_key)):
    path = _resolve_path(req.path, req.workspace)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Directory not found: {req.path}")

    entries: list[dict[str, Any]] = []
    iterator = path.rglob("*") if req.recursive else path.iterdir()
    for item in iterator:
        rel = str(item.relative_to(path if path.is_dir() else path.parent))
        entries.append({
            "name": item.name,
            "relative_path": rel,
            "is_directory": item.is_dir(),
            "size_bytes": item.stat().st_size if item.is_file() else 0,
        })
    return {"path": str(path), "entries": entries, "count": len(entries)}


class FsMkdirRequest(BaseModel):
    path: str
    workspace: str = "factory"


@app.post("/mcp/filesystem/create_directory")
async def fs_create_directory(req: FsMkdirRequest, _: None = Depends(verify_api_key)):
    path = _resolve_path(req.path, req.workspace)
    path.mkdir(parents=True, exist_ok=True)
    return {"path": str(path), "success": True}


class FsMoveRequest(BaseModel):
    source: str
    destination: str
    workspace: str = "factory"


@app.post("/mcp/filesystem/move_file")
async def fs_move_file(req: FsMoveRequest, _: None = Depends(verify_api_key)):
    src = _resolve_path(req.source, req.workspace)
    dst = _resolve_path(req.destination, req.workspace)
    _check_write_ext(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)
    return {"source": str(src), "destination": str(dst), "success": True}


# ---------------------------------------------------------------------------
# GitHub MCP Tools
# ---------------------------------------------------------------------------

class GitHubPushRequest(BaseModel):
    branch: str = GITHUB_BRANCH
    files: list[dict[str, str]] = Field(..., description="List of {path, content}")
    commit_message: str = "Automated hackathon factory output"


class GitHubBranchRequest(BaseModel):
    branch: str
    from_branch: str = GITHUB_BRANCH


class GitHubPRRequest(BaseModel):
    title: str
    body: str
    head: str
    base: str = GITHUB_BRANCH


def _github_headers() -> dict[str, str]:
    if not GITHUB_TOKEN:
        raise HTTPException(status_code=503, detail="GITHUB_TOKEN not configured")
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


@app.post("/mcp/github/create_branch")
async def github_create_branch(req: GitHubBranchRequest, _: None = Depends(verify_api_key)):
    if not GITHUB_OWNER:
        raise HTTPException(status_code=503, detail="GITHUB_OWNER not configured")
    async with httpx.AsyncClient(timeout=30.0) as client:
        ref_resp = await client.get(
            f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/git/ref/heads/{req.from_branch}",
            headers=_github_headers(),
        )
        ref_resp.raise_for_status()
        sha = ref_resp.json()["object"]["sha"]
        create = await client.post(
            f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/git/refs",
            headers=_github_headers(),
            json={"ref": f"refs/heads/{req.branch}", "sha": sha},
        )
        if create.status_code not in (201, 422):
            create.raise_for_status()
    return {"branch": req.branch, "from": req.from_branch, "success": True}


@app.post("/mcp/github/push_files")
async def github_push_files(req: GitHubPushRequest, _: None = Depends(verify_api_key)):
    if not GITHUB_OWNER:
        raise HTTPException(status_code=503, detail="GITHUB_OWNER not configured")
    results: list[dict] = []
    async with httpx.AsyncClient(timeout=60.0) as client:
        for f in req.files:
            path = f["path"].lstrip("/")
            if f.get("encoding") == "base64":
                content_b64 = f["content"]
            else:
                content_b64 = base64.b64encode(f["content"].encode()).decode()
            resp = await client.put(
                f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/contents/{path}",
                headers=_github_headers(),
                json={
                    "message": req.commit_message,
                    "content": content_b64,
                    "branch": req.branch,
                },
            )
            resp.raise_for_status()
            results.append({"path": path, "sha": resp.json()["content"]["sha"]})
    return {"branch": req.branch, "files_pushed": len(results), "results": results}


@app.post("/mcp/github/create_pull_request")
async def github_create_pr(req: GitHubPRRequest, _: None = Depends(verify_api_key)):
    if not GITHUB_OWNER:
        raise HTTPException(status_code=503, detail="GITHUB_OWNER not configured")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/pulls",
            headers=_github_headers(),
            json={"title": req.title, "body": req.body, "head": req.head, "base": req.base},
        )
        resp.raise_for_status()
        data = resp.json()
    return {"pr_number": data["number"], "url": data["html_url"], "success": True}


@app.get("/mcp/github/get_file_contents")
async def github_get_file(path: str, branch: str = GITHUB_BRANCH, _: None = Depends(verify_api_key)):
    if not GITHUB_OWNER:
        raise HTTPException(status_code=503, detail="GITHUB_OWNER not configured")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/contents/{path.lstrip('/')}",
            headers=_github_headers(),
            params={"ref": branch},
        )
        resp.raise_for_status()
        data = resp.json()
    content = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
    return {"path": path, "branch": branch, "content": content, "sha": data["sha"]}


# ---------------------------------------------------------------------------
# Convenience: batch write outputs from Agent 3
# ---------------------------------------------------------------------------

class BatchWriteRequest(BaseModel):
    run_id: str
    files: list[dict[str, str]]


@app.post("/mcp/batch_write_run")
async def batch_write_run(req: BatchWriteRequest, _: None = Depends(verify_api_key)):
    run_dir = MCP_ROOT / "outputs" / req.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for f in req.files:
        rel = f["path"].lstrip("/")
        target = _resolve_path(f"outputs/{req.run_id}/{rel}")
        _check_write_ext(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if f.get("encoding") == "base64":
            target.write_bytes(base64.b64decode(f["content"]))
        else:
            target.write_text(f["content"], encoding="utf-8")
        written.append(str(target))
    return {"run_id": req.run_id, "written": written, "count": len(written)}
