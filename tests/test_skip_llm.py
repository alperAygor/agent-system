"""Skip-LLM dry-run pipeline tests."""

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORCH = ROOT / "orchestrator"
sys.path.insert(0, str(ORCH))

os.environ["FACTORY_ROOT"] = str(ROOT)
os.environ["FACTORY_DATA"] = str(ROOT / "data")


def test_skip_llm_pipeline_corporate(tmp_path):
    from pipeline_runner import execute_pipeline

    brief = tmp_path / "brief.txt"
    brief.write_text("Dry-run corporate brief", encoding="utf-8")
    run_id = "pytest_skip_llm"

    artifacts = asyncio.run(
        execute_pipeline(
            brief,
            run_id=run_id,
            workflow_type="corporate",
            skip_llm=True,
        )
    )

    assert artifacts["skip_llm"] is True
    assert artifacts["quality_gates"]["vision"]["passed"] is True
    manifest_path = ROOT / "data" / "outputs" / run_id / "pipeline_manifest.json"
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["workflow_type"] == "corporate"
    assert (ROOT / "data" / "outputs" / run_id / "05_proje_teslim_raporu.md").exists()
