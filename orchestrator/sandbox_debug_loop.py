"""
Self-Correcting Sandbox Execution Layer — Code-Debugging Loop for Agent 3.
Captures stdout/stderr, parses errors via regex, feeds back to qwen2.5-coder until exit 0.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable

import httpx

# ---------------------------------------------------------------------------
# Error detection patterns (Python runtime + compile-time)
# ---------------------------------------------------------------------------
ERROR_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("syntax_error", re.compile(r"SyntaxError: (.+)", re.MULTILINE)),
    ("indent_error", re.compile(r"IndentationError: (.+)", re.MULTILINE)),
    ("name_error", re.compile(r"NameError: (.+)", re.MULTILINE)),
    ("type_error", re.compile(r"TypeError: (.+)", re.MULTILINE)),
    ("value_error", re.compile(r"ValueError: (.+)", re.MULTILINE)),
    ("import_error", re.compile(r"(ModuleNotFoundError|ImportError): (.+)", re.MULTILINE)),
    ("attribute_error", re.compile(r"AttributeError: (.+)", re.MULTILINE)),
    ("key_error", re.compile(r"KeyError: (.+)", re.MULTILINE)),
    ("file_not_found", re.compile(r"FileNotFoundError: (.+)", re.MULTILINE)),
    ("index_error", re.compile(r"IndexError: (.+)", re.MULTILINE)),
    ("zero_division", re.compile(r"ZeroDivisionError: (.+)", re.MULTILINE)),
    ("traceback", re.compile(r"Traceback \(most recent call last\):(.+?)(?:\n[A-Z]\w+Error|\Z)", re.DOTALL)),
    ("generic_error", re.compile(r"^(\w+Error): (.+)$", re.MULTILINE)),
]

FIX_SYSTEM_INSTRUCTION = """You are qwen2.5-coder acting as a self-healing code repair agent.
The previous Python script failed in an isolated sandbox. Analyze the error output carefully.
Rewrite the COMPLETE corrected script. Do not omit imports or helper functions.
Ensure all file paths use os.environ.get("FACTORY_DATA", "/factory-data").
Output ONLY valid JSON with keys: name, description, code, expected_outputs."""


@dataclass
class SandboxExecutionResult:
    exit_code: int
    stdout: str
    stderr: str
    success: bool
    error_type: str | None = None
    error_message: str | None = None
    parsed_errors: list[dict[str, str]] = field(default_factory=list)


@dataclass
class DebugLoopResult:
    success: bool
    attempts: int
    final_code: str
    script_name: str
    execution_history: list[dict[str, Any]]
    last_result: SandboxExecutionResult


def parse_sandbox_output(result: dict[str, Any]) -> SandboxExecutionResult:
    """Normalize Dify sandbox API response into structured result."""
    exit_code = result.get("code", result.get("exit_code", 1))
    stdout = result.get("stdout", result.get("data", {}).get("stdout", "")) or ""
    stderr = result.get("stderr", result.get("message", result.get("error", ""))) or ""
    combined = f"{stdout}\n{stderr}"

    parsed: list[dict[str, str]] = []
    error_type = None
    error_message = None

    for name, pattern in ERROR_PATTERNS:
        match = pattern.search(combined)
        if match:
            parsed.append({
                "pattern": name,
                "match": match.group(0).strip()[:2000],
            })
            if error_type is None:
                error_type = name
                error_message = match.group(0).strip()[:1000]

    return SandboxExecutionResult(
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        success=exit_code == 0,
        error_type=error_type,
        error_message=error_message,
        parsed_errors=parsed,
    )


def build_error_schema(
    script_name: str,
    code: str,
    execution: SandboxExecutionResult,
    attempt: int,
) -> dict[str, Any]:
    """Wrap error context in schema fed back to qwen2.5-coder."""
    return {
        "debug_loop": {
            "attempt": attempt,
            "success_flag": False,
            "script_name": script_name,
            "exit_code": execution.exit_code,
            "error_type": execution.error_type,
            "error_message": execution.error_message,
            "parsed_errors": execution.parsed_errors,
            "stdout": execution.stdout[-3000:],
            "stderr": execution.stderr[-3000:],
        },
        "failed_code": code,
        "instruction": (
            "Fix the Python script below. The sandbox returned a non-zero exit code. "
            "Address the root cause shown in stderr/stdout. Return corrected full script as JSON."
        ),
    }


def build_fix_prompt(error_schema: dict[str, Any]) -> str:
    return json.dumps(error_schema, ensure_ascii=False, indent=2)


async def run_sandbox(
    sandbox_url: str,
    api_key: str,
    code: str,
    language: str = "python3",
) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=300.0) as client:
        resp = await client.post(
            f"{sandbox_url.rstrip('/')}/v1/sandbox/run",
            headers={"X-Api-Key": api_key},
            json={"language": language, "code": code},
        )
        resp.raise_for_status()
        return resp.json()


async def run_with_self_correction(
    *,
    script_name: str,
    initial_code: str,
    sandbox_url: str,
    sandbox_api_key: str,
    llm_fix_fn: Callable[[str, str], Awaitable[str]],
    max_retries: int = 5,
    trace_fn: Callable[[str, dict], Any] | None = None,
) -> DebugLoopResult:
    """
    Execute code in sandbox; on failure, invoke llm_fix_fn with error schema until success.

    llm_fix_fn(system_instruction, user_prompt) -> raw JSON string with corrected code
    """
    history: list[dict[str, Any]] = []
    current_code = initial_code

    for attempt in range(1, max_retries + 1):
        raw_result = await run_sandbox(sandbox_url, sandbox_api_key, current_code)
        execution = parse_sandbox_output(raw_result)

        history.append({
            "attempt": attempt,
            "exit_code": execution.exit_code,
            "error_type": execution.error_type,
            "success": execution.success,
        })

        if trace_fn:
            trace_fn("sandbox_execution", {
                "attempt": attempt,
                "script_name": script_name,
                "exit_code": execution.exit_code,
                "error_type": execution.error_type,
            })

        if execution.success:
            return DebugLoopResult(
                success=True,
                attempts=attempt,
                final_code=current_code,
                script_name=script_name,
                execution_history=history,
                last_result=execution,
            )

        if attempt >= max_retries:
            break

        error_schema = build_error_schema(script_name, current_code, execution, attempt)
        fix_prompt = build_fix_prompt(error_schema)
        fix_raw = await llm_fix_fn(FIX_SYSTEM_INSTRUCTION, fix_prompt)

        try:
            fix_data = json.loads(fix_raw.strip().removeprefix("```json").removesuffix("```").strip())
            current_code = fix_data.get("code", fix_raw)
        except json.JSONDecodeError:
            current_code = fix_raw

    return DebugLoopResult(
        success=False,
        attempts=max_retries,
        final_code=current_code,
        script_name=script_name,
        execution_history=history,
        last_result=execution,
    )


def dify_regex_extract_error(sandbox_output: str) -> dict[str, Any]:
    """
    Dify Code node function — paste into workflow IF/ELSE pre-processor.
    Input: sandbox stdout+stderr string. Output: error schema for LLM retry node.
    """
    fake_result = {"code": 1, "stdout": sandbox_output, "stderr": sandbox_output}
    execution = parse_sandbox_output(fake_result)
    return build_error_schema("agent3_script", "", execution, 1)
