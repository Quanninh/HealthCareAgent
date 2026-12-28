"""Pydantic schemas for the local-only clinical diagnosis web application."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from llm_provider import ProviderType, validate_localhost_url

ModeType = Literal["direct", "rag", "multi_agent", "rag_multi_agent"]
MessageRole = Literal["user", "assistant"]
RagStatusType = Literal["placeholder", "ready"]

DEFAULT_SYSTEM_PROMPT = (
    "You are a local-only clinical diagnosis decision-support assistant. "
    "Provide structured, evidence-minded clinical reasoning including: "
    "Primary Working Impression, Differential Diagnoses, Suggested Diagnostic Workup, "
    "and Red Flags to monitor. Never fabricate clinical findings and remind the user "
    "that outputs support—not replace—licensed clinical judgment."
)


class Settings(BaseModel):
    provider: ProviderType = "ollama"
    ollama_url: str = "http://127.0.0.1:11434"
    model_name: str = "llama3.2"
    use_rag: bool = False
    use_multi_agent: bool = False
    top_k: int = Field(default=3, ge=1, le=5)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    default_system_prompt: str = DEFAULT_SYSTEM_PROMPT

    @field_validator("ollama_url")
    @classmethod
    def _validate_ollama_url(cls, value: str) -> str:
        return validate_localhost_url(value)

    @field_validator("model_name")
    @classmethod
    def _validate_model_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("model_name cannot be blank.")
        return cleaned

    @field_validator("system_prompt")
    @classmethod
    def _validate_system_prompt(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("System prompt cannot be empty.")
        return cleaned

    @field_validator("default_system_prompt")
    @classmethod
    def _enforce_default_system_prompt(cls, value: str) -> str:
        return DEFAULT_SYSTEM_PROMPT


class SettingsUpdate(BaseModel):
    provider: Optional[ProviderType] = None
    ollama_url: Optional[str] = None
    model_name: Optional[str] = None
    use_rag: Optional[bool] = None
    use_multi_agent: Optional[bool] = None
    top_k: Optional[int] = Field(default=None, ge=1, le=5)
    temperature: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    system_prompt: Optional[str] = None

    @field_validator("ollama_url")
    @classmethod
    def _validate_ollama_url(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return validate_localhost_url(value)

    @field_validator("model_name")
    @classmethod
    def _validate_model_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("model_name cannot be blank.")
        return cleaned

    @field_validator("system_prompt")
    @classmethod
    def _validate_system_prompt(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("System prompt cannot be empty.")
        return cleaned


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    local_only: bool = True
    provider: ProviderType
    ollama_connected: bool
    ollama_url: str
    ollama_error: Optional[str] = None
    available_models: list[str] = Field(default_factory=list)
    rag_status: RagStatusType = "placeholder"
    rag_is_placeholder: bool = True


class TestConnectionRequest(BaseModel):
    provider: Optional[ProviderType] = None
    ollama_url: Optional[str] = None
    model_name: Optional[str] = None

    @field_validator("ollama_url")
    @classmethod
    def _validate_ollama_url(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return validate_localhost_url(value)

    @field_validator("model_name")
    @classmethod
    def _validate_model_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class TestConnectionResponse(BaseModel):
    ok: bool
    provider: ProviderType
    model_name: str
    latency_ms: int
    message: str


class RetrievedCase(BaseModel):
    case_id: str
    title: str
    diagnosis: str
    snippet: str
    score: float
    is_placeholder: bool = True


class AgentTraceStep(BaseModel):
    agent_name: str
    role: str
    output: str
    latency_ms: int


class Message(BaseModel):
    id: str
    role: MessageRole
    content: str
    created_at: str
    mode_used: Optional[ModeType] = None
    model_used: Optional[str] = None
    provider_used: Optional[ProviderType] = None
    total_latency_ms: Optional[int] = None
    rag_is_placeholder: Optional[bool] = None
    retrieved_cases: list[RetrievedCase] = Field(default_factory=list)
    agent_trace: list[AgentTraceStep] = Field(default_factory=list)


class SessionCreateRequest(BaseModel):
    title: Optional[str] = None


class SessionSummary(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int


class SessionDetail(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    messages: list[Message] = Field(default_factory=list)


class DeleteSessionResponse(BaseModel):
    deleted: bool = True
    id: str


class ChatMessageRequest(BaseModel):
    content: str
    use_rag: Optional[bool] = None
    use_multi_agent: Optional[bool] = None
    top_k: Optional[int] = Field(default=None, ge=1, le=5)

    @field_validator("content")
    @classmethod
    def _validate_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message content cannot be blank.")
        return cleaned


class ChatMessageResponse(BaseModel):
    session_id: str
    session_title: str
    user_message: Message
    assistant_message: Message
