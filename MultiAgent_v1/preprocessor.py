"""Deterministic SOAP S+O preprocessor matching Khoi's fine-tuning format."""

import json
from typing import Any, Dict, List, Optional, Set

from config import canonical_disease
from interfaces import Preprocessor
from schemas import CaseInput


SUBJECTIVE_KEYS = (
    "chief_complaint",
    "history_of_present_illness",
    "past_medical_history",
    "review_of_systems",
)

OBJECTIVE_KEYS = (
    "physical_examination",
    "routine_investigations",
    "advanced_workup",
)


def format_soap_presentation(soap_note: Dict[str, Any]) -> str:
    """Concatenate Subjective and Objective fields into clean prose without headers.

    Matches `finetune/dataset_loader.py:format_soap_presentation` on origin/finetune
    so Llama-3.2-3B final_adapter sees the exact input distribution it was trained on.
    """
    if not isinstance(soap_note, dict):
        return ""

    subj = soap_note.get("subjective") or {}
    obj = soap_note.get("objective") or {}
    parts: List[str] = []

    if isinstance(subj, dict):
        for key in SUBJECTIVE_KEYS:
            val = subj.get(key)
            if val is not None and str(val).strip():
                parts.append(str(val).strip())

    if isinstance(obj, dict):
        for key in OBJECTIVE_KEYS:
            val = obj.get(key)
            if val is not None and str(val).strip():
                parts.append(str(val).strip())

    return "\n\n".join(parts)


class SoapPreprocessor(Preprocessor):
    """Converts raw v3 JSONL records into leakage-free CaseInput objects."""

    def process(self, record: Dict[str, Any]) -> Optional[CaseInput]:
        if not isinstance(record, dict):
            return None

        soap_note = record.get("soap_note") or record.get("clinical_soap") or {}
        clinical_presentation = record.get("clinical_presentation")
        if not clinical_presentation:
            clinical_presentation = format_soap_presentation(soap_note)
        clinical_presentation = str(clinical_presentation or "").strip()
        if not clinical_presentation:
            return None

        case_id = str(record.get("case_id") or record.get("document_id") or "").strip()
        pair_id = str(record.get("pair_id") or case_id).strip()
        gt_label = str(record.get("clinical_label") or "").strip().upper()
        gt_disease = canonical_disease(record.get("target_disease", ""))

        gt_assessment = ""
        if isinstance(soap_note, dict):
            ap = soap_note.get("assessment_and_plan") or {}
            if isinstance(ap, dict):
                gt_assessment = str(ap.get("assessment_and_confirmation") or "").strip()

        return CaseInput(
            pair_id=pair_id,
            case_id=case_id,
            clinical_presentation=clinical_presentation,
            ground_truth_label=gt_label,
            ground_truth_disease=gt_disease,
            ground_truth_assessment=gt_assessment,
            quality_ranking_score=record.get("quality_ranking_score"),
        )


def load_test_cases(
    test_path: str,
    preprocessor: Preprocessor,
    excluded_case_ids: Optional[Set[str]] = None,
    only_positive: bool = False,
    max_cases: Optional[int] = None,
) -> List[CaseInput]:
    """Load and pre-process JSONL test records with optional zero-leakage filtering."""
    excluded = excluded_case_ids or set()
    cases: List[CaseInput] = []

    with open(test_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            record = json.loads(line_str)
            case = preprocessor.process(record)
            if case is None:
                continue
            if case.case_id in excluded:
                continue
            if only_positive and case.ground_truth_label != "POSITIVE":
                continue
            cases.append(case)
            if max_cases is not None and len(cases) >= max_cases:
                break

    return cases
