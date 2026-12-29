"""LightRAG clinical knowledge base indexing, loading, and benchmark data loaders."""

import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import DEFAULT_KB_FILE, DEFAULT_TEST_FILE
from rag.data import DISEASE_POOL, canonical_disease
from rag.lightrag.model_manager import SequentialModelManager

DEFAULT_LIGHTRAG_WORKING_DIR = Path("lightrag_rag_kb_wd")

CLINICAL_SYSTEM_PROMPT = f"""You are an expert Infectious Disease Specialist and Clinical Diagnostic AI.
Your objective is to analyze a patient's clinical presentation structured in SOAP format alongside retrieved reference case reports, and determine the single most likely definitive diagnosis.

### CONSTRAINED CANDIDATE POOL:
You MUST classify the patient's illness STRICTLY into one of the following 21 target diseases:
{", ".join(DISEASE_POOL)}
or output OUT_OF_SCOPE if none of the 21 diseases apply.

### CLINICAL INSTRUCTIONS:
1. Rely primarily on objective laboratory evidence, clinical signs, and epidemiological history provided in the presentation.
2. Cross-reference the patient's presentation with the provided REFERENCE CASES from the clinical knowledge base.
3. If multiple diseases share overlapping constitutional symptoms (e.g., acute fever, headache, thrombocytopenia), differentiate based on pathognomonic signs, geographical exposure, or specific diagnostic test patterns.

### MANDATORY RESPONSE FORMAT:
You MUST respond strictly in the following two-line structure without any additional preamble, markdown headers, or greetings:
DIAGNOSIS: <Exact Disease Name chosen strictly from the 21 target diseases or OUT_OF_SCOPE>
REASONING: <1-2 clear clinical sentences explaining why this diagnosis fits the patient's specific presentation and labs compared to reference cases>"""

CLINICAL_USER_QUERY_TEMPLATE = """=== CLINICAL KNOWLEDGE BASE (RETRIEVED REFERENCE CASES) ===
{context}

=== CURRENT PATIENT PRESENTATION (SOAP: SUBJECTIVE & OBJECTIVE) ===
{question}

Based on the patient's presentation and reference cases above, determine the definitive diagnosis from the 21 target diseases."""


def _configure_lightrag_prompts() -> None:
    """Applies the custom clinical prompt override on demand (not at import time)."""
    import lightrag.prompt

    clinical_query_prompt = (
        f"{CLINICAL_SYSTEM_PROMPT}\n\n"
        f"=== CLINICAL KNOWLEDGE BASE (RETRIEVED REFERENCE CASES) ===\n{{context_data}}\n"
    )
    lightrag.prompt.PROMPTS["rag_response"] = clinical_query_prompt
    lightrag.prompt.PROMPTS["naive_rag_response"] = clinical_query_prompt


def load_jsonl(file_path: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def load_rag_knowledge_base(kb_file: Path = Path(DEFAULT_KB_FILE)) -> List[Dict[str, Any]]:
    """Loads records from `dataset/rag_knowledge_base.jsonl` for LightRAG indexing."""
    print(f"Loading RAG knowledge base from {kb_file}...")
    records = load_jsonl(kb_file)
    unique_docs = len({r.get("document_id", "") for r in records if r.get("document_id")})
    label_counts = Counter(str(r.get("clinical_label", "UNKNOWN")).upper() for r in records)
    dis_counts = Counter(r.get("target_disease", "unknown") for r in records)
    print(
        f"  Loaded {len(records)} KB records ({unique_docs} unique document_ids): "
        f"{label_counts.get('POSITIVE', 0)} POSITIVE, {label_counts.get('NEGATIVE', 0)} NEGATIVE "
        f"across {len(dis_counts)} diseases."
    )
    return records


def load_test_benchmark(
    test_file: Path = Path(DEFAULT_TEST_FILE),
    positive_only: bool = False,
) -> List[Dict[str, Any]]:
    """Loads held-out test records from `dataset/test_benchmark.jsonl` without assessment leakage."""
    print(f"Loading test benchmark from {test_file}...")
    records = load_jsonl(test_file)
    formatted: List[Dict[str, Any]] = []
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
        })

    unique_cases = len({c["case_id"] for c in formatted if c["case_id"]})
    label_counts = Counter(c["clinical_label"] for c in formatted)
    filter_note = " [POSITIVE only]" if positive_only else ""
    print(
        f"  Loaded {len(formatted)} test benchmark records{filter_note} ({unique_cases} unique case_ids): "
        f"{label_counts.get('POSITIVE', 0)} POSITIVE, {label_counts.get('NEGATIVE', 0)} NEGATIVE."
    )
    return formatted


def _format_index_document(record: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    case_id = record.get("document_id") or record.get("case_id") or ""
    target_disease = record.get("target_disease", "")

    if "retrieval_context" in record:
        pair_id = str(record.get("pair_id") or f"{case_id}::{target_disease}").strip()
        clinical_label = str(record.get("clinical_label", "POSITIVE")).upper().strip()
        label_desc = (
            "POSITIVE (Confirmed)"
            if clinical_label == "POSITIVE"
            else "NEGATIVE (Ruled Out - see Definitive Diagnosis below)"
        )
        readable_disease = canonical_disease(target_disease)
        doc_content = (
            f"Document ID: {case_id}\n"
            f"Pair ID: {pair_id}\n"
            f"Evaluated Target Disease: {readable_disease} ({target_disease})\n"
            f"Target Disease Clinical Label: {label_desc}\n\n"
            f"--- Clinical Presentation & Workup ---\n"
            f"{record.get('retrieval_context', '').strip()}\n\n"
            f"--- Definitive Diagnosis & Plan ---\n"
            f"{record.get('gold_diagnosis', '').strip()}"
        )
        return doc_content, (pair_id or None)

    raw_text = record.get("raw_case_text", "").strip()
    doc_content = (
        f"Case ID: {case_id}\n"
        f"Confirmed Diagnosis: {target_disease}\n\n"
        f"Clinical Narrative:\n{raw_text}"
    )
    return doc_content, None


async def build_lightrag_index(
    cases_to_index: List[Dict[str, Any]],
    model_manager: SequentialModelManager,
    working_dir: Path = DEFAULT_LIGHTRAG_WORKING_DIR,
) -> Any:
    """Builds a LightRAG Knowledge Base from structured clinical KB records."""
    from lightrag import LightRAG
    from lightrag.utils import EmbeddingFunc

    _configure_lightrag_prompts()
    working_dir.mkdir(parents=True, exist_ok=True)
    model_manager.load_generator()

    rag = LightRAG(
        working_dir=str(working_dir),
        llm_model_func=model_manager.generate_async,
        embedding_func=EmbeddingFunc(
            embedding_dim=384, max_token_size=512, func=model_manager.embed_async
        ),
    )
    await rag.initialize_storages()

    print(f"\n==================== Building LightRAG Index ({len(cases_to_index)} Cases) ====================")
    for i, c in enumerate(cases_to_index, start=1):
        doc_content, insert_id = _format_index_document(c)
        if not doc_content.strip():
            continue
        if insert_id:
            await rag.ainsert(doc_content, ids=insert_id)
        else:
            await rag.ainsert(doc_content)
        if i % 10 == 0 or i == len(cases_to_index):
            print(f"  [Index Progress] Indexed {i}/{len(cases_to_index)} case reports", flush=True)

    if hasattr(rag, "finalize_storages"):
        await rag.finalize_storages()
    print(f"=== LightRAG Knowledge Base indexing completed at {working_dir} ===\n")
    return rag


async def load_existing_rag(
    model_manager: SequentialModelManager,
    working_dir: Path = DEFAULT_LIGHTRAG_WORKING_DIR,
) -> Any:
    """Loads an existing LightRAG index from disk."""
    from lightrag import LightRAG
    from lightrag.utils import EmbeddingFunc

    _configure_lightrag_prompts()
    if not (working_dir / "vdb_chunks.json").exists():
        raise FileNotFoundError(
            f"LightRAG working directory {working_dir} does not contain 'vdb_chunks.json'. "
            f"Run indexing first: python -m rag.lightrag.cli --mode index"
        )
    rag = LightRAG(
        working_dir=str(working_dir),
        llm_model_func=model_manager.generate_async,
        embedding_func=EmbeddingFunc(
            embedding_dim=384, max_token_size=512, func=model_manager.embed_async
        ),
    )
    await rag.initialize_storages()
    return rag
