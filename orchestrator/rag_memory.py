"""
Advanced RAG Memory Layer — Qdrant + Ollama nomic-embed-text hybrid retrieval.
Supports PDF/XLSX ingest and incremental indexing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx

from paths import KNOWLEDGE, RAG_INDEX_DIR, UPLOADS

QDRANT_URL = os.getenv("QDRANT_URL", "http://127.0.0.1:6333")
OLLAMA_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
EMBED_MODEL = os.getenv("RAG_EMBED_MODEL", "nomic-embed-text")
COLLECTION = os.getenv("RAG_COLLECTION", "hackathon_factory_memory")
VECTOR_SIZE = 768

MANIFEST_PATH = RAG_INDEX_DIR / "manifest.json"


class RAGMemoryLayer:
    def __init__(self, factory_root: Path | None = None):
        self.knowledge_dir = KNOWLEDGE
        self.uploads_dir = UPLOADS
        self.qdrant = QDRANT_URL.rstrip("/")
        self.ollama = OLLAMA_URL.rstrip("/")
        RAG_INDEX_DIR.mkdir(parents=True, exist_ok=True)

    async def _embed(self, text: str) -> list[float]:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{self.ollama}/api/embeddings",
                json={"model": EMBED_MODEL, "prompt": text[:8000]},
            )
            resp.raise_for_status()
            return resp.json()["embedding"]

    async def ensure_collection(self) -> None:
        async with httpx.AsyncClient(timeout=30.0) as client:
            check = await client.get(f"{self.qdrant}/collections/{COLLECTION}")
            if check.status_code == 200:
                return
            await client.put(
                f"{self.qdrant}/collections/{COLLECTION}",
                json={
                    "vectors": {"size": VECTOR_SIZE, "distance": "Cosine"},
                    "optimizers_config": {"default_segment_number": 2},
                },
            )

    def _file_hash(self, path: Path) -> str:
        h = hashlib.sha256()
        h.update(path.read_bytes())
        return h.hexdigest()

    def _load_manifest(self) -> dict[str, str]:
        if MANIFEST_PATH.exists():
            return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        return {}

    def _save_manifest(self, manifest: dict[str, str]) -> None:
        MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    def _extract_text(self, path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix in (".txt", ".md", ".csv"):
            return path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".pdf":
            try:
                from pypdf import PdfReader
                reader = PdfReader(str(path))
                return "\n".join(page.extract_text() or "" for page in reader.pages)
            except Exception:
                return ""
        if suffix in (".xlsx", ".xls"):
            try:
                from openpyxl import load_workbook
                wb = load_workbook(str(path), read_only=True, data_only=True)
                rows: list[str] = []
                for sheet in wb.worksheets:
                    rows.append(f"## Sheet: {sheet.title}")
                    for row in sheet.iter_rows(max_row=500, values_only=True):
                        rows.append("\t".join(str(c) if c is not None else "" for c in row))
                wb.close()
                return "\n".join(rows)
            except Exception:
                return ""
        return ""

    def _chunk_text(self, text: str, chunk_size: int = 800, overlap: int = 100) -> list[str]:
        words = text.split()
        chunks: list[str] = []
        i = 0
        while i < len(words):
            chunk = " ".join(words[i : i + chunk_size])
            if chunk.strip():
                chunks.append(chunk)
            i += chunk_size - overlap
        return chunks or ([text] if text.strip() else [])

    def _discover_files(self) -> list[Path]:
        supported = {".txt", ".md", ".csv", ".pdf", ".xlsx", ".xls"}
        files: list[Path] = []
        for directory in (self.knowledge_dir, self.uploads_dir):
            if not directory.exists():
                continue
            for path in directory.rglob("*"):
                if path.is_file() and path.suffix.lower() in supported:
                    files.append(path)
        return files

    async def index_all(self, *, skip_embed: bool = False) -> dict[str, int | bool]:
        if not skip_embed:
            await self.ensure_collection()
        manifest = self._load_manifest()
        all_files = self._discover_files()
        changed_files: list[Path] = []

        for path in all_files:
            fhash = self._file_hash(path)
            key = str(path)
            if manifest.get(key) == fhash:
                continue
            changed_files.append(path)
            manifest[key] = fhash

        total_files = len(all_files)
        skipped_unchanged = total_files - len(changed_files)
        if not changed_files:
            return {
                "new_chunks": 0,
                "changed_files": 0,
                "total_files": total_files,
                "skipped_unchanged": skipped_unchanged,
            }

        if skip_embed:
            self._save_manifest(manifest)
            return {
                "new_chunks": 0,
                "changed_files": len(changed_files),
                "total_files": total_files,
                "skipped_unchanged": skipped_unchanged,
                "embed_skipped": True,
            }

        indexed = 0
        async with httpx.AsyncClient(timeout=120.0) as client:
            for path in changed_files:
                text = self._extract_text(path)
                if not text.strip():
                    continue
                chunks = self._chunk_text(text)
                points: list[dict] = []
                for idx, chunk in enumerate(chunks):
                    vector = await self._embed(chunk)
                    point_id = int(
                        hashlib.md5(f"{path}:{idx}:{manifest[str(path)]}".encode()).hexdigest()[:15],
                        16,
                    )
                    points.append({
                        "id": point_id,
                        "vector": vector,
                        "payload": {
                            "source": str(path),
                            "chunk_index": idx,
                            "text": chunk,
                            "doc_type": path.suffix.lower(),
                            "keywords": list(set(re.findall(r"\b\w{4,}\b", chunk)))[:20],
                        },
                    })
                if points:
                    await client.put(
                        f"{self.qdrant}/collections/{COLLECTION}/points",
                        json={"points": points},
                    )
                    indexed += len(points)

        self._save_manifest(manifest)
        return {
            "new_chunks": indexed,
            "changed_files": len(changed_files),
            "total_files": total_files,
            "skipped_unchanged": skipped_unchanged,
        }

    def get_index_stats(self) -> dict[str, int]:
        manifest = self._load_manifest()
        all_files = self._discover_files()
        return {
            "total_files": len(all_files),
            "indexed_files": len(manifest),
            "unchanged_files": max(0, len(all_files) - len({str(p) for p in all_files if str(p) in manifest})),
            "manifest_entries": len(manifest),
        }

    async def retrieve(
        self,
        query: str,
        *,
        phase: str = "general",
        top_k: int = 8,
        score_threshold: float = 0.45,
    ) -> list[dict[str, Any]]:
        await self.ensure_collection()
        vector = await self._embed(f"{phase}: {query}")

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{self.qdrant}/collections/{COLLECTION}/points/search",
                json={
                    "vector": vector,
                    "limit": top_k,
                    "score_threshold": score_threshold,
                    "with_payload": True,
                },
            )
            resp.raise_for_status()
            hits = resp.json().get("result", [])

        query_tokens = set(re.findall(r"\w+", query.lower()))
        results: list[dict[str, Any]] = []
        for hit in hits:
            payload = hit.get("payload", {})
            text = payload.get("text", "")
            text_tokens = set(re.findall(r"\w+", text.lower()))
            overlap = len(query_tokens & text_tokens)
            hybrid_score = hit.get("score", 0) + (overlap * 0.02)
            results.append({
                "source": payload.get("source"),
                "text": text,
                "score": hybrid_score,
                "phase": phase,
            })
        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:top_k]

    async def get_phase_context(self, phase: str, query: str) -> str:
        phase_queries = {
            "strategy": f"BDDK TCMB regulation market analysis {query}",
            "persona": f"user friction desirability banking UX {query}",
            "coding": f"data analysis python dataset columns {query}",
            "copywriting": f"Turkish corporate report executive summary {query}",
            "jury": f"banking executive questions CAC compliance scale {query}",
        }
        enriched = phase_queries.get(phase, query)
        hits = await self.retrieve(enriched, phase=phase)
        if not hits:
            return ""
        blocks = [f"[{h['source']}] (score={h['score']:.3f})\n{h['text']}" for h in hits]
        return "\n\n---\n\n".join(blocks)
