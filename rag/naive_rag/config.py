"""Configuration, disease pool, and canonical disease normalization for NaiveRAG."""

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


@dataclass
class NaiveRAGConfig:
    """Runtime configuration for NaiveRAG v3 (HuggingFace + persistent ChromaDB)."""

    model_name: str = "meta-llama/Llama-3.1-8B-Instruct"
    adapter_path: Optional[str] = None
    embed_model_name: str = "BAAI/bge-m3"
    embed_device: str = "cpu"
    kb_path: str = "rag_knowledge_base.jsonl"
    test_path: str = "test_benchmark.jsonl"
    persist_dir: Optional[str] = "chroma_db"
    collection_name: str = "multicare_multiagent_v1_kb"
    chunk_size: int = 1200
    chunk_overlap: int = 200
    top_k: int = 5
    include_candidate_hint: bool = False
    load_in_4bit: bool = True
    max_new_tokens: int = 512
    temperature: float = 0.0
    top_p: float = 0.9
