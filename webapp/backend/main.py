"""FastAPI backend for the local-only Clinical Diagnosis AI WebApp."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Optional
from uuid import uuid4

import uvicorn
from fastapi import Body, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from llm_provider import (
    LLMProvider,
    LLMProviderError,
    MockProvider,
    OllamaProvider,
    is_embedding_model,
    model_is_installed,
)
from orchestrator import DiagnosisOrchestrator
from rag_service import PlaceholderRAGRetriever, RAGRetriever
from schemas import (
    ChatMessageRequest,
    ChatMessageResponse,
    DeleteSessionResponse,
    HealthResponse,
    Message,
    SessionCreateRequest,
    SessionDetail,
    SessionSummary,
    Settings,
    SettingsUpdate,
    TestConnectionRequest,
    TestConnectionResponse,
)
from store import InMemoryStore, utc_now_iso

FRONTEND_DIST_DIR = (Path(__file__).resolve().parent.parent / "frontend" / "dist").resolve()

app = FastAPI(
    title="HealthCareAgent Local Clinical Diagnosis API",
    version="0.1.0",
    description="100% local-only clinical decision-support MVP backend.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

store = InMemoryStore()
_auto_select_lock = asyncio.Lock()
# Swap PlaceholderRAGRetriever for a real ChromaDB + BAAI/bge-m3 retriever here once ready.
rag_retriever: RAGRetriever = PlaceholderRAGRetriever()
orchestrator = DiagnosisOrchestrator(rag_retriever=rag_retriever)


def build_provider(provider_name: str, ollama_url: str) -> LLMProvider:
    if provider_name == "mock":
        return MockProvider()
    return OllamaProvider(base_url=ollama_url)


async def ensure_default_ollama_model_resolved() -> Settings:
    """Resolve the untouched default Ollama model once via a single-flight lock."""
    settings = store.get_settings()
    if not store.needs_default_model_resolution():
        return settings

    async with _auto_select_lock:
        settings = store.get_settings()
        if not store.needs_default_model_resolution():
            return settings
        try:
            ollama = OllamaProvider(base_url=settings.ollama_url)
            connected, _, available_models = await ollama.health_check()
            if connected and available_models:
                return store.auto_select_model_if_default(available_models)
        except LLMProviderError:
            pass
        return settings


@app.get("/api/health", response_model=HealthResponse)
async def get_health() -> HealthResponse:
    settings = store.get_settings()
    ollama = OllamaProvider(base_url=settings.ollama_url)
    ollama_connected, ollama_error, available_models = await ollama.health_check()
    if ollama_connected and available_models:
        settings = store.auto_select_model_if_default(available_models)
    return HealthResponse(
        status="ok",
        local_only=True,
        provider=settings.provider,
        ollama_connected=ollama_connected,
        ollama_url=settings.ollama_url,
        ollama_error=ollama_error,
        available_models=available_models,
        rag_status=rag_retriever.status,
        rag_is_placeholder=rag_retriever.is_placeholder,
    )


@app.get("/api/settings", response_model=Settings)
async def get_settings() -> Settings:
    return await ensure_default_ollama_model_resolved()


@app.put("/api/settings", response_model=Settings)
async def update_settings(payload: SettingsUpdate) -> Settings:
    return store.update_settings(payload)


@app.post("/api/settings/test-connection", response_model=TestConnectionResponse)
async def test_connection(
    payload: Optional[TestConnectionRequest] = Body(default=None),
) -> TestConnectionResponse:
    current = store.get_settings()
    req = payload or TestConnectionRequest()

    provider_name = req.provider or current.provider
    ollama_url = req.ollama_url or current.ollama_url
    model_name = req.model_name or current.model_name

    started = time.perf_counter()

    if provider_name == "mock":
        latency_ms = int((time.perf_counter() - started) * 1000)
        return TestConnectionResponse(
            ok=True,
            provider="mock",
            model_name=model_name,
            latency_ms=latency_ms,
            message="MockProvider is active locally (offline simulation mode, zero external calls).",
        )

    ollama = OllamaProvider(base_url=ollama_url)
    connected, error_message, models = await ollama.health_check()
    latency_ms = int((time.perf_counter() - started) * 1000)

    if not connected:
        return TestConnectionResponse(
            ok=False,
            provider="ollama",
            model_name=model_name,
            latency_ms=latency_ms,
            message=error_message
            or f"Unable to connect to local Ollama at {ollama_url}.",
        )

    if is_embedding_model(model_name):
        installed_preview = ", ".join(models[:5]) if models else "none"
        return TestConnectionResponse(
            ok=False,
            provider="ollama",
            model_name=model_name,
            latency_ms=latency_ms,
            message=(
                f"Model '{model_name}' is an embedding model and does not support chat. "
                f"Choose an installed chat model in Settings (available: {installed_preview})."
            ),
        )

    if model_is_installed(model_name, models):
        return TestConnectionResponse(
            ok=True,
            provider="ollama",
            model_name=model_name,
            latency_ms=latency_ms,
            message=f"Connected to local Ollama at {ollama_url}; model '{model_name}' is ready.",
        )

    installed_preview = ", ".join(models[:5]) if models else "none"
    return TestConnectionResponse(
        ok=False,
        provider="ollama",
        model_name=model_name,
        latency_ms=latency_ms,
        message=(
            f"Connected to local Ollama at {ollama_url}, but model '{model_name}' is not installed "
            f"(installed: {installed_preview}). Run `ollama pull {model_name}` or pick an installed model."
        ),
    )


@app.get("/api/sessions", response_model=list[SessionSummary])
async def list_sessions() -> list[SessionSummary]:
    return store.list_sessions()


@app.post("/api/sessions", response_model=SessionDetail, status_code=status.HTTP_201_CREATED)
async def create_session(
    payload: Optional[SessionCreateRequest] = Body(default=None),
) -> SessionDetail:
    title = payload.title if payload else None
    return store.create_session(title=title)


@app.get("/api/sessions/{session_id}", response_model=SessionDetail)
async def get_session(session_id: str) -> SessionDetail:
    session = store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
    return session


@app.delete("/api/sessions/{session_id}", response_model=DeleteSessionResponse)
async def delete_session(session_id: str) -> DeleteSessionResponse:
    deleted = store.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
    return DeleteSessionResponse(deleted=True, id=session_id)


@app.post("/api/sessions/{session_id}/messages", response_model=ChatMessageResponse)
async def send_message(session_id: str, payload: ChatMessageRequest) -> ChatMessageResponse:
    session = store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")

    settings = await ensure_default_ollama_model_resolved()

    use_rag = settings.use_rag if payload.use_rag is None else payload.use_rag
    use_multi_agent = (
        settings.use_multi_agent if payload.use_multi_agent is None else payload.use_multi_agent
    )
    top_k = settings.top_k if payload.top_k is None else payload.top_k

    provider = build_provider(settings.provider, settings.ollama_url)
    user_created_at = utc_now_iso()

    try:
        result = await orchestrator.handle_query(
            provider=provider,
            model=settings.model_name,
            temperature=settings.temperature,
            user_prompt=payload.content,
            history=session.messages,
            use_rag=use_rag,
            use_multi_agent=use_multi_agent,
            top_k=top_k,
            system_prompt=settings.system_prompt,
        )
    except LLMProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    user_message = Message(
        id=str(uuid4()),
        role="user",
        content=payload.content,
        created_at=user_created_at,
    )
    assistant_message = Message(
        id=str(uuid4()),
        role="assistant",
        content=result.content,
        created_at=utc_now_iso(),
        mode_used=result.mode_used,
        model_used=result.model_used,
        provider_used=result.provider_used,
        total_latency_ms=result.total_latency_ms,
        rag_is_placeholder=result.rag_is_placeholder,
        retrieved_cases=result.retrieved_cases,
        agent_trace=result.agent_trace,
    )

    updated = store.append_turn(
        session_id=session_id,
        user_message=user_message,
        assistant_message=assistant_message,
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")

    return ChatMessageResponse(
        session_id=updated.id,
        session_title=updated.title,
        user_message=user_message,
        assistant_message=assistant_message,
    )


@app.get("/{full_path:path}", include_in_schema=False)
async def serve_frontend_spa(full_path: str):
    """Serve built Vite frontend assets & SPA fallback when webapp/frontend/dist exists."""
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API endpoint not found.")

    index_file = FRONTEND_DIST_DIR / "index.html"
    if not index_file.is_file():
        if full_path == "":
            return JSONResponse(
                {
                    "status": "ok",
                    "local_only": True,
                    "message": (
                        "HealthCareAgent backend is running on 127.0.0.1:8000. "
                        "Frontend build not found at webapp/frontend/dist; run Vite dev server "
                        "or `npm run build` inside webapp/frontend."
                    ),
                }
            )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found.")

    if full_path:
        candidate = (FRONTEND_DIST_DIR / full_path).resolve()
        try:
            candidate.relative_to(FRONTEND_DIST_DIR)
            if candidate.is_file():
                return FileResponse(candidate)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found.")

    return FileResponse(index_file)


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000)
