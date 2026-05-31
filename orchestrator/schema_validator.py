"""JSON schema validation for agent LLM outputs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
from jsonschema import Draft7Validator

from vram_manager import AgentPhase

FACTORY_ROOT = Path(__file__).resolve().parent.parent
AGENTS_DIR = FACTORY_ROOT / "agents"

PHASE_SCHEMA_FILES: dict[AgentPhase, str] = {
    AgentPhase.STRATEGY: "01_strategy_output.schema.json",
    AgentPhase.PERSONA: "02_persona_matrix.schema.json",
    AgentPhase.CODING: "03_coding_output.schema.json",
    AgentPhase.VISION: "04_vision_audit.schema.json",
    AgentPhase.COPYWRITING: "05_turkish_report.schema.json",
    AgentPhase.JURY: "06_jury_defense.schema.json",
}

_validators: dict[AgentPhase, Draft7Validator] = {}


def _get_validator(phase: AgentPhase) -> Draft7Validator:
    if phase not in _validators:
        path = AGENTS_DIR / PHASE_SCHEMA_FILES[phase]
        schema = json.loads(path.read_text(encoding="utf-8"))
        _validators[phase] = Draft7Validator(schema)
    return _validators[phase]


def validate_phase_output(phase: AgentPhase, data: dict[str, Any]) -> list[str]:
    """Return list of validation error messages (empty if valid)."""
    validator = _get_validator(phase)
    errors = sorted(validator.iter_errors(data), key=lambda e: e.path)
    return [f"{'/'.join(map(str, e.path)) or 'root'}: {e.message}" for e in errors]


def parse_json_response(raw: str) -> dict:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        text = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
    return json.loads(text)
