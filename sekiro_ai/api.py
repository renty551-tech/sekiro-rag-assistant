from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .clients import DifyAPIError, DifyAppClient, apply_grounding_guardrail, extract_sources
from .config import ROOT, Settings


settings = Settings.from_env()
app = FastAPI(
    title="Sekiro RAG Service",
    version=__version__,
    description="带来源追溯、模型降级、反馈收集和运行监控的只狼知识库问答服务。",
    docs_url=None,
    redoc_url=None,
)

DATA_DIR = ROOT / "data"
REPORT_DIR = ROOT / "reports"
FEEDBACK_PATH = DATA_DIR / "feedback.jsonl"
STATIC_DIR = ROOT / "sekiro_ai" / "static"
_feedback_lock = threading.Lock()
FALLBACK_STATUS_CODES = {408, 429, 500, 502, 503, 504}
THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*?</think>", re.IGNORECASE | re.DOTALL)
THINK_OPEN_RE = re.compile(r"<think\b[^>]*>.*$", re.IGNORECASE | re.DOTALL)
THINK_CLOSE_RE = re.compile(r"^.*?</think>", re.IGNORECASE | re.DOTALL)
THINK_TAG_RE = re.compile(r"</?think\b[^>]*>", re.IGNORECASE)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    mode: Literal["auto", "primary", "local"] = "auto"
    conversation_id: str | None = None
    user: str | None = None


class ChatResponse(BaseModel):
    answer: str
    conversation_id: str | None = None
    message_id: str | None = None
    model_route: str
    fallback_used: bool
    latency_ms: float
    sources: list[dict[str, Any]]
    usage: dict[str, Any]
    grounding_warnings: list[dict[str, str]]
    answer_postprocessed: bool


class FeedbackRequest(BaseModel):
    message_id: str | None = None
    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(min_length=1, max_length=12000)
    rating: Literal[-1, 1]
    comment: str = Field(default="", max_length=2000)
    model_route: str = "unknown"


def _client(route: str) -> DifyAppClient:
    current = Settings.from_env()
    if route == "primary":
        return DifyAppClient(current.dify_base_url, current.primary_api_key)
    if route == "local":
        return DifyAppClient(current.dify_base_url, current.fallback_api_key)
    raise ValueError(f"Unknown route: {route}")


def _chat_once(request: ChatRequest, route: str) -> dict[str, Any]:
    current = Settings.from_env()
    return _client(route).chat(
        request.question,
        user=request.user or current.api_user,
        conversation_id=request.conversation_id,
    )


def _normalize_model_answer(answer: str) -> str:
    cleaned = THINK_BLOCK_RE.sub("", answer)
    cleaned = THINK_CLOSE_RE.sub("", cleaned)
    cleaned = THINK_OPEN_RE.sub("", cleaned)
    return THINK_TAG_RE.sub("", cleaned).strip()


@app.get("/", include_in_schema=False)
@app.get("/docs", include_in_schema=False)
def user_interface() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/api/info")
def service_info() -> dict[str, Any]:
    return {
        "service": "Sekiro RAG Service",
        "version": __version__,
        "features": ["source-tracing", "model-fallback", "feedback", "evaluation", "incremental-sync"],
        "ui": "/docs",
        "openapi": "/openapi.json",
        "health": "/health",
    }


@app.get("/health")
def health() -> dict[str, Any]:
    current = Settings.from_env()
    result: dict[str, Any] = {
        "status": "ok",
        "dify": False,
        "ollama": False,
        "primary_api_configured": bool(current.primary_api_key),
        "fallback_api_configured": bool(current.fallback_api_key),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        result["dify"] = httpx.get(current.dify_base_url, timeout=3).status_code < 500
    except httpx.HTTPError:
        pass
    try:
        response = httpx.get(f"{current.ollama_base_url}/api/tags", timeout=3)
        result["ollama"] = response.status_code == 200
        if result["ollama"]:
            result["ollama_models"] = [item.get("name") for item in response.json().get("models", [])]
    except (httpx.HTTPError, ValueError):
        pass
    if not result["dify"] or not result["primary_api_configured"]:
        result["status"] = "degraded"
    return result


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    routes = [request.mode] if request.mode != "auto" else ["primary", "local"]
    started = time.perf_counter()
    last_error: DifyAPIError | None = None
    for index, route in enumerate(routes):
        try:
            result = _chat_once(request, route)
            model_answer = str(result.get("answer") or "")
            raw_answer = _normalize_model_answer(model_answer)
            if not raw_answer.strip():
                raise DifyAPIError("Model returned an empty answer", 503, result)
            guarded_answer, warnings = apply_grounding_guardrail(raw_answer, result)
            return ChatResponse(
                answer=guarded_answer,
                conversation_id=result.get("conversation_id"),
                message_id=result.get("message_id"),
                model_route=route,
                fallback_used=index > 0,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                sources=extract_sources(result),
                usage=(result.get("metadata") or {}).get("usage") or {},
                grounding_warnings=warnings,
                answer_postprocessed=guarded_answer != model_answer,
            )
        except DifyAPIError as exc:
            last_error = exc
            if request.mode != "auto" or (exc.status_code and exc.status_code not in FALLBACK_STATUS_CODES):
                break
    detail = str(last_error) if last_error else "No model route available"
    raise HTTPException(status_code=502, detail=detail)


def _sse(data: dict[str, Any]) -> str:
    return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"


@app.post("/api/chat/stream")
def chat_stream(request: ChatRequest) -> StreamingResponse:
    routes = [request.mode] if request.mode != "auto" else ["primary", "local"]

    def generate():
        current = Settings.from_env()
        request_started = time.perf_counter()
        last_error: DifyAPIError | None = None
        for index, route in enumerate(routes):
            try:
                yield _sse({"event": "route", "model_route": route, "fallback_used": index > 0})
                answer_parts: list[str] = []
                message_end: dict[str, Any] = {}
                latest_event: dict[str, Any] = {}
                for event in _client(route).stream_chat(
                    request.question,
                    user=request.user or current.api_user,
                    conversation_id=request.conversation_id,
                ):
                    latest_event = event
                    if event.get("event") in {"message", "agent_message"}:
                        answer_part = str(event.get("answer") or "")
                        answer_parts.append(answer_part)
                        public_part = _normalize_model_answer(answer_part)
                        if public_part != answer_part:
                            if not public_part:
                                continue
                            event = {**event, "answer": public_part}
                    if event.get("event") == "message_end":
                        message_end = event
                    yield _sse(event)
                model_answer = "".join(answer_parts)
                raw_answer = _normalize_model_answer(model_answer)
                if not raw_answer.strip():
                    raise DifyAPIError("Model returned an empty answer", 503, message_end)

                response_payload = {
                    "answer": raw_answer,
                    "metadata": message_end.get("metadata") or {},
                    "retriever_resources": message_end.get("retriever_resources") or [],
                    "message_id": message_end.get("message_id") or latest_event.get("message_id"),
                    "conversation_id": message_end.get("conversation_id")
                    or latest_event.get("conversation_id"),
                }
                guarded, warnings = apply_grounding_guardrail(raw_answer, response_payload)
                yield _sse(
                    {
                        "event": "complete",
                        "answer": guarded,
                        "raw_answer": raw_answer,
                        "conversation_id": response_payload["conversation_id"],
                        "message_id": response_payload["message_id"],
                        "model_route": route,
                        "fallback_used": index > 0,
                        "latency_ms": round((time.perf_counter() - request_started) * 1000, 2),
                        "sources": extract_sources(response_payload),
                        "usage": response_payload["metadata"].get("usage") or {},
                        "grounding_warnings": warnings,
                        "answer_postprocessed": guarded != model_answer,
                    }
                )
                return
            except DifyAPIError as exc:
                last_error = exc
                yield _sse({"event": "route_error", "model_route": route, "message": str(exc)})
                if request.mode != "auto" or (exc.status_code and exc.status_code not in FALLBACK_STATUS_CODES):
                    break

        yield _sse(
            {
                "event": "error",
                "message": str(last_error) if last_error else "No model route available",
            }
        )

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/feedback")
def feedback(payload: FeedbackRequest) -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    record = {
        "id": str(uuid.uuid4()),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        **payload.model_dump(),
    }
    with _feedback_lock:
        with FEEDBACK_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"status": "saved", "feedback_id": record["id"]}


@app.get("/api/stats")
def stats() -> dict[str, Any]:
    manifest_path = ROOT / "sekiro_kb" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    feedback_count = 0
    if FEEDBACK_PATH.exists():
        feedback_count = sum(1 for line in FEEDBACK_PATH.read_text(encoding="utf-8").splitlines() if line.strip())
    reports = sorted(REPORT_DIR.glob("rag_eval_*.json"), key=lambda item: item.stat().st_mtime, reverse=True)
    latest_summary = None
    if reports:
        latest_summary = json.loads(reports[0].read_text(encoding="utf-8")).get("summary")
    return {
        "knowledge_entries": manifest.get("entry_count", 0),
        "knowledge_documents": len(list((ROOT / "sekiro_kb" / "docs").glob("*.md"))),
        "feedback_count": feedback_count,
        "latest_evaluation": latest_summary,
    }
