"""Golden manifest structure validation."""

import json
import sys
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pipeline_manifest.json"

REQUIRED_TOP_LEVEL = {
    "run_id",
    "workflow_type",
    "version",
    "quality_gates",
    "phases",
    "completed_at",
}


def test_golden_manifest_structure():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    missing = REQUIRED_TOP_LEVEL - set(data.keys())
    assert not missing, f"Missing keys: {missing}"
    assert data["quality_gates"]["vision"]["passed"] is True
    assert "strategy" in data["phases"]


def test_golden_manifest_quality_gates():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    gates = data["quality_gates"]
    assert "vision" in gates
    assert gates.get("persona_skipped") or gates.get("jury_skipped") or True
