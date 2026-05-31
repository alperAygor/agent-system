"""
Hackathon Factory — Web Search Tool API with graceful fallback.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Literal

import httpx
from cachetools import TTLCache
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

SEARXNG_URL = os.getenv("SEARXNG_URL", "http://searxng:8080")
BRAVE_API_KEY = os.getenv("BRAVE_API_KEY", "")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
CACHE_DIR = Path(os.getenv("CACHE_DIR", "/cache"))
MAX_RESULTS = int(os.getenv("MAX_RESULTS", "10"))

app = FastAPI(title="Hackathon Factory Search Tool", version="1.1.0")
memory_cache: TTLCache = TTLCache(maxsize=256, ttl=3600)
CACHE_DIR.mkdir(parents=True, exist_ok=True)


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=500)
    mode: Literal["surface", "deep"] = "surface"
    language: str = "tr-TR"
    max_results: int = Field(default=10, ge=1, le=20)


class SearchResult(BaseModel):
    title: str
    url: str
    snippet: str
    source: str
    relevance_score: float


class SearchResponse(BaseModel):
    query: str
    mode: str
    results: list[SearchResult]
    total: int
    cache_hit: bool
    search_degraded: bool = False
    provider: str = "searxng"


SURFACE_SUFFIX = " overview features market competitors 2025 2026"
DEEP_SUFFIX = " regulation compliance BDDK TCMB KVKK technical specification official"


def _cache_key(req: SearchRequest) -> str:
    raw = f"{req.mode}:{req.language}:{req.query.lower().strip()}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _expand_query(req: SearchRequest) -> str:
    base = req.query.strip()
    if req.mode == "surface":
        return f"{base}{SURFACE_SUFFIX}"
    return f"{base}{DEEP_SUFFIX} site:gov.tr OR site:bddk.org.tr OR site:tcmb.gov.tr OR filetype:pdf"


async def _searxng_search(query: str, language: str, max_results: int) -> list[SearchResult]:
    params = {"q": query, "format": "json", "language": language, "categories": "general"}
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(f"{SEARXNG_URL}/search", params=params)
        resp.raise_for_status()
        data = resp.json()
    results: list[SearchResult] = []
    for i, item in enumerate(data.get("results", [])[:max_results]):
        score = max(0.1, 1.0 - (i * 0.08))
        results.append(
            SearchResult(
                title=item.get("title", ""),
                url=item.get("url", ""),
                snippet=item.get("content", item.get("snippet", "")),
                source=item.get("engine", "searxng"),
                relevance_score=round(score, 3),
            )
        )
    return results


async def _duckduckgo_fallback(query: str, max_results: int) -> list[SearchResult]:
    url = "https://api.duckduckgo.com/"
    params = {"q": query, "format": "json", "no_html": 1, "skip_disambig": 1}
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        data = resp.json()
    results: list[SearchResult] = []
    if data.get("AbstractText"):
        results.append(
            SearchResult(
                title=data.get("Heading", query)[:200],
                url=data.get("AbstractURL", "https://duckduckgo.com"),
                snippet=data.get("AbstractText", "")[:500],
                source="duckduckgo",
                relevance_score=0.7,
            )
        )
    for i, topic in enumerate(data.get("RelatedTopics", [])[: max_results - 1]):
        if isinstance(topic, dict) and "Text" in topic:
            results.append(
                SearchResult(
                    title=topic.get("Text", "")[:120],
                    url=topic.get("FirstURL", "https://duckduckgo.com"),
                    snippet=topic.get("Text", "")[:500],
                    source="duckduckgo",
                    relevance_score=max(0.3, 0.6 - i * 0.05),
                )
            )
    return results[:max_results]


async def _tavily_search(query: str, max_results: int) -> list[SearchResult]:
    if not TAVILY_API_KEY:
        return []
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://api.tavily.com/search",
            json={"api_key": TAVILY_API_KEY, "query": query, "max_results": max_results},
        )
        resp.raise_for_status()
        data = resp.json()
    return [
        SearchResult(
            title=r.get("title", ""),
            url=r.get("url", ""),
            snippet=r.get("content", "")[:500],
            source="tavily",
            relevance_score=round(r.get("score", 0.5), 3),
        )
        for r in data.get("results", [])[:max_results]
    ]


async def _search_with_fallback(query: str, language: str, max_results: int) -> tuple[list[SearchResult], str, bool]:
    try:
        results = await _searxng_search(query, language, max_results)
        if results:
            return results, "searxng", False
    except httpx.HTTPError:
        pass

    if TAVILY_API_KEY:
        try:
            results = await _tavily_search(query, max_results)
            if results:
                return results, "tavily", True
        except httpx.HTTPError:
            pass

    try:
        results = await _duckduckgo_fallback(query, max_results)
        if results:
            return results, "duckduckgo", True
    except httpx.HTTPError:
        pass

    return [], "none", True


@app.get("/health")
async def health():
    return {"status": "ok", "searxng": SEARXNG_URL, "tavily": bool(TAVILY_API_KEY)}


@app.post("/search", response_model=SearchResponse)
async def search(req: SearchRequest):
    key = _cache_key(req)
    if key in memory_cache:
        cached = memory_cache[key]
        cached["cache_hit"] = True
        return SearchResponse(**cached)

    disk_path = CACHE_DIR / f"{key}.json"
    if disk_path.exists():
        data = json.loads(disk_path.read_text())
        data["cache_hit"] = True
        memory_cache[key] = {**data, "cache_hit": False}
        return SearchResponse(**data)

    expanded = _expand_query(req)
    results, provider, degraded = await _search_with_fallback(
        expanded, req.language, min(req.max_results, MAX_RESULTS)
    )
    if not results:
        raise HTTPException(status_code=502, detail="All search providers failed")

    payload = {
        "query": req.query,
        "mode": req.mode,
        "results": [r.model_dump() for r in results],
        "total": len(results),
        "cache_hit": False,
        "search_degraded": degraded,
        "provider": provider,
    }
    disk_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    memory_cache[key] = payload
    return SearchResponse(**payload)


@app.post("/dual_search")
async def dual_search(query: str, language: str = "tr-TR"):
    surface_req = SearchRequest(query=query, mode="surface", language=language)
    deep_req = SearchRequest(query=query, mode="deep", language=language)
    surface = await search(surface_req)
    deep = await search(deep_req)
    return {
        "search_degraded": surface.search_degraded or deep.search_degraded,
        "surface_search": surface.model_dump(),
        "deep_search": deep.model_dump(),
    }
