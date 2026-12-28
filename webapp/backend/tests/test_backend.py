"""Comprehensive pytest suite for the local-only Clinical Diagnosis backend."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

# Ensure webapp/backend is importable regardless of where pytest is invoked.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import main  # noqa: E402
import orchestrator  # noqa: E402
import schemas  # noqa: E402
from llm_provider import (  # noqa: E402
    LLMConnectionError,
    LLMProvider,
    LLMProviderError,
    OllamaProvider,
    validate_localhost_url,
)
from rag_service import PlaceholderRAGRetriever  # noqa: E402


@pytest.fixture(autouse=True)
def reset_store():
    main.store.reset()
    yield
    main.store.reset()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(main.app)


def _find_unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ---------------------------------------------------------------------------
# 1. Localhost-only URL validation tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "valid_url,expected",
    [
        ("http://127.0.0.1:11434", "http://127.0.0.1:11434"),
        ("http://localhost:11434", "http://localhost:11434"),
        ("http://localhost:11434/", "http://localhost:11434"),
        ("https://127.0.0.1:8443", "https://127.0.0.1:8443"),
        ("http://LOCALHOST:11434", "http://localhost:11434"),
    ],
)
def test_validate_localhost_url_accepts_local_urls(valid_url: str, expected: str):
    assert validate_localhost_url(valid_url) == expected


@pytest.mark.parametrize(
    "invalid_url",
    [
        "https://api.openai.com",
        "http://8.8.8.8:11434",
        "http://localhost@evil.com",
        "http://127.0.0.1@evil.com:11434",
        "http://127.0.0.1.evil.com:11434",
        "http://localhost\\@evil.com",
        "ftp://127.0.0.1:11434",
        "file:///etc/passwd",
        "http://0.0.0.0:11434",
        "http://127.0.0.1:11434/api/chat",
        "http://127.0.0.1:11434?x=1",
        "",
    ],
)
def test_validate_localhost_url_rejects_external_or_malformed_urls(invalid_url: str):
    with pytest.raises(ValueError):
        validate_localhost_url(invalid_url)


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://api.openai.com",
        "http://8.8.8.8:11434",
        "http://localhost@evil.com",
        "ftp://127.0.0.1",
    ],
)
def test_settings_and_test_connection_reject_non_localhost_urls(client: TestClient, bad_url: str):
    res_put = client.put("/api/settings", json={"ollama_url": bad_url})
    assert res_put.status_code == 422

    res_test = client.post(
        "/api/settings/test-connection",
        json={"provider": "ollama", "ollama_url": bad_url},
    )
    assert res_test.status_code == 422


# ---------------------------------------------------------------------------
# 2. CORS & Health tests
# ---------------------------------------------------------------------------

def test_cors_allows_localhost_and_blocks_external_origin(client: TestClient):
    res_local = client.get(
        "/api/settings",
        headers={"Origin": "http://127.0.0.1:5173"},
    )
    assert res_local.status_code == 200
    assert res_local.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"

    res_ext = client.get(
        "/api/settings",
        headers={"Origin": "https://evil.example.com"},
    )
    assert res_ext.status_code == 200
    assert "access-control-allow-origin" not in res_ext.headers


def test_health_endpoint_contract(client: TestClient):
    unused_port = _find_unused_local_port()
    client.put("/api/settings", json={"ollama_url": f"http://127.0.0.1:{unused_port}"})

    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["local_only"] is True
    assert body["provider"] == "ollama"
    assert body["ollama_connected"] is False
    assert body["ollama_url"] == f"http://127.0.0.1:{unused_port}"
    assert isinstance(body["ollama_error"], str) and len(body["ollama_error"]) > 0
    assert body["available_models"] == []
    assert body["rag_status"] == "placeholder"
    assert body["rag_is_placeholder"] is True


# ---------------------------------------------------------------------------
# 3. Settings GET/PUT & test-connection tests
# ---------------------------------------------------------------------------

def test_settings_get_and_partial_put(client: TestClient, monkeypatch):
    async def _offline_health_check(self):
        return False, "Ollama offline", []

    monkeypatch.setattr(OllamaProvider, "health_check", _offline_health_check)

    res_get = client.get("/api/settings")
    assert res_get.status_code == 200
    defaults = res_get.json()
    assert defaults == {
        "provider": "ollama",
        "ollama_url": "http://127.0.0.1:11434",
        "model_name": "llama3.2",
        "use_rag": False,
        "use_multi_agent": False,
        "top_k": 3,
        "temperature": 0.2,
        "system_prompt": schemas.DEFAULT_SYSTEM_PROMPT,
        "default_system_prompt": schemas.DEFAULT_SYSTEM_PROMPT,
    }

    res_put = client.put(
        "/api/settings",
        json={"provider": "mock", "use_rag": True, "top_k": 4, "temperature": 0.5},
    )
    assert res_put.status_code == 200
    updated = res_put.json()
    assert updated["provider"] == "mock"
    assert updated["use_rag"] is True
    assert updated["use_multi_agent"] is False
    assert updated["top_k"] == 4
    assert updated["temperature"] == 0.5
    assert updated["ollama_url"] == "http://127.0.0.1:11434"

    # Out-of-range constraints return 422
    assert client.put("/api/settings", json={"top_k": 0}).status_code == 422
    assert client.put("/api/settings", json={"top_k": 6}).status_code == 422
    assert client.put("/api/settings", json={"temperature": -0.1}).status_code == 422
    assert client.put("/api/settings", json={"temperature": 2.5}).status_code == 422


def test_settings_system_prompt_defaults_update_and_validation(client: TestClient):
    assert hasattr(schemas, "DEFAULT_SYSTEM_PROMPT")
    assert hasattr(orchestrator, "DEFAULT_SYSTEM_PROMPT")
    assert schemas.DEFAULT_SYSTEM_PROMPT == orchestrator.DEFAULT_SYSTEM_PROMPT
    assert isinstance(schemas.DEFAULT_SYSTEM_PROMPT, str) and len(schemas.DEFAULT_SYSTEM_PROMPT.strip()) > 0

    initial = client.get("/api/settings").json()
    assert initial["system_prompt"] == schemas.DEFAULT_SYSTEM_PROMPT
    assert initial["default_system_prompt"] == schemas.DEFAULT_SYSTEM_PROMPT

    # Update system_prompt (trims whitespace) and ensure default_system_prompt cannot be overwritten
    custom_prompt = "You are a concise infectious-disease triage specialist. Always list red flags first."
    res_update = client.put(
        "/api/settings",
        json={
            "system_prompt": f"  {custom_prompt}  \n",
            "default_system_prompt": "SHOULD NOT OVERWRITE",
        },
    )
    assert res_update.status_code == 200
    updated = res_update.json()
    assert updated["system_prompt"] == custom_prompt
    assert updated["default_system_prompt"] == schemas.DEFAULT_SYSTEM_PROMPT

    # Blank / whitespace-only system_prompt rejected with HTTP 422
    for bad_prompt in ("", "   ", "\n\t  "):
        res_bad = client.put("/api/settings", json={"system_prompt": bad_prompt})
        assert res_bad.status_code == 422
        assert "System prompt cannot be empty." in res_bad.text


class _RecordingProvider(LLMProvider):
    provider_name = "mock"

    def __init__(self) -> None:
        self.recorded_calls: list[list[dict[str, str]]] = []

    async def generate(
        self,
        messages: list[dict[str, str]],
        model: str,
        temperature: float = 0.2,
    ) -> str:
        self.recorded_calls.append(messages)
        return f"Recorded call #{len(self.recorded_calls)}"

    async def health_check(self):
        return True, None, ["recording-model"]

    async def list_models(self) -> list[str]:
        return ["recording-model"]


@pytest.mark.parametrize(
    "use_rag,use_multi_agent,expected_calls",
    [
        (False, False, 1),
        (True, False, 1),
        (False, True, 3),
        (True, True, 3),
    ],
)
def test_custom_system_prompt_propagated_across_all_modes(
    client: TestClient,
    monkeypatch,
    use_rag: bool,
    use_multi_agent: bool,
    expected_calls: int,
):
    custom_prompt = "CUSTOM_CLINICAL_POLICY: Prioritize tropical infectious diseases and cite certainty level."
    recorder = _RecordingProvider()
    monkeypatch.setattr(main, "build_provider", lambda provider_name, ollama_url: recorder)

    res_put = client.put(
        "/api/settings",
        json={"provider": "mock", "system_prompt": custom_prompt},
    )
    assert res_put.status_code == 200

    session = client.post("/api/sessions").json()
    res_msg = client.post(
        f"/api/sessions/{session['id']}/messages",
        json={
            "content": "Patient with 4 days of fever, retro-orbital headache, and petechiae.",
            "use_rag": use_rag,
            "use_multi_agent": use_multi_agent,
            "top_k": 2,
        },
    )
    assert res_msg.status_code == 200
    assert len(recorder.recorded_calls) == expected_calls

    if not use_multi_agent:
        system_msg = recorder.recorded_calls[0][0]
        assert system_msg["role"] == "system"
        if not use_rag:
            assert system_msg["content"] == custom_prompt
        else:
            assert system_msg["content"].startswith(custom_prompt)
            assert "CASE-MOCK-001" in system_msg["content"]
    else:
        # Step 1: Intake, Step 2: Diagnostician, Step 3: Verifier
        diag_system = recorder.recorded_calls[1][0]["content"]
        verifier_system = recorder.recorded_calls[2][0]["content"]
        assert "[ROLE: DIAGNOSTICIAN_AGENT]" in diag_system
        assert custom_prompt in diag_system
        assert "[ROLE: VERIFIER_AGENT]" in verifier_system
        assert custom_prompt in verifier_system
        if use_rag:
            assert "CASE-MOCK-001" in recorder.recorded_calls[1][1]["content"]
            assert "CASE-MOCK-001" in recorder.recorded_calls[2][1]["content"]


def test_connection_mock_and_unreachable_ollama(client: TestClient):
    res_mock = client.post(
        "/api/settings/test-connection",
        json={"provider": "mock", "model_name": "mock-clinical-slm"},
    )
    assert res_mock.status_code == 200
    body_mock = res_mock.json()
    assert body_mock["ok"] is True
    assert body_mock["provider"] == "mock"
    assert body_mock["model_name"] == "mock-clinical-slm"
    assert body_mock["latency_ms"] >= 0
    assert "MockProvider" in body_mock["message"]

    unused_port = _find_unused_local_port()
    res_ollama = client.post(
        "/api/settings/test-connection",
        json={
            "provider": "ollama",
            "ollama_url": f"http://127.0.0.1:{unused_port}",
            "model_name": "llama3.2",
        },
    )
    assert res_ollama.status_code == 200
    body_ollama = res_ollama.json()
    assert body_ollama["ok"] is False
    assert body_ollama["provider"] == "ollama"
    assert body_ollama["latency_ms"] >= 0
    assert "Ollama" in body_ollama["message"]


# ---------------------------------------------------------------------------
# 4. Session CRUD, auto-title & 404 handling
# ---------------------------------------------------------------------------

def test_session_crud_ordering_auto_title_and_404(client: TestClient):
    # Initially empty
    assert client.get("/api/sessions").json() == []

    # Create two sessions
    s1 = client.post("/api/sessions").json()
    assert s1["title"] == "New Consultation"
    assert s1["messages"] == []

    s2_res = client.post("/api/sessions", json={"title": "Custom Clinic Note"})
    assert s2_res.status_code == 201
    s2 = s2_res.json()
    assert s2["title"] == "Custom Clinic Note"

    # Switch to MockProvider and send first message to s1 -> auto-titles s1 and moves it to top
    client.put("/api/settings", json={"provider": "mock"})
    msg_res = client.post(
        f"/api/sessions/{s1['id']}/messages",
        json={"content": "28yo with high fever, retro-orbital headache, rash, and low platelets"},
    )
    assert msg_res.status_code == 200
    msg_body = msg_res.json()
    assert msg_body["session_title"] != "New Consultation"
    assert "28yo with high fever" in msg_body["session_title"]

    # List sessions -> newest updated (s1) first
    listing = client.get("/api/sessions").json()
    assert len(listing) == 2
    assert listing[0]["id"] == s1["id"]
    assert listing[0]["message_count"] == 2
    assert listing[1]["id"] == s2["id"]
    assert listing[1]["message_count"] == 0

    # Get session detail
    detail = client.get(f"/api/sessions/{s1['id']}").json()
    assert len(detail["messages"]) == 2
    assert detail["messages"][0]["role"] == "user"
    assert detail["messages"][1]["role"] == "assistant"

    # Blank message rejected with 422
    blank_res = client.post(f"/api/sessions/{s1['id']}/messages", json={"content": "   "})
    assert blank_res.status_code == 422

    # Delete session
    del_res = client.delete(f"/api/sessions/{s1['id']}")
    assert del_res.status_code == 200
    assert del_res.json() == {"deleted": True, "id": s1["id"]}

    # 404 on missing session across GET, DELETE, POST messages
    assert client.get(f"/api/sessions/{s1['id']}").status_code == 404
    assert client.delete(f"/api/sessions/{s1['id']}").status_code == 404
    assert (
        client.post(f"/api/sessions/{s1['id']}/messages", json={"content": "hello"}).status_code
        == 404
    )


# ---------------------------------------------------------------------------
# 5. All 4 operating modes via MockProvider + RAG scoring checks
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "use_rag,use_multi_agent,expected_mode,expect_cases,expect_trace",
    [
        (False, False, "direct", False, False),
        (True, False, "rag", True, False),
        (False, True, "multi_agent", False, True),
        (True, True, "rag_multi_agent", True, True),
    ],
)
def test_all_four_modes_via_mock_provider(
    client: TestClient,
    use_rag: bool,
    use_multi_agent: bool,
    expected_mode: str,
    expect_cases: bool,
    expect_trace: bool,
):
    client.put("/api/settings", json={"provider": "mock", "model_name": "mock-slm", "top_k": 3})
    session = client.post("/api/sessions").json()

    res = client.post(
        f"/api/sessions/{session['id']}/messages",
        json={
            "content": "Patient has 4 days of high fever, retro-orbital pain, petechiae, and thrombocytopenia.",
            "use_rag": use_rag,
            "use_multi_agent": use_multi_agent,
            "top_k": 3,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assistant = data["assistant_message"]

    assert assistant["role"] == "assistant"
    assert assistant["mode_used"] == expected_mode
    assert assistant["provider_used"] == "mock"
    assert assistant["model_used"] == "mock-slm"
    assert isinstance(assistant["total_latency_ms"], int) and assistant["total_latency_ms"] >= 0
    assert "Dengue" in assistant["content"]

    if expect_cases:
        assert assistant["rag_is_placeholder"] is True
        cases = assistant["retrieved_cases"]
        assert len(cases) == 3
        assert cases[0]["case_id"] == "CASE-MOCK-001"
        for case in cases:
            assert case["is_placeholder"] is True
            assert 0.0 <= case["score"] <= 1.0
    else:
        assert assistant["rag_is_placeholder"] is None
        assert assistant["retrieved_cases"] == []

    if expect_trace:
        trace = assistant["agent_trace"]
        assert len(trace) == 3
        assert [step["agent_name"] for step in trace] == [
            "Intake Agent",
            "Diagnostician Agent",
            "Verifier / Critic Agent",
        ]
        for step in trace:
            assert isinstance(step["output"], str) and len(step["output"]) > 0
            assert isinstance(step["latency_ms"], int) and step["latency_ms"] >= 0
    else:
        assert assistant["agent_trace"] == []


def test_placeholder_rag_retriever_ranks_relevant_cases():
    retriever = PlaceholderRAGRetriever()
    meningitis_hits = retriever.retrieve(
        "acute severe headache, stiff neck, photophobia, confusion, high fever",
        top_k=3,
    )
    assert len(meningitis_hits) == 3
    assert meningitis_hits[0].case_id == "CASE-MOCK-005"
    assert meningitis_hits[0].is_placeholder is True
    assert meningitis_hits[0].score >= meningitis_hits[1].score >= meningitis_hits[2].score


# ---------------------------------------------------------------------------
# 6. Graceful 503 when Ollama is unreachable
# ---------------------------------------------------------------------------

def test_unreachable_ollama_returns_graceful_503_without_orphaning_message(client: TestClient):
    unused_port = _find_unused_local_port()
    client.put(
        "/api/settings",
        json={"provider": "ollama", "ollama_url": f"http://127.0.0.1:{unused_port}"},
    )
    session = client.post("/api/sessions").json()

    res = client.post(
        f"/api/sessions/{session['id']}/messages",
        json={"content": "Fever and productive cough for 3 days"},
    )
    assert res.status_code == 503
    detail = res.json()["detail"]
    assert "Ollama" in detail
    assert "Mock" in detail

    # Verify session was not polluted with an orphaned user message on failure
    saved = client.get(f"/api/sessions/{session['id']}").json()
    assert saved["messages"] == []


# ---------------------------------------------------------------------------
# 7. SPA static serving & unknown /api/* 404 handling
# ---------------------------------------------------------------------------

def test_spa_static_serving_and_api_404(client: TestClient, tmp_path: Path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><body>SPA OK</body></html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('local');", encoding="utf-8")
    monkeypatch.setattr(main, "FRONTEND_DIST_DIR", dist.resolve())

    root_res = client.get("/")
    assert root_res.status_code == 200
    assert "SPA OK" in root_res.text

    asset_res = client.get("/assets/app.js")
    assert asset_res.status_code == 200
    assert "console.log('local')" in asset_res.text

    fallback_res = client.get("/sessions/some-client-route")
    assert fallback_res.status_code == 200
    assert "SPA OK" in fallback_res.text

    api_404 = client.get("/api/does-not-exist")
    assert api_404.status_code == 404
    assert api_404.json()["detail"] == "API endpoint not found."


# ---------------------------------------------------------------------------
# 8. Ollama default model auto-selection, timeout & thinking-model edge cases
# ---------------------------------------------------------------------------

def test_embedding_model_filtering_and_default_chat_model_picker():
    from llm_provider import is_embedding_model, pick_default_chat_model

    assert is_embedding_model("bge-m3:latest") is True
    assert is_embedding_model("nomic-embed-text:latest") is True
    assert is_embedding_model("custom-model", capabilities=["embedding"]) is True
    assert is_embedding_model("llama3.1:latest", capabilities=["completion", "tools"]) is False
    assert is_embedding_model("qwen2.5:7b") is False

    picked = pick_default_chat_model(
        [
            "bge-m3:latest",
            "qwen2.5vl:7b",
            "qwen2.5:7b",
            "llama3.1:latest",
            "hf.co/unsloth/medgemma-1.5-4b-it-GGUF:UD-Q4_K_XL",
            "gemma4:e2b",
        ]
    )
    assert picked in {"llama3.1:latest", "qwen2.5:7b"}
    assert pick_default_chat_model(["bge-m3:latest", "nomic-embed-text"]) is None


def test_ollama_provider_timeout_chat_unsupported_and_thinking_fallback(monkeypatch):
    import asyncio

    provider = OllamaProvider()
    assert provider.timeout_seconds >= 300.0

    class _FakeTimeoutClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            raise httpx.ReadTimeout("read timed out")

    monkeypatch.setattr(httpx, "AsyncClient", _FakeTimeoutClient)
    with pytest.raises(LLMConnectionError) as exc_info:
        asyncio.run(
            provider.generate(
                messages=[{"role": "user", "content": "hi"}],
                model="llama3.1:latest",
            )
        )
    assert "300s" in str(exc_info.value)
    assert "timed out" in str(exc_info.value).lower()

    def _make_response_client(status_code: int, payload: dict):
        class _FakeResp:
            def __init__(self):
                self.status_code = status_code
                self.text = str(payload)

            def json(self):
                return payload

        class _FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, *args, **kwargs):
                return _FakeResp()

        return _FakeClient

    # Embedding model HTTP 400 "does not support chat"
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        _make_response_client(400, {"error": '"bge-m3:latest" does not support chat'}),
    )
    with pytest.raises(LLMProviderError) as exc_embed:
        asyncio.run(
            provider.generate(
                messages=[{"role": "user", "content": "hi"}],
                model="bge-m3:latest",
            )
        )
    assert "embedding" in str(exc_embed.value).lower()

    # Thinking-only response falls back to thinking text cleanly
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        _make_response_client(
            200,
            {"message": {"role": "assistant", "content": "", "thinking": "Clinical reasoning output"}},
        ),
    )
    out = asyncio.run(
        provider.generate(
            messages=[{"role": "user", "content": "hi"}],
            model="gemma4:e2b",
        )
    )
    assert out == "Clinical reasoning output"

    # Both content and thinking empty -> clear error instead of blank bubble
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        _make_response_client(200, {"message": {"role": "assistant", "content": ""}}),
    )
    with pytest.raises(LLMProviderError) as exc_empty:
        asyncio.run(
            provider.generate(
                messages=[{"role": "user", "content": "hi"}],
                model="gemma4:e2b",
            )
        )
    assert "empty response" in str(exc_empty.value).lower()


def test_auto_select_installed_chat_model_and_respect_explicit_override(
    client: TestClient,
    monkeypatch,
):
    fake_models = ["qwen2.5vl:7b", "llama3.1:latest", "gemma4:e2b"]

    async def _fake_health_check(self):
        return True, None, fake_models

    monkeypatch.setattr(OllamaProvider, "health_check", _fake_health_check)

    # 1. /api/health auto-resolves missing default llama3.2 -> installed chat model
    health = client.get("/api/health").json()
    assert health["ollama_connected"] is True
    assert health["available_models"] == fake_models
    settings_after_health = client.get("/api/settings").json()
    assert settings_after_health["model_name"] == "llama3.1:latest"

    # 2. Reset store and send message WITHOUT prior /api/health -> still auto-selects installed chat model
    main.store.reset()
    used_models: list[str] = []

    async def _fake_generate(self, messages, model, temperature=0.2):
        used_models.append(model)
        return "Clinical assessment complete."

    monkeypatch.setattr(OllamaProvider, "generate", _fake_generate)

    session = client.post("/api/sessions").json()
    msg_res = client.post(
        f"/api/sessions/{session['id']}/messages",
        json={"content": "Fever and retro-orbital headache for 4 days."},
    )
    assert msg_res.status_code == 200
    assert used_models == ["llama3.1:latest"]
    assert msg_res.json()["assistant_message"]["model_used"] == "llama3.1:latest"

    # 3. Explicitly selecting a custom model via PUT /api/settings is NOT overridden
    client.put("/api/settings", json={"model_name": "my-custom-missing-model"})
    used_models.clear()
    msg_res2 = client.post(
        f"/api/sessions/{session['id']}/messages",
        json={"content": "Follow-up question"},
    )
    assert msg_res2.status_code == 200
    assert used_models == ["my-custom-missing-model"]


def test_get_settings_first_auto_resolves_and_handles_offline_ollama(
    client: TestClient,
    monkeypatch,
):
    # Part 1: Calling GET /api/settings FIRST (before GET /api/health) auto-resolves
    # missing default llama3.2 -> installed chat model, and caches resolution (no repeat probe).
    probe_calls = 0

    async def _fake_online_health_check(self):
        nonlocal probe_calls
        probe_calls += 1
        return True, None, ["qwen2.5vl:7b", "llama3.1:latest", "gemma4:e2b"]

    monkeypatch.setattr(OllamaProvider, "health_check", _fake_online_health_check)

    first = client.get("/api/settings")
    assert first.status_code == 200
    assert first.json()["model_name"] == "llama3.1:latest"
    assert probe_calls == 1

    # Subsequent GET /api/settings does zero unnecessary Ollama network probes
    second = client.get("/api/settings")
    assert second.status_code == 200
    assert second.json()["model_name"] == "llama3.1:latest"
    assert probe_calls == 1

    # Part 2: When Ollama is offline, GET /api/settings still returns HTTP 200 gracefully
    main.store.reset()

    async def _fake_offline_health_check(self):
        return False, "Cannot reach local Ollama server", []

    monkeypatch.setattr(OllamaProvider, "health_check", _fake_offline_health_check)

    offline = client.get("/api/settings")
    assert offline.status_code == 200
    assert offline.json()["model_name"] == "llama3.2"


def test_test_connection_rejects_embedding_model_with_clear_message(
    client: TestClient,
    monkeypatch,
):
    async def _fake_health_check(self):
        return True, None, ["llama3.1:latest", "qwen2.5:7b"]

    monkeypatch.setattr(OllamaProvider, "health_check", _fake_health_check)

    res = client.post(
        "/api/settings/test-connection",
        json={"provider": "ollama", "model_name": "bge-m3:latest"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is False
    assert "embedding" in body["message"].lower()


# ---------------------------------------------------------------------------
# 9. Optional live Ollama smoke test (skips cleanly if Ollama is not running)
# ---------------------------------------------------------------------------

def test_optional_live_ollama_smoke(client: TestClient):
    try:
        resp = httpx.get("http://127.0.0.1:11434/api/tags", timeout=1.5)
        resp.raise_for_status()
        models = [m["name"] for m in resp.json().get("models", []) if "name" in m]
    except Exception:
        pytest.skip("Local Ollama not reachable on 127.0.0.1:11434; skipping live smoke test.")

    client.put("/api/settings", json={"provider": "ollama", "ollama_url": "http://127.0.0.1:11434"})
    health = client.get("/api/health").json()
    assert health["ollama_connected"] is True
    assert isinstance(health["available_models"], list)

    if not models:
        pytest.skip("Local Ollama reachable but no models installed; skipping generation check.")

    test_res = client.post(
        "/api/settings/test-connection",
        json={"provider": "ollama", "ollama_url": "http://127.0.0.1:11434", "model_name": models[0]},
    )
    assert test_res.status_code == 200
    assert test_res.json()["ok"] is True
