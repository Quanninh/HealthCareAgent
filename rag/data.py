"""Shared data loading, SOAP S+O formatting, and 21-disease pool normalization for RAG baselines."""

import json
import os
import re
from typing import Iterable, List, Optional, Sequence, Set, Union

import pandas as pd

DISEASE_POOL: List[str] = [
    "Aspergillosis", "Brucellosis", "Cholera", "COVID-19", "Cryptococcosis",
    "Cytomegalovirus", "Dengue", "Ebola Filovirus", "Echinococcosis",
    "Histoplasmosis", "HIV AIDS", "Leishmaniasis", "Leprosy", "Malaria",
    "Neurocysticercosis", "Nocardiosis", "Pneumocystis", "Rabies",
    "Syphilis", "Tuberculosis", "Yellow Fever",
]


def norm_disease(name: str) -> str:
    """Normalize disease names consistently across KB, test set, and predictions."""
    if not name:
        return ""
    cleaned = re.sub(r"[`*_.,;:]", " ", str(name)).replace("-", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    cleaned = re.sub(r"^confirmed\s+", "", cleaned)
    if "out of scope" in cleaned or cleaned == "oos":
        return "out of scope"
    return cleaned


POOL_NORM_MAP = {norm_disease(d): d for d in DISEASE_POOL}
POOL_NORM_MAP["out of scope"] = "OUT_OF_SCOPE"


def canonical_disease(name: str) -> str:
    return POOL_NORM_MAP.get(norm_disease(name), str(name).strip())


def normalize_predicted_to_pool(predicted_disease: str) -> str:
    """Map detailed predicted variants to a canonical pool disease when unambiguous."""
    pred_norm = norm_disease(predicted_disease)
    if pred_norm in POOL_NORM_MAP:
        return pred_norm
    matches = [
        pool_key for pool_key in POOL_NORM_MAP
        if pool_key != "out of scope" and re.search(r"\b" + re.escape(pool_key) + r"\b", pred_norm)
    ]
    return matches[0] if len(matches) == 1 else pred_norm


def check_prediction_correct(
    predicted_disease: str,
    true_target: Union[str, Iterable[str]],
) -> bool:
    pred_norm = normalize_predicted_to_pool(predicted_disease)
    if isinstance(true_target, (list, tuple, set)):
        return pred_norm in {norm_disease(d) for d in true_target}
    return pred_norm == norm_disease(true_target)


def extract_so_text(soap_note: Optional[dict]) -> str:
    """Extract only Subjective and Objective sections as model input."""
    if not soap_note:
        return ""
    sections: List[str] = []
    for key, header in (("subjective", "SUBJECTIVE"), ("objective", "OBJECTIVE")):
        section_dict = soap_note.get(key)
        if not section_dict:
            continue
        lines = [
            f"{field.replace('_', ' ').title()}: {val}"
            for field, val in section_dict.items()
            if val
        ]
        if lines:
            sections.append(f"[{header}]\n" + "\n".join(lines))
    return "\n\n".join(sections).strip()


def resolve_file_path(candidate_paths: Sequence[Optional[str]], description: str) -> str:
    for path in candidate_paths:
        if path and os.path.isfile(path):
            return path
    raise FileNotFoundError(f"Could not find '{description}'.")


def load_knowledge_base(kb_path: str) -> pd.DataFrame:
    cases = []
    with open(kb_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            data = json.loads(line_str)
            text_to_chunk = (data.get("retrieval_context") or "").strip()
            if not text_to_chunk:
                continue
            doc_id = (data.get("document_id") or "").strip()
            target_disease = canonical_disease(data.get("target_disease", ""))
            pair_id = data.get("pair_id") or f"{doc_id}::{target_disease}"
            cases.append({
                "case_id": doc_id,
                "pair_id": pair_id,
                "disease": target_disease,
                "clinical_label": (data.get("clinical_label") or "").strip().upper(),
                "text_to_chunk": text_to_chunk,
                "gold_diagnosis": (data.get("gold_diagnosis") or "").strip(),
            })
    return pd.DataFrame(cases)


def load_test_set(
    test_path: str,
    kb_case_ids: Optional[Set[str]] = None,
    only_positive: bool = False,
    max_cases: Optional[int] = None,
) -> pd.DataFrame:
    eval_records = []
    skipped_leakage = 0
    skipped_non_positive = 0
    skipped_no_soap = 0
    kb_ids = kb_case_ids or set()

    with open(test_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            data = json.loads(line_str)
            case_id = (data.get("case_id") or data.get("document_id") or "").strip()
            if case_id in kb_ids:
                skipped_leakage += 1
                continue

            clinical_label = (data.get("clinical_label") or "").strip().upper()
            if only_positive and clinical_label != "POSITIVE":
                skipped_non_positive += 1
                continue

            soap_note = data.get("soap_note") or {}
            so_text = extract_so_text(soap_note)
            if not so_text:
                skipped_no_soap += 1
                continue

            pair_id = (data.get("pair_id") or case_id).strip()
            target_disease = canonical_disease(data.get("target_disease", ""))
            raw_diags = data.get("diagnoses") or []

            if raw_diags:
                diagnoses = [canonical_disease(d) for d in raw_diags if str(d).strip()]
            elif clinical_label == "POSITIVE" and target_disease:
                diagnoses = [target_disease]
            else:
                diagnoses = ["OUT_OF_SCOPE"]

            plan = soap_note.get("assessment_and_plan") or {}
            reasoning = (plan.get("assessment_and_confirmation") or "").strip() if isinstance(plan, dict) else ""
            gt_display = ", ".join(diagnoses)
            reference = f"DIAGNOSIS: {gt_display}\nREASONING: {reasoning}" if reasoning else f"DIAGNOSIS: {gt_display}"

            eval_records.append({
                "pair_id": pair_id,
                "case_id": case_id,
                "clinical_label": clinical_label or ("POSITIVE" if gt_display != "OUT_OF_SCOPE" else "NEGATIVE"),
                "target_disease": target_disease or gt_display,
                "diagnoses": diagnoses,
                "ground_truth": gt_display,
                "ground_truth_reasoning": reasoning,
                "input_text": so_text,
                "reference": reference,
            })

    df_eval = pd.DataFrame(eval_records)
    print(
        f"[FILTER] Skipped {skipped_leakage} KB-overlap, {skipped_non_positive} non-POSITIVE, "
        f"and {skipped_no_soap} missing SOAP S+O."
    )
    if len(df_eval) == 0:
        raise ValueError("No valid evaluation records found.")
    if max_cases is not None and max_cases < len(df_eval):
        df_eval = df_eval.sample(n=max_cases, random_state=42).reset_index(drop=True)
        print(f"[PILOT] Subsampled {len(df_eval)} records.")
    return df_eval
