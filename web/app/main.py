"""
Hackathon Factory — Web Control Panel API
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from job_manager import (
    build_download_zip,
    cancel_job,
    create_job,
    get_logs,
    get_queue_position,
    is_job_running,
    list_jobs,
    load_job,
    recover_stale_jobs,
    start_job_background,
)

FACTORY_ROOT = Path(os.getenv("FACTORY_ROOT", "/opt/hackathon-factory"))
UPLOADS = FACTORY_ROOT / "data" / "uploads"
OUTPUTS = FACTORY_ROOT / "data" / "outputs"
UI_PASSWORD = os.getenv("FACTORY_UI_PASSWORD", "")
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(50 * 1024 * 1024)))
ALLOWED_EXTENSIONS = {".pdf", ".csv", ".xlsx", ".xls", ".txt", ".md", ".pptx", ".png"}
OLLAMA_URL = os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434")
DIFY_URL = os.getenv("DIFY_API_URL", "http://api:5001")
MCP_URL = os.getenv("MCP_GATEWAY_URL", "http://mcp_gateway:8100")
LANGFUSE_URL = os.getenv("LANGFUSE_HOST", "http://langfuse:3000")
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333")
PUBLIC_LANGFUSE = os.getenv("PUBLIC_LANGFUSE_URL", "http://127.0.0.1:3000")
PUBLIC_DIFY = os.getenv("PUBLIC_DIFY_URL", "http://127.0.0.1:80")

app = FastAPI(title="Hackathon Factory Control Panel", version="1.1.0")


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not UI_PASSWORD:
            return await call_next(request)
        if request.url.path in ("/", "/static") or request.url.path.startswith("/static/"):
            return await call_next(request)
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        if request.url.path == "/api/config":
            return await call_next(request)
        token = request.headers.get("X-Factory-Password", "")
        if not token:
            token = request.query_params.get("password", "")
        if token != UI_PASSWORD:
            return HTMLResponse('{"detail":"Geçersiz parola"}', status_code=401, media_type="application/json")
        return await call_next(request)


app.add_middleware(AuthMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = Path(__file__).parent.parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.on_event("startup")
async def startup():
    n = recover_stale_jobs()
    if n:
        print(f"Recovered {n} stale job(s)")


@app.get("/", response_class=HTMLResponse)
async def index():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/api/config")
async def get_config():
    return {
        "auth_required": bool(UI_PASSWORD),
        "public_urls": {"langfuse": PUBLIC_LANGFUSE, "dify": PUBLIC_DIFY},
        "workflow_types": [
            {"id": "hackathon", "label": "Hackathon / Vaka Yarışması"},
            {"id": "corporate", "label": "Kurumsal İş Akışı (Özet + Sunum)"},
        ],
        "max_upload_mb": MAX_UPLOAD_BYTES // (1024 * 1024),
        "model_profile": os.getenv("MODEL_PROFILE", "4090-quality"),
    }


@app.get("/api/rag/status")
async def api_rag_status():
    ORCH = FACTORY_ROOT / "orchestrator"
    if str(ORCH) not in sys.path:
        sys.path.insert(0, str(ORCH))
    from rag_memory import RAGMemoryLayer

    rag = RAGMemoryLayer()
    return rag.get_index_stats()


@app.get("/api/health")
async def system_health():
    checks = {}

    async def ping(name: str, url: str, path: str = ""):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(f"{url.rstrip('/')}{path}")
                checks[name] = {"ok": r.status_code < 400, "status": r.status_code}
        except Exception as exc:
            checks[name] = {"ok": False, "error": str(exc)}

    await ping("ollama", OLLAMA_URL, "/api/tags")
    await ping("dify", DIFY_URL, "/health")
    await ping("mcp", MCP_URL, "/health")
    await ping("langfuse", LANGFUSE_URL, "/api/public/health")
    await ping("qdrant", QDRANT_URL, "/collections")

    return {"healthy": all(c.get("ok") for c in checks.values()), "services": checks, "job_running": is_job_running()}


@app.get("/api/jobs")
async def api_list_jobs():
    return {"jobs": list_jobs()}


@app.get("/api/jobs/{job_id}")
async def api_get_job(job_id: str):
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Görev bulunamadı")
    qpos = get_queue_position(job_id)
    if qpos:
        job["queue_position"] = qpos
    return job


@app.get("/api/jobs/{job_id}/logs")
async def api_job_logs(job_id: str, tail: int = 200):
    if not load_job(job_id):
        raise HTTPException(status_code=404, detail="Görev bulunamadı")
    return {"logs": get_logs(job_id, tail=tail)}


@app.get("/api/jobs/{job_id}/stream")
async def api_job_stream(job_id: str):
    if not load_job(job_id):
        raise HTTPException(status_code=404, detail="Görev bulunamadı")

    async def event_generator():
        last_log_len = 0
        while True:
            job = load_job(job_id)
            if not job:
                break
            payload = {
                "status": job.get("status"),
                "progress_percent": job.get("progress_percent", 0),
                "current_phase": job.get("current_phase"),
                "phase_status": job.get("phase_status", {}),
                "error": job.get("error"),
            }
            yield f"data: {__import__('json').dumps(payload, ensure_ascii=False)}\n\n"
            if job.get("status") in ("completed", "failed", "cancelled", "interrupted"):
                break
            await asyncio.sleep(2)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/api/jobs/{job_id}/preview")
async def api_job_preview(job_id: str):
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Görev bulunamadı")
    run_dir = OUTPUTS / job_id
    preview: dict = {
        "markdown": None,
        "png_urls": [],
        "files": [],
        "pptx_url": None,
        "quality_summary": job.get("quality_gates", {}),
    }
    md_path = run_dir / "05_proje_teslim_raporu.md"
    if md_path.exists():
        text = md_path.read_text(encoding="utf-8", errors="replace")
        preview["markdown"] = text[:8000]
    pptx_path = run_dir / "slides" / "hackathon_presentation.pptx"
    if pptx_path.exists():
        preview["pptx_url"] = f"/api/jobs/{job_id}/files/slides/hackathon_presentation.pptx"
    png_dir = run_dir / "png"
    if png_dir.exists():
        preview["png_urls"] = [
            f"/api/jobs/{job_id}/files/png/{p.name}" for p in sorted(png_dir.glob("*.png"))[:20]
        ]
    for p in sorted(run_dir.rglob("*")):
        if p.is_file():
            preview["files"].append(str(p.relative_to(run_dir)))
    manifest_path = run_dir / "pipeline_manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            preview["quality_summary"] = manifest.get("quality_gates", preview["quality_summary"])
            preview["search_degraded"] = manifest.get("search_degraded", False)
            preview["rag_index_stats"] = manifest.get("rag_index_stats", {})
        except json.JSONDecodeError:
            pass
    return preview


@app.post("/api/jobs")
async def api_create_job(
    title: Annotated[str, Form()],
    workflow_type: Annotated[str, Form()] = "hackathon",
    brief: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    files: list[UploadFile] = File(default=[]),
):
    if UI_PASSWORD and password != UI_PASSWORD:
        raise HTTPException(status_code=401, detail="Geçersiz parola")
    if not brief.strip():
        raise HTTPException(status_code=400, detail="Görev açıklaması (brief) zorunlu")

    UPLOADS.mkdir(parents=True, exist_ok=True)
    saved_files: list[str] = []
    for upload in files:
        if not upload.filename:
            continue
        ext = Path(upload.filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(status_code=400, detail=f"Desteklenmeyen dosya türü: {ext}")
        content = await upload.read()
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail=f"Dosya çok büyük (max {MAX_UPLOAD_BYTES // 1024 // 1024}MB)")
        dest = UPLOADS / upload.filename
        dest.write_bytes(content)
        saved_files.append(upload.filename)

    job = create_job(title=title, workflow_type=workflow_type, brief_text=brief, uploaded_files=saved_files)
    start_job_background(job["job_id"])
    msg = "Görev başlatıldı" if not is_job_running() or job["status"] == "running" else "Görev kuyruğa alındı"
    return {"job": job, "message": msg}


@app.post("/api/jobs/{job_id}/cancel")
async def api_cancel_job(job_id: str):
    if not load_job(job_id):
        raise HTTPException(status_code=404, detail="Görev bulunamadı")
    if cancel_job(job_id):
        return {"message": "İptal isteği gönderildi", "job_id": job_id}
    raise HTTPException(status_code=400, detail="Görev iptal edilemedi")


@app.get("/api/jobs/{job_id}/download")
async def api_download(job_id: str):
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Görev bulunamadı")
    if job.get("status") != "completed":
        raise HTTPException(status_code=400, detail="Görev henüz tamamlanmadı")
    zip_path = build_download_zip(job_id)
    return FileResponse(path=str(zip_path), filename=f"hackathon_factory_{job_id}.zip", media_type="application/zip")


@app.get("/api/jobs/{job_id}/files/{file_path:path}")
async def api_get_output_file(job_id: str, file_path: str):
    run_dir = OUTPUTS / job_id
    target = (run_dir / file_path).resolve()
    if not str(target).startswith(str(run_dir.resolve())):
        raise HTTPException(status_code=403, detail="Erişim reddedildi")
    if not target.exists():
        raise HTTPException(status_code=404, detail="Dosya bulunamadı")
    return FileResponse(path=str(target), filename=target.name)
