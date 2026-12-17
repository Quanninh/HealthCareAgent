"""Zero-leakage dataset loaders and disease normalization helpers for Clinical GraphRAG."""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

from configs.prompts import TARGET_DISEASES_21

DISEASE_ALIASES: Dict[str, Tuple[List[str], List[str]]] = {
    "hiv_aids": (["hiv/aids", "hiv aids", "hiv", "aids", "human immunodeficiency virus", "acquired immunodeficiency syndrome"], []),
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

_CANONICAL_LOOKUP: Dict[str, str] = {
    "aspergillosis": "Aspergillosis",
    "brucellosis": "Brucellosis",
    "cholera": "Cholera",
    "covid-19": "COVID-19",
    "covid 19": "COVID-19",
    "covid_19": "COVID-19",
    "covid19": "COVID-19",
    "cryptococcosis": "Cryptococcosis",
    "cytomegalovirus": "Cytomegalovirus",
    "dengue": "Dengue",
    "ebola_filovirus": "Ebola Filovirus",
    "ebola filovirus": "Ebola Filovirus",
    "ebola": "Ebola Filovirus",
    "echinococcosis": "Echinococcosis",
    "histoplasmosis": "Histoplasmosis",
    "hiv_aids": "HIV/AIDS",
    "hiv aids": "HIV/AIDS",
    "hiv/aids": "HIV/AIDS",
    "leishmaniasis": "Leishmaniasis",
    "leprosy": "Leprosy",
    "malaria": "Malaria",
    "neurocysticercosis": "Neurocysticercosis",
    "nocardiosis": "Nocardiosis",
    "pneumocystis": "Pneumocystis",
    "rabies": "Rabies",
    "syphilis": "Syphilis",
    "tuberculosis": "Tuberculosis",
    "yellow_fever": "Yellow Fever",
    "yellow fever": "Yellow Fever",
}


def _safe_str(value: Any, default: str = "") -> str:
    """Converts potentially None/NaN values into clean strings."""
    if value is None:
        return default
    text = str(value).strip()
    if text.lower() in {"", "nan", "none", "null"}:
        return default
    return text


def canonicalize_disease(name: str) -> str:
    """Normalizes a disease identifier or label to the canonical 21-disease form."""
    raw = _safe_str(name)
    if not raw:
        return "Unknown"
    low = raw.lower().strip()
    if low in _CANONICAL_LOOKUP:
        return _CANONICAL_LOOKUP[low]
    norm = re.sub(r"[\s_/\\-]+", " ", low).strip()
    if norm in _CANONICAL_LOOKUP:
        return _CANONICAL_LOOKUP[norm]
    for canon in TARGET_DISEASES_21:
        sub_terms, rx_terms = disease_search_terms(canon)
        if any(t in low for t in sub_terms) or any(re.search(rx, low) for rx in rx_terms):
            return canon
    return raw


def disease_search_terms(target_disease: str) -> Tuple[List[str], List[str]]:
    """Returns normalized (substring_terms, regex_word_terms) for matching a disease name."""
    raw = _safe_str(target_disease).lower()
    if not raw:
        return [], []

    sub_terms: List[str] = [raw]
    for variant in (
        raw.replace("_", " "),
        raw.replace("_", "/"),
        raw.replace("-", " "),
        raw.replace("/", " "),
        raw.replace("_", " ").replace("-", " "),
    ):
        if variant and variant not in sub_terms:
            sub_terms.append(variant)

    regex_terms: List[str] = []
    alias_key = raw.replace(" ", "_").replace("/", "_")
    for key in (raw, alias_key):
        if key in DISEASE_ALIASES:
            extra_sub, extra_rx = DISEASE_ALIASES[key]
            for term in extra_sub:
                if term not in sub_terms:
                    sub_terms.append(term)
            for rx in extra_rx:
                if rx not in regex_terms:
                    regex_terms.append(rx)
    return sub_terms, regex_terms


def disease_matches(candidate: str, target_disease: str) -> bool:
    """Alias-aware match check between a predicted disease string and a target disease."""
    cand_norm = _safe_str(candidate).lower()
    target_norm = _safe_str(target_disease).lower()
    if not cand_norm or not target_norm:
        return False

    if canonicalize_disease(cand_norm) == canonicalize_disease(target_norm) and canonicalize_disease(target_norm) in TARGET_DISEASES_21:
        return True

    sub_terms, regex_terms = disease_search_terms(target_disease)
    if any(t in cand_norm for t in sub_terms):
        return True
    if any(re.search(rx, cand_norm) for rx in regex_terms):
        return True

    tokens = [t for t in re.split(r"[\s\-_/()]+", target_norm) if len(t) > 3]
    return bool(tokens and all(tok in cand_norm for tok in tokens))


def load_jsonl(path: str | Path) -> List[Dict[str, Any]]:
    """Reads a UTF-8 JSONL file into a list of dicts."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"JSONL file not found: {file_path}")
    records: List[Dict[str, Any]] = []
    with file_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def load_rag_knowledge_base(kb_path: str | Path = "dataset/rag_knowledge_base.jsonl") -> List[Dict[str, Any]]:
    """Loads dataset/rag_knowledge_base.jsonl records with canonicalized labels."""
    raw_records = load_jsonl(kb_path)
    formatted: List[Dict[str, Any]] = []
    for rec in raw_records:
        doc_id = _safe_str(rec.get("document_id"))
        raw_disease = _safe_str(rec.get("target_disease"), "Unknown")
        canon_disease = canonicalize_disease(raw_disease)
        pair_id = _safe_str(rec.get("pair_id")) or f"{doc_id}::{canon_disease}"
        label = _safe_str(rec.get("clinical_label"), "POSITIVE").upper()
        formatted.append({
            "document_id": doc_id,
            "pair_id": pair_id,
            "target_disease": raw_disease,
            "canonical_disease": canon_disease,
            "clinical_label": label,
            "quality_ranking_score": rec.get("quality_ranking_score"),
            "retrieval_context": _safe_str(rec.get("retrieval_context")),
            "gold_diagnosis": _safe_str(rec.get("gold_diagnosis")),
        })
    return formatted


def format_soap_benchmark_prompt(soap_note: Dict[str, Any]) -> str:
    """Formats Subjective + Objective SOAP sections strictly without assessment_and_plan."""
    subj = soap_note.get("subjective", {}) or {}
    obj = soap_note.get("objective", {}) or {}
    return (
        "--- Clinical Subjective Findings ---\n"
        f"Chief Complaint: {_safe_str(subj.get('chief_complaint'), 'N/A')}\n"
        f"History of Present Illness: {_safe_str(subj.get('history_of_present_illness'), 'N/A')}\n"
        f"Past Medical History: {_safe_str(subj.get('past_medical_history'), 'N/A')}\n"
        f"Review of Systems: {_safe_str(subj.get('review_of_systems'), 'N/A')}\n\n"
        "--- Clinical Objective Findings ---\n"
        f"Physical Examination: {_safe_str(obj.get('physical_examination'), 'N/A')}\n"
        f"Routine Investigations: {_safe_str(obj.get('routine_investigations'), 'N/A')}\n"
        f"Advanced Workup: {_safe_str(obj.get('advanced_workup'), 'N/A')}"
    )


def load_test_benchmark(test_path: str | Path = "dataset/test_benchmark.jsonl") -> List[Dict[str, Any]]:
    """Loads held-out dataset/test_benchmark.jsonl without assessment_and_plan leakage."""
    raw_records = load_jsonl(test_path)
    formatted: List[Dict[str, Any]] = []
    for rec in raw_records:
        soap = rec.get("soap_note", {}) or {}
        ap = soap.get("assessment_and_plan", {}) or {}
        raw_disease = _safe_str(rec.get("target_disease"), "Unknown")
        canon_disease = canonicalize_disease(raw_disease)
        clinical_label = _safe_str(rec.get("clinical_label"), "POSITIVE").upper()
        formatted.append({
            "case_id": _safe_str(rec.get("case_id")),
            "pair_id": _safe_str(rec.get("pair_id")),
            "target_disease": raw_disease,
            "canonical_disease": canon_disease,
            "clinical_label": clinical_label,
            "split": clinical_label.lower(),
            "quality_ranking_score": rec.get("quality_ranking_score"),
            "benchmark_prompt": format_soap_benchmark_prompt(soap),
            "gold_reasoning": _safe_str(ap.get("assessment_and_confirmation")),
        })
    return formatted


def verify_zero_leakage(kb_records: List[Dict[str, Any]], test_records: List[Dict[str, Any]]) -> int:
    """Asserts zero patient/case_id overlap between KB and test benchmark."""
    kb_ids = {r.get("document_id", "") for r in kb_records if r.get("document_id")}
    test_ids = {r.get("case_id", "") for r in test_records if r.get("case_id")}
    overlap = kb_ids & test_ids
    if overlap:
        raise ValueError(f"Patient leakage detected across KB and test set: {len(overlap)} overlapping IDs (e.g., {sorted(overlap)[:5]})")
    return 0
