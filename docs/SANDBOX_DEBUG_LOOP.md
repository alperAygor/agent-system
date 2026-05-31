# Section 4: Self-Correcting Sandbox Execution Layer (Code-Debugging Loop)

## Overview

Agent 3 (Qwen2.5-Coder) generates Python scripts that execute inside Dify's isolated `sandbox` container. When a script fails (non-zero exit code), stdout/stderr is captured, parsed via regex, wrapped in a structured error schema, and fed back to `qwen2.5-coder` until `exit_code == 0` or max retries exhausted.

Implementation: `orchestrator/sandbox_debug_loop.py`

---

## Architecture Flow

```
┌─────────────────┐     ┌──────────────────┐     ┌─────────────────────┐
│  Agent 3 (LLM)  │────▶│  Dify Sandbox    │────▶│  exit_code == 0 ?   │
│  qwen2.5-coder  │     │  :8194           │     └──────────┬──────────┘
└────────▲────────┘     └──────────────────┘                │
         │                                                    │
         │  NO (stderr parsed)                                │ YES
         │                                                    ▼
┌────────┴────────┐                              ┌─────────────────────┐
│ Error Schema    │                              │ MCP Filesystem Write│
│ + Failed Code   │                              │ + Vision Audit      │
└─────────────────┘                              └─────────────────────┘
```

---

## Step-by-Step Execution Protocol

### Step 1: Code Generation
Agent 3 outputs JSON with `scripts[]` array. Each entry contains:
```json
{
  "name": "slide_builder",
  "description": "Build 16-slide PPTX and export PNGs",
  "code": "import os\n...",
  "expected_outputs": ["outputs/RUN_ID/png/slide_01.png"]
}
```

### Step 2: Sandbox Submission
```python
POST http://sandbox:8194/v1/sandbox/run
Headers: X-Api-Key: ${CODE_EXECUTION_API_KEY}
Body: {"language": "python3", "code": "<script>"}
```

### Step 3: Response Normalization
`sandbox_debug_loop.parse_sandbox_output()` extracts:
- `exit_code` from `code` field
- `stdout` / `stderr`
- Error type via regex patterns (SyntaxError, ImportError, Traceback, etc.)

### Step 4: Success Check
```python
if execution.exit_code == 0:
    return DebugLoopResult(success=True, ...)
```

### Step 5: Error Schema Construction
On failure, `build_error_schema()` produces:
```json
{
  "debug_loop": {
    "attempt": 2,
    "success_flag": false,
    "script_name": "slide_builder",
    "exit_code": 1,
    "error_type": "import_error",
    "error_message": "ModuleNotFoundError: No module named 'pptx'",
    "parsed_errors": [{"pattern": "import_error", "match": "..."}],
    "stdout": "...",
    "stderr": "..."
  },
  "failed_code": "<original python>",
  "instruction": "Fix the Python script below..."
}
```
Schema definition: `agents/sandbox_error_feedback.schema.json`

### Step 6: LLM Re-Prompt
```python
fix_raw = await llm_fix_fn(FIX_SYSTEM_INSTRUCTION, json.dumps(error_schema))
corrected = json.loads(fix_raw)["code"]
```

### Step 7: Retry Loop
Default `MAX_CODE_RETRIES=5`. Each attempt logged to Langfuse via `PipelineTracer.log_sandbox_attempt()`.

### Step 8: MCP Persist on Success
Corrected script written to MCP volume:
```
/factory-data/outputs/{run_id}/python/{script_name}.py
```

---

## Dify Workflow Integration

### Node A: Code Runner (Sandbox)
- Type: **Code** node with sandbox enabled
- Execute Agent 3 script output

### Node B: Error Regex Extractor (Code node)
Paste this Python into a Dify Code node:

```python
import re
import json

def main(sandbox_result: str) -> dict:
    ERROR_PATTERNS = [
        ("syntax_error", r"SyntaxError: (.+)"),
        ("import_error", r"(ModuleNotFoundError|ImportError): (.+)"),
        ("traceback", r"Traceback \(most recent call last\):(.+)"),
    ]
    exit_code = 1
    parsed = []
    for name, pat in ERROR_PATTERNS:
        m = re.search(pat, sandbox_result, re.MULTILINE | re.DOTALL)
        if m:
            parsed.append({"pattern": name, "match": m.group(0)[:2000]})
    return {
        "success_flag": exit_code == 0,
        "exit_code": exit_code,
        "parsed_errors": parsed,
        "raw_output": sandbox_result[-5000:],
        "instruction": "Rewrite the complete Python script fixing the error above."
    }
```

### Node C: IF/ELSE
- Condition: `{{#error_extractor.success_flag#}} == true`
- **False** → LLM node (qwen2.5-coder) with error schema input → back to Node A
- **True** → Vision Audit phase

### Node D: Iteration Counter
- Variable `code_retry_count` incremented each loop
- IF `code_retry_count > 5` → Error handler node

---

## Regex Error Patterns

| Pattern ID | Matches |
|-----------|---------|
| `syntax_error` | `SyntaxError:` |
| `indent_error` | `IndentationError:` |
| `name_error` | `NameError:` |
| `type_error` | `TypeError:` |
| `import_error` | `ModuleNotFoundError` / `ImportError` |
| `file_not_found` | `FileNotFoundError:` |
| `traceback` | Full Python traceback block |
| `generic_error` | Any `*Error:` line |

---

## Environment Variables

```bash
CODE_EXECUTION_ENDPOINT=http://sandbox:8194
CODE_EXECUTION_API_KEY=hackathon-sandbox-key-2026
PIPELINE_MAX_CODE_RETRIES=5
```

---

## Langfuse Trace Events

Each sandbox attempt emits:
```json
{
  "event": "sandbox_debug_loop",
  "script_name": "data_analyzer",
  "attempt": 3,
  "exit_code": 1,
  "error_type": "type_error",
  "success": false
}
```

View at: `http://<RUNPOD_IP>:3000`

---

## Python Orchestrator Usage

```python
from sandbox_debug_loop import run_with_self_correction

result = await run_with_self_correction(
    script_name="slide_builder",
    initial_code=agent3_output["scripts"][0]["code"],
    sandbox_url="http://127.0.0.1:8194",
    sandbox_api_key="hackathon-sandbox-key-2026",
    llm_fix_fn=async_fix_function,
    max_retries=5,
    trace_fn=tracer.log_sandbox_attempt,
)

if result.success:
    print(f"Fixed in {result.attempts} attempts")
else:
    print(f"Failed: {result.last_result.error_message}")
```

---

## Sandbox Dependencies

Pre-installed via `config/sandbox/requirements.txt`:
- python-pptx, pandas, matplotlib, pdf2image, Pillow, scikit-learn

If Agent 3 imports an unavailable package, the debug loop catches `ModuleNotFoundError` and instructs qwen2.5-coder to use stdlib alternatives or add the import to a try/except with fallback.
