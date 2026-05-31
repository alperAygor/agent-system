#!/usr/bin/env python3
"""
Progress-aware pipeline runner with quality gates, workflow branching, and critic loops.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import httpx

from fixture_loader import vision_fixture
from critic_engine import CriticEngine
from exceptions import PipelineCancelledError, VisionGateError
from langfuse_tracer import PipelineTracer
from mcp_client import MCPClient
from model_router import ModelRouter
from paths import DATA_DIR, OUTPUTS, UPLOADS, run_png_dir
from rag_memory import RAGMemoryLayer
from sandbox_debug_loop import run_with_self_correction
from schema_validator import parse_json_response, validate_phase_output
from vram_manager import AgentPhase, VRAMManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pipeline_runner")

SEARCH_URL = os.getenv("SEARCH_TOOL_URL", "http://127.0.0.1:8090")
SANDBOX_URL = os.getenv("CODE_EXECUTION_ENDPOINT", "http://127.0.0.1:8194")
SANDBOX_KEY = os.getenv("CODE_EXECUTION_API_KEY", "hackathon-sandbox-key-2026")
MAX_VISION_RETRIES = int(os.getenv("PIPELINE_MAX_VISION_RETRIES", "5"))
MAX_CODE_RETRIES = int(os.getenv("PIPELINE_MAX_CODE_RETRIES", "5"))
GITHUB_PUSH = os.getenv("GITHUB_AUTO_PUSH", "false").lower() == "true"
SKIP_LLM_ENV = os.getenv("SKIP_LLM", "").lower() in ("1", "true", "yes")

STUB_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

PIPELINE_PHASES = [
    ("rag_index", "RAG bellek indeksleme"),
    ("agent_01_strategy", "Strateji & düzenleyici analiz"),
    ("agent_02_persona", "Sentetik kullanıcı paneli"),
    ("agent_03_coding", "Veri bilimi & sunum kodu"),
    ("agent_04_vision", "Görsel kalite denetimi"),
    ("agent_05_copywriter", "Türkçe proje raporu"),
    ("agent_06_jury", "Jüri simülasyonu"),
    ("complete", "Tamamlandı"),
]

ProgressCallback = Callable[[str, str, str], None]
CancelCheck = Callable[[], bool]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def emit(on_progress: ProgressCallback | None, phase: str, status: str, message: str = "") -> None:
    if on_progress:
        on_progress(phase, status, message)
    logger.info("[%s] %s — %s", phase, status, message or phase)


def check_cancelled(cancel_check: CancelCheck | None) -> None:
    if cancel_check and cancel_check():
        raise PipelineCancelledError("Görev kullanıcı tarafından iptal edildi")


async def write_output(
    mcp: MCPClient,
    run_dir: Path,
    skip_llm: bool,
    mcp_rel: str,
    content: str | bytes,
) -> None:
    if skip_llm:
        prefix = f"outputs/{run_dir.name}/"
        local_rel = mcp_rel[len(prefix):] if mcp_rel.startswith(prefix) else Path(mcp_rel).name
        target = run_dir / local_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        return
    await mcp.write_file(mcp_rel, content)


def create_stub_artifacts(run_dir: Path) -> None:
    png_dir = run_dir / "png"
    slides_dir = run_dir / "slides"
    png_dir.mkdir(parents=True, exist_ok=True)
    slides_dir.mkdir(parents=True, exist_ok=True)
    (png_dir / "slide_01.png").write_bytes(STUB_PNG)
    (slides_dir / "hackathon_presentation.pptx").write_bytes(b"PK dry-run pptx stub")


async def safe_evict(vram: VRAMManager, skip_llm: bool) -> None:
    if not skip_llm:
        await safe_evict(vram, skip_llm)


async def dual_search(query: str, *, skip_llm: bool = False) -> dict:
    if skip_llm:
        return {
            "query": query,
            "search_degraded": False,
            "surface": {"results": [], "provider": "dry-run"},
            "deep": {"results": [], "provider": "dry-run"},
        }
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            f"{SEARCH_URL}/dual_search",
            params={"query": query, "language": "tr-TR"},
        )
        resp.raise_for_status()
        return resp.json()


async def _async_collect_png_paths(run_id: str, mcp: MCPClient, coding_output: dict) -> list[str]:
    png_dir = run_png_dir(run_id)
    paths = sorted(str(p) for p in png_dir.glob("*.png")) if png_dir.exists() else []
    if not paths:
        listing = await mcp.list_directory(f"outputs/{run_id}/png", recursive=False)
        paths = [
            str(DATA_DIR / "outputs" / run_id / "png" / e["name"])
            for e in listing.get("entries", [])
            if e.get("name", "").endswith(".png")
        ]
    if not paths:
        for p in coding_output.get("slide_png_paths", []):
            if str(p).startswith("/"):
                resolved = Path(p)
                if not resolved.exists():
                    resolved = DATA_DIR / str(p).lstrip("/factory-data/").lstrip("/")
                if resolved.exists():
                    paths.append(str(resolved))
            else:
                candidate = DATA_DIR / p
                if candidate.exists():
                    paths.append(str(candidate))
    return paths


async def execute_pipeline(
    competition_brief_path: Path,
    *,
    run_id: str | None = None,
    workflow_type: str = "hackathon",
    on_progress: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
    skip_llm: bool | None = None,
) -> dict:
    skip_llm = SKIP_LLM_ENV if skip_llm is None else skip_llm
    router = ModelRouter(workflow_type=workflow_type, skip_llm=skip_llm)
    vram = VRAMManager()
    mcp = MCPClient()
    rag = RAGMemoryLayer()
    critic = CriticEngine(vram, skip_llm=skip_llm)

    run_id = run_id or datetime.now().strftime("%Y%m%d_%H%M%S")
    router._run_id = run_id
    run_dir = OUTPUTS / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    is_corporate = workflow_type == "corporate"

    tracer = PipelineTracer(run_id)
    brief = competition_brief_path.read_text(encoding="utf-8")
    quality_gates: dict = {}
    artifacts: dict = {
        "run_id": run_id,
        "workflow_type": workflow_type,
        "started_at": utc_now(),
        "version": "v3.2",
        "skip_llm": skip_llm,
        "phases": {},
        "quality_gates": quality_gates,
        "langfuse_trace": tracer.get_trace_url(),
    }

    check_cancelled(cancel_check)
    emit(on_progress, "rag_index", "running", "Belgeler indeksleniyor")
    with tracer.span("rag_index", metadata={"phase": "init", "skip_llm": skip_llm}):
        rag_stats = await rag.index_all(skip_embed=skip_llm)
        artifacts["rag_index_stats"] = rag_stats
        artifacts["rag_indexed_chunks"] = rag_stats.get("new_chunks", 0)
    rag_msg = (
        f"{rag_stats.get('changed_files', 0)} dosya güncellendi, "
        f"{rag_stats.get('new_chunks', 0)} yeni parça indekslendi"
    )
    if rag_stats.get("embed_skipped"):
        rag_msg += " (embed atlandı — dry-run)"
    emit(on_progress, "rag_index", "done", rag_msg)

    check_cancelled(cancel_check)
    emit(on_progress, "agent_01_strategy", "running", "Web araması ve strateji üretiliyor")
    with tracer.span("agent_01_strategy", model="deepseek-r1:14b"):
        search_data = await dual_search(brief[:500], skip_llm=skip_llm)
        rag_ctx = "" if skip_llm else await rag.get_phase_context("strategy", brief[:1000])
        artifacts["search_degraded"] = search_data.get("search_degraded", False)
        strategy_input = json.dumps(
            {
                "competition_brief": brief,
                "search_results": search_data,
                "search_degraded": search_data.get("search_degraded", False),
                "rag_context": rag_ctx,
            },
            ensure_ascii=False,
        )
        strategy = await router.run_phase(AgentPhase.STRATEGY, strategy_input, temperature=0.4)
        await safe_evict(vram, skip_llm)

        with tracer.span("critic_review", metadata={"target": "strategy"}):
            critic_result = await critic.review_strategy(strategy)
            quality_gates["strategy_critic"] = critic_result
            if CriticEngine.should_revise(critic_result):
                revision = critic_result.get("revision_instructions", "")
                strategy = await router.run_phase(
                    AgentPhase.STRATEGY,
                    json.dumps({"strategy": strategy, "revision": revision}, ensure_ascii=False),
                    temperature=0.35,
                )
                await safe_evict(vram, skip_llm)

        await write_output(
            mcp, run_dir, skip_llm,
            f"outputs/{run_id}/01_strategy.json",
            json.dumps(strategy, ensure_ascii=False, indent=2),
        )
        artifacts["phases"]["strategy"] = strategy
    emit(on_progress, "agent_01_strategy", "done", "Strateji çerçevesi hazır")

    persona_matrix: dict = {}
    if not is_corporate:
        check_cancelled(cancel_check)
        emit(on_progress, "agent_02_persona", "running", "3 persona simülasyonu")
        with tracer.span("agent_02_persona", model=router.model_for_phase(AgentPhase.PERSONA)):
            rag_ctx = await rag.get_phase_context("persona", json.dumps(strategy)[:1000])
            persona_matrix = await router.run_phase(
                AgentPhase.PERSONA,
                json.dumps({"strategy": strategy, "rag_context": rag_ctx}, ensure_ascii=False),
                temperature=0.7,
            )
            await write_output(
                mcp, run_dir, skip_llm,
                f"outputs/{run_id}/02_persona_matrix.json",
                json.dumps(persona_matrix, ensure_ascii=False, indent=2),
            )
            artifacts["phases"]["persona"] = persona_matrix
        await safe_evict(vram, skip_llm)
        emit(on_progress, "agent_02_persona", "done", "Persona matrisi tamam")
    else:
        emit(on_progress, "agent_02_persona", "done", "Kurumsal mod — atlandı")
        quality_gates["persona_skipped"] = True

    coding_input = json.dumps(
        {
            "strategy": strategy,
            "persona_matrix": persona_matrix,
            "mcp_root": str(DATA_DIR),
            "mcp_output_dir": f"outputs/{run_id}",
            "data_dir": str(UPLOADS),
        },
        ensure_ascii=False,
    )
    vision_passed = False
    vision_attempt = 0
    coding_output: dict = {}
    last_vision_report: dict = {}

    if skip_llm:
        create_stub_artifacts(run_dir)
        emit(on_progress, "agent_03_coding", "running", "Dry-run kod fazı")
        coding_output = await router.run_phase(AgentPhase.CODING, coding_input, temperature=0.2)
        await write_output(
            mcp, run_dir, skip_llm,
            f"outputs/{run_id}/python/analysis.py",
            coding_output["scripts"][0]["code"],
        )
        vision_passed = True
        vision_attempt = 1
        last_vision_report = vision_fixture()
        quality_gates["vision"] = {"passed": True, "attempts": 1, "dry_run": True}
        emit(on_progress, "agent_03_coding", "done", "Dry-run sunum stub oluşturuldu")
        emit(on_progress, "agent_04_vision", "done", "Dry-run vision atlandı")
    else:
        async def llm_fix_fn(system: str, user: str) -> str:
            await vram.preload(AgentPhase.CODING)
            messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
            result = await vram.chat(AgentPhase.CODING, messages, temperature=0.15)
            await safe_evict(vram, skip_llm)
            return result

        while not vision_passed and vision_attempt < MAX_VISION_RETRIES:
            check_cancelled(cancel_check)
            vision_attempt += 1
            emit(on_progress, "agent_03_coding", "running", f"Kod üretimi deneme {vision_attempt}")

            with tracer.span("agent_03_coding", model="qwen2.5-coder:32b", metadata={"attempt": vision_attempt}):
                rag_ctx = await rag.get_phase_context("coding", brief[:500])
                coding_output = await router.run_phase(
                    AgentPhase.CODING,
                    json.dumps({**json.loads(coding_input), "rag_context": rag_ctx}, ensure_ascii=False),
                    temperature=0.2,
                )
                await safe_evict(vram, skip_llm)

                all_scripts_ok = True
                for script in coding_output.get("scripts", []):
                    debug_result = await run_with_self_correction(
                        script_name=script.get("name", "unnamed"),
                        initial_code=script["code"],
                        sandbox_url=SANDBOX_URL,
                        sandbox_api_key=SANDBOX_KEY,
                        llm_fix_fn=llm_fix_fn,
                        max_retries=MAX_CODE_RETRIES,
                        trace_fn=tracer.log_sandbox_attempt,
                    )
                    script["debug_result"] = {
                        "success": debug_result.success,
                        "attempts": debug_result.attempts,
                        "history": debug_result.execution_history,
                    }
                    script["code"] = debug_result.final_code

                    if debug_result.success:
                        await mcp.write_file(
                            f"outputs/{run_id}/python/{script.get('name', 'script')}.py",
                            debug_result.final_code,
                        )
                    else:
                        all_scripts_ok = False
                        coding_input = json.dumps(
                            {
                                "strategy": strategy,
                                "persona_matrix": persona_matrix,
                                "sandbox_error": debug_result.last_result.error_message,
                                "failed_script": script.get("name"),
                            },
                            ensure_ascii=False,
                        )
                        break

                if not all_scripts_ok:
                    continue

            png_paths = await _async_collect_png_paths(run_id, mcp, coding_output)
            if not png_paths:
                quality_gates["missing_png"] = {"attempt": vision_attempt, "passed": False}
                emit(on_progress, "agent_04_vision", "retry", "PNG çıktıları bulunamadı — kod düzeltiliyor")
                coding_input = json.dumps(
                    {
                        "strategy": strategy,
                        "persona_matrix": persona_matrix,
                        "missing_png_outputs": True,
                        "expected_dir": str(run_png_dir(run_id)),
                    },
                    ensure_ascii=False,
                )
                continue

            check_cancelled(cancel_check)
            emit(on_progress, "agent_04_vision", "running", f"Slayt denetimi ({len(png_paths)} PNG)")
            with tracer.span("agent_04_vision", model="llama3.2-vision:latest"):
                vision_prompt = router.load_system_prompt(AgentPhase.VISION)
                vision_raw = await router.vram.vision_audit(png_paths, vision_prompt)
                await safe_evict(vram, skip_llm)
                try:
                    vision_report = parse_json_response(vision_raw)
                    errors = validate_phase_output(AgentPhase.VISION, vision_report)
                    if errors:
                        vision_report["overall_pass"] = False
                        vision_report["validation_errors"] = errors
                except json.JSONDecodeError:
                    vision_report = {"overall_pass": False, "issues": [{"description": "Invalid vision JSON"}]}
                last_vision_report = vision_report

                await mcp.write_file(
                    f"outputs/{run_id}/04_vision_audit_{vision_attempt}.json",
                    json.dumps(vision_report, ensure_ascii=False, indent=2),
                )

                if vision_report.get("overall_pass", False):
                    vision_passed = True
                    quality_gates["vision"] = {"passed": True, "attempts": vision_attempt}
                    emit(on_progress, "agent_04_vision", "done", "Görsel denetim geçti")
                else:
                    quality_gates["vision"] = {"passed": False, "attempt": vision_attempt}
                    emit(on_progress, "agent_04_vision", "retry", "Düzeltme gerekli")
                    coding_input = json.dumps(
                        {
                            "strategy": strategy,
                            "persona_matrix": persona_matrix,
                            "vision_errors": vision_report.get("issues", []),
                        },
                        ensure_ascii=False,
                    )

        if not vision_passed:
            quality_gates["vision"] = {
                "passed": False,
                "attempts": vision_attempt,
                "last_report": last_vision_report,
            }
            raise VisionGateError(
                f"Görsel kalite kapısı geçilemedi ({vision_attempt} deneme). "
                f"PNG sayısı veya slayt düzeni uygun değil.",
                quality_gates=quality_gates,
            )

        emit(on_progress, "agent_03_coding", "done", "Sunum ve analiz kodu tamam")
    artifacts["phases"]["coding"] = coding_output

    check_cancelled(cancel_check)
    emit(on_progress, "agent_05_copywriter", "running", "Türkçe rapor yazılıyor")
    with tracer.span("agent_05_copywriter", model=router.model_for_phase(AgentPhase.COPYWRITING)):
        rag_ctx = "" if skip_llm else await rag.get_phase_context("copywriting", brief[:500])
        copy_input = json.dumps(
            {
                "strategy": strategy,
                "persona_matrix": persona_matrix,
                "coding_output": coding_output,
                "search_logs": search_data,
                "rag_context": rag_ctx,
                "workflow_type": workflow_type,
            },
            ensure_ascii=False,
        )
        report = await router.run_phase(AgentPhase.COPYWRITING, copy_input, temperature=0.5)
        await safe_evict(vram, skip_llm)

        with tracer.span("critic_review", metadata={"target": "report"}):
            report_critic = await critic.review_report(report)
            quality_gates["report_critic"] = report_critic
            if CriticEngine.should_revise(report_critic):
                report = await router.run_phase(
                    AgentPhase.COPYWRITING,
                    json.dumps(
                        {
                            "report": report,
                            "revision": report_critic.get("revision_instructions", ""),
                        },
                        ensure_ascii=False,
                    ),
                    temperature=0.45,
                )
                await safe_evict(vram, skip_llm)

        await write_output(
            mcp, run_dir, skip_llm,
            f"outputs/{run_id}/05_turkish_report.json",
            json.dumps(report, ensure_ascii=False, indent=2),
        )
        if report.get("full_report_markdown"):
            await write_output(
                mcp, run_dir, skip_llm,
                f"outputs/{run_id}/05_proje_teslim_raporu.md",
                report["full_report_markdown"],
            )
        artifacts["phases"]["copywriting"] = report
    emit(on_progress, "agent_05_copywriter", "done", "Proje raporu hazır")

    jury: dict = {}
    if not is_corporate:
        check_cancelled(cancel_check)
        emit(on_progress, "agent_06_jury", "running", "Jüri savunma belgesi üretiliyor")
        with tracer.span("agent_06_jury", model="deepseek-r1:14b"):
            rag_ctx = "" if skip_llm else await rag.get_phase_context("jury", report.get("title", brief[:200]))
            jury = await router.run_phase(
                AgentPhase.JURY,
                json.dumps({"report": report, "strategy": strategy, "rag_context": rag_ctx}, ensure_ascii=False),
                temperature=0.6,
            )
            await write_output(
                mcp, run_dir, skip_llm,
                f"outputs/{run_id}/06_jury_defense.json",
                json.dumps(jury, ensure_ascii=False, indent=2),
            )
            if jury.get("defense_document_markdown"):
                await write_output(
                    mcp, run_dir, skip_llm,
                    f"outputs/{run_id}/06_juri_savunma.md",
                    jury["defense_document_markdown"],
                )
            artifacts["phases"]["jury"] = jury
        await safe_evict(vram, skip_llm)
        emit(on_progress, "agent_06_jury", "done", "Jüri savunması hazır")
    else:
        emit(on_progress, "agent_06_jury", "done", "Kurumsal mod — atlandı")
        quality_gates["jury_skipped"] = True

    if GITHUB_PUSH and os.getenv("GITHUB_TOKEN"):
        with tracer.span("mcp_github_push"):
            files_to_push: list[dict[str, str]] = []
            binary_ext = {".pptx", ".png", ".xlsx"}
            for path in run_dir.rglob("*"):
                if not path.is_file():
                    continue
                rel = str(path.relative_to(run_dir))
                entry: dict[str, str] = {"path": f"runs/{run_id}/{rel}"}
                if path.suffix.lower() in binary_ext:
                    entry["content"] = base64.b64encode(path.read_bytes()).decode()
                    entry["encoding"] = "base64"
                elif path.suffix.lower() in (".md", ".json", ".py", ".txt", ".csv"):
                    entry["content"] = path.read_text(encoding="utf-8", errors="replace")
                else:
                    continue
                files_to_push.append(entry)
            if files_to_push:
                branch = f"factory-run-{run_id}"
                await mcp.push_to_github(files_to_push[:20], branch, f"Hackathon Factory run {run_id}")

    artifacts["completed_at"] = utc_now()
    artifacts["output_dir"] = str(run_dir)
    artifacts["quality_gates"] = quality_gates
    (run_dir / "pipeline_manifest.json").write_text(json.dumps(artifacts, ensure_ascii=False, indent=2))
    tracer.flush()
    emit(on_progress, "complete", "done", "Pipeline tamamlandı")
    logger.info("Pipeline complete: %s", run_dir)
    return artifacts


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Hackathon Factory Pipeline")
    parser.add_argument("--skip-llm", action="store_true", help="Dry-run without Ollama LLM calls")
    parser.add_argument("--brief", type=str, default="", help="Path to brief file")
    parser.add_argument("--run-id", type=str, default="", help="Optional run/job id")
    parser.add_argument("--workflow-type", choices=["hackathon", "corporate"], default="hackathon")
    args = parser.parse_args()

    skip_llm = args.skip_llm or SKIP_LLM_ENV
    brief_path = Path(args.brief) if args.brief else UPLOADS / "competition_brief.txt"
    if not brief_path.exists():
        logger.error("Missing competition brief: %s", brief_path)
        sys.exit(1)

    async def _run() -> dict:
        return await execute_pipeline(
            brief_path,
            run_id=args.run_id or None,
            workflow_type=args.workflow_type,
            skip_llm=skip_llm,
        )

    result = asyncio.run(_run())
    logger.info("Pipeline finished: %s (skip_llm=%s)", result.get("output_dir"), skip_llm)


if __name__ == "__main__":
    main()
