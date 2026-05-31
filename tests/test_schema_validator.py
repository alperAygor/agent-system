"""Tests for schema_validator module."""

import json
import sys
from pathlib import Path

ORCH = Path(__file__).resolve().parent.parent / "orchestrator"
sys.path.insert(0, str(ORCH))

from schema_validator import parse_json_response, validate_phase_output  # noqa: E402
from vram_manager import AgentPhase  # noqa: E402


def test_parse_json_strips_fence():
    raw = '```json\n{"a": 1}\n```'
    assert parse_json_response(raw) == {"a": 1}


def test_strategy_schema_requires_executive_summary():
    data = {"reasoning_chain": [], "product_framework": [], "search_references": []}
    errors = validate_phase_output(AgentPhase.STRATEGY, data)
    assert any("executive_summary" in e for e in errors)


def test_vision_schema_overall_pass():
    data = {
        "overall_pass": True,
        "slides_audited": 1,
        "issues": [],
        "summary": "ok",
    }
    assert validate_phase_output(AgentPhase.VISION, data) == []
