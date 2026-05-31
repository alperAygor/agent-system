"""
Langfuse tracing integration for Hackathon Factory pipeline.
Traces agent phases, token usage estimates, latencies, and sandbox errors.
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from typing import Any, Generator

try:
    from langfuse import Langfuse
    from langfuse.decorators import langfuse_context, observe
    LANGFUSE_AVAILABLE = True
except ImportError:
    LANGFUSE_AVAILABLE = False
    Langfuse = None  # type: ignore


LANGFUSE_HOST = os.getenv("LANGFUSE_HOST", "http://127.0.0.1:3000")
LANGFUSE_PUBLIC_KEY = os.getenv("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_SECRET_KEY = os.getenv("LANGFUSE_SECRET_KEY", "")


class PipelineTracer:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self.enabled = LANGFUSE_AVAILABLE and bool(LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY)
        self._client = None
        self._trace = None

        if self.enabled:
            self._client = Langfuse(
                public_key=LANGFUSE_PUBLIC_KEY,
                secret_key=LANGFUSE_SECRET_KEY,
                host=LANGFUSE_HOST,
            )
            self._trace = self._client.trace(
                id=f"factory-{run_id}",
                name="hackathon-factory-pipeline",
                metadata={"run_id": run_id, "version": "v3"},
            )

    @contextmanager
    def span(
        self,
        name: str,
        *,
        model: str | None = None,
        input_data: Any = None,
        metadata: dict | None = None,
    ) -> Generator[dict, None, None]:
        ctx: dict[str, Any] = {"start": time.time(), "name": name}
        generation = None

        if self.enabled and self._trace:
            generation = self._trace.generation(
                name=name,
                model=model or "unknown",
                input=input_data,
                metadata=metadata or {},
            )

        try:
            yield ctx
        except Exception as exc:
            if generation:
                generation.end(
                    output={"error": str(exc)},
                    level="ERROR",
                    status_message=str(exc),
                )
            raise
        finally:
            elapsed_ms = int((time.time() - ctx["start"]) * 1000)
            ctx["latency_ms"] = elapsed_ms
            if generation:
                generation.end(
                    output={"latency_ms": elapsed_ms, **ctx.get("output", {})},
                    metadata={"elapsed_ms": elapsed_ms},
                )

    def log_event(self, name: str, metadata: dict[str, Any]) -> None:
        if self.enabled and self._trace:
            self._trace.event(name=name, metadata=metadata)

    def log_sandbox_attempt(
        self,
        script_name: str,
        attempt: int,
        exit_code: int,
        error_type: str | None,
    ) -> None:
        self.log_event("sandbox_debug_loop", {
            "script_name": script_name,
            "attempt": attempt,
            "exit_code": exit_code,
            "error_type": error_type,
            "success": exit_code == 0,
        })

    def flush(self) -> None:
        if self.enabled and self._client:
            self._client.flush()

    def get_trace_url(self) -> str | None:
        if self.enabled:
            return f"{LANGFUSE_HOST}/trace/factory-{self.run_id}"
        return None


def observe_phase(phase_name: str):
    """Decorator for sync functions when langfuse decorators available."""
    if LANGFUSE_AVAILABLE:
        return observe(name=phase_name)
    return lambda fn: fn
