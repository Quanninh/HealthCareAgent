"""Local-only LLM providers (OllamaProvider and MockProvider) + strict URL validation."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Literal, Optional
from urllib.parse import urlparse

import httpx

ProviderType = Literal["ollama", "mock"]

ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_OLLAMA_TIMEOUT_SECONDS = 300.0
_EMBEDDING_MODEL_MARKERS = (
    "embed",
    "bge-m3",
    "bge-large",
    "bge-base",
    "bge-small",
    "nomic-embed",
    "mxbai-embed",
    "all-minilm",
    "snowflake-arctic-embed",
    "gte-",
)


class LLMProviderError(Exception):
    """Base error raised when a local LLM provider fails."""


class LLMConnectionError(LLMProviderError):
    """Raised when the local LLM runtime cannot be reached or times out."""


class LLMModelNotFoundError(LLMProviderError):
    """Raised when the requested model is not installed in the local LLM runtime."""


def validate_localhost_url(url: str) -> str:
    """Validate that a URL targets localhost/127.0.0.1 over http(s) with no userinfo.

    Rejects external hosts, remote IPs, userinfo tricks (`http://localhost@evil.com`),
    backslash confusion, non-http/https schemes, and query/fragment suffixes.
    """
    if not isinstance(url, str):
        raise ValueError("URL must be a string.")

    cleaned = url.strip()
    if not cleaned:
        raise ValueError("URL cannot be empty.")

    if "\\" in cleaned or any(ch.isspace() for ch in cleaned):
        raise ValueError("URL contains invalid characters.")

    parsed = urlparse(cleaned)

    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError(
            f"Unsupported URL scheme '{parsed.scheme}'. Only 'http' and 'https' are allowed."
        )

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("URL userinfo ('@') is not allowed.")

    hostname = (parsed.hostname or "").lower()
    if hostname not in ALLOWED_LOCAL_HOSTS:
        raise ValueError(
            f"Host '{hostname or parsed.netloc}' is not allowed. "
            "Only local-only hosts ('127.0.0.1' or 'localhost') are permitted."
        )

    # Accessing parsed.port validates that the port is numeric and in 0..65535.
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid port in URL '{cleaned}'.") from exc

    if port is not None and not (1 <= port <= 65535):
        raise ValueError(f"Port {port} out of valid range (1-65535).")

    if parsed.query or parsed.fragment:
        raise ValueError("Query strings and fragments are not allowed in the LLM base URL.")

    path = parsed.path.rstrip("/")
    if path:
        raise ValueError(
            "Base URL should not include a sub-path (use e.g. 'http://127.0.0.1:11434')."
        )

    netloc = f"{hostname}:{port}" if port is not None else hostname
    return f"{parsed.scheme.lower()}://{netloc}"


class LLMProvider(ABC):
    """Abstract interface for local LLM inference backends.

    To swap in a fine-tuned local model served via vLLM, llama.cpp, or HuggingFace
    local inference later, subclass `LLMProvider` and wire it in `main.py`.
    """

    provider_name: ProviderType

    @abstractmethod
    async def generate(
        self,
        messages: list[dict[str, str]],
        model: str,
        temperature: float = 0.2,
    ) -> str:
        """Generate a chat completion given OpenAI/Ollama-style role/content messages."""

    @abstractmethod
    async def health_check(self) -> tuple[bool, Optional[str], list[str]]:
        """Check provider health and return (connected, error_message, available_models)."""

    @abstractmethod
    async def list_models(self) -> list[str]:
        """List locally available models."""


class OllamaProvider(LLMProvider):
    """Local Ollama REST API provider (http://127.0.0.1:11434 by default)."""

    provider_name: ProviderType = "ollama"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        timeout_seconds: float = DEFAULT_OLLAMA_TIMEOUT_SECONDS,
        health_timeout_seconds: float = 3.0,
    ) -> None:
        self.base_url = validate_localhost_url(base_url)
        self.timeout_seconds = timeout_seconds
        self.health_timeout_seconds = health_timeout_seconds

    async def list_models(self) -> list[str]:
        url = f"{self.base_url}/api/tags"
        try:
            async with httpx.AsyncClient(timeout=self.health_timeout_seconds) as client:
                response = await client.get(url)
                response.raise_for_status()
                payload = response.json()
        except httpx.ConnectError as exc:
            raise LLMConnectionError(
                f"Cannot reach local Ollama server at {self.base_url}. "
                "Start Ollama (`ollama serve`) or switch to the Mock provider in Settings."
            ) from exc
        except httpx.TimeoutException as exc:
            raise LLMConnectionError(
                f"Timed out connecting to local Ollama server at {self.base_url}. "
                "Verify Ollama is running or switch to the Mock provider in Settings."
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LLMProviderError(
                f"Local Ollama returned HTTP {exc.response.status_code} on /api/tags."
            ) from exc
        except Exception as exc:
            raise LLMProviderError(
                f"Unexpected error querying local Ollama at {self.base_url}: {exc}"
            ) from exc

        models: list[str] = []
        for item in payload.get("models", []):
            name = item.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            capabilities = item.get("capabilities")
            caps_list = capabilities if isinstance(capabilities, list) else None
            if is_embedding_model(name, capabilities=caps_list):
                continue
            models.append(name.strip())
        return models

    async def health_check(self) -> tuple[bool, Optional[str], list[str]]:
        try:
            models = await self.list_models()
            return True, None, models
        except LLMProviderError as exc:
            return False, str(exc), []

    async def generate(
        self,
        messages: list[dict[str, str]],
        model: str,
        temperature: float = 0.2,
    ) -> str:
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature},
        }
        client_timeout = httpx.Timeout(
            connect=10.0,
            read=self.timeout_seconds,
            write=30.0,
            pool=10.0,
        )
        try:
            async with httpx.AsyncClient(timeout=client_timeout) as client:
                response = await client.post(url, json=payload)
        except httpx.ConnectError as exc:
            raise LLMConnectionError(
                f"Cannot reach local Ollama server at {self.base_url}. "
                "Ensure Ollama is running (`ollama serve`), or switch to the Mock provider in Settings."
            ) from exc
        except httpx.TimeoutException as exc:
            timeout_s = int(self.timeout_seconds)
            raise LLMConnectionError(
                f"Local Ollama at {self.base_url} timed out after {timeout_s}s waiting for model '{model}'. "
                "Local models can exceed timeouts during cold load, long clinical prompts, or Multi-Agent mode "
                "(3 sequential calls). Try a faster chat model, turn off Multi-Agent for a single pass, "
                "or switch to the Mock provider in Settings."
            ) from exc
        except Exception as exc:
            raise LLMProviderError(
                f"Unexpected error calling local Ollama at {self.base_url}: {exc}"
            ) from exc

        if response.status_code == 404:
            detail = _extract_ollama_error(response)
            raise LLMModelNotFoundError(
                f"Model '{model}' is not available in local Ollama ({self.base_url})"
                f"{f': {detail}' if detail else ''}. "
                f"Run `ollama pull {model}`, choose an installed model in Settings, or switch to the Mock provider."
            )

        if response.status_code >= 400:
            detail = _extract_ollama_error(response)
            detail_lower = detail.lower()
            if "not found" in detail_lower:
                raise LLMModelNotFoundError(
                    f"Model '{model}' was not found in local Ollama ({self.base_url}): {detail}. "
                    f"Run `ollama pull {model}` or switch to the Mock provider in Settings."
                )
            if "does not support chat" in detail_lower or is_embedding_model(model):
                raise LLMProviderError(
                    f"Model '{model}' is an embedding model and does not support chat"
                    f"{f' ({detail})' if detail else ''}. "
                    "Select an installed chat model in Settings or switch to the Mock provider."
                )
            raise LLMProviderError(
                f"Local Ollama returned HTTP {response.status_code}"
                f"{f': {detail}' if detail else ''}. "
                "Verify your Ollama configuration or switch to the Mock provider in Settings."
            )

        try:
            data = response.json()
        except Exception as exc:
            raise LLMProviderError(
                f"Malformed response received from local Ollama at {self.base_url}."
            ) from exc

        if isinstance(data, dict) and data.get("error"):
            raise LLMProviderError(
                f"Local Ollama returned an error for model '{model}': {data['error']}"
            )

        message_obj = data.get("message") if isinstance(data, dict) else None
        if not isinstance(message_obj, dict):
            raise LLMProviderError(
                f"Malformed response received from local Ollama at {self.base_url}."
            )

        content = str(message_obj.get("content") or "").strip()
        if content:
            return content

        thinking = str(message_obj.get("thinking") or "").strip()
        if thinking:
            return thinking

        raise LLMProviderError(
            f"Local Ollama model '{model}' returned an empty response. "
            "Try again, select a different chat model in Settings, or switch to the Mock provider."
        )


def _extract_ollama_error(response: httpx.Response) -> str:
    try:
        body = response.json()
        err = body.get("error")
        if isinstance(err, str):
            return err.strip()
    except Exception:
        pass
    return response.text.strip()[:200]


def is_embedding_model(
    name: str,
    capabilities: Optional[list[str]] = None,
) -> bool:
    """Return True if an Ollama model is embedding-only and cannot serve /api/chat."""
    if capabilities:
        caps = {str(cap).strip().lower() for cap in capabilities}
        if "embedding" in caps and "completion" not in caps:
            return True
    lowered = name.strip().lower()
    return any(marker in lowered for marker in _EMBEDDING_MODEL_MARKERS)


def pick_default_chat_model(available_models: list[str]) -> Optional[str]:
    """Choose the best installed chat-capable Ollama model, skipping embedding models."""
    candidates = [m.strip() for m in available_models if m.strip() and not is_embedding_model(m)]
    if not candidates:
        return None

    def _rank(model_name: str) -> tuple[int, int]:
        lowered = model_name.lower()
        base = lowered.split(":", 1)[0]
        is_vision = "vl" in base or "vision" in base
        is_hf = lowered.startswith("hf.co/")
        if base == "llama3.2":
            return (0, 0)
        if not is_vision and not is_hf and (base.startswith("llama3.1") or base.startswith("qwen2.5")):
            return (1, 0 if base.startswith("llama3.1") else 1)
        if not is_vision and not is_hf and not base.startswith("gemma4"):
            return (2, 0)
        return (3, 0)

    return min(candidates, key=_rank)


def model_is_installed(requested_model: str, available_models: list[str]) -> bool:
    """Match Ollama model names flexibly (e.g. 'llama3.2' matches 'llama3.2:latest')."""
    req = requested_model.strip().lower()
    if not req:
        return False
    for installed in available_models:
        inst = installed.strip().lower()
        if inst == req or inst == f"{req}:latest":
            return True
        if ":" not in req and inst.split(":", 1)[0] == req:
            return True
    return False


class MockProvider(LLMProvider):
    """Offline mock LLM provider for local testing and demos without Ollama."""

    provider_name: ProviderType = "mock"

    _CLINICAL_PATTERNS: list[tuple[tuple[str, ...], str, list[str], list[str]]] = [
        (
            ("dengue", "retro-orbital", "platelet", "thrombocytopenia", "petechiae", "tourniquet", "rash", "myalgia"),
            "Dengue Fever (evaluate for warning signs)",
            ["Chikungunya / Zika viral syndrome", "Malaria", "Leptospirosis", "Enteric (Typhoid) fever"],
            ["CBC with serial hematocrit & platelet count", "Dengue NS1 antigen / IgM ELISA", "Liver enzymes (AST/ALT)", "Fluid status & warning-sign monitoring"],
        ),
        (
            ("malaria", "rigor", "chills", "mosquito", "endemic", "cyclical", "anemia", "splenomegaly"),
            "Malaria (consider Plasmodium falciparum until excluded)",
            ["Dengue fever", "Typhoid fever", "Leptospirosis", "Sepsis of unclear origin"],
            ["Thick & thin peripheral blood smears", "Malaria rapid diagnostic test (RDT)", "CBC, blood glucose, renal/liver panel", "Blood cultures if febrile & ill-appearing"],
        ),
        (
            ("meningitis", "stiff neck", "nuchal", "photophobia", "kernig", "brudzinski", "headache", "confusion"),
            "Acute Bacterial Meningitis (medical emergency)",
            ["Viral meningoencephalitis", "Subarachnoid hemorrhage", "Cerebral malaria", "Brain abscess"],
            ["Immediate blood cultures & empiric stabilization/evaluation", "Lumbar puncture (CSF cell count, glucose, protein, Gram stain/culture) after safety check", "Head CT if focal deficits/papilledema/altered consciousness", "Serum lactate, CBC, BMP, coagulation panel"],
        ),
        (
            ("pneumonia", "cough", "sputum", "crackles", "dyspnea", "pleuritic", "consolidation", "hypoxia"),
            "Community-Acquired Pneumonia (CAP)",
            ["Acute bronchitis / viral respiratory infection", "Pulmonary tuberculosis", "Pulmonary embolism", "Heart failure exacerbation"],
            ["Chest radiograph (CXR)", "Pulse oximetry & respiratory severity score (CURB-65)", "CBC, BMP, CRP/procalcitonin", "Sputum Gram stain/culture & respiratory viral panel as indicated"],
        ),
        (
            ("typhoid", "enteric", "rose spots", "constipation", "diarrhea", "stepwise", "bradycardia", "abdominal"),
            "Typhoid / Enteric Fever",
            ["Viral gastroenteritis", "Malaria", "Dengue fever", "Intra-abdominal infection / appendicitis"],
            ["Blood cultures (highest yield in week 1)", "CBC, liver transaminases, electrolytes", "Stool / urine cultures as clinically appropriate", "Abdominal assessment for perforation/peritonitis warning signs"],
        ),
        (
            ("leptospirosis", "flood", "calf", "conjunctival", "jaundice", "renal", "weil"),
            "Leptospirosis",
            ["Dengue hemorrhagic fever", "Malaria", "Acute viral hepatitis", "Hantavirus / rickettsial infection"],
            ["Leptospira PCR (early) / IgM serology", "Renal function (creatinine, BUN) & electrolytes", "Liver function tests & bilirubin", "CBC, urinalysis, and coagulation studies"],
        ),
        (
            ("tuberculosis", "tb", "night sweats", "hemoptysis", "weight loss", "chronic cough", "cavitary"),
            "Pulmonary Tuberculosis",
            ["Community-acquired or atypical pneumonia", "Lung malignancy", "Fungal pulmonary infection", "Bronchiectasis"],
            ["Chest radiograph (CXR)", "Sputum AFB smear, culture, and NAAT (GeneXpert)", "Infection control / airborne precautions evaluation", "Baseline CBC, LFTs, and HIV screening"],
        ),
        (
            ("pyelonephritis", "flank", "dysuria", "urinary", "uti", "costovertebral", "sepsis", "hypotension"),
            "Acute Pyelonephritis (assess for urosepsis)",
            ["Obstructive nephrolithiasis with infection", "Lower urinary tract infection", "Pelvic inflammatory disease", "Intra-abdominal sepsis"],
            ["Urinalysis with microscopy & urine culture", "Blood cultures if febrile or hemodynamically unstable", "CBC, BMP/creatinine, serum lactate", "Renal ultrasound if obstruction or poor response is suspected"],
        ),
    ]

    async def list_models(self) -> list[str]:
        return ["mock-clinical-slm"]

    async def health_check(self) -> tuple[bool, Optional[str], list[str]]:
        return True, None, await self.list_models()

    async def generate(
        self,
        messages: list[dict[str, str]],
        model: str,
        temperature: float = 0.2,
    ) -> str:
        system_text = "\n".join(
            m.get("content", "") for m in messages if m.get("role") == "system"
        )
        user_messages = [m.get("content", "") for m in messages if m.get("role") == "user"]
        latest_user = user_messages[-1] if user_messages else ""
        combined_text = f"{system_text}\n{latest_user}"

        primary, differentials, workup = self._match_clinical_profile(combined_text)
        referenced_cases = _extract_case_refs(combined_text)
        case_line = (
            f"Retrieved reference cases considered: {', '.join(referenced_cases)} (placeholder KB)."
            if referenced_cases
            else "No external or RAG case context attached for this step."
        )

        role_tag = system_text.upper()

        if "[ROLE: INTAKE_AGENT]" in role_tag:
            snippet = _condense_patient_prompt(latest_user)
            return (
                "### Structured Clinical Intake\n"
                f"- **Chief Presentation Summary:** {snippet}\n"
                "- **Objective / Data Gaps to Clarify:** Vital signs (temperature, BP, HR, RR, SpO2), "
                "symptom onset & duration, travel/exposure history, comorbidities, and current medications.\n"
                "- **Red Flags to Screen Immediately:** Hemodynamic instability, altered mental status, "
                "respiratory distress/hypoxia, mucosal bleeding, persistent vomiting, or meningeal signs.\n"
                f"- **Initial Triage Signal:** Pattern overlaps most closely with **{primary}**."
            )

        if "[ROLE: DIAGNOSTICIAN_AGENT]" in role_tag:
            diff_bullets = "\n".join(f"  - {item}" for item in differentials)
            workup_bullets = "\n".join(f"  - {item}" for item in workup)
            return (
                "### Differential Diagnosis & Clinical Reasoning\n"
                f"- **Primary Working Diagnosis:** **{primary}**\n"
                f"- **Differential Diagnoses:**\n{diff_bullets}\n"
                f"- **Evidence Grounding:** {case_line}\n"
                f"- **Targeted Diagnostic Workup:**\n{workup_bullets}"
            )

        if "[ROLE: VERIFIER_AGENT]" in role_tag:
            diff_bullets = "\n".join(f"- {item}" for item in differentials)
            workup_bullets = "\n".join(f"- {item}" for item in workup)
            return (
                "### Clinical Decision-Support Summary (Verified)\n\n"
                f"**Primary Working Impression:** {primary}\n\n"
                f"**Key Differential Diagnoses:**\n{diff_bullets}\n\n"
                f"**Recommended Diagnostic Workup:**\n{workup_bullets}\n\n"
                "**Verification & Safety Checks:**\n"
                f"- **Evidence Check:** {case_line}\n"
                "- **Uncertainty & Missing Information:** Confirm full vital signs, onset timeline, "
                "exposure/travel history, and baseline labs before narrowing the differential.\n"
                "- **Red-Flag Escalation:** Urgent in-person evaluation is required for hypotension, "
                "hypoxia, confusion, stiff neck, severe abdominal pain, or active bleeding.\n\n"
                "> *MockProvider local simulation — for clinical decision support & research demonstration only; "
                "not a substitute for licensed medical judgment.*"
            )

        # Direct or RAG-only single-agent response
        diff_bullets = "\n".join(f"- {item}" for item in differentials)
        workup_bullets = "\n".join(f"- {item}" for item in workup)
        rag_section = (
            f"\n**Retrieved Case Context:** {case_line}\n" if referenced_cases else ""
        )
        return (
            "### Clinical Decision-Support Assessment\n\n"
            f"**Primary Working Impression:** {primary}\n"
            f"{rag_section}\n"
            f"**Differential Diagnoses to Consider:**\n{diff_bullets}\n\n"
            f"**Suggested Initial Workup:**\n{workup_bullets}\n\n"
            "**Red Flags to Monitor:** Hypotension, hypoxia, altered mental status, meningeal signs, "
            "or rapid clinical deterioration warrant urgent escalation.\n\n"
            "> *Generated locally by MockProvider (`"
            f"{model}"
            "`) for MVP testing — clinical decision support only, not a definitive medical diagnosis.*"
        )

    def _match_clinical_profile(self, text: str) -> tuple[str, list[str], list[str]]:
        lowered = text.lower()
        best_score = 0
        best_match: Optional[tuple[str, list[str], list[str]]] = None

        for keywords, primary, diffs, workup in self._CLINICAL_PATTERNS:
            score = sum(1 for kw in keywords if kw in lowered)
            if score > best_score:
                best_score = score
                best_match = (primary, diffs, workup)

        if best_match is not None:
            return best_match

        return (
            "Undifferentiated Acute Febrile / Infectious Illness",
            [
                "Viral upper/systemic febrile syndrome",
                "Bacterial respiratory or urinary tract infection",
                "Vector-borne infection (e.g., Dengue or Malaria depending on exposure)",
            ],
            [
                "Full vital signs & focused physical examination",
                "CBC with differential, comprehensive metabolic panel, urinalysis",
                "Targeted rapid testing or cultures guided by localizing symptoms and exposure history",
            ],
        )


def _extract_case_refs(text: str) -> list[str]:
    matches = re.findall(r"CASE-MOCK-\d+", text)
    seen: list[str] = []
    for item in matches:
        if item not in seen:
            seen.append(item)
    return seen


def _condense_patient_prompt(prompt: str) -> str:
    cleaned = " ".join(prompt.split())
    if not cleaned:
        return "No patient vignette supplied."
    if len(cleaned) <= 220:
        return cleaned
    return cleaned[:217].rstrip() + "..."
