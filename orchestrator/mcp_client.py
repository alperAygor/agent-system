"""
MCP client for orchestrator — filesystem + GitHub tool calls.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

MCP_URL = os.getenv("MCP_GATEWAY_URL", "http://127.0.0.1:8100")
MCP_KEY = os.getenv("MCP_GATEWAY_API_KEY", "")


class MCPClient:
    def __init__(self, base_url: str = MCP_URL, api_key: str = MCP_KEY):
        self.base_url = base_url.rstrip("/")
        self.headers = {"X-Api-Key": api_key} if api_key else {}

    async def write_file(self, path: str, content: str, workspace: str = "factory") -> dict:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{self.base_url}/mcp/filesystem/write_file",
                headers=self.headers,
                json={"path": path, "content": content, "workspace": workspace},
            )
            resp.raise_for_status()
            return resp.json()

    async def read_file(self, path: str, workspace: str = "factory") -> dict:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{self.base_url}/mcp/filesystem/read_file",
                headers=self.headers,
                json={"path": path, "workspace": workspace},
            )
            resp.raise_for_status()
            return resp.json()

    async def list_directory(self, path: str = ".", recursive: bool = False) -> dict:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{self.base_url}/mcp/filesystem/list_directory",
                headers=self.headers,
                json={"path": path, "recursive": recursive},
            )
            resp.raise_for_status()
            return resp.json()

    async def batch_write_run(self, run_id: str, files: list[dict[str, str]]) -> dict:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{self.base_url}/mcp/batch_write_run",
                headers=self.headers,
                json={"run_id": run_id, "files": files},
            )
            resp.raise_for_status()
            return resp.json()

    async def create_branch(self, branch: str, from_branch: str = "main") -> dict:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{self.base_url}/mcp/github/create_branch",
                headers=self.headers,
                json={"branch": branch, "from_branch": from_branch},
            )
            resp.raise_for_status()
            return resp.json()

    async def push_to_github(
        self,
        files: list[dict[str, str]],
        branch: str,
        commit_message: str,
        create_branch_first: bool = True,
    ) -> dict[str, Any]:
        if create_branch_first:
            try:
                await self.create_branch(branch)
            except httpx.HTTPStatusError:
                pass
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{self.base_url}/mcp/github/push_files",
                headers=self.headers,
                json={"branch": branch, "files": files, "commit_message": commit_message},
            )
            resp.raise_for_status()
            return resp.json()
