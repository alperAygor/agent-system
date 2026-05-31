# Dify Workflow Wiring Specification

> **⚠️ ADVANCED / MANUAL ONLY** — Dify is **not** the primary orchestrator for Hackathon Factory.
> Production jobs run via **Web Panel (:8888) → `orchestrator/pipeline_runner.py`**. Import this workflow only if you want to experiment with or customize agent wiring inside Dify Studio.

Import this as a manual workflow in Dify Studio. Each node maps to an agent phase.

## Workflow: `Hackathon Factory Pipeline`

### Node Graph (Sequential — NO parallel LLM nodes)

```
[Start] → [Doc Extractor] → [Agent 1: LLM + Search Tool] → [Code: JSON Parse]
       → [Agent 2: LLM Persona] → [Code: JSON Parse]
       → [Agent 3: LLM + MCP Tools] → [Code Runner: Sandbox] → [Regex Error Extractor]
           → [IF/ELSE: exit_code==0?] ──false──▶ [Agent 3 Fix LLM] (max 5) ──▶ Sandbox
           → [MCP Write Outputs] → [Agent 4: Vision LLM] → [IF/ELSE: overall_pass?]
           ├─ false → [Agent 3 retry] (max 5)
           └─ true  → [Agent 5: LLM Copywriter] → [Code: JSON Parse]
                     → [Agent 6: LLM Jury] → [Template: Markdown Export] → [End]
```

---

## Node Configurations

### Node 1: Document Extractor
- **Type**: Document Extractor
- **Input**: `{{#start.competition_files#}}`
- **Output variable**: `competition_text`

### Node 2: Agent 1 — Visionary Mastermind
- **Type**: LLM
- **Model**: Ollama / `deepseek-r1:14b`
- **System prompt**: Paste from `prompts/01_visionary_mastermind.system.md`
- **User prompt**:
  ```
  Yarışma materyalleri:
  {{#doc_extractor.competition_text#}}

  Aşağıdaki arama sonuçlarını kullan:
  {{#search_tool.body#}}
  ```
- **Tools**: Custom Tool `dualSearch` (call before LLM with competition topic)
- **Temperature**: 0.4
- **Max tokens**: 4096

### Node 3: Agent 2 — Synthetic User Panel
- **Type**: LLM
- **Model**: Ollama / `gemma2:27b`
- **System prompt**: `prompts/02_synthetic_user_panel.system.md`
- **User prompt**: `{{#agent1.output#}}`
- **Temperature**: 0.7

### Node 4: Agent 3 — Quant Data Scientist
- **Type**: LLM
- **Model**: Ollama / `qwen2.5-coder:32b`
- **System prompt**: `prompts/03_quant_data_scientist.system.md`
- **Tools**: MCP `mcpWriteFile`, `mcpListDirectory` (import `workflows/mcp_gateway_openapi.json`)
- **User prompt**:
  ```
  Strateji: {{#agent1.output#}}
  Persona Matrisi: {{#agent2.output#}}
  MCP root: /factory-data
  Output dir: outputs/{{#sys.run_id#}}/
  Veri dizini: /factory-data/uploads
  ```
- **Temperature**: 0.2
- **Max tokens**: 8192

### Node 5: Code Runner (Sandbox)
- **Type**: Code — Sandbox enabled
- **Input**: Parse `scripts[0].code` from Agent 3 JSON

### Node 5b: Regex Error Extractor (Self-Correction Loop)
- **Type**: Code (no sandbox)
- **Input**: Sandbox stdout+stderr
- **Logic**: See `docs/SANDBOX_DEBUG_LOOP.md` — returns `success_flag`, `error_type`, `parsed_errors`
- **IF/ELSE**: `success_flag == false` AND `retry_count < 5` → Agent 3 Fix LLM with error schema

### Node 5c: MCP Write
- **Type**: Tool call `mcpWriteFile`
- **Trigger**: After sandbox success
- **Paths**: `outputs/{run_id}/python/*.py`, `outputs/{run_id}/slides/*.pptx`

### Node 6: Agent 4 — Visual Auditor
- **Type**: LLM (Vision)
- **Model**: Ollama / `llama3.2-vision:latest`
- **System prompt**: `prompts/04_visual_auditor.system.md`
- **Vision input**: Upload PNG files from `/factory-data/outputs/png/`
- **Temperature**: 0.1

### Node 7: Conditional — Vision Pass
- **Type**: IF/ELSE
- **Condition**: `{{#agent4.overall_pass#}} == true`
- **False branch**: Loop to Node 4 with `{{#agent4.issues#}}` as correction context

### Node 8: Agent 5 — Copywriter
- **Type**: LLM
- **Model**: Ollama / `gemma2:27b`
- **System prompt**: `prompts/05_enterprise_copywriter.system.md`
- **Temperature**: 0.5
- **Max tokens**: 8192

### Node 9: Agent 6 — Jury Simulator
- **Type**: LLM
- **Model**: Ollama / `deepseek-r1:14b`
- **System prompt**: `prompts/06_adversarial_jury.system.md`
- **Temperature**: 0.6

### Node 10: Export
- **Type**: Template
- **Output files**:
  - `05_proje_teslim_raporu.md`
  - `06_juri_savunma.md`
  - `hackathon_presentation.pptx`

---

## Critical Dify Settings

1. **Workflow mode**: Workflow (not Chatflow) for deterministic sequencing
2. **Disable parallel LLM execution** — VRAM constraint
3. **Ollama provider URL**: `http://host.docker.internal:11434`
4. **Sandbox API key**: Match `CODE_EXECUTION_API_KEY` in `.env`
5. **Langfuse**: Set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` on api/worker env
6. **MCP Gateway auth**: Header `X-Api-Key: ${MCP_GATEWAY_API_KEY}`

## State Machine (v3)

```
IDLE → INGEST → STRATEGY → PERSONA → CODING → SANDBOX → [DEBUG LOOP] → MCP WRITE → VISION
                                              ↑                              |
                                              └──────── FIX (max 5) ─────────┘
VISION(pass) → COPYWRITING → JURY → COMPLETE
```
