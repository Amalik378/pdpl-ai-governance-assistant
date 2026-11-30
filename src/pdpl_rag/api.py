"""HTTP API (FastAPI) in front of the agent. The web interface talks to this.

  GET  /health                    is the service up, and is the index loaded?
  POST /api/chat                  ask a question -> cited answer + the steps taken (rate limited per visitor)
  GET  /api/articles/{citation}   full text of one article (opened when a citation is clicked)

Run:  uvicorn pdpl_rag.api:app --reload
Docs: http://localhost:8000/docs  (generated automatically from the Pydantic models)
"""
from __future__ import annotations

import os
import re
from functools import lru_cache

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from . import store
from .agent import run_agent
from .llm import LLM, LLMError, get_llm
from .ratelimit import from_env as rate_limiter_from_env
from .telemetry import setup_tracing

setup_tracing()
app = FastAPI(title="PDPL & AI Governance Assistant", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    # Which web origins may call this API from a browser.
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:3000").split(","),
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


limiter = rate_limiter_from_env()


def rate_limit(request: Request) -> None:
    """Each visitor (by IP) gets a few questions per minute and per day, so a
    public demo cannot run up the owner's API bill."""
    visitor = request.client.host if request.client else "unknown"
    wait = limiter.check(visitor)
    if wait:
        raise HTTPException(
            status_code=429,
            detail=f"Too many questions. Please try again in {max(1, round(wait))} seconds.",
            headers={"Retry-After": str(max(1, round(wait)))},
        )


# ---------- request / response shapes (validated by Pydantic) ----------

class ChatRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class Citation(BaseModel):
    id: str     # e.g. "PDPL-29"
    label: str  # e.g. "PDPL Law, Article 29"
    title: str


class StepOut(BaseModel):
    tool: str
    args: dict
    citations: list[str]
    is_error: bool


class ChatResponse(BaseModel):
    answer: str
    covered: bool                 # False = the documents do not answer this
    citations: list[Citation]     # verified: each was returned by a tool during the run
    invalid_citations: list[str]  # cited by the model but never retrieved (should be empty)
    steps: list[StepOut]          # the tool calls the agent made, in order
    model: str
    usage: dict
    latency_s: float


class Article(BaseModel):
    id: str
    label: str
    title: str
    text: str


# ---------- dependencies ----------

@lru_cache(maxsize=1)
def _default_llm() -> LLM:
    return get_llm()


def llm_dependency() -> LLM:
    """Tests replace this with a fake model via app.dependency_overrides."""
    try:
        return _default_llm()
    except LLMError as e:  # e.g. no API key configured
        raise HTTPException(status_code=503, detail=str(e)) from e


# ---------- routes ----------

@app.get("/health")
def health() -> dict:
    try:
        with store.connect() as conn:
            chunks = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"database unavailable: {type(e).__name__}") from e
    return {"status": "ok", "chunks": chunks}


@app.post("/api/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest, llm: LLM = Depends(llm_dependency), _limit: None = Depends(rate_limit)
) -> ChatResponse:
    try:
        result = run_agent(request.question, llm)
    except LLMError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    return ChatResponse(
        answer=result.text,
        covered=result.covered,
        citations=[_citation(c) for c in result.citations],
        invalid_citations=result.invalid_citations,
        steps=[StepOut(tool=s.tool, args=s.args, citations=s.citations, is_error=s.is_error) for s in result.steps],
        model=result.model,
        usage=result.usage,
        latency_s=result.latency_s,
    )


@app.get("/api/articles/{citation}", response_model=Article)
def article(citation: str) -> Article:
    parts = store.get_article(citation.strip().upper())
    if not parts:
        raise HTTPException(status_code=404, detail=f"No article with id {citation!r}")
    first = parts[0]
    return Article(id=first.citation, label=first.label, title=first.title, text=_reflow("\n".join(p.text for p in parts)))


# A new paragraph starts at a numbered or lettered item: "1-", "2.", "a)", "A.", "•"
_ITEM = re.compile(r"^(\d+\s*[-.)]|[a-zA-Z][.)]\s|[•\-]\s)")


def _reflow(text: str) -> str:
    """The PDFs break lines mid-sentence. Join them back into paragraphs for reading."""
    paragraphs: list[str] = []
    for line in text.splitlines():
        if paragraphs and not _ITEM.match(line):
            paragraphs[-1] += " " + line
        else:
            paragraphs.append(line)
    return "\n\n".join(paragraphs)


def _citation(citation: str) -> Citation:
    parts = store.get_article(citation)
    first = parts[0] if parts else None
    return Citation(id=citation, label=first.label if first else citation, title=first.title if first else "")
