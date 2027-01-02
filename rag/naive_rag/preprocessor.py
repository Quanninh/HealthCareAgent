"""Deterministic SOAP S+O preprocessor aligned with `core/dataset.py`."""

import json
from typing import Any, Dict, List, Optional, Set

from config import canonical_disease
from interfaces import Preprocessor, TestCase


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

    Matches `core/prompts.py:format_soap_presentation` so Base, NaiveRAG, SFT,
    and MultiAgent all receive the exact same input distribution.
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
    """Converts raw v3 JSONL records into leakage-free TestCase objects."""

    def process(self, record: Dict[str, Any]) -> Optional[TestCase]:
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
        clinical_label = str(record.get("clinical_label") or "").strip().upper()
        target_disease = canonical_disease(record.get("target_disease", ""))

        assessment = ""
        if isinstance(soap_note, dict):
            ap = soap_note.get("assessment_and_plan") or {}
            if isinstance(ap, dict):
                assessment = str(ap.get("assessment_and_confirmation") or "").strip()

        target_output = (
            f"Clinical Label: {clinical_label}\n"
            f"Target Disease: {target_disease}\n"
            f"Assessment & Confirmation: {assessment}"
        )

        return TestCase(
            pair_id=pair_id,
            case_id=case_id,
            clinical_presentation=clinical_presentation,
            clinical_label=clinical_label,
            target_disease=target_disease,
            assessment_and_confirmation=assessment,
            target_output=target_output,
        )


def load_test_cases(
    test_path: str,
    preprocessor: Preprocessor,
    excluded_case_ids: Optional[Set[str]] = None,
    only_positive: bool = False,
) -> List[TestCase]:
    """Load and pre-process JSONL test records with optional zero-leakage filtering."""
    excluded = excluded_case_ids or set()
    cases: List[TestCase] = []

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
            if only_positive and case.clinical_label != "POSITIVE":
                continue
            cases.append(case)

    return cases
