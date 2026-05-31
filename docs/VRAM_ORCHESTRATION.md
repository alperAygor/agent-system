# Section 4: Hardware Compliance & VRAM Isolation Constraints

## RTX 4090 — 24GB VRAM Budget

| Model | Quantization | Est. VRAM | Role |
|-------|-------------|-----------|------|
| `deepseek-r1:14b` | Q4_K_M (default pull) | ~9.5 GB | Strategy, Jury |
| `qwen2.5-coder:32b` | Q4_K_M | ~18.5 GB | Code + PPTX |
| `llama3.2-vision:latest` | Q4_K_M | ~7.8 GB | Vision audit |
| `gemma2:27b` | Q4_K_M | ~16.5 GB | Persona + Copywriting |

**Hard rule:** Never load two models simultaneously on 4090. Peak single-model load is `qwen2.5-coder:32b` at ~18.5 GB — leaves ~5.5 GB headroom for KV cache at 8K context.

## A100 80GB — Elevated Profile

| Model | Quantization | Est. VRAM |
|-------|-------------|-----------|
| `llama3.3:70b` | Q4_K_M | ~42 GB |
| All others | Same as 4090 | Same |

On A100, `llama3.3:70b` replaces `gemma2:27b` for Persona + Copywriting phases.

---

## Ollama Runtime Configuration

Applied via systemd override in `setup_hackathon_factory.sh`:

```ini
Environment="OLLAMA_HOST=0.0.0.0:11434"
Environment="OLLAMA_NUM_PARALLEL=1"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_KEEP_ALIVE=5m"
Environment="OLLAMA_FLASH_ATTENTION=1"
```

### Parameter Rationale

| Variable | Value | Purpose |
|----------|-------|---------|
| `OLLAMA_NUM_PARALLEL=1` | 1 | Prevents concurrent inference requests from allocating duplicate KV caches |
| `OLLAMA_MAX_LOADED_MODELS=1` | 1 | Hard cap: only one model weights set in VRAM at any time |
| `OLLAMA_KEEP_ALIVE=5m` | 5m | Safety TTL; overridden per-request with `keep_alive: 0` in pipeline |
| `OLLAMA_FLASH_ATTENTION=1` | 1 | Reduces attention memory footprint ~20% |

---

## Sequential Context Switching Protocol

### Force Eviction via API

```bash
# List loaded models
curl http://127.0.0.1:11434/api/ps

# Evict specific model
curl http://127.0.0.1:11434/api/generate -d '{
  "model": "qwen2.5-coder:32b",
  "prompt": "",
  "keep_alive": 0
}'

# Evict ALL models (run between every phase)
for model in $(curl -s http://127.0.0.1:11434/api/ps | jq -r '.models[].name'); do
  curl -s http://127.0.0.1:11434/api/generate -d "{\"model\": \"$model\", \"prompt\": \"\", \"keep_alive\": 0}"
done
```

### Orchestration Sequence with Eviction Gates

```
GATE 0: evict_all()
  ├─ LOAD  deepseek-r1:14b     → Agent 1 (Strategy)
  └─ EVICT deepseek-r1:14b

GATE 1: evict_all()
  ├─ LOAD  gemma2:27b          → Agent 2 (Persona)
  └─ EVICT gemma2:27b

GATE 2: evict_all()
  ├─ LOAD  qwen2.5-coder:32b   → Agent 3 (Code + PPTX)
  └─ EVICT qwen2.5-coder:32b

GATE 3: evict_all()
  ├─ LOAD  llama3.2-vision     → Agent 4 (Vision Audit)
  └─ EVICT llama3.2-vision

GATE 4 (conditional): evict_all()
  ├─ LOAD  qwen2.5-coder:32b   → Agent 3 fix loop (if vision failed)
  └─ GOTO GATE 3 (max 5 iterations)

GATE 5: evict_all()
  ├─ LOAD  gemma2:27b          → Agent 5 (Turkish Report)
  └─ EVICT gemma2:27b

GATE 6: evict_all()
  ├─ LOAD  deepseek-r1:14b     → Agent 6 (Jury)
  └─ EVICT deepseek-r1:14b

GATE 7: evict_all() → PIPELINE COMPLETE
```

Implemented in `orchestrator/vram_manager.py` — every `preload()` call evicts the previous model before loading the next.

---

## Quantization Specifications

### Production Pull Commands (pre-quantized from Ollama registry)

```bash
ollama pull deepseek-r1:14b        # Q4_K_M, ~9GB
ollama pull qwen2.5-coder:32b      # Q4_K_M, ~19GB
ollama pull llama3.2-vision:latest # Q4_K_M, ~8GB
ollama pull gemma2:27b             # Q4_K_M, ~16GB
```

### Custom Modelfile (if re-quantization needed)

```dockerfile
# config/ollama/Modelfile.qwen32b-q4
FROM qwen2.5-coder:32b
PARAMETER num_ctx 32768
PARAMETER temperature 0.2
PARAMETER num_gpu 999
```

```bash
ollama create qwen2.5-coder:32b-factory -f config/ollama/Modelfile.qwen32b-q4
```

### Precision Thresholds

| Model Size | Minimum Quant | Max Context (4090) | Quality Impact |
|-----------|---------------|-------------------|----------------|
| ≤14B | Q4_K_M or Q8_0 | 16K | Negligible for reasoning |
| 27-32B | Q4_K_M only | 8-32K | Acceptable for code gen |
| 70B | Q4_K_M (A100 only) | 8K | Required for persona nuance |
| Vision | Q4_K_M | 4K + images | Sufficient for layout audit |

**Do NOT use Q2_K or Q3_K_S** — code generation and Turkish copywriting quality degrades below Q4.

---

## OOM Prevention Checklist

1. Set `keep_alive: 0` on every inference request (done in `vram_manager.py`)
2. Call `evict_all()` between every agent phase
3. Never run Dify workflow nodes in parallel for GPU-bound agents
4. Monitor: `watch -n 1 'nvidia-smi --query-gpu=memory.used,memory.free --format=csv'`
5. If OOM occurs: `systemctl restart ollama && sleep 5` then resume from last checkpoint JSON

---

## Dify-Specific VRAM Guard

In Dify workflow settings for each LLM node:
- **Model**: assign per agent spec (see `agents/*.yaml`)
- **Max tokens**: Strategy=4096, Persona=2048, Code=8192, Copy=8192, Jury=4096
- **Disable** "Continue on error" for GPU nodes
- **Enable** sequential execution mode (disable parallel branches for LLM nodes)
