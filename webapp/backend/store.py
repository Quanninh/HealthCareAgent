"""Simple thread-safe in-memory store for sessions, messages, and settings."""

from __future__ import annotations

from datetime import datetime, timezone
from threading import Lock
from typing import Optional
from uuid import uuid4

from llm_provider import model_is_installed, pick_default_chat_model
from schemas import (
    DEFAULT_SYSTEM_PROMPT,
    Message,
    SessionDetail,
    SessionSummary,
    Settings,
    SettingsUpdate,
)

DEFAULT_SESSION_TITLE = "New Consultation"


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with millisecond precision."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def generate_session_title(first_message: str, max_len: int = 56) -> str:
    """Derive a readable consultation title from the first user prompt."""
    collapsed = " ".join(first_message.split()).strip()
    if not collapsed:
        return DEFAULT_SESSION_TITLE
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 3].rstrip() + "..."


class InMemoryStore:
    """In-memory session and configuration repository (local-only, zero external persistence)."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._settings = Settings()
        self._model_explicitly_set = False
        self._model_resolved = False
        self._sessions: dict[str, SessionDetail] = {}

    def reset(self) -> None:
        """Reset all sessions and restore default settings (primarily for testing)."""
        with self._lock:
            self._settings = Settings()
            self._model_explicitly_set = False
            self._model_resolved = False
            self._sessions.clear()

    def is_model_explicitly_set(self) -> bool:
        with self._lock:
            return self._model_explicitly_set

    def needs_default_model_resolution(self) -> bool:
        """Return True only when using Ollama with an unresolved, untouched default model."""
        with self._lock:
            return (
                self._settings.provider == "ollama"
                and not self._model_explicitly_set
                and not self._model_resolved
            )

    def auto_select_model_if_default(self, available_chat_models: list[str]) -> Settings:
        """Replace the untouched default model name with an installed chat model if missing."""
        with self._lock:
            if not self._model_explicitly_set and available_chat_models:
                if model_is_installed(self._settings.model_name, available_chat_models):
                    self._model_resolved = True
                else:
                    picked = pick_default_chat_model(available_chat_models)
                    if picked:
                        self._settings.model_name = picked
                        self._model_resolved = True
            return self._settings.model_copy(deep=True)

    def get_settings(self) -> Settings:
        with self._lock:
            return self._settings.model_copy(deep=True)

    def update_settings(self, update: SettingsUpdate) -> Settings:
        with self._lock:
            patch = update.model_dump(exclude_none=True)
            merged = self._settings.model_dump()
            merged.update(patch)
            merged["default_system_prompt"] = DEFAULT_SYSTEM_PROMPT
            self._settings = Settings(**merged)
            if update.model_name is not None:
                self._model_explicitly_set = True
                self._model_resolved = True
            elif update.ollama_url is not None and not self._model_explicitly_set:
                self._model_resolved = False
            return self._settings.model_copy(deep=True)

    def list_sessions(self) -> list[SessionSummary]:
        with self._lock:
            ordered = sorted(
                self._sessions.values(),
                key=lambda s: (s.updated_at, s.created_at),
                reverse=True,
            )
            return [
                SessionSummary(
                    id=s.id,
                    title=s.title,
                    created_at=s.created_at,
                    updated_at=s.updated_at,
                    message_count=len(s.messages),
                )
                for s in ordered
            ]

    def create_session(self, title: Optional[str] = None) -> SessionDetail:
        now = utc_now_iso()
        cleaned_title = (title or "").strip() or DEFAULT_SESSION_TITLE
        session = SessionDetail(
            id=str(uuid4()),
            title=cleaned_title,
            created_at=now,
            updated_at=now,
            messages=[],
        )
        with self._lock:
            self._sessions[session.id] = session
            return session.model_copy(deep=True)

    def get_session(self, session_id: str) -> Optional[SessionDetail]:
        with self._lock:
            session = self._sessions.get(session_id)
            return session.model_copy(deep=True) if session is not None else None

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            return self._sessions.pop(session_id, None) is not None

    def append_turn(
        self,
        session_id: str,
        user_message: Message,
        assistant_message: Message,
    ) -> Optional[SessionDetail]:
        """Append a completed user+assistant turn and auto-title if still default."""
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            if session.title == DEFAULT_SESSION_TITLE and not session.messages:
                session.title = generate_session_title(user_message.content)
            session.messages.append(user_message)
            session.messages.append(assistant_message)
            session.updated_at = assistant_message.created_at
            return session.model_copy(deep=True)
