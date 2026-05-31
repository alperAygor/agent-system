"""
Multi-model router with schema validation and workflow-aware prompts.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from exceptions import SchemaValidationError
from fixture_loader import load_fixture
from schema_validator import parse_json_response, validate_phase_output
from vram_manager import AgentPhase, EXECUTION_SEQUENCE, MODEL_REGISTRY, VRAMManager

logger = logging.getLogger("model_router")

FACTORY_ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = FACTORY_ROOT / "prompts"
CORPORATE_PROMPTS_DIR = PROMPTS_DIR / "corporate"
AGENTS_DIR = FACTORY_ROOT / "agents"


class ModelRouter:
    def __init__(self, workflow_type: str = "hackathon", *, skip_llm: bool = False):
        self.vram = VRAMManager()
        self.phase_index = 0
        self.workflow_type = workflow_type
        self.skip_llm = skip_llm
        self._run_id = ""

    def load_system_prompt(self, phase: AgentPhase) -> str:
        mapping = {
            AgentPhase.STRATEGY: "01_visionary_mastermind.system.md",
            AgentPhase.PERSONA: "02_synthetic_user_panel.system.md",
            AgentPhase.CODING: "03_quant_data_scientist.system.md",
            AgentPhase.VISION: "04_visual_auditor.system.md",
            AgentPhase.COPYWRITING: "05_enterprise_copywriter.system.md",
            AgentPhase.JURY: "06_adversarial_jury.system.md",
        }
        filename = mapping[phase]
        if self.workflow_type == "corporate":
            corp_path = CORPORATE_PROMPTS_DIR / filename
            if corp_path.exists():
                return corp_path.read_text(encoding="utf-8")
        return (PROMPTS_DIR / filename).read_text(encoding="utf-8")

    def load_json_schema(self, phase: AgentPhase) -> dict[str, Any]:
        mapping = {
            AgentPhase.STRATEGY: "01_strategy_output.schema.json",
            AgentPhase.PERSONA: "02_persona_matrix.schema.json",
            AgentPhase.CODING: "03_coding_output.schema.json",
            AgentPhase.VISION: "04_vision_audit.schema.json",
            AgentPhase.COPYWRITING: "05_turkish_report.schema.json",
            AgentPhase.JURY: "06_jury_defense.schema.json",
        }
        return json.loads((AGENTS_DIR / mapping[phase]).read_text(encoding="utf-8"))

    def model_for_phase(self, phase: AgentPhase) -> str:
        return MODEL_REGISTRY[phase].name

    async def run_phase(
        self,
        phase: AgentPhase,
        user_input: str,
        *,
        temperature: float = 0.3,
        max_retries: int = 2,
    ) -> dict[str, Any]:
        if self.skip_llm:
            return load_fixture(phase, self._run_id)

        system = self.load_system_prompt(phase)
        schema_hint = json.dumps(self.load_json_schema(phase), ensure_ascii=False, indent=2)
        last_errors: list[str] = []
        last_raw = ""

        for attempt in range(max_retries):
            extra = ""
            if last_errors:
                extra = (
                    f"\n\nPREVIOUS OUTPUT FAILED VALIDATION:\n"
                    f"{chr(10).join(last_errors)}\n"
                    f"Fix and return valid JSON only."
                )
            messages = [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": (
                        f"{user_input}\n\n"
                        f"Respond ONLY with valid JSON matching this schema:\n{schema_hint}"
                        f"{extra}"
                    ),
                },
            ]
            temp = temperature if attempt == 0 else max(0.1, temperature - 0.15)
            last_raw = await self.vram.chat(phase, messages, temperature=temp)
            try:
                data = parse_json_response(last_raw)
            except json.JSONDecodeError as exc:
                last_errors = [f"JSON parse error: {exc}"]
                logger.warning("Phase %s JSON parse failed attempt %d", phase.value, attempt + 1)
                continue

            errors = validate_phase_output(phase, data)
            if not errors:
                return data
            last_errors = errors
            logger.warning("Phase %s schema validation failed: %s", phase.value, errors[:3])

        raise SchemaValidationError(
            f"Agent {phase.value} output failed schema validation after {max_retries} attempts: "
            f"{'; '.join(last_errors[:5])}",
        )

    async def run_phase_raw(
        self,
        phase: AgentPhase,
        user_input: str,
        *,
        temperature: float = 0.3,
    ) -> str:
        system = self.load_system_prompt(phase)
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_input},
        ]
        return await self.vram.chat(phase, messages, temperature=temperature)
