# HealthCareAgent — Local-Only Clinical Diagnosis WebApp (MVP)

A lean, 100% local-only clinical decision-support chat application built inside `webapp/` (strictly isolated from the rest of the repository).

## Privacy & Local-Only Guarantees

- **Loopback-only backend:** FastAPI / Uvicorn binds strictly to `127.0.0.1:8000`.
- **Strict localhost LLM validation:** `validate_localhost_url()` in `webapp/backend/llm_provider.py` only permits `http`/`https` URLs pointing to `127.0.0.1` or `localhost` (rejecting remote hosts, external IPs, and `@` userinfo tricks).
- **Zero external calls:** No cloud LLM APIs, no telemetry, and no runtime external CDN dependencies (frontend assets are bundled locally with Vite).
- **Offline fallback:** Includes a built-in `MockProvider` and `PlaceholderRAGRetriever` so all 4 operating modes (`Direct`, `RAG`, `Multi-Agent`, `RAG + Multi-Agent`) work locally even when Ollama is not running.

---

## Quick Start

### 1. Backend Setup (Isolated Virtual Environment)

```bash
cd webapp/backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```
Once done, delete the .venv using:
```bash
deactivate && rm -rf .venv
```

### 2. Frontend Setup

```bash
cd webapp/frontend
npm install
```

### Option A — Development Mode (2 Commands, Hot Reload)

Terminal 1 (Backend on `http://127.0.0.1:8000`):
```bash
cd webapp/backend
source .venv/bin/activate
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

Terminal 2 (Frontend on `http://127.0.0.1:5173`):
```bash
cd webapp/frontend
npm run dev
```

Open `http://127.0.0.1:5173` in your browser.

### Option B — Single-Command Production-Style Local Mode (No Node at Runtime)

Build the frontend bundle once:
```bash
cd webapp/frontend
npm run build
```

Then serve both the API and the built SPA from a single local backend command:
```bash
cd webapp/backend
source .venv/bin/activate
uvicorn main:app --host 127.0.0.1 --port 8000
```
(Or run `python main.py`, which invokes `uvicorn.run("main:app", host="127.0.0.1", port=8000)`.)

Open `http://127.0.0.1:8000` in your browser.

---

## Selecting a Local Ollama Model (or Mock Mode)

1. Start Ollama locally (listens on `http://127.0.0.1:11434` by default):
   ```bash
   ollama serve
   ollama pull llama3.2
   ```
2. Open **Settings** in the web app:
   - Choose **Provider**: `ollama` (real local SLM) or `mock` (offline simulation).
   - Keep **Ollama URL** on `http://127.0.0.1:11434` or `http://localhost:11434`.
   - Select or enter any installed model name (e.g., `llama3.2`, `qwen2.5:3b`, or your custom fine-tuned GGUF model tag).
   - View or customize the **Clinical System Prompt** (applied across Direct, RAG, Multi-Agent, and RAG + Multi-Agent modes, with a **Reset to Default** option).
   - Click **Test Connection** to verify local reachability and model availability.
3. If Ollama is stopped or the model is not yet pulled, chat requests return a clear HTTP 503 message suggesting how to start Ollama, pull the model, or switch to `mock`.

---

## Running Backend Tests

```bash
cd webapp/backend
source .venv/bin/activate
pytest -v
```

---

## How to Swap In Real RAG, Fine-Tuned Model, and Custom Multi-Agent Pipeline Later

This MVP is intentionally structured around clean extension points so you can plug in finalized research assets without rewriting the UI or API contract.

### (a) Swap in Real ChromaDB RAG (`rag_knowledge_base.jsonl` + `BAAI/bge-m3`)

- **File:** `webapp/backend/rag_service.py`
- **Interface:** `RAGRetriever` (`retrieve(self, query: str, top_k: int = 3) -> list[RetrievedCase]`)
- **Steps:**
  1. Subclass `RAGRetriever` (e.g., `ChromaRAGRetriever`) with `is_placeholder = False` and `status = "ready"`.
  2. Load your local ChromaDB persistent collection indexed from `rag_knowledge_base.jsonl` using local `BAAI/bge-m3` embeddings.
  3. Return `list[RetrievedCase]` with `is_placeholder=False` and normalized similarity scores (`0.0..1.0`).
  4. In `webapp/backend/main.py`, replace:
     ```python
     rag_retriever: RAGRetriever = PlaceholderRAGRetriever()
     ```
     with your `ChromaRAGRetriever(...)` instance. `/api/health` and message badges will automatically switch from `placeholder` to `ready`.

### (b) Swap in Your Fine-Tuned Local Clinical SLM

- **Fastest path (via Ollama):** Export your fine-tuned model to GGUF, create a local Ollama model with `ollama create clinical-slm -f Modelfile`, and select `clinical-slm` in the Settings drawer (zero code changes required).
- **Custom local runtime path (vLLM / llama.cpp / HuggingFace local):**
  - **File:** `webapp/backend/llm_provider.py`
  - **Interface:** `LLMProvider` (`generate(messages, model, temperature)`, `health_check()`, `list_models()`)
  - Implement a new subclass (e.g., `LocalHFProvider` or `LocalVLLMProvider` enforcing `validate_localhost_url`), and wire it in `build_provider()` inside `webapp/backend/main.py`.

### (c) Swap in a Custom Multi-Agent Pipeline

- **File:** `webapp/backend/orchestrator.py`
- **Class:** `MultiAgentPipeline` (method `async def run(self, provider, model, temperature, user_prompt, history, retrieved_cases, system_prompt=DEFAULT_SYSTEM_PROMPT) -> tuple[str, list[AgentTraceStep]]`)
- **Steps:**
  1. Replace or subclass `MultiAgentPipeline` with your finalized clinical agent graph (e.g., specialist agents, consensus voting, tool-verified clinical guidelines).
  2. Return `(final_markdown_response, list_of_agent_trace_steps)` where each step is an `AgentTraceStep(agent_name, role, output, latency_ms)`.
  3. Inject it into `DiagnosisOrchestrator(rag_retriever=rag_retriever, multi_agent_pipeline=YourPipeline())` in `webapp/backend/main.py`. The frontend `TraceAccordion` will automatically render every step in your trace.
