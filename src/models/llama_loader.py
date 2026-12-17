"""Llama-3.1-8B-Instruct engine for clinical entity extraction and diagnostic reasoning."""

import gc
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import torch

try:
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
except ImportError:
    AutoModelForCausalLM = None
    AutoTokenizer = None
    BitsAndBytesConfig = None

from configs.prompts import (
    KG_ENTITY_EXTRACTION_SYSTEM_PROMPT,
    KG_ENTITY_EXTRACTION_USER_PROMPT,
    QUERY_ENTITY_EXTRACTION_USER_PROMPT,
    TARGET_DISEASES_21,
)

# Default HF cache & TMPDIR to /data/koikk when unset
_DEFAULT_CACHE = Path("/data/koikk/huggingface")
_DEFAULT_TMP = Path("/data/koikk/tmp")
os.environ.setdefault("HF_HOME", str(_DEFAULT_CACHE))
os.environ.setdefault("HF_HUB_CACHE", str(_DEFAULT_CACHE / "hub"))
os.environ.setdefault("HF_DATASETS_CACHE", str(_DEFAULT_CACHE / "datasets"))
os.environ.setdefault("HF_ASSETS_CACHE", str(_DEFAULT_CACHE / "assets"))
os.environ.setdefault("HF_XET_CACHE", str(_DEFAULT_CACHE / "xet"))
os.environ.setdefault("TMPDIR", str(_DEFAULT_TMP))

_MOCK_KEYWORDS = [
    ("fever", "symptoms"),
    ("cough", "symptoms"),
    ("dyspnea", "symptoms"),
    ("shortness of breath", "symptoms"),
    ("headache", "symptoms"),
    ("rash", "symptoms"),
    ("pruritus", "symptoms"),
    ("nausea", "symptoms"),
    ("vomiting", "symptoms"),
    ("diarrhea", "symptoms"),
    ("abdominal pain", "symptoms"),
    ("weight loss", "symptoms"),
    ("night sweats", "symptoms"),
    ("hemoptysis", "symptoms"),
    ("lymphadenopathy", "symptoms"),
    ("hepatosplenomegaly", "symptoms"),
    ("jaundice", "symptoms"),
    ("seizure", "symptoms"),
    ("neck stiffness", "symptoms"),
    ("chest x-ray", "lab_findings"),
    ("chest ct", "lab_findings"),
    ("ct", "lab_findings"),
    ("mri", "lab_findings"),
    ("pcr", "lab_findings"),
    ("afb smear", "lab_findings"),
    ("aspergillus", "lab_findings"),
    ("galactomannan", "lab_findings"),
    ("beta-d-glucan", "lab_findings"),
    ("cryptococcal antigen", "lab_findings"),
    ("blood culture", "lab_findings"),
    ("biopsy", "lab_findings"),
    ("thrombocytopenia", "lab_findings"),
    ("leukocytosis", "lab_findings"),
    ("hypereosinophilia", "lab_findings"),
    ("anemia", "lab_findings"),
    ("cavitation", "lab_findings"),
    ("ground-glass", "lab_findings"),
    ("mrsa", "differential_mimics"),
    ("darier", "differential_mimics"),
    ("hhv-6", "differential_mimics"),
    ("ruled out", "differential_mimics"),
    ("excluded", "differential_mimics"),
    ("immunocompromised", "risk_factors"),
    ("transplant", "risk_factors"),
    ("hiv", "risk_factors"),
    ("chemotherapy", "risk_factors"),
    ("prednisone", "risk_factors"),
]


def resolve_hf_token() -> Optional[str]:
    """Safely resolves HF_TOKEN from environment or .env files without sourcing CUDA vars."""
    token = os.getenv("HF_TOKEN")
    if token:
        return token
    for env_path in (
        "/home/koikk/HealthCareAgent/.env",
        "/home/koikk/Project/HealthCareAgent/.env",
    ):
        if not os.path.isfile(env_path):
            continue
        with open(env_path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[len("export "):].strip()
                k, v = line.split("=", 1)
                if k.strip() == "HF_TOKEN":
                    val = v.strip().strip('"').strip("'")
                    if val:
                        os.environ["HF_TOKEN"] = val
                        return val
    return None


def _clean_phrase_list(items: Any, limit: int = 10) -> List[str]:
    """Normalizes, deduplicates, and truncates extracted phrase lists."""
    if not isinstance(items, list):
        return []
    seen = set()
    cleaned: List[str] = []
    for item in items:
        phrase = re.sub(r"\s+", " ", str(item).lower().strip(" .,;:\"'"))
        if not phrase or len(phrase) < 2 or phrase in {"none", "n/a", "na", "unknown"}:
            continue
        if phrase not in seen:
            seen.add(phrase)
            cleaned.append(phrase)
        if len(cleaned) >= limit:
            break
    return cleaned


class LlamaEngine:
    """Wrapper for meta-llama/Llama-3.1-8B-Instruct supporting extraction and diagnosis."""

    def __init__(
        self,
        model_id: str = "meta-llama/Llama-3.1-8B-Instruct",
        use_4bit: bool = False,
        mock_mode: bool = False,
    ):
        self.model_id = model_id
        self.use_4bit = use_4bit and torch.cuda.is_available()
        self.mock_mode = mock_mode
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model = None
        self.tokenizer = None

    def load_model(self) -> None:
        """Loads tokenizer and model onto GPU/CPU."""
        if self.mock_mode:
            print("[LlamaEngine] Running in MOCK MODE (no LLM weights loaded).")
            return
        if self.model is not None and self.tokenizer is not None:
            return
        if AutoModelForCausalLM is None or AutoTokenizer is None:
            raise ImportError("transformers is required for real model execution.")

        hf_token = resolve_hf_token()
        mode_str = "4-bit NF4" if self.use_4bit else ("bfloat16" if self.device == "cuda" else "float32")
        print(f"[LlamaEngine] Loading {self.model_id} ({mode_str}) on {self.device}...", flush=True)

        self.tokenizer = AutoTokenizer.from_pretrained(self.model_id, token=hf_token)
        if self.tokenizer.pad_token_id is None:
            self.tokenizer.pad_token_id = self.tokenizer.eos_token_id

        load_kwargs: Dict[str, Any] = {
            "token": hf_token,
            "device_map": {"": 0} if self.device == "cuda" else "cpu",
            "low_cpu_mem_usage": True,
        }
        if self.use_4bit and BitsAndBytesConfig is not None:
            load_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.bfloat16,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
            )
        else:
            load_kwargs["dtype"] = torch.bfloat16 if self.device == "cuda" else torch.float32

        self.model = AutoModelForCausalLM.from_pretrained(self.model_id, **load_kwargs)
        self.model.eval()
        print(f"[LlamaEngine] {self.model_id} loaded successfully.", flush=True)

    def unload_model(self) -> None:
        """Unloads model weights and clears VRAM."""
        if self.model is not None:
            del self.model
            self.model = None
        if self.tokenizer is not None:
            del self.tokenizer
            self.tokenizer = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def _mock_diagnosis_response(self, prompt: str) -> str:
        """Deterministic offline diagnosis response grounded in retrieved KG candidates."""
        candidates: List[str] = []
        for line in prompt.splitlines():
            if line.startswith("| **"):
                m = re.match(r"\|\s*\*\*([^*]+)\*\*", line)
                if m:
                    cand = m.group(1).strip()
                    if cand in TARGET_DISEASES_21 and cand not in candidates:
                        candidates.append(cand)
        if not candidates:
            candidates = ["Tuberculosis", "Aspergillosis", "Cryptococcosis"]

        low = prompt.lower()
        # Heuristic mock rule-out detection for offline negative-case testing
        non_target_cues = ["darier's disease", "gleich's syndrome", "mrsa", "hhv-6", "excluded", "negative galactomannan"]
        if any(cue in low for cue in non_target_cues) and "NEGATIVE (Ruled Out)" in prompt:
            diag = "OUT_OF_SCOPE"
        else:
            diag = candidates[0]

        ranked = candidates[:5]
        return (
            f"DIAGNOSIS: {diag}\n"
            f"DIFFERENTIALS: {', '.join(ranked)}\n"
            f"REASONING: Offline mock diagnosis grounded in top Knowledge Graph candidates ({', '.join(ranked[:3])})."
        )

    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        max_new_tokens: int = 512,
        temperature: float = 0.0,
    ) -> str:
        """Executes chat-templated generation."""
        if self.mock_mode:
            return self._mock_diagnosis_response(prompt)

        if self.model is None or self.tokenizer is None:
            raise RuntimeError("LlamaEngine model is not loaded. Call load_model() first.")

        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        formatted = self.tokenizer.apply_chat_template(
            messages,
            tokenize=False,
            add_generation_prompt=True,
        )
        model_device = self.model.device if hasattr(self.model, "device") else self.device
        inputs = self.tokenizer(formatted, return_tensors="pt").to(model_device)

        gen_kwargs: Dict[str, Any] = {
            "max_new_tokens": max_new_tokens,
            "do_sample": temperature > 0.0,
            "pad_token_id": self.tokenizer.eos_token_id,
        }
        if temperature > 0.0:
            gen_kwargs["temperature"] = temperature

        with torch.no_grad():
            outputs = self.model.generate(**inputs, **gen_kwargs)

        gen_tokens = outputs[0][inputs["input_ids"].shape[-1]:]
        return self.tokenizer.decode(gen_tokens, skip_special_tokens=True).strip()

    @staticmethod
    def _parse_entity_json(raw_text: str) -> Dict[str, List[str]]:
        """Parses extracted entity JSON with resilient fallback."""
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw_text, re.DOTALL)
        if match:
            candidate = match.group(1)
        else:
            brace = re.search(r"(\{.*\})", raw_text, re.DOTALL)
            candidate = brace.group(1) if brace else raw_text

        parsed: Dict[str, Any] = {}
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                parsed = obj
        except Exception:
            for field in ("symptoms", "lab_findings", "risk_factors", "differential_mimics"):
                m = re.search(rf'"{field}"\s*:\s*\[(.*?)\]', raw_text, re.DOTALL)
                if m:
                    parsed[field] = re.findall(r'"([^"]+)"', m.group(1))

        return {
            "symptoms": _clean_phrase_list(parsed.get("symptoms", []), limit=10),
            "lab_findings": _clean_phrase_list(parsed.get("lab_findings", []), limit=10),
            "risk_factors": _clean_phrase_list(parsed.get("risk_factors", []), limit=10),
            "differential_mimics": _clean_phrase_list(parsed.get("differential_mimics", []), limit=10),
        }

    def extract_entities(
        self,
        clinical_text: str,
        include_mimics: bool = False,
        max_new_tokens: int = 512,
    ) -> Dict[str, List[str]]:
        """Extracts structured clinical entities from KB text or patient SOAP presentation."""
        text_trimmed = (clinical_text or "")[:6000]
        if self.mock_mode:
            low = text_trimmed.lower()
            out: Dict[str, List[str]] = {
                "symptoms": [],
                "lab_findings": [],
                "risk_factors": [],
                "differential_mimics": [],
            }
            for kw, bucket in _MOCK_KEYWORDS:
                if re.search(r"\b" + re.escape(kw) + r"\b", low):
                    if bucket == "differential_mimics" and not include_mimics:
                        continue
                    if kw not in out[bucket]:
                        out[bucket].append(kw)
            return out

        template = KG_ENTITY_EXTRACTION_USER_PROMPT if include_mimics else QUERY_ENTITY_EXTRACTION_USER_PROMPT
        prompt = template.format(clinical_text=text_trimmed)
        raw_out = self.generate(
            prompt=prompt,
            system_prompt=KG_ENTITY_EXTRACTION_SYSTEM_PROMPT,
            max_new_tokens=max_new_tokens,
            temperature=0.0,
        )
        entities = self._parse_entity_json(raw_out)
        if not include_mimics:
            entities["differential_mimics"] = []
        return entities
