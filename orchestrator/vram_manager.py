"""
VRAM-aware Ollama model lifecycle manager.
Enforces sequential single-model loading on 24GB GPUs.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from enum import Enum
from typing import Any

import httpx

from profile_loader import apply_model_profile

logger = logging.getLogger(__name__)

apply_model_profile()

OLLAMA_BASE = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
GPU_VRAM_GB = int(os.getenv("GPU_VRAM_GB", "24"))


def _env_model(key: str, default: str) -> str:
    return os.getenv(key, default)


def _large_model(default_small: str, default_large: str) -> str:
    explicit = os.getenv("OLLAMA_COPYWRITER_MODEL")
    if explicit:
        return explicit
    return default_large if GPU_VRAM_GB >= 48 else default_small


def _persona_model() -> str:
    return _env_model(
        "OLLAMA_PERSONA_MODEL",
        "llama3.3:70b" if GPU_VRAM_GB >= 48 else "gemma2:27b",
    )


def _copywriter_model() -> str:
    return _env_model(
        "OLLAMA_COPYWRITER_MODEL",
        "llama3.3:70b" if GPU_VRAM_GB >= 48 else "gemma2:27b",
    )


class AgentPhase(str, Enum):
    STRATEGY = "strategy"
    PERSONA = "persona"
    CODING = "coding"
    VISION = "vision"
    COPYWRITING = "copywriting"
    JURY = "jury"


@dataclass(frozen=True)
class ModelSpec:
    name: str
    quant: str
    vram_gb: float
    keep_alive: str = "0"


MODEL_REGISTRY: dict[AgentPhase, ModelSpec] = {
    AgentPhase.STRATEGY: ModelSpec(_env_model("OLLAMA_REASONING_MODEL", "deepseek-r1:14b"), "Q4_K_M", 9.5, "0"),
    AgentPhase.PERSONA: ModelSpec(
        _persona_model(),
        "Q4_K_M",
        16.5 if GPU_VRAM_GB < 48 else 42.0,
        "0",
    ),
    AgentPhase.CODING: ModelSpec(_env_model("OLLAMA_CODER_MODEL", "qwen2.5-coder:32b"), "Q4_K_M", 18.5, "0"),
    AgentPhase.VISION: ModelSpec(_env_model("OLLAMA_VISION_MODEL", "llama3.2-vision:latest"), "Q4_K_M", 7.8, "0"),
    AgentPhase.COPYWRITING: ModelSpec(
        _copywriter_model(),
        "Q4_K_M",
        16.5 if GPU_VRAM_GB < 48 else 42.0,
        "0",
    ),
    AgentPhase.JURY: ModelSpec(_env_model("OLLAMA_REASONING_MODEL", "deepseek-r1:14b"), "Q4_K_M", 9.5, "0"),
}

EXECUTION_SEQUENCE: list[AgentPhase] = [
    AgentPhase.STRATEGY,
    AgentPhase.PERSONA,
    AgentPhase.CODING,
    AgentPhase.VISION,
    AgentPhase.CODING,
    AgentPhase.COPYWRITING,
    AgentPhase.JURY,
]


class VRAMManager:
    def __init__(self, base_url: str = OLLAMA_BASE):
        self.base_url = base_url.rstrip("/")
        self._loaded_model: str | None = None
        self._lock = asyncio.Lock()

    async def list_running(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(f"{self.base_url}/api/ps")
            resp.raise_for_status()
            return resp.json().get("models", [])

    async def evict_all(self) -> None:
        running = await self.list_running()
        async with httpx.AsyncClient(timeout=120.0) as client:
            for entry in running:
                model = entry.get("name", entry.get("model", ""))
                if not model:
                    continue
                logger.info("Evicting model from VRAM: %s", model)
                await client.post(
                    f"{self.base_url}/api/generate",
                    json={"model": model, "prompt": "", "keep_alive": 0},
                )
        self._loaded_model = None
        await asyncio.sleep(2)

    async def evict_model(self, model: str) -> None:
        async with httpx.AsyncClient(timeout=60.0) as client:
            await client.post(
                f"{self.base_url}/api/generate",
                json={"model": model, "prompt": "", "keep_alive": 0},
            )
        if self._loaded_model == model:
            self._loaded_model = None
        await asyncio.sleep(1)

    async def preload(self, phase: AgentPhase) -> ModelSpec:
        spec = MODEL_REGISTRY[phase]
        async with self._lock:
            if self._loaded_model and self._loaded_model != spec.name:
                await self.evict_model(self._loaded_model)
            elif self._loaded_model is None:
                await self.evict_all()

            logger.info(
                "Loading phase=%s model=%s quant=%s est_vram=%.1fGB",
                phase.value,
                spec.name,
                spec.quant,
                spec.vram_gb,
            )
            async with httpx.AsyncClient(timeout=600.0) as client:
                await client.post(
                    f"{self.base_url}/api/generate",
                    json={
                        "model": spec.name,
                        "prompt": "ready",
                        "stream": False,
                        "keep_alive": spec.keep_alive,
                        "options": {"num_predict": 1},
                    },
                )
            self._loaded_model = spec.name
            return spec

    async def chat(
        self,
        phase: AgentPhase,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        num_ctx: int = 8192,
    ) -> str:
        spec = await self.preload(phase)
        payload = {
            "model": spec.name,
            "messages": messages,
            "stream": False,
            "keep_alive": spec.keep_alive,
            "options": {"temperature": temperature, "num_ctx": num_ctx},
        }
        async with httpx.AsyncClient(timeout=900.0) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
        return data.get("message", {}).get("content", "")

    async def vision_audit(self, image_paths: list[str], prompt: str) -> str:
        import base64
        from pathlib import Path

        spec = await self.preload(AgentPhase.VISION)
        images_b64 = [base64.b64encode(Path(p).read_bytes()).decode() for p in image_paths]
        payload = {
            "model": spec.name,
            "prompt": prompt,
            "images": images_b64,
            "stream": False,
            "keep_alive": "0",
        }
        async with httpx.AsyncClient(timeout=600.0) as client:
            resp = await client.post(f"{self.base_url}/api/generate", json=payload)
            resp.raise_for_status()
            return resp.json().get("response", "")
