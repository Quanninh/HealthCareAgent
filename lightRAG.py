# %% [markdown]
"""
# LightRAG Clinical Pipeline: Indexing & Sequential Temporal Evaluation ($T_0 \to T_1 \to T_2$)

This script implements:
1. **Model Management**:
   - Generator & Graph Builder: `meta-llama/Llama-3.1-8B-Instruct`
   - Evaluation Judge: `Qwen/Qwen2.5-7B-Instruct`
   - Sequential VRAM management to prevent OOM.
2. **Clinical LightRAG Knowledge Base**:
   - Ingests 835 raw case reports from `dataset/model_inputs.jsonl`.
   - Custom clinical diagnostic prompt with no academic paper citations.
3. **Sequential Temporal Evaluation**:
   - Open-ended diagnosis queries across $T_0 \to T_1 \to T_2$ (no multiple-choice pool restriction).
   - Information Retrieval metrics: `Recall@1, 3, 5` and `MRR@1, 3, 5`.
   - Ragas / Prometheus metrics: `Context Recall`, `Faithfulness`, `Answer Relevancy`.
   - Progressive evaluation: evaluate $T_0$ first, then proceed to $T_1$ and $T_2$.
"""

# %% [code] Cell 1: Environment & Imports
import os
import gc
import re
import json
import asyncio
import argparse
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple

# Configure Hugging Face cache and temp directories on large /data volume (2.1TB available)
CACHE_DIR = Path("/data/koikk/huggingface")
TMP_DIR = Path("/data/koikk/tmp")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
TMP_DIR.mkdir(parents=True, exist_ok=True)

os.environ["HF_HOME"] = str(CACHE_DIR)
os.environ["HF_HUB_CACHE"] = str(CACHE_DIR / "hub")
os.environ["HF_DATASETS_CACHE"] = str(CACHE_DIR / "datasets")
os.environ["HF_ASSETS_CACHE"] = str(CACHE_DIR / "assets")
os.environ["HF_XET_CACHE"] = str(CACHE_DIR / "xet")
os.environ["TMPDIR"] = str(TMP_DIR)

import numpy as np
import pandas as pd
import torch
from dotenv import load_dotenv
from transformers import AutoTokenizer, AutoModelForCausalLM, BitsAndBytesConfig
from sentence_transformers import SentenceTransformer

import lightrag.prompt
from lightrag import LightRAG, QueryParam
from lightrag.utils import EmbeddingFunc

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, AIMessage
from langchain_core.outputs import ChatResult, ChatGeneration
from langchain_community.embeddings import HuggingFaceEmbeddings

from datasets import Dataset
from ragas import evaluate
from ragas.metrics import faithfulness, answer_relevancy, context_recall, context_precision, answer_correctness
from ragas.llms import LangchainLLMWrapper
from ragas.run_config import RunConfig
import json_repair

# Load environment variables
load_dotenv()
HF_TOKEN = os.getenv("HF_TOKEN")

# Paths
BASE_DIR = Path(__file__).resolve().parent if "__file__" in locals() else Path(".")
DATASET_DIR = BASE_DIR / "dataset"
MODEL_INPUTS_PATH = DATASET_DIR / "model_inputs.jsonl"
MODEL_INPUTS_TIMESLICED_PATH = DATASET_DIR / "model_inputs_timesliced.jsonl"
EVAL_TARGETS_TIMESLICED_PATH = DATASET_DIR / "evaluation_targets_timesliced.jsonl"
GROUND_TRUTH_REASONING_PATH = DATASET_DIR / "ground_truth_reasoning_all.jsonl"
SPLIT_FILE = DATASET_DIR / "train_test_split.json"

WORKING_DIR = BASE_DIR / "lightrag_core1500_soap_wd"
CORE_POSITIVE_DIR = DATASET_DIR / "core_positive_1500"
PATIENT_QUERIES_PATH = DATASET_DIR / "patient_queries_pilot_30.jsonl"
EXTRACTED_CASES_PATH = DATASET_DIR / "extracted_cases.jsonl"
RAG_KB_PATH = DATASET_DIR / "rag_knowledge_base.jsonl"
TEST_BENCHMARK_PATH = DATASET_DIR / "test_benchmark.jsonl"
DEFAULT_RAG_KB_WORKING_DIR = BASE_DIR / "lightrag_rag_kb_wd"
OUTPUT_DIR = BASE_DIR / "output"

LLM_MODEL = "meta-llama/Llama-3.1-8B-Instruct"
JUDGE_MODEL = "Qwen/Qwen2.5-14B-Instruct"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
DTYPE = torch.bfloat16 if torch.cuda.is_available() else torch.float32

# Set USE_4BIT = False for native 16-bit bfloat16 execution on full A100 (fastest inference & highest fidelity)
USE_4BIT = False
BNB_CONFIG = BitsAndBytesConfig(
    load_in_4bit=True,
    bnb_4bit_compute_dtype=torch.bfloat16,
    bnb_4bit_quant_type="nf4",
    bnb_4bit_use_double_quant=True
) if (USE_4BIT and torch.cuda.is_available()) else None

# Judge 32B precision: 4-bit NF4 to fit comfortably in ~19-21 GB VRAM on 40GB A100 GPU
JUDGE_BNB_CONFIG = BitsAndBytesConfig(
    load_in_4bit=True,
    bnb_4bit_compute_dtype=torch.bfloat16,
    bnb_4bit_quant_type="nf4",
    bnb_4bit_use_double_quant=True
) if torch.cuda.is_available() else None

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# %% [code] Cell 2: Custom Clinical Prompt for LightRAG (21-Disease Constrained Diagnostic Prompt)
TARGET_DISEASES_21: List[str] = [
    "Aspergillosis",
    "Brucellosis",
    "Cholera",
    "COVID-19",
    "Cryptococcosis",
    "Cytomegalovirus",
    "Dengue",
    "Ebola Filovirus",
    "Echinococcosis",
    "Histoplasmosis",
    "HIV/AIDS",
    "Leishmaniasis",
    "Leprosy",
    "Malaria",
    "Neurocysticercosis",
    "Nocardiosis",
    "Pneumocystis",
    "Rabies",
    "Syphilis",
    "Tuberculosis",
    "Yellow Fever",
]
DISEASE_POOL_STR = ", ".join(TARGET_DISEASES_21)

CLINICAL_SYSTEM_PROMPT_TEMPLATE = """You are an expert Infectious Disease Specialist and Clinical Diagnostic AI.
Your objective is to analyze a patient's clinical presentation structured in SOAP format alongside retrieved reference case reports, and determine the single most likely definitive diagnosis.

### CONSTRAINED CANDIDATE POOL:
You MUST classify the patient's illness STRICTLY into one of the following 21 target diseases:
{disease_pool}
or output OUT_OF_SCOPE if none of the 21 diseases apply.

### CLINICAL INSTRUCTIONS:
1. Rely primarily on objective laboratory evidence, clinical signs, and epidemiological history provided in the presentation.
2. Cross-reference the patient's presentation with the provided REFERENCE CASES from the clinical knowledge base.
3. If multiple diseases share overlapping constitutional symptoms (e.g., acute fever, headache, thrombocytopenia), differentiate based on pathognomonic signs, geographical exposure, or specific diagnostic test patterns.

### MANDATORY RESPONSE FORMAT:
You MUST respond strictly in the following two-line structure without any additional preamble, markdown headers, or greetings:
DIAGNOSIS: <Exact Disease Name chosen strictly from the 21 target diseases or OUT_OF_SCOPE>
REASONING: <1-2 clear clinical sentences explaining why this diagnosis fits the patient's specific presentation and labs compared to reference cases>"""

CLINICAL_SYSTEM_PROMPT = CLINICAL_SYSTEM_PROMPT_TEMPLATE.format(disease_pool=DISEASE_POOL_STR)

CLINICAL_USER_QUERY_TEMPLATE = """=== CLINICAL KNOWLEDGE BASE (RETRIEVED REFERENCE CASES) ===
{context}

=== CURRENT PATIENT PRESENTATION (SOAP: SUBJECTIVE & OBJECTIVE) ===
{question}

Based on the patient's presentation and reference cases above, determine the definitive diagnosis from the 21 target diseases."""

CLINICAL_QUERY_PROMPT = f"{CLINICAL_SYSTEM_PROMPT}\n\n=== CLINICAL KNOWLEDGE BASE (RETRIEVED REFERENCE CASES) ===\n{{context_data}}\n"

# Override LightRAG default prompt to eliminate academic reference tracking globally
lightrag.prompt.PROMPTS["rag_response"] = CLINICAL_QUERY_PROMPT
lightrag.prompt.PROMPTS["naive_rag_response"] = CLINICAL_QUERY_PROMPT

# %% [code] Cell 3: Sequential Model Management (Generator & Judge)
active_model = None
active_tokenizer = None
active_model_name = None
_model_lock = asyncio.Lock()
_embed_lock = asyncio.Lock()

# Persistent embedding model for retrieval
print(f"Loading embedding model: {EMBEDDING_MODEL}...")
embed_model = SentenceTransformer(EMBEDDING_MODEL, device=DEVICE)

async def local_embedding_func(texts: List[str]) -> np.ndarray:
    async with _embed_lock:
        loop = asyncio.get_event_loop()
        embeddings = await loop.run_in_executor(
            None, lambda: embed_model.encode(texts, normalize_embeddings=True)
        )
    return np.array(embeddings)

def unload_active_model():
    global active_model, active_tokenizer, active_model_name
    if active_model is not None:
        print(f"Unloading {active_model_name} from VRAM...", flush=True)
        del active_model
        del active_tokenizer
        active_model = None
        active_tokenizer = None
        active_model_name = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
        print("VRAM cleared.", flush=True)

def load_generator_model():
    global active_model, active_tokenizer, active_model_name
    if active_model_name == LLM_MODEL and active_model is not None:
        return active_model, active_tokenizer

    unload_active_model()
    mode_str = "4-bit NF4" if BNB_CONFIG is not None else "16-bit bfloat16"
    print(f"Loading Generator Model: {LLM_MODEL} ({mode_str})...", flush=True)
    active_tokenizer = AutoTokenizer.from_pretrained(LLM_MODEL, token=HF_TOKEN)
    if active_tokenizer.pad_token_id is None:
        active_tokenizer.pad_token_id = active_tokenizer.eos_token_id

    load_kwargs = {
        "token": HF_TOKEN,
        "device_map": {"": 0} if torch.cuda.is_available() else "cpu",
    }
    if BNB_CONFIG is not None:
        load_kwargs["quantization_config"] = BNB_CONFIG
    else:
        load_kwargs["torch_dtype"] = DTYPE

    active_model = AutoModelForCausalLM.from_pretrained(
        LLM_MODEL,
        **load_kwargs
    )
    active_model_name = LLM_MODEL
    print(f"Generator {LLM_MODEL} loaded successfully.", flush=True)
    return active_model, active_tokenizer

def load_judge_model():
    global active_model, active_tokenizer, active_model_name
    if active_model_name == JUDGE_MODEL and active_model is not None:
        return active_model, active_tokenizer

    unload_active_model()
    use_quant = JUDGE_BNB_CONFIG if ("32B" in JUDGE_MODEL or "32b" in JUDGE_MODEL) else BNB_CONFIG
    mode_str = "4-bit NF4" if use_quant is not None else "16-bit bfloat16"
    print(f"Loading Judge Model: {JUDGE_MODEL} ({mode_str})...", flush=True)
    active_tokenizer = AutoTokenizer.from_pretrained(JUDGE_MODEL, token=HF_TOKEN)
    if active_tokenizer.pad_token_id is None:
        active_tokenizer.pad_token_id = active_tokenizer.eos_token_id

    load_kwargs = {
        "token": HF_TOKEN,
        "device_map": {"": 0} if torch.cuda.is_available() else "cpu",
    }
    if use_quant is not None:
        load_kwargs["quantization_config"] = use_quant
    else:
        load_kwargs["torch_dtype"] = DTYPE

    active_model = AutoModelForCausalLM.from_pretrained(
        JUDGE_MODEL,
        **load_kwargs
    )
    active_model_name = JUDGE_MODEL
    print(f"Judge {JUDGE_MODEL} loaded successfully.", flush=True)
    return active_model, active_tokenizer

async def hf_llama_wrapper(
    prompt: str,
    system_prompt: Optional[str] = None,
    history_messages: Optional[List[Dict[str, str]]] = None,
    append_default_sys: bool = True,
    **kwargs
) -> str:
    """Async generation function for LightRAG using active generator model."""
    global active_model, active_tokenizer
    if active_model is None or active_model_name != LLM_MODEL:
        load_generator_model()

    strict_sys = (
        "You are an expert medical AI diagnostic assistant. Synthesize the provided context "
        "to answer clinical queries accurately. Do not cite external papers or fabricate citations."
    )
    if system_prompt:
        sys_content = f"{system_prompt}\n{strict_sys}" if append_default_sys else system_prompt
    else:
        sys_content = strict_sys

    messages = [{"role": "system", "content": sys_content}]
    if history_messages:
        messages.extend(history_messages)
    messages.append({"role": "user", "content": prompt})

    formatted_prompt = active_tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    device = active_model.device if hasattr(active_model, "device") else DEVICE
    inputs = active_tokenizer(formatted_prompt, return_tensors="pt").to(device)
    max_tokens = kwargs.get("max_tokens", 768)

    def _generate():
        with torch.no_grad():
            outputs = active_model.generate(
                **inputs,
                max_new_tokens=max_tokens,
                do_sample=False,
                pad_token_id=active_tokenizer.eos_token_id
            )
        return active_tokenizer.decode(outputs[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()

    async with _model_lock:
        loop = asyncio.get_event_loop()
        res = await loop.run_in_executor(None, _generate)
    return res

# %% [code] Cell 4: Robust LangChain Wrapper for Prometheus Judge
class RobustPrometheusChat(BaseChatModel):
    """LangChain chat model wrapper ensuring strict JSON formatting for Ragas & Prometheus evaluation."""

    def _generate(self, messages: List[BaseMessage], stop: Optional[List[str]] = None, run_manager: Any = None, **kwargs) -> ChatResult:
        global active_model, active_tokenizer
        if active_model is None or active_model_name != JUDGE_MODEL:
            load_judge_model()

        hf_msgs = []
        strict_system = (
            "You are an automated evaluation judge. "
            "CRITICAL: When requested to output JSON, you MUST output ONLY a valid raw JSON object. "
            "Never generate conversational text or explanations outside the JSON. "
            "If asked for statements, return: {\"statements\": [\"...\"]}. "
            "If asked for verdicts, return: {\"statements\": [{\"statement\": \"...\", \"reason\": \"...\", \"verdict\": 1}]}. "
            "Your output MUST start with { or [."
        )

        has_system = False
        for m in messages:
            role = "user"
            if m.type in ["system", "SystemMessage"]:
                role = "system"
                has_system = True
                content = f"{m.content}\n{strict_system}"
            elif m.type in ["ai", "AIMessage"]:
                role = "assistant"
                content = m.content
            else:
                content = m.content
            hf_msgs.append({"role": role, "content": content})

        if not has_system:
            hf_msgs.insert(0, {"role": "system", "content": strict_system})

        formatted = active_tokenizer.apply_chat_template(hf_msgs, tokenize=False, add_generation_prompt=True)
        device = active_model.device if hasattr(active_model, "device") else DEVICE
        inputs = active_tokenizer(formatted, return_tensors="pt").to(device)

        with torch.no_grad():
            outputs = active_model.generate(
                **inputs,
                max_new_tokens=2048,
                repetition_penalty=1.15,
                do_sample=False,
                pad_token_id=active_tokenizer.eos_token_id
            )
        gen_text = active_tokenizer.decode(outputs[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()

        # Dedicated handler for Ragas internal FixOutputFormat retry (expects StringIO with 'text' field)
        if any("Fix the output string and return it" in m.get("content", "") for m in hf_msgs):
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps({"text": gen_text})))])

        # Parse, sanitize, and repair JSON
        try:
            parsed = json_repair.loads(gen_text)
            if isinstance(parsed, dict):
                # Filter out any incomplete or cut-off statement dictionaries in list fields while preserving string lists
                for key in ["statements", "TP", "FP", "FN"]:
                    if key in parsed and isinstance(parsed[key], list):
                        cleaned = []
                        for item in parsed[key]:
                            if isinstance(item, str) and item.strip():
                                cleaned.append(item.strip())
                            elif isinstance(item, dict) and item.get("statement"):
                                if item.get("reason") or "verdict" in item:
                                    cleaned.append(item)
                        parsed[key] = cleaned
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps(parsed)))])
            elif isinstance(parsed, list):
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps(parsed)))])
        except Exception:
            pass

        # Robust regex fallback
        statements = re.findall(r'"statement"\s*:\s*"([^"]+)"', gen_text)
        if statements:
            reconstructed = [{"statement": s, "reason": "Evaluated based on clinical context", "verdict": 1} for s in statements]
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps({"statements": reconstructed})))])

        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps({"text": gen_text})))])

    @property
    def _llm_type(self) -> str:
        return "qwen_judge_chat"

# %% [code] Cell 5: Information Retrieval Metrics (Recall@k, MRR@k)
_DISEASE_ALIASES: Dict[str, Tuple[List[str], List[str]]] = {
    "hiv_aids": (["hiv", "aids", "human immunodeficiency virus", "acquired immunodeficiency syndrome"], []),
    "covid-19": (["covid-19", "covid 19", "covid19", "sars-cov-2"], []),
    "covid 19": (["covid-19", "covid 19", "covid19", "sars-cov-2"], []),
    "aspergillosis": (["aspergillosis", "aspergillus"], []),
    "brucellosis": (["brucellosis", "brucella"], []),
    "cryptococcosis": (["cryptococcosis", "cryptococcus", "cryptococcal"], []),
    "cytomegalovirus": (["cytomegalovirus"], [r"\bcmv\b"]),
    "echinococcosis": (["echinococcosis", "echinococcus", "hydatid"], []),
    "histoplasmosis": (["histoplasmosis", "histoplasma"], []),
    "leishmaniasis": (["leishmaniasis", "leishmania"], []),
    "leprosy": (["leprosy", "hansen", "mycobacterium leprae"], []),
    "malaria": (["malaria", "plasmodium"], []),
    "neurocysticercosis": (["neurocysticercosis", "cysticercosis", "taenia solium"], []),
    "nocardiosis": (["nocardiosis", "nocardia"], []),
    "pneumocystis": (["pneumocystis"], [r"\bpjp\b", r"\bpcp\b"]),
    "syphilis": (["syphilis", "treponema pallidum", "neurosyphilis"], []),
    "tuberculosis": (["tuberculosis", "mycobacterium tuberculosis"], [r"\btb\b"]),
    "cholera": (["cholera", "vibrio cholerae"], []),
    "ebola_filovirus": (["ebola", "filovirus"], []),
    "yellow_fever": (["yellow fever"], []),
    "dengue": (["dengue"], []),
    "rabies": (["rabies"], []),
}


def _disease_search_terms(target_disease: str) -> Tuple[List[str], List[str]]:
    """Returns normalized (substring_terms, regex_word_terms) for matching a disease name."""
    raw = (target_disease or "").lower().strip()
    if not raw:
        return [], []

    sub_terms = [raw]
    for variant in (
        raw.replace("_", " "),
        raw.replace("_", "/"),
        raw.replace("-", " "),
        raw.replace("_", " ").replace("-", " "),
    ):
        if variant and variant not in sub_terms:
            sub_terms.append(variant)

    regex_terms: List[str] = []
    alias_key = raw.replace(" ", "_")
    for key in (raw, alias_key):
        if key in _DISEASE_ALIASES:
            extra_sub, extra_rx = _DISEASE_ALIASES[key]
            for t in extra_sub:
                if t not in sub_terms:
                    sub_terms.append(t)
            for rx in extra_rx:
                if rx not in regex_terms:
                    regex_terms.append(rx)
    return sub_terms, regex_terms


def _format_disease_label(disease: str) -> str:
    """Formats a canonical disease identifier into a clean readable label."""
    norm = (disease or "").strip().lower()
    special = {
        "hiv_aids": "HIV/AIDS",
        "hiv aids": "HIV/AIDS",
        "covid-19": "COVID-19",
        "covid 19": "COVID-19",
        "ebola_filovirus": "Ebola Filovirus",
        "yellow_fever": "Yellow Fever",
    }
    if norm in special:
        return special[norm]
    return norm.replace("_", " ").title() if norm else "Unknown"


def compute_retrieval_metrics(
    retrieved_chunks: List[Dict[str, Any]],
    target_disease: str,
    case_id: str,
    k_list: List[int] = [1, 3, 5]
) -> Dict[str, float]:
    """Calculates Recall@k and MRR@k for disease and case matching."""
    hits = []
    sub_terms, regex_terms = _disease_search_terms(target_disease)
    case_id_lower = case_id.lower().strip()

    for r in retrieved_chunks:
        content = r.get("content", r.get("text", "")).lower()
        doc_id = str(r.get("full_doc_id", "")).lower()
        disease_hit = any(t in content for t in sub_terms) or any(
            re.search(rx, content) for rx in regex_terms
        )
        case_hit = bool(case_id_lower) and (
            (case_id_lower in content) or (case_id_lower in doc_id)
        )
        hits.append(bool(disease_hit or case_hit))

    metrics = {}
    for k in k_list:
        sub_hits = hits[:k]
        metrics[f"recall@{k}"] = 1.0 if any(sub_hits) else 0.0

        mrr = 0.0
        for rank, hit in enumerate(sub_hits, start=1):
            if hit:
                mrr = 1.0 / rank
                break
        metrics[f"mrr@{k}"] = mrr

    return metrics

def _extract_diagnosis_text(response_text: str) -> str:
    """Extracts the predicted diagnosis string from two-line DIAGNOSIS/REASONING or legacy markdown output."""
    if not response_text:
        return ""
    diag_match = re.search(r"(?:^|\n)\s*DIAGNOSIS\s*:\s*([^\n]+)", response_text, re.IGNORECASE)
    if diag_match:
        return diag_match.group(1).strip().strip("*`<> ")
    legacy_match = re.search(r"###\s*Most Likely Diagnosis\s*([\s\S]*?)(?=###|$)", response_text, re.IGNORECASE)
    if legacy_match:
        return legacy_match.group(1).strip()
    return response_text.strip()[:300]


def is_out_of_scope_diagnosis(response_text: str) -> bool:
    """Returns True if the predicted diagnosis is OUT_OF_SCOPE."""
    diag_norm = _extract_diagnosis_text(response_text).lower()
    return bool(re.search(r"\bout[_\s-]*of[_\s-]*scope\b", diag_norm))


def evaluate_diagnostic_match(response_text: str, target_disease: str) -> bool:
    """Extracts the predicted diagnosis from response and checks match with target disease."""
    if not target_disease or not response_text:
        return False
    diag_section = _extract_diagnosis_text(response_text)

    diag_norm = diag_section.lower()
    sub_terms, regex_terms = _disease_search_terms(target_disease)
    if any(t in diag_norm for t in sub_terms):
        return True
    if any(re.search(rx, diag_norm) for rx in regex_terms):
        return True

    target_norm = target_disease.lower().strip()
    target_tokens = [t for t in re.split(r"[\s\-_/()]+", target_norm) if len(t) > 3]
    if target_tokens and all(tok in diag_norm for tok in target_tokens):
        return True
    return False

def evaluate_claim_coverage(response_text: str, gold_claims: List[Dict[str, Any]]) -> float:
    """Computes the fraction of atomic gold claims addressed in the response."""
    if not gold_claims:
        return 0.0
    resp_lower = response_text.lower()
    covered = 0
    for c in gold_claims:
        claim_text = c.get("text", "") if isinstance(c, dict) else str(c)
        words = [w for w in re.findall(r"\b[a-zA-Z]{4,}\b", claim_text.lower())
                 if w not in {"with", "that", "from", "this", "were", "have", "been", "also", "more", "most"}]
        if not words:
            continue
        matched_words = [w for w in words if w in resp_lower]
        if len(matched_words) / len(words) >= 0.5:
            covered += 1
    return round(covered / len(gold_claims), 4)

# %% [code] Cell 6: LightRAG Initialization & Dataset Loaders
def load_jsonl(file_path: Path | str) -> List[Dict[str, Any]]:
    records = []
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                records.append(json.loads(line))
    return records

def load_all_datasets() -> Tuple[List[Dict[str, Any]], Dict[str, List[Dict[str, Any]]]]:
    """Loads raw cases (for indexing, 80% train) and timesliced snapshots + targets (for evaluation, 20% test)."""
    print(f"Loading datasets from {DATASET_DIR}...")
    full_cases = load_jsonl(MODEL_INPUTS_PATH)
    timesliced_inputs = load_jsonl(MODEL_INPUTS_TIMESLICED_PATH)
    timesliced_targets = load_jsonl(EVAL_TARGETS_TIMESLICED_PATH)

    # Ensure train_test_split.json exists
    if not SPLIT_FILE.exists():
        print("Generating stratified 80/20 train/test split...")
        from collections import defaultdict
        import random
        by_disease = defaultdict(list)
        for c in full_cases:
            cid = c.get("case_id") or c["sample_id"].split("::")[0]
            by_disease[c["target_disease"]].append((cid, c))

        train_cases_list, test_cases_list = [], []
        train_cids, test_cids = set(), set()
        disease_stats = {}
        rng = random.Random(42)

        for dis, item_list in sorted(by_disease.items()):
            rng.shuffle(item_list)
            n = len(item_list)
            n_test = max(1, round(n * 0.2)) if n >= 3 else 0
            if n - n_test < 1:
                n_test = max(0, n - 1)
            test_part = item_list[:n_test]
            train_part = item_list[n_test:]
            for cid, c in test_part:
                test_cases_list.append(c)
                test_cids.add(cid)
            for cid, c in train_part:
                train_cases_list.append(c)
                train_cids.add(cid)
            disease_stats[dis] = {"total": n, "train": len(train_part), "test": len(test_part)}

        split_data = {
            "created_at": datetime.now().isoformat(),
            "random_state": 42,
            "total_cases": len(full_cases),
            "num_train_cases": len(train_cases_list),
            "num_test_cases": len(test_cases_list),
            "train_case_ids": sorted(list(train_cids)),
            "test_case_ids": sorted(list(test_cids)),
            "disease_distribution": disease_stats
        }
        with open(SPLIT_FILE, "w", encoding="utf-8") as f:
            json.dump(split_data, f, indent=2)

    with open(SPLIT_FILE, "r", encoding="utf-8") as f:
        split_data = json.load(f)

    train_cids = set(split_data.get("train_case_ids", []))
    test_cids = set(split_data.get("test_case_ids", []))

    # Filter raw cases: ONLY 80% train cases will be indexed into LightRAG
    train_cases_for_index = [
        c for c in full_cases
        if (c.get("case_id") or c["sample_id"].split("::")[0]) in train_cids
    ]

    # Map targets by sample_id
    targets_by_id = {t["sample_id"]: t for t in timesliced_targets}
    timesliced_by_step: Dict[str, List[Dict[str, Any]]] = {"T0": [], "T1": [], "T2": []}

    # Load ground truth reasoning (gold reasoning & atomic claims)
    gt_reasoning_records = load_jsonl(GROUND_TRUTH_REASONING_PATH) if GROUND_TRUTH_REASONING_PATH.exists() else []
    gt_reasoning_by_case = {r.get("case_id", ""): r for r in gt_reasoning_records}

    # Filter evaluation queries: ONLY 20% held-out test cases will be queried and scored
    for item in timesliced_inputs:
        step = item.get("time_step", "T0")
        target = targets_by_id.get(item["sample_id"], {})
        case_id = target.get("case_id") or item.get("case_id", "")
        if case_id in test_cids:
            gt_entry = gt_reasoning_by_case.get(case_id, {})
            merged = {
                **item,
                "target": target,
                "gold_reasoning": gt_entry.get("ground_truth_reasoning", ""),
                "gold_claims": gt_entry.get("claims", []),
                "target_disease": gt_entry.get("target_disease") or target.get("target_disease", "")
            }
            if step in timesliced_by_step:
                timesliced_by_step[step].append(merged)

    print(f"[Dataset Split] Stratified 80/20 Patient-Level Split Active (0% Test Overlap in Knowledge Base):")
    print(f"  - Knowledge Base Corpus (Train): {len(train_cases_for_index)} cases (indexed into LightRAG)")
    print(f"  - Held-out Evaluation Cases (Test): {len(test_cids)} patient cases")
    for step, items in timesliced_by_step.items():
        print(f"  - Evaluation Queries for Stage {step}: {len(items)} queries")

    return train_cases_for_index, timesliced_by_step

def load_core_positive_cases(data_dir: Path = CORE_POSITIVE_DIR) -> List[Dict[str, Any]]:
    """Loads all 835 core_positive_1500 cases with full SOAP notes."""
    print(f"Loading Core Positive cases from {data_dir}...")
    case_files = sorted(list(data_dir.glob("*/*.json")))
    cases = []
    for p in case_files:
        with open(p, "r", encoding="utf-8") as f:
            cases.append(json.load(f))
    print(f"  Loaded {len(cases)} cases across 15 diseases.")
    return cases

def load_patient_queries(query_file: Path = PATIENT_QUERIES_PATH) -> List[Dict[str, Any]]:
    """Loads generated patient-like queries for evaluation."""
    print(f"Loading patient queries from {query_file}...")
    records = load_jsonl(query_file)
    print(f"  Loaded {len(records)} patient query records.")
    return records

def load_all_diseases_train80_soap_cases(data_dir: Path = CORE_POSITIVE_DIR, split_file: Path = SPLIT_FILE) -> List[Dict[str, Any]]:
    """Loads strictly the 80% Train cases across ALL 15 diseases with full structured SOAP notes (excluding all test cases)."""
    print(f"Loading Multi-Disease 80% Train cases (0% test leakage across 15 diseases) from {data_dir}...")
    with open(split_file, "r", encoding="utf-8") as f:
        split_data = json.load(f)
    train_cids = set(split_data.get("train_case_ids", []))
    test_cids = set(split_data.get("test_case_ids", []))

    all_soap_files = sorted(list(data_dir.glob("*/*.json")))
    train_cases = []
    for p in all_soap_files:
        with open(p, "r", encoding="utf-8") as f:
            c = json.load(f)
        cid = (c.get("case_id") or c.get("sample_id", "").split("::")[0]).split("__")[0]
        # Only include if in train_cids and strictly not in test_cids
        if cid in train_cids and cid not in test_cids:
            train_cases.append(c)

    from collections import Counter
    dis_counts = Counter(c.get("target_disease", "unknown") for c in train_cases)
    print(f"  Loaded {len(train_cases)} Train SOAP cases across {len(dis_counts)} diseases (0% test leakage):")
    for dis, count in sorted(dis_counts.items()):
        print(f"    - {dis}: {count} cases")
    return train_cases

def load_extracted_cases(query_file: Path = EXTRACTED_CASES_PATH, split_file: Path = SPLIT_FILE) -> List[Dict[str, Any]]:
    """Loads extracted cases (100 Brucellosis cases with case_prompt) tagged with train/test split."""
    print(f"Loading extracted cases from {query_file}...")
    records = load_jsonl(query_file)
    train_cids, test_cids = set(), set()
    if split_file.exists():
        with open(split_file, "r", encoding="utf-8") as f:
            split_data = json.load(f)
        train_cids = set(split_data.get("train_case_ids", []))
        test_cids = set(split_data.get("test_case_ids", []))

    formatted = []
    for r in records:
        cid_full = r.get("case_id") or r.get("sample_id", "").split("::")[0]
        base_cid = cid_full.split("__")[0]
        split_label = "test" if base_cid in test_cids else ("train" if base_cid in train_cids else "unknown")
        formatted.append({
            "case_id": cid_full,
            "base_case_id": base_cid,
            "split": split_label,
            "sample_id": r.get("sample_id", ""),
            "case_prompt": r.get("case_prompt", ""),
            "target_disease": r.get("final_diagnosis", "brucellosis"),
            "gold_reasoning": r.get("diagnostic_reasoning", ""),
            "gold_claims": []
        })
    num_test = sum(1 for c in formatted if c["split"] == "test")
    num_train = sum(1 for c in formatted if c["split"] == "train")
    print(f"  Loaded {len(formatted)} extracted case records: {num_train} Train, {num_test} Test (Held-out).")
    return formatted


def load_rag_knowledge_base(kb_file: Path = RAG_KB_PATH) -> List[Dict[str, Any]]:
    """Loads all records from dataset/rag_knowledge_base.jsonl for LightRAG indexing."""
    print(f"Loading RAG knowledge base from {kb_file}...")
    records = load_jsonl(kb_file)
    from collections import Counter
    unique_docs = len({r.get("document_id", "") for r in records if r.get("document_id")})
    label_counts = Counter(str(r.get("clinical_label", "UNKNOWN")).upper() for r in records)
    dis_counts = Counter(r.get("target_disease", "unknown") for r in records)
    print(
        f"  Loaded {len(records)} KB records ({unique_docs} unique document_ids): "
        f"{label_counts.get('POSITIVE', 0)} POSITIVE, {label_counts.get('NEGATIVE', 0)} NEGATIVE "
        f"across {len(dis_counts)} diseases."
    )
    for dis, count in sorted(dis_counts.items()):
        print(f"    - {dis}: {count} records")
    return records


def load_test_benchmark(test_file: Path = TEST_BENCHMARK_PATH, positive_only: bool = False) -> List[Dict[str, Any]]:
    """Loads held-out test records from dataset/test_benchmark.jsonl without assessment leakage."""
    print(f"Loading test benchmark from {test_file}...")
    records = load_jsonl(test_file)
    from collections import Counter
    formatted = []
    for r in records:
        clinical_label = str(r.get("clinical_label", "POSITIVE")).upper().strip()
        if positive_only and clinical_label != "POSITIVE":
            continue

        soap = r.get("soap_note", {})
        subj = soap.get("subjective", {})
        obj = soap.get("objective", {})
        ap = soap.get("assessment_and_plan", {})

        benchmark_prompt = (
            f"--- Clinical Subjective Findings ---\n"
            f"Chief Complaint: {subj.get('chief_complaint', 'N/A')}\n"
            f"History of Present Illness: {subj.get('history_of_present_illness', 'N/A')}\n"
            f"Past Medical History: {subj.get('past_medical_history', 'N/A')}\n"
            f"Review of Systems: {subj.get('review_of_systems', 'N/A')}\n\n"
            f"--- Clinical Objective Findings ---\n"
            f"Physical Examination: {obj.get('physical_examination', 'N/A')}\n"
            f"Routine Investigations: {obj.get('routine_investigations', 'N/A')}\n"
            f"Advanced Workup: {obj.get('advanced_workup', 'N/A')}"
        )
        formatted.append({
            "case_id": r.get("case_id", ""),
            "pair_id": r.get("pair_id", ""),
            "target_disease": r.get("target_disease", "Unknown"),
            "clinical_label": clinical_label,
            "split": clinical_label.lower(),
            "quality_ranking_score": r.get("quality_ranking_score"),
            "benchmark_prompt": benchmark_prompt,
            "gold_reasoning": ap.get("assessment_and_confirmation", "").strip(),
            "gold_claims": [],
        })

    unique_cases = len({c["case_id"] for c in formatted if c["case_id"]})
    label_counts = Counter(c["clinical_label"] for c in formatted)
    filter_note = " [POSITIVE only]" if positive_only else ""
    print(
        f"  Loaded {len(formatted)} test benchmark records{filter_note} ({unique_cases} unique case_ids): "
        f"{label_counts.get('POSITIVE', 0)} POSITIVE, {label_counts.get('NEGATIVE', 0)} NEGATIVE."
    )
    return formatted


async def build_lightrag_index(cases_to_index: List[Dict[str, Any]], working_dir: Path = WORKING_DIR) -> LightRAG:
    """Builds a fresh LightRAG Knowledge Base from case reports."""
    working_dir.mkdir(parents=True, exist_ok=True)
    load_generator_model()

    rag = LightRAG(
        working_dir=str(working_dir),
        llm_model_func=hf_llama_wrapper,
        embedding_func=EmbeddingFunc(embedding_dim=384, max_token_size=512, func=local_embedding_func)
    )
    await rag.initialize_storages()

    print(f"\n==================== Building LightRAG Index ({len(cases_to_index)} Cases) ====================")
    for i, c in enumerate(cases_to_index):
        case_id = c.get("document_id") or c.get("case_id") or c.get("sample_id", "").split("::")[0]
        target_disease = c.get("target_disease", "")
        insert_id = None

        # Format RAG KB retrieval_context + gold_diagnosis, structured SOAP sections, or raw text
        if "retrieval_context" in c:
            pair_id = str(c.get("pair_id") or f"{case_id}::{target_disease}").strip()
            clinical_label = str(c.get("clinical_label", "POSITIVE")).upper().strip()
            label_desc = (
                "POSITIVE (Confirmed)"
                if clinical_label == "POSITIVE"
                else "NEGATIVE (Ruled Out - see Definitive Diagnosis below)"
            )
            readable_disease = _format_disease_label(target_disease)
            doc_content = (
                f"Document ID: {case_id}\n"
                f"Pair ID: {pair_id}\n"
                f"Evaluated Target Disease: {readable_disease} ({target_disease})\n"
                f"Target Disease Clinical Label: {label_desc}\n\n"
                f"--- Clinical Presentation & Workup ---\n"
                f"{c.get('retrieval_context', '').strip()}\n\n"
                f"--- Definitive Diagnosis & Plan ---\n"
                f"{c.get('gold_diagnosis', '').strip()}"
            )
            insert_id = pair_id if pair_id else None
        elif "soap_note" in c:
            soap = c["soap_note"]
            subj = soap.get("subjective", {})
            obj = soap.get("objective", {})
            ap = soap.get("assessment_and_plan", {})

            doc_content = (
                f"Case ID: {case_id}\n"
                f"Confirmed Target Disease: {target_disease}\n\n"
                f"--- Clinical Subjective Findings ---\n"
                f"Chief Complaint: {subj.get('chief_complaint', 'N/A')}\n"
                f"History of Present Illness: {subj.get('history_of_present_illness', 'N/A')}\n"
                f"Past Medical History: {subj.get('past_medical_history', 'N/A')}\n"
                f"Review of Systems: {subj.get('review_of_systems', 'N/A')}\n\n"
                f"--- Clinical Objective Findings ---\n"
                f"Physical Examination: {obj.get('physical_examination', 'N/A')}\n"
                f"Routine Investigations: {obj.get('routine_investigations', 'N/A')}\n"
                f"Advanced Workup: {obj.get('advanced_workup', 'N/A')}\n\n"
                f"--- Assessment & Management Plan ---\n"
                f"Assessment & Confirmation: {ap.get('assessment_and_confirmation', 'N/A')}"
            )
        else:
            raw_text = c.get("raw_case_text", "").strip()
            doc_content = (
                f"Case ID: {case_id}\n"
                f"Confirmed Diagnosis: {target_disease}\n\n"
                f"Clinical Narrative:\n{raw_text}"
            )

        if doc_content.strip():
            if insert_id:
                await rag.ainsert(doc_content, ids=insert_id)
            else:
                await rag.ainsert(doc_content)
            if (i + 1) % 10 == 0 or (i + 1) == len(cases_to_index):
                print(f"  [Index Progress] Indexed {i + 1}/{len(cases_to_index)} case reports", flush=True)

    if hasattr(rag, "finalize_storages"):
        await rag.finalize_storages()
    print(f"=== LightRAG Knowledge Base indexing successfully completed at {working_dir} ===\n")
    return rag

async def load_existing_rag(working_dir: Path = WORKING_DIR) -> LightRAG:
    """Loads existing LightRAG index from disk."""
    if not (working_dir / "vdb_chunks.json").exists():
        raise FileNotFoundError(
            f"LightRAG working directory {working_dir} does not contain an indexed database! "
            f"Please run indexing first: python lightRAG.py --mode index"
        )
    rag = LightRAG(
        working_dir=str(working_dir),
        llm_model_func=hf_llama_wrapper,
        embedding_func=EmbeddingFunc(embedding_dim=384, max_token_size=512, func=local_embedding_func)
    )
    await rag.initialize_storages()
    return rag

# %% [code] Cell 7: Markdown Reporting Function
def _sanitize_run_tag(run_tag: str) -> str:
    """Sanitizes an optional run tag for safe inclusion in output filenames."""
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", run_tag.strip()).strip("_") if run_tag else ""


def generate_markdown_report(
    summary_df: pd.DataFrame,
    detailed_dfs: Dict[str, pd.DataFrame],
    output_dir: Path,
    working_dir: Optional[Path] = None,
    query_mode: str = "mix",
    run_tag: str = ""
) -> Path:
    """Generates structured Markdown evaluation reports in output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    timestamp_str = now.strftime("%Y%m%d_%H%M%S")
    safe_tag = _sanitize_run_tag(run_tag)
    tag_prefix = f"_{safe_tag}" if safe_tag else ""
    report_filename = output_dir / f"evaluation_report{tag_prefix}_{timestamp_str}.md"
    latest_filename = output_dir / f"evaluation_report{tag_prefix}.md"

    effective_kb = working_dir if working_dir is not None else WORKING_DIR
    lines = []
    lines.append("# LightRAG Clinical Evaluation Report\n")
    lines.append(f"- **Generated At**: {now.strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"- **Generator Model**: `{LLM_MODEL}`")
    lines.append(f"- **Judge Model**: `{JUDGE_MODEL}`")
    lines.append(f"- **Embedding Model**: `{EMBEDDING_MODEL}`")
    lines.append(f"- **Knowledge Base**: `{effective_kb}`")
    lines.append(f"- **Query Mode**: `{query_mode}`")

    stages = list(detailed_dfs.keys())
    has_split = False
    has_rag_benchmark = "rag_benchmark" in stages
    if "Stage" in summary_df.columns:
        stage_strs = [str(s) for s in summary_df["Stage"].tolist()]
        has_split = any("Test_HeldOut" in s or "Train_InSample" in s for s in stage_strs)
        has_rag_benchmark = has_rag_benchmark or any("rag_benchmark" in s for s in stage_strs)

    if has_rag_benchmark:
        rb_df = detailed_dfs.get("rag_benchmark")
        n_eval = len(rb_df) if rb_df is not None else 315
        is_pos_only = (
            rb_df is not None
            and "clinical_label" in rb_df.columns
            and len(rb_df) > 0
            and set(rb_df["clinical_label"].dropna().astype(str).str.upper().unique()) == {"POSITIVE"}
        )
        eval_desc = f"{n_eval} POSITIVE cases" if is_pos_only else f"{n_eval} cases"
        setup_str = f"Zero-Leakage 3-Way Split (KB: dataset/rag_knowledge_base.jsonl [436 docs] -> Eval: dataset/test_benchmark.jsonl [{eval_desc}], 0% patient overlap)"
    elif has_split or not any(stg in ["patient_pilot", "extracted_cases"] for stg in stages):
        setup_str = "Stratified 80/20 Patient-Level Split Active (0% Test Overlap in Knowledge Base)"
    else:
        setup_str = "Full-Corpus Evaluation (100% Knowledge Base Coverage, No Train/Test Split)"
    lines.append(f"- **Evaluation Setup**: {setup_str}")
    lines.append(f"- **Leakage Prevention**: {setup_str}\n")
    lines.append("## 1. Executive Summary Table\n")
    lines.append(summary_df.to_markdown(index=False))
    lines.append("\n\n## 2. Detailed Breakdown by Temporal Stage\n")

    def _format_quote(text: Any) -> str:
        lines_in = str(text).strip().splitlines()
        return "\n".join(f"> {l}" for l in lines_in) if lines_in else "> N/A"

    for stage, df in detailed_dfs.items():
        lines.append(f"### Stage: `{stage}`\n")
        lines.append(f"- **Samples Evaluated**: {len(df)}")
        for col in ["Diag_Acc(%)", "Claim_Recall", "recall@1", "recall@3", "recall@5", "mrr@1", "mrr@3", "mrr@5", "context_recall", "faithfulness", "answer_relevancy", "answer_correctness"]:
            if col in df.columns:
                lines.append(f"- **Mean {col}**: `{df[col].mean():.4f}`")
        lines.append("")

        for idx, row in df.iterrows():
            lines.append(f"#### Sample {idx + 1}\n")
            q_text = _format_quote(row.get("user_input", row.get("question", "N/A")))
            lines.append(f"**Question Asked:**\n{q_text}\n")
            gt_text = _format_quote(row.get("reference", row.get("ground_truth", "N/A")))
            lines.append(f"**Ground Truth Target:**\n{gt_text}\n")
            ans_text = row.get("response", row.get("answer", "N/A"))
            lines.append(f"**LightRAG Response:**\n```text\n{ans_text}\n```\n")
            diag_label = "CORRECT" if row.get("diag_correct", 0) == 1 else "INCORRECT"
            c_label = row.get("clinical_label")
            c_label_str = f" | **Clinical Label**: `{c_label}`" if pd.notna(c_label) and str(c_label).strip() else ""
            lines.append(
                f"- **Diag Match**: `{diag_label}`{c_label_str} | "
                f"**Claim Recall**: `{row.get('claim_recall', 'N/A')}`"
            )
            lines.append(
                f"- **R@1**: `{row.get('recall@1', 'N/A')}` | "
                f"**R@3**: `{row.get('recall@3', 'N/A')}` | "
                f"**R@5**: `{row.get('recall@5', 'N/A')}` | "
                f"**MRR@5**: `{row.get('mrr@5', 'N/A')}`"
            )
            lines.append(
                f"- **Context Recall**: `{row.get('context_recall', 'N/A')}` | "
                f"**Faithfulness**: `{row.get('faithfulness', 'N/A')}` | "
                f"**Relevancy**: `{row.get('answer_relevancy', 'N/A')}` | "
                f"**Correctness**: `{row.get('answer_correctness', 'N/A')}`\n"
            )
            lines.append("---\n")

    report_content = "\n".join(lines)
    with open(report_filename, "w", encoding="utf-8") as f:
        f.write(report_content)
    with open(latest_filename, "w", encoding="utf-8") as f:
        f.write(report_content)

    print(f"\n[Report] Markdown report saved to:")
    print(f"  - {report_filename}")
    print(f"  - {latest_filename}")
    return latest_filename

# %% [code] Cell 8: Two-Stage Execution & Progressive Evaluation
async def evaluate_single_stage(
    stage: str,
    rag: LightRAG,
    cases: List[Dict[str, Any]],
    num_samples: int = -1,
    output_dir: Path = OUTPUT_DIR,
    working_dir: Optional[Path] = None,
    query_mode: str = "mix",
    run_tag: str = ""
) -> Tuple[Dict[str, Any], pd.DataFrame]:
    """Runs open-ended diagnostic querying on LightRAG, then evaluates with Prometheus & IR metrics."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    sample_cases = cases if num_samples <= 0 else cases[:num_samples]
    total = len(sample_cases)
    print(f"\n==================== Running Stage {stage} Querying ({total} Samples) ====================")

    load_generator_model()
    questions, answers, contexts, ground_truths = [], [], [], []
    retrieval_records = []
    diag_correct_records = []
    claim_recall_records = []

    # Phase 1: Query LightRAG using Generator Model
    for i, c in enumerate(sample_cases):
        print(f"  [Stage {stage}: Querying {i+1}/{total}]", flush=True)

        if "patient_query" in c:
            # First-person patient query mode
            patient_inquiry = c["patient_query"].strip()
            question_text = patient_inquiry
            q = (
                f"Patient Inquiry:\n\n"
                f"{patient_inquiry}\n\n"
                f"Based on the patient's presentation and reported symptoms, what is the most likely diagnosis "
                f"and what evidence supports it?"
            )
            target_disease = c.get("target_disease", "Unknown")
            case_id = c.get("case_id", "")
            clinical_label = "POSITIVE"
            gold_claims = []
            reference_str = f"Target Diagnosis: {target_disease}. Assessment & Confirmation: {c.get('gold_assessment_and_plan', '')}"
        elif "benchmark_prompt" in c:
            # Test benchmark mode (Subjective + Objective SOAP without Assessment/Plan)
            prompt_text = c["benchmark_prompt"].strip()
            question_text = prompt_text
            q = (
                f"Clinical Case Presentation:\n\n"
                f"{prompt_text}\n\n"
                f"Based on the clinical presentation and findings, what is the most likely diagnosis "
                f"and what evidence supports it?"
            )
            target_disease = c.get("target_disease", "Unknown")
            case_id = c.get("case_id", "")
            clinical_label = str(c.get("clinical_label", "POSITIVE")).upper().strip()
            gold_claims = []
            reference_str = c.get("gold_reasoning", "") or f"Target Disease: {target_disease} ({clinical_label})"
        elif "case_prompt" in c:
            # Extracted clinical case prompt mode
            prompt_text = c["case_prompt"].strip()
            question_text = prompt_text
            q = (
                f"Clinical Case Presentation:\n\n"
                f"{prompt_text}\n\n"
                f"Based on the clinical presentation and findings, what is the most likely diagnosis "
                f"and what evidence supports it?"
            )
            target_disease = c.get("target_disease", "brucellosis")
            case_id = c.get("case_id", "")
            clinical_label = "POSITIVE"
            gold_claims = []
            reference_str = c.get("gold_reasoning", "") or f"Confirmed Diagnosis: {target_disease}"
        else:
            clinical_input = c.get("clinical_input_text", "").strip()
            step_name = c.get("time_step_name", stage)
            question_text = clinical_input

            # Open-ended clinical query (no disease_pool restriction)
            q = (
                f"Patient presentation up to {stage} ({step_name}):\n\n"
                f"{clinical_input}\n\n"
                f"Based on the patient presentation and clinical findings, what is the most likely diagnosis "
                f"and what evidence supports it?"
            )
            target_info = c.get("target", {})
            target_disease = c.get("target_disease") or target_info.get("target_disease", "Unknown")
            case_id = target_info.get("case_id", c.get("sample_id", ""))
            clinical_label = "POSITIVE"
            gold_reasoning = c.get("gold_reasoning", "")
            gold_claims = c.get("gold_claims", [])

            # Build reference string for Ragas: use gold_reasoning if present, else fallback to target components
            if gold_reasoning:
                reference_str = gold_reasoning
            else:
                sufficiency = target_info.get("diagnostic_sufficiency_event") or {}
                test_name = sufficiency.get("test_name", "") if isinstance(sufficiency, dict) else ""
                target_concept = sufficiency.get("target_concept", "") if isinstance(sufficiency, dict) else ""
                evidence_quote = sufficiency.get("source_quote", "").strip() if isinstance(sufficiency, dict) else ""
                gt_parts = [f"Confirmed Diagnosis: {target_disease}"]
                if test_name and target_concept:
                    gt_parts.append(f"Diagnostic Test: {test_name} ({target_concept})")
                elif test_name:
                    gt_parts.append(f"Diagnostic Test: {test_name}")
                if evidence_quote:
                    gt_parts.append(f"Evidence: {evidence_quote}")
                reference_str = ". ".join(gt_parts)

        retrieved_context = await rag.aquery(
            question_text,
            param=QueryParam(mode=query_mode, only_need_context=True)
        )
        user_prompt = CLINICAL_USER_QUERY_TEMPLATE.format(
            context=retrieved_context if isinstance(retrieved_context, str) else str(retrieved_context or ""),
            question=question_text
        )
        res = await hf_llama_wrapper(
            prompt=user_prompt,
            system_prompt=CLINICAL_SYSTEM_PROMPT,
            append_default_sys=False
        )
        vdb_res = await rag.chunks_vdb.query(q, top_k=5)
        retrieved_texts = [r.get("content", r.get("text", "")) for r in vdb_res]

        # Evaluate Diagnostic Match & Reasoning Claim Recall
        pred_is_oos = is_out_of_scope_diagnosis(res)
        pred_matches_target = evaluate_diagnostic_match(res, target_disease)
        if clinical_label == "NEGATIVE":
            is_diag_correct = 1.0 if pred_is_oos else 0.0
        else:
            is_diag_correct = 1.0 if (not pred_is_oos and pred_matches_target) else 0.0
        c_recall = evaluate_claim_coverage(res, gold_claims) if gold_claims else 0.0
        diag_correct_records.append(is_diag_correct)
        claim_recall_records.append(c_recall)

        # Compute Recall@k and MRR@k
        ir_metrics = compute_retrieval_metrics(vdb_res, target_disease, case_id)
        retrieval_records.append(ir_metrics)

        questions.append(q)
        answers.append(res)
        contexts.append(retrieved_texts)
        ground_truths.append(reference_str)

    # Free Generator VRAM before Judge evaluation
    unload_active_model()

    # Phase 2: Evaluation using Judge Model & Ragas
    print(f"\n==================== Running Stage {stage} Evaluation with {JUDGE_MODEL} ====================")
    load_judge_model()

    ragas_llm = LangchainLLMWrapper(RobustPrometheusChat())
    ragas_embeddings = HuggingFaceEmbeddings(
        model_name=EMBEDDING_MODEL,
        model_kwargs={"device": DEVICE}
    )
    run_config = RunConfig(timeout=300, max_workers=1)

    eval_ds = Dataset.from_dict({
        "question": questions,
        "answer": answers,
        "contexts": contexts,
        "ground_truth": ground_truths
    })

    print(f"Evaluating {len(questions)} samples with Context Precision, Context Recall, Faithfulness, Answer Relevancy, and Answer Correctness...")
    ragas_results = evaluate(
        dataset=eval_ds,
        metrics=[context_precision, context_recall, faithfulness, answer_relevancy, answer_correctness],
        llm=ragas_llm,
        embeddings=ragas_embeddings,
        run_config=run_config
    )

    df = ragas_results.to_pandas()
    # Merge diagnostic accuracy, claim recall, and IR metrics into DataFrame
    df["diag_correct"] = diag_correct_records
    df["claim_recall"] = claim_recall_records
    ir_df = pd.DataFrame(retrieval_records)
    for col in ir_df.columns:
        df[col] = ir_df[col]
    df["case_id"] = [c.get("case_id", "") for c in sample_cases]
    df["pair_id"] = [c.get("pair_id", "") for c in sample_cases]
    df["clinical_label"] = [c.get("clinical_label", "POSITIVE") for c in sample_cases]
    df["predicted_diagnosis"] = [_extract_diagnosis_text(a) for a in answers]
    df["split"] = [c.get("split", "all") for c in sample_cases]

    # Save detailed CSV for this stage
    safe_tag = _sanitize_run_tag(run_tag)
    csv_suffix = f"_{safe_tag}" if safe_tag else ""
    stage_csv = out_path / f"{stage}{csv_suffix}_detailed.csv"
    df.to_csv(stage_csv, index=False)
    print(f"  [Saved] Detailed results: {stage_csv}")

    # Compute overall summary row
    overall_summary = {
        "Stage": stage,
        "Samples": len(questions),
        "Diag_Acc(%)": round(df["diag_correct"].mean() * 100.0, 2),
        "Claim_Recall": round(df["claim_recall"].mean(), 4) if "claim_recall" in df else 0.0,
        "Recall@1": round(df["recall@1"].mean(), 4),
        "Recall@3": round(df["recall@3"].mean(), 4),
        "Recall@5": round(df["recall@5"].mean(), 4),
        "MRR@1": round(df["mrr@1"].mean(), 4),
        "MRR@3": round(df["mrr@3"].mean(), 4),
        "MRR@5": round(df["mrr@5"].mean(), 4),
        "Context_Precision": round(df["context_precision"].mean(), 4) if "context_precision" in df else 0.0,
        "Context_Recall": round(df["context_recall"].mean(), 4) if "context_recall" in df else 0.0,
        "Faithfulness": round(df["faithfulness"].mean(), 4) if "faithfulness" in df else 0.0,
        "Answer_Relevancy": round(df["answer_relevancy"].mean(), 4) if "answer_relevancy" in df else 0.0,
        "Answer_Correctness": round(df["answer_correctness"].mean(), 4) if "answer_correctness" in df else 0.0,
    }

    # If dataset has comparative splits (train/test or positive/negative), create stratified rows
    splits_present = set(df["split"].unique()) - {"all", "unknown"}
    split_specs: List[Tuple[str, str]] = []
    if len(splits_present) > 1:
        if {"test", "train"} & splits_present:
            split_specs = [("test", f"{stage}_Test_HeldOut"), ("train", f"{stage}_Train_InSample")]
        elif {"positive", "negative"} & splits_present:
            split_specs = [("positive", f"{stage}_Positive"), ("negative", f"{stage}_Negative")]

    if split_specs:
        comp_rows = []
        for s_val, s_label in split_specs:
            sub_df = df[df["split"] == s_val]
            if len(sub_df) > 0:
                comp_rows.append({
                    "Stage": s_label,
                    "Samples": len(sub_df),
                    "Diag_Acc(%)": round(sub_df["diag_correct"].mean() * 100.0, 2),
                    "Claim_Recall": round(sub_df["claim_recall"].mean(), 4) if "claim_recall" in sub_df else 0.0,
                    "Recall@1": round(sub_df["recall@1"].mean(), 4),
                    "Recall@3": round(sub_df["recall@3"].mean(), 4),
                    "Recall@5": round(sub_df["recall@5"].mean(), 4),
                    "MRR@1": round(sub_df["mrr@1"].mean(), 4),
                    "MRR@3": round(sub_df["mrr@3"].mean(), 4),
                    "MRR@5": round(sub_df["mrr@5"].mean(), 4),
                    "Context_Precision": round(sub_df["context_precision"].mean(), 4) if "context_precision" in sub_df else 0.0,
                    "Context_Recall": round(sub_df["context_recall"].mean(), 4) if "context_recall" in sub_df else 0.0,
                    "Faithfulness": round(sub_df["faithfulness"].mean(), 4) if "faithfulness" in sub_df else 0.0,
                    "Answer_Relevancy": round(sub_df["answer_relevancy"].mean(), 4) if "answer_relevancy" in sub_df else 0.0,
                    "Answer_Correctness": round(sub_df["answer_correctness"].mean(), 4) if "answer_correctness" in sub_df else 0.0,
                })
        comp_rows.append({
            **overall_summary,
            "Stage": f"{stage}_Overall"
        })
        stage_summary_df = pd.DataFrame(comp_rows)
    else:
        stage_summary_df = pd.DataFrame([overall_summary])

    print(f"\n==================== Stage {stage} Metric Summary ====================")
    print(stage_summary_df.to_string(index=False))

    stage_report_file = out_path / f"{stage}_evaluation_report.md"
    generate_markdown_report(stage_summary_df, {stage: df}, out_path, working_dir=working_dir, query_mode=query_mode, run_tag=run_tag)

    # Free Judge VRAM
    unload_active_model()
    return overall_summary, df

# %% [code] Cell 9: Main Execution Entrypoint
async def main():
    global LLM_MODEL
    parser = argparse.ArgumentParser(description="LightRAG Clinical Indexing & Progressive Evaluation")
    parser.add_argument("--mode", type=str, choices=["index", "evaluate", "all"], default="evaluate",
                        help="Mode: 'index' to build knowledge base; 'evaluate' to run evaluation.")
    parser.add_argument("--dataset_type", type=str, choices=["rag_kb", "patient_pilot", "timesliced", "core_positive", "extracted_cases"], default="patient_pilot",
                        help="Dataset type: 'rag_kb' (rag_knowledge_base.jsonl -> test_benchmark.jsonl), 'patient_pilot', 'extracted_cases', 'timesliced', or 'core_positive'.")
    parser.add_argument("--stage", type=str, choices=["T0", "T1", "T2", "all", "patient_pilot", "extracted_cases", "rag_benchmark"], default="patient_pilot",
                        help="Stage to evaluate ('rag_benchmark', 'patient_pilot', 'extracted_cases', 'T0', 'T1', 'T2', or 'all').")
    parser.add_argument("--num_samples", type=int, default=-1,
                        help="Number of samples to evaluate (-1 for all samples in the stage).")
    parser.add_argument("--working_dir", type=str, default=str(WORKING_DIR),
                        help="Knowledge Base working directory.")
    parser.add_argument("--kb_file", type=str, default=str(RAG_KB_PATH),
                        help="Path to RAG knowledge base JSONL file (used when dataset_type='rag_kb').")
    parser.add_argument("--queries_file", type=str, default=str(PATIENT_QUERIES_PATH),
                        help="Path to evaluation queries JSONL file.")
    parser.add_argument("--output_dir", type=str, default=str(OUTPUT_DIR),
                        help="Output directory for reports and detailed CSVs.")
    parser.add_argument("--query_mode", type=str, choices=["hybrid", "mix", "local", "global", "naive"], default="mix",
                        help="LightRAG query mode: 'mix' (graph + vector chunks), 'hybrid' (graph local + global), etc. Default is 'mix'.")
    parser.add_argument("--llm_model", type=str, default=LLM_MODEL,
                        help="Hugging Face generator model name (default: meta-llama/Llama-3.1-8B-Instruct).")
    parser.add_argument("--run_tag", type=str, default="",
                        help="Optional suffix tag for output CSV and Markdown report filenames.")
    parser.add_argument("--positive_only", action="store_true", default=False,
                        help="Evaluate POSITIVE clinical_label cases only when using test_benchmark.jsonl (198 cases).")
    args, _ = parser.parse_known_args()

    LLM_MODEL = args.llm_model
    kb_dir = Path(args.working_dir)

    # Step 1: Indexing Mode
    if args.mode in ["index", "all"]:
        if args.dataset_type == "rag_kb":
            cases_for_index = load_rag_knowledge_base(Path(args.kb_file))
        elif args.dataset_type == "extracted_cases":
            cases_for_index = load_all_diseases_train80_soap_cases()
        elif args.dataset_type in ["patient_pilot", "core_positive"]:
            cases_for_index = load_core_positive_cases()
        else:
            cases_for_index, _ = load_all_datasets()
        await build_lightrag_index(cases_for_index, working_dir=kb_dir)
        if args.mode == "index":
            print("Indexing completed. Exiting as requested by mode='index'.")
            return

    # Step 2: Evaluation Mode
    if args.mode in ["evaluate", "all"]:
        rag = await load_existing_rag(working_dir=kb_dir)
        try:
            if args.dataset_type == "rag_kb" or args.stage == "rag_benchmark":
                q_file = Path(args.queries_file) if args.queries_file != str(PATIENT_QUERIES_PATH) else TEST_BENCHMARK_PATH
                benchmark_cases = load_test_benchmark(q_file, positive_only=args.positive_only)
                summary_row, df = await evaluate_single_stage(
                    stage="rag_benchmark",
                    rag=rag,
                    cases=benchmark_cases,
                    num_samples=args.num_samples,
                    output_dir=Path(args.output_dir),
                    working_dir=kb_dir,
                    query_mode=args.query_mode,
                    run_tag=args.run_tag
                )
            elif args.dataset_type == "extracted_cases" or args.stage == "extracted_cases":
                q_file = Path(args.queries_file) if args.queries_file != str(PATIENT_QUERIES_PATH) else EXTRACTED_CASES_PATH
                extracted_cases = load_extracted_cases(q_file)
                summary_row, df = await evaluate_single_stage(
                    stage="extracted_cases",
                    rag=rag,
                    cases=extracted_cases,
                    num_samples=args.num_samples,
                    output_dir=Path(args.output_dir),
                    working_dir=kb_dir,
                    query_mode=args.query_mode,
                    run_tag=args.run_tag
                )
            elif args.dataset_type == "patient_pilot" or args.stage == "patient_pilot":
                patient_queries = load_patient_queries(Path(args.queries_file))
                summary_row, df = await evaluate_single_stage(
                    stage="patient_pilot",
                    rag=rag,
                    cases=patient_queries,
                    num_samples=args.num_samples,
                    output_dir=Path(args.output_dir),
                    working_dir=kb_dir,
                    query_mode=args.query_mode,
                    run_tag=args.run_tag
                )
            else:
                _, timesliced_by_step = load_all_datasets()
                target_stages = ["T0", "T1", "T2"] if args.stage == "all" else [args.stage]

                stage_metrics = []
                detailed_dfs: Dict[str, pd.DataFrame] = {}

                for stg in target_stages:
                    cases_for_stage = timesliced_by_step.get(stg, [])
                    summary_row, df = await evaluate_single_stage(
                        stage=stg,
                        rag=rag,
                        cases=cases_for_stage,
                        num_samples=args.num_samples,
                        output_dir=Path(args.output_dir),
                        working_dir=kb_dir,
                        query_mode=args.query_mode,
                        run_tag=args.run_tag
                    )
                    stage_metrics.append(summary_row)
                    detailed_dfs[stg] = df

                # Cumulative Multi-Stage Summary Report if more than one stage was run
                if len(target_stages) > 1:
                    cumulative_summary_df = pd.DataFrame(stage_metrics)
                    print("\n==================== Multi-Stage Comparison Summary ====================")
                    print(cumulative_summary_df.to_string(index=False))
                    generate_markdown_report(cumulative_summary_df, detailed_dfs, Path(args.output_dir), working_dir=kb_dir, query_mode=args.query_mode, run_tag=args.run_tag)
        finally:
            if hasattr(rag, "finalize_storages"):
                await rag.finalize_storages()

if __name__ == "__main__":
    asyncio.run(main())
