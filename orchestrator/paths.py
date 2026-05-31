"""Centralized path constants for factory data."""

from __future__ import annotations

import os
from pathlib import Path

FACTORY_ROOT = Path(os.getenv("FACTORY_ROOT", "/opt/hackathon-factory"))
FACTORY_DATA = Path(os.getenv("FACTORY_DATA", str(FACTORY_ROOT / "data")))

# Docker sandbox/MCP use /factory-data; host uses FACTORY_ROOT/data
if Path("/factory-data").exists() and os.getenv("FACTORY_DATA") is None:
    FACTORY_DATA = Path("/factory-data")

DATA_DIR = FACTORY_DATA
UPLOADS = DATA_DIR / "uploads"
OUTPUTS = DATA_DIR / "outputs"
KNOWLEDGE = DATA_DIR / "knowledge"
JOBS_DIR = DATA_DIR / "jobs"
RAG_INDEX_DIR = DATA_DIR / "rag_index"
MCP_WORKSPACE = DATA_DIR / "outputs" / "mcp_workspace"


def run_output_dir(run_id: str) -> Path:
    return OUTPUTS / run_id


def run_png_dir(run_id: str) -> Path:
    return run_output_dir(run_id) / "png"


def mcp_relative(path: str) -> str:
    """Path relative to MCP root (/factory-data)."""
    return path.lstrip("/").removeprefix("factory-data/")
