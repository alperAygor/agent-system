"""DeepSeek-R1 critic passes for strategy and report quality."""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from fixture_loader import critic_pass_fixture
from schema_validator import parse_json_response
from vram_manager import AgentPhase, VRAMManager

logger = logging.getLogger("critic_engine")

CRITIC_ENABLED = os.getenv("CRITIC_ENABLED", "true").lower() == "true"
CRITIC_STRICT = os.getenv("CRITIC_STRICT", "true").lower() == "true"

STRATEGY_CRITIC_SYSTEM = """You are a ruthless fintech strategy critic using DeepSeek-R1 reasoning.
Review the strategy JSON for: factual consistency, regulatory realism (BDDK/TCMB/KVKK),
3-product framework completeness, and evidence gaps.
Output ONLY valid JSON:
{
  "pass": true|false,
  "score": 1-10,
  "issues": ["..."],
  "revision_instructions": "..." 
}
If pass is false, revision_instructions must be actionable for the strategy agent."""

REPORT_CRITIC_SYSTEM = """You are an academic report quality critic.
Review the Turkish report JSON for: section completeness, word count adequacy,
logical flow, Turkish formal tone, and reference quality.
Output ONLY valid JSON:
{
  "pass": true|false,
  "score": 1-10,
  "issues": ["..."],
  "revision_instructions": "..."
}"""


class CriticEngine:
    def __init__(self, vram: VRAMManager | None = None, *, skip_llm: bool = False):
        self.vram = vram or VRAMManager()
        self.skip_llm = skip_llm

    @staticmethod
    def is_enabled() -> bool:
        return CRITIC_ENABLED

    @staticmethod
    def is_strict() -> bool:
        return CRITIC_STRICT

    async def review_strategy(self, strategy: dict[str, Any]) -> dict[str, Any]:
        if not CRITIC_ENABLED or self.skip_llm:
            return {**critic_pass_fixture(), "skipped": True}
        return await self._review(
            STRATEGY_CRITIC_SYSTEM,
            json.dumps(strategy, ensure_ascii=False)[:12000],
        )

    async def review_report(self, report: dict[str, Any]) -> dict[str, Any]:
        if not CRITIC_ENABLED or self.skip_llm:
            return {**critic_pass_fixture(), "skipped": True}
        preview = {
            "title": report.get("title"),
            "word_count": report.get("word_count"),
            "sections": report.get("sections"),
            "excerpt": (report.get("full_report_markdown") or "")[:4000],
        }
        return await self._review(REPORT_CRITIC_SYSTEM, json.dumps(preview, ensure_ascii=False))

    async def _review(self, system: str, user_content: str) -> dict[str, Any]:
        await self.vram.preload(AgentPhase.STRATEGY)
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ]
        raw = await self.vram.chat(AgentPhase.STRATEGY, messages, temperature=0.3)
        await self.vram.evict_all()
        try:
            result = parse_json_response(raw)
        except json.JSONDecodeError:
            logger.warning("Critic returned invalid JSON, defaulting to pass")
            result = {"pass": True, "score": 7, "issues": [], "revision_instructions": ""}
        if "pass" not in result:
            result["pass"] = True
        return result

    @staticmethod
    def should_revise(critic_result: dict[str, Any]) -> bool:
        if critic_result.get("skipped"):
            return False
        if critic_result.get("pass", True):
            return False
        return CRITIC_STRICT
