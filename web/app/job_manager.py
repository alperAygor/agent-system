"""
Job manager — queue, cancel, stale recovery, background pipeline execution.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import zipfile
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from paths import DATA_DIR, JOBS_DIR, OUTPUTS, UPLOADS

FACTORY_ROOT = Path(os.getenv("FACTORY_ROOT", "/opt/hackathon-factory"))
ORCHESTRATOR_DIR = FACTORY_ROOT / "orchestrator"
if str(ORCHESTRATOR_DIR) not in sys.path:
    sys.path.insert(0, str(ORCHESTRATOR_DIR))

logger = logging.getLogger("job_manager")

_active_tasks: dict[str, asyncio.Task] = {}
_cancel_flags: dict[str, bool] = {}
_job_queue: deque[str] = deque()
_queue_processor_running = False


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _job_path(job_id: str) -> Path:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    return JOBS_DIR / f"{job_id}.json"


def _log_path(job_id: str) -> Path:
    return JOBS_DIR / f"{job_id}.log"


def load_job(job_id: str) -> dict | None:
    path = _job_path(job_id)
    if not path.exists():
        return None
    job = json.loads(path.read_text(encoding="utf-8"))
    return enrich_job(job)


def enrich_job(job: dict) -> dict:
    """Merge pipeline manifest fields into job response for UI."""
    run_dir = OUTPUTS / job.get("job_id", "")
    manifest_path = run_dir / "pipeline_manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            job["quality_gates"] = {
                **job.get("quality_gates", {}),
                **manifest.get("quality_gates", {}),
            }
            job["search_degraded"] = manifest.get("search_degraded", False)
            job["rag_indexed_chunks"] = manifest.get("rag_indexed_chunks", 0)
            job["rag_index_stats"] = manifest.get("rag_index_stats", {})
        except json.JSONDecodeError:
            pass
    return job


def save_job(job: dict) -> None:
    _job_path(job["job_id"]).write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")


def append_log(job_id: str, message: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    with _log_path(job_id).open("a", encoding="utf-8") as f:
        f.write(f"[{ts}] {message}\n")


def list_jobs(limit: int = 50) -> list[dict]:
    jobs: list[dict] = []
    for path in sorted(JOBS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            jobs.append(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue
        if len(jobs) >= limit:
            break
    return jobs


def recover_stale_jobs() -> int:
    """Mark interrupted running jobs on startup."""
    count = 0
    for path in JOBS_DIR.glob("*.json"):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if job.get("status") == "running":
            job["status"] = "interrupted"
            job["error"] = "Servis yeniden başlatıldı — görev yarıda kesildi"
            job["completed_at"] = _utc_now()
            save_job(job)
            append_log(job["job_id"], "Görev interrupted olarak işaretlendi (stale recovery)")
            count += 1
    return count


def create_job(
    *,
    title: str,
    workflow_type: str,
    brief_text: str,
    uploaded_files: list[str] | None = None,
) -> dict:
    job_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = OUTPUTS / job_id
    run_dir.mkdir(parents=True, exist_ok=True)

    UPLOADS.mkdir(parents=True, exist_ok=True)
    brief_path = UPLOADS / f"brief_{job_id}.txt"
    brief_path.write_text(brief_text, encoding="utf-8")

    job = {
        "job_id": job_id,
        "title": title,
        "workflow_type": workflow_type,
        "status": "queued",
        "current_phase": None,
        "phase_status": {},
        "progress_percent": 0,
        "created_at": _utc_now(),
        "started_at": None,
        "completed_at": None,
        "error": None,
        "quality_gates": {},
        "brief_path": str(brief_path),
        "output_dir": str(run_dir),
        "uploaded_files": uploaded_files or [],
        "langfuse_trace": None,
        "artifacts_summary": [],
    }
    save_job(job)
    append_log(job_id, f"Görev oluşturuldu: {title} ({workflow_type})")
    return job


def _phase_percent(phase: str, status: str, workflow_type: str = "hackathon") -> int:
    if workflow_type == "corporate":
        order = [
            "rag_index", "agent_01_strategy", "agent_02_persona",
            "agent_03_coding", "agent_04_vision", "agent_05_copywriter",
            "agent_06_jury", "complete",
        ]
    else:
        order = [
            "rag_index", "agent_01_strategy", "agent_02_persona",
            "agent_03_coding", "agent_04_vision", "agent_05_copywriter",
            "agent_06_jury", "complete",
        ]
    try:
        idx = order.index(phase)
    except ValueError:
        return 0
    base = int((idx / len(order)) * 100)
    if status == "done":
        base = int(((idx + 1) / len(order)) * 100)
    return min(base, 100)


def _on_progress(job_id: str, phase: str, status: str, message: str) -> None:
    job = load_job(job_id)
    if not job:
        return
    job["current_phase"] = phase
    job["phase_status"][phase] = {"status": status, "message": message, "at": _utc_now()}
    job["progress_percent"] = _phase_percent(phase, status, job.get("workflow_type", "hackathon"))
    if job["status"] == "queued":
        job["status"] = "running"
        job["started_at"] = _utc_now()
    append_log(job_id, f"{phase} → {status}: {message}")
    save_job(job)


def is_cancelled(job_id: str) -> bool:
    return _cancel_flags.get(job_id, False)


async def run_job(job_id: str) -> None:
    from exceptions import PipelineCancelledError, PipelineError, VisionGateError
    from pipeline_runner import PIPELINE_PHASES, execute_pipeline

    job = load_job(job_id)
    if not job:
        raise ValueError(f"Job not found: {job_id}")

    _cancel_flags[job_id] = False
    job["status"] = "running"
    job["started_at"] = _utc_now()
    job["phase_status"] = {p[0]: {"status": "pending", "message": p[1]} for p in PIPELINE_PHASES}
    save_job(job)
    append_log(job_id, "Pipeline başlatılıyor...")

    brief_path = Path(job["brief_path"])

    def progress_cb(phase: str, status: str, message: str = "") -> None:
        _on_progress(job_id, phase, status, message)

    def cancel_check() -> bool:
        return is_cancelled(job_id)

    try:
        artifacts = await execute_pipeline(
            brief_path,
            run_id=job_id,
            workflow_type=job.get("workflow_type", "hackathon"),
            on_progress=progress_cb,
            cancel_check=cancel_check,
        )
        job = load_job(job_id) or job
        job["status"] = "completed"
        job["completed_at"] = _utc_now()
        job["progress_percent"] = 100
        job["langfuse_trace"] = artifacts.get("langfuse_trace")
        job["quality_gates"] = artifacts.get("quality_gates", {})
        job["search_degraded"] = artifacts.get("search_degraded", False)
        job["rag_indexed_chunks"] = artifacts.get("rag_indexed_chunks", 0)
        job["rag_index_stats"] = artifacts.get("rag_index_stats", {})
        wf = job.get("workflow_type", "hackathon")
        job["artifacts_summary"] = [
            "01_strategy.json",
            "05_proje_teslim_raporu.md",
            "pipeline_manifest.json",
        ]
        if wf == "hackathon":
            job["artifacts_summary"].extend(["02_persona_matrix.json", "06_juri_savunma.md"])
        save_job(job)
        append_log(job_id, "Pipeline başarıyla tamamlandı.")
    except PipelineCancelledError as exc:
        job = load_job(job_id) or job
        job["status"] = "cancelled"
        job["error"] = str(exc)
        job["completed_at"] = _utc_now()
        save_job(job)
        append_log(job_id, f"İptal edildi: {exc}")
    except (VisionGateError, PipelineError) as exc:
        logger.exception("Job %s failed quality gate", job_id)
        job = load_job(job_id) or job
        job["status"] = "failed"
        job["error"] = str(exc)
        job["quality_gates"] = getattr(exc, "quality_gates", {})
        job["completed_at"] = _utc_now()
        save_job(job)
        append_log(job_id, f"KALİTE KAPISI HATASI: {exc}")
    except Exception as exc:
        logger.exception("Job %s failed", job_id)
        job = load_job(job_id) or job
        job["status"] = "failed"
        job["error"] = str(exc)
        job["completed_at"] = _utc_now()
        save_job(job)
        append_log(job_id, f"HATA: {exc}")
    finally:
        _active_tasks.pop(job_id, None)
        _cancel_flags.pop(job_id, None)
        await _process_queue()


async def _process_queue() -> None:
    global _queue_processor_running
    if _queue_processor_running or is_job_running():
        return
    if not _job_queue:
        return
    _queue_processor_running = True
    try:
        while _job_queue and not is_job_running():
            next_id = _job_queue.popleft()
            job = load_job(next_id)
            if job and job.get("status") == "queued":
                start_job_background(next_id)
                break
    finally:
        _queue_processor_running = False


def enqueue_job(job_id: str) -> None:
    if job_id not in _job_queue:
        _job_queue.append(job_id)


def start_job_background(job_id: str) -> None:
    if is_job_running():
        enqueue_job(job_id)
        job = load_job(job_id)
        if job:
            job["status"] = "queued"
            save_job(job)
            append_log(job_id, "Kuyruğa alındı — GPU meşgul")
        return
    if job_id in _active_tasks and not _active_tasks[job_id].done():
        raise RuntimeError("Görev zaten çalışıyor")
    task = asyncio.create_task(run_job(job_id))
    _active_tasks[job_id] = task


def cancel_job(job_id: str) -> bool:
    _cancel_flags[job_id] = True
    task = _active_tasks.get(job_id)
    if task and not task.done():
        task.cancel()
        append_log(job_id, "İptal isteği gönderildi")
        return True
    job = load_job(job_id)
    if job and job.get("status") == "queued":
        job["status"] = "cancelled"
        job["completed_at"] = _utc_now()
        job["error"] = "Kuyruktan iptal edildi"
        save_job(job)
        try:
            _job_queue.remove(job_id)
        except ValueError:
            pass
        return True
    return False


def get_logs(job_id: str, tail: int = 200) -> str:
    path = _log_path(job_id)
    if not path.exists():
        return ""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(lines[-tail:])


def build_download_zip(job_id: str) -> Path:
    run_dir = OUTPUTS / job_id
    if not run_dir.exists():
        raise FileNotFoundError("Çıktı klasörü bulunamadı")
    zip_path = JOBS_DIR / f"{job_id}_outputs.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in run_dir.rglob("*"):
            if file.is_file():
                zf.write(file, arcname=str(file.relative_to(run_dir)))
    return zip_path


def is_job_running() -> bool:
    return any(not t.done() for t in _active_tasks.values())


def get_queue_position(job_id: str) -> int | None:
    try:
        return list(_job_queue).index(job_id) + 1
    except ValueError:
        return None
