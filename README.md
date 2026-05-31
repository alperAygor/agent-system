# Autonomous Hackathon Factory v3

Production multi-agent system for hackathons and daily corporate workflows on RunPod.

**Stack:** Ollama + Web Panel Orchestrator + MCP Gateway + Langfuse + Qdrant RAG + SearXNG + Sandbox

> **Dify** (:80) is deployed but **optional** — use it only for manual workflow editing. The primary execution path is **Web Panel (:8888) → orchestrator/pipeline_runner.py**.

## Quick Start

```bash
sudo bash setup_hackathon_factory_v3.sh
# Open Web Panel: http://<IP>:8888
```

See **`DEPLOY_GUIDE_TR.md`** for complete Turkish deployment & usage guide.

## Web Control Panel (:8888)

- Start hackathon/corporate jobs from browser
- Upload PDF/CSV/XLSX files (RAG indexed incrementally)
- Live SSE progress, logs, phase tracking
- Cancel running jobs; FIFO queue when GPU busy
- MD/PNG preview + ZIP download when complete
- Global API auth via `FACTORY_UI_PASSWORD`
- Links to Langfuse & Dify (optional)

## v3 Additions

| Component | Purpose |
|-----------|---------|
| **MCP Gateway** (:8100) | Filesystem + GitHub tools for Agent 3 |
| **Langfuse** (:3000) | Token/latency/error tracing per agent |
| **Qdrant** (:6333) | Advanced RAG memory layer |
| **Debug Loop** | Auto-fix sandbox Python errors via qwen2.5-coder |
| **Critic Loops** | Vision audit + code self-correction |

## Services

| URL | Service |
|-----|---------|
| **:8888** | **Web Control Panel (start here)** |
| :80 | Dify (optional manual workflows) |
| :3000 | Langfuse |
| :5001 | Dify API |
| :6333 | Qdrant |
| :8080 | SearXNG |
| :8090 | Search Tool |
| :8100 | MCP Gateway |
| :8194 | Sandbox |
| :11434 | Ollama |

## Documentation

- `DEPLOYMENT_CHECKLIST.md` — Section 6 turn-key guide
- `docs/SANDBOX_DEBUG_LOOP.md` — Section 4 self-correcting sandbox
- `docs/VRAM_ORCHESTRATION.md` — Section 5 GPU constraints
- `workflows/DIFY_WORKFLOW_SPEC.md` — Dify node wiring (**manual/advanced only**)

## Post-deploy verification

```bash
chmod +x scripts/smoke_test.sh scripts/backup_factory.sh
FACTORY_UI_PASSWORD=your_password ./scripts/smoke_test.sh
./scripts/smoke_test.sh --golden          # manifest fixture tests
./scripts/smoke_test.sh --skip-llm        # LLM'siz pipeline dry-run
```

## Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `MODEL_PROFILE` | `4090-quality` | `4090-fast`, `4090-quality`, `a100-full` |
| `CRITIC_ENABLED` | `true` | DeepSeek-R1 critic passes |
| `CRITIC_STRICT` | `true` | Critic fail → revision pass |
| `SKIP_LLM` | `0` | Dry-run without Ollama (ops/testing) |

See `config/model_profiles.yaml` and `docs/COLD_START_CHECKLIST_TR.md`.

## Agent Pipeline

1. **Visionary Mastermind** (deepseek-r1:14b) + dual web search + RAG
2. **Synthetic User Panel** (gemma2:27b / llama3.3:70b) — 3 personas
3. **Quant Data Scientist** (qwen2.5-coder:32b) + MCP + debug loop
4. **Visual Auditor** (llama3.2-vision) — critic loop
5. **Enterprise Copywriter** (gemma2:27b) — Turkish report
6. **Adversarial Jury** (deepseek-r1:14b) — Q&A defense
