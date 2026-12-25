"""Configuration, target disease pool, and disease normalization helpers."""

from dataclasses import dataclass
import re
from typing import Optional


DISEASE_POOL = [
    "Aspergillosis", "Brucellosis", "Cholera", "COVID-19", "Cryptococcosis",
    "Cytomegalovirus", "Dengue", "Ebola Filovirus", "Echinococcosis",
    "Histoplasmosis", "HIV AIDS", "Leishmaniasis", "Leprosy", "Malaria",
    "Neurocysticercosis", "Nocardiosis", "Pneumocystis", "Rabies",
    "Syphilis", "Tuberculosis", "Yellow Fever",
]


def norm_disease(s: str) -> str:
    """Normalize disease names consistently across KB, test set, and predictions."""
    if not s:
        return ""
    cleaned = re.sub(r"[`*_.,;:]", " ", str(s)).replace("-", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    cleaned = re.sub(r"^confirmed\s+", "", cleaned)
    if "out of scope" in cleaned or cleaned == "oos":
        return "out of scope"
    return cleaned


POOL_NORM_MAP = {norm_disease(d): d for d in DISEASE_POOL}
POOL_NORM_MAP["out of scope"] = "OUT_OF_SCOPE"


def canonical_disease(s: str) -> str:
    """Return canonical display name from DISEASE_POOL if matched, else stripped input."""
    n = norm_disease(s)
    return POOL_NORM_MAP.get(n, str(s).strip())


def normalize_predicted_to_pool(predicted_disease: str) -> str:
    """Map detailed predicted variants to a single pool disease key when unambiguous."""
    pred_norm = norm_disease(predicted_disease)
    if pred_norm in POOL_NORM_MAP:
        return pred_norm
    matches = [
        pool_key for pool_key in POOL_NORM_MAP
        if pool_key != "out of scope" and re.search(r"\b" + re.escape(pool_key) + r"\b", pred_norm)
    ]
    if len(matches) == 1:
        return matches[0]
    return pred_norm


def check_prediction_correct(predicted_disease: str, true_target) -> bool:
    """Check whether a predicted disease matches the ground-truth target(s)."""
    pred_norm = normalize_predicted_to_pool(predicted_disease)
    if isinstance(true_target, (list, tuple, set)):
        true_norms = {norm_disease(d) for d in true_target}
        return pred_norm in true_norms
    return pred_norm == norm_disease(true_target)


@dataclass
class PipelineConfig:
    """Runtime configuration for Pre-processor, Retriever, and SLM-G."""

    base_model_name: str = "meta-llama/Llama-3.2-3B-Instruct"
    adapter_path: Optional[str] = "."
    embed_model_name: str = "BAAI/bge-m3"
    kb_path: str = "rag_knowledge_base.jsonl"
    test_path: str = "test_benchmark.jsonl"
    chunk_size: int = 1200
    chunk_overlap: int = 200
    top_k: int = 5
    include_candidate_hint: bool = False
    max_new_tokens: int = 512
    temperature: float = 0.0
    top_p: float = 0.9
    collection_name: str = "multicare_multiagent_v1_kb"
    persist_dir: Optional[str] = "chroma_db"
    embed_device: str = "cpu"
    # SLM-E (Dual-Stream Evaluator)
    evaluator_model_name: str = "Qwen/Qwen2.5-14B-Instruct"
    evaluator_max_new_tokens: int = 1024
    evaluator_temperature: float = 0.0
    evaluator_load_in_4bit: bool = False
    evaluator_confidence_threshold: float = 0.70
    # Loop Controller
    max_iterations: int = 3
    min_score_delta: float = 0.05
