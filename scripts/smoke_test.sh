#!/usr/bin/env bash
# Hackathon Factory — post-deploy smoke tests
set -euo pipefail

FACTORY_ROOT="${FACTORY_ROOT:-/opt/hackathon-factory}"
PASS=${FACTORY_UI_PASSWORD:-}
AUTH=()
[[ -n "$PASS" ]] && AUTH=(-H "X-Factory-Password: $PASS")
RUN_GOLDEN=false
RUN_SKIP_LLM=false

for arg in "$@"; do
  case "$arg" in
    --golden) RUN_GOLDEN=true ;;
    --skip-llm) RUN_SKIP_LLM=true ;;
  esac
done

echo "=== Hackathon Factory Smoke Test ==="

check() {
  local name="$1" url="$2"
  if curl -sf "${AUTH[@]}" "$url" >/dev/null; then
    echo "OK  $name"
  else
    echo "FAIL $name ($url)"
    exit 1
  fi
}

if [[ "$RUN_GOLDEN" == false && "$RUN_SKIP_LLM" == false ]]; then
  check "Web Panel" "http://127.0.0.1:8888/api/health"
  check "Dify API" "http://127.0.0.1:5001/health"
  check "MCP Gateway" "http://127.0.0.1:8100/health"
  check "Search Tool" "http://127.0.0.1:8090/health"
  check "Langfuse" "http://127.0.0.1:3000/api/public/health"
  check "Qdrant" "http://127.0.0.1:6333/collections"
  check "Ollama" "http://127.0.0.1:11434/api/tags"
fi

echo "=== Python import check ==="
cd "$FACTORY_ROOT/orchestrator"
python3 -c "
from schema_validator import validate_phase_output, parse_json_response
from paths import DATA_DIR, OUTPUTS
from exceptions import VisionGateError
from profile_loader import apply_model_profile
print('OK  orchestrator imports')
"

echo "=== Pytest suite ==="
if [[ -f "$FACTORY_ROOT/tests/test_schema_validator.py" ]]; then
  python3 -m pytest "$FACTORY_ROOT/tests/test_schema_validator.py" -q
fi

if [[ "$RUN_GOLDEN" == true ]]; then
  python3 -m pytest "$FACTORY_ROOT/tests/test_golden_manifest.py" -q
fi

if [[ "$RUN_SKIP_LLM" == true ]]; then
  python3 -m pytest "$FACTORY_ROOT/tests/test_skip_llm.py" -q
  BRIEF="$FACTORY_ROOT/config/golden_briefs/corporate.txt"
  RUN_ID="smoke_$(date +%Y%m%d_%H%M%S)"
  FACTORY_ROOT="$FACTORY_ROOT" FACTORY_DATA="$FACTORY_ROOT/data" \
    python3 "$FACTORY_ROOT/orchestrator/pipeline_runner.py" \
    --skip-llm --brief "$BRIEF" --run-id "$RUN_ID" --workflow-type corporate
  test -f "$FACTORY_ROOT/data/outputs/$RUN_ID/pipeline_manifest.json"
  echo "OK  skip-llm pipeline dry-run ($RUN_ID)"
fi

echo "=== All smoke checks passed ==="
