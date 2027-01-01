"""Clinical prompt builders, ChatML message helpers, and 5-section JSON output serializers."""

import json
import os
import re
from typing import Any, Dict, List, Optional, Union

from core.config import DEFAULT_PROMPT_SCHEMA_FILE

DEFAULT_QUESTION_OPEN = "Which diseases is the patient positive?"

_FALLBACK_SYSTEM_PROMPT = (
    "You are an expert clinical diagnostic reasoning agent.\n"
    "Given a pre-confirmatory patient presentation, produce a structured clinical assessment using ONLY facts explicitly stated in the patient record.\n\n"
    "Follow this exact 4-step clinical framework inside a single JSON object:\n"
    "1. [cpa_slr & problem_representation]:\n"
    "   - Extract `timeline`, `symptoms_and_signs`, `location_and_travel`, `risk_factors_and_chronic_history`, and explicit `unknown_items`.\n"
    "   - Write a 1-sentence `problem_representation` using clinical semantic qualifiers (age/host, onset/tempo, syndrome, key exposures).\n"
    "2. [differential]:\n"
    "   - Maintain competing hypotheses across `likely`, `less_likely`, and `must_not_miss` (life-threatening conditions or dangerous mimics).\n"
    "   - Build `evidence_matrix` using polarity:\n"
    "     * `+`: Supports diagnosis (MUST include verbatim `quote` copied from the patient record).\n"
    "     * `-`: Argues against diagnosis (MUST include verbatim `quote` copied from the patient record).\n"
    "     * `=`: Equivocal / non-discriminating across candidates.\n"
    "     * `?`: Missing / not yet assessed (`quote` must be `\"\"`). NEVER treat `?` as `-`.\n"
    "   - Check relevant clinical axes: enabling conditions/exposures, clinical temporality, typical/distinguishing syndrome, pre-confirmatory labs/imaging, false-positive traps, and red flags.\n"
    "3. [unexplained_check]:\n"
    "   - Compare `abnormal_findings` in the record against `accounted_findings` explained by your leading hypothesis, and list remaining `unexplained_findings`.\n"
    "   - If major abnormal findings remain unexplained, consider co-infection or an alternative diagnosis before finalizing.\n"
    "4. [decision]:\n"
    "   - Output ranked free-text `working_diagnoses` (open-world; include co-infections or concurrent etiologies when needed to explain all findings, consistent with `differential.likely` / `differential.must_not_miss`).\n"
    "   - Set `data_sufficiency`: `\"sufficient\"` if enough clues exist to propose working diagnoses, else `\"insufficient_data\"` (with `working_diagnoses = []`).\n"
    "   - Set `uncertainty` (`\"low\" | \"moderate\" | \"high\"`): pre-confirmatory records without definitive testing should generally be `\"moderate\"` or `\"high\"` unless pathognomonic evidence is already present.\n\n"
    "Strict Epistemic Rules:\n"
    "- Absence of a test or finding in the record is NOT a negative result: NEVER write \"no X test\" or \"X negative\" unless explicitly stated.\n"
    "- NEVER fabricate confirmatory test results, microbial species, biopsy findings, probabilities, or treatment outcomes absent from the patient record.\n"
    "- Output strictly valid JSON matching the required schema (no extra text)."
)

_FALLBACK_JSON_SCHEMA: Dict[str, Any] = {
    "additionalProperties": False,
    "properties": {
        "cpa_slr": {
            "additionalProperties": False,
            "properties": {
                "timeline": {"type": "string"},
                "symptoms_and_signs": {"items": {"type": "string"}, "type": "array"},
                "location_and_travel": {"items": {"type": "string"}, "type": "array"},
                "risk_factors_and_chronic_history": {"items": {"type": "string"}, "type": "array"},
                "unknown_items": {"items": {"type": "string"}, "type": "array"},
            },
            "required": [
                "timeline",
                "symptoms_and_signs",
                "location_and_travel",
                "risk_factors_and_chronic_history",
                "unknown_items",
            ],
            "type": "object",
        },
        "problem_representation": {"type": "string"},
        "differential": {
            "additionalProperties": False,
            "properties": {
                "likely": {"items": {"type": "string"}, "type": "array"},
                "less_likely": {"items": {"type": "string"}, "type": "array"},
                "must_not_miss": {"items": {"type": "string"}, "type": "array"},
                "evidence_matrix": {
                    "items": {
                        "additionalProperties": False,
                        "properties": {
                            "disease_name": {"type": "string"},
                            "findings": {
                                "items": {
                                    "additionalProperties": False,
                                    "properties": {
                                        "polarity": {"enum": ["+", "-", "=", "?"], "type": "string"},
                                        "claim": {"type": "string"},
                                        "quote": {"type": "string"},
                                    },
                                    "required": ["polarity", "claim", "quote"],
                                    "type": "object",
                                },
                                "type": "array",
                            },
                        },
                        "required": ["disease_name", "findings"],
                        "type": "object",
                    },
                    "type": "array",
                },
            },
            "type": "object",
            "required": ["likely", "less_likely", "must_not_miss", "evidence_matrix"],
        },
        "unexplained_check": {
            "additionalProperties": False,
            "properties": {
                "abnormal_findings": {"items": {"type": "string"}, "type": "array"},
                "accounted_findings": {"items": {"type": "string"}, "type": "array"},
                "unexplained_findings": {"items": {"type": "string"}, "type": "array"},
            },
            "type": "object",
            "required": ["abnormal_findings", "accounted_findings", "unexplained_findings"],
        },
        "decision": {
            "additionalProperties": False,
            "properties": {
                "working_diagnoses": {"items": {"type": "string"}, "type": "array"},
                "data_sufficiency": {"enum": ["sufficient", "insufficient_data"], "type": "string"},
                "uncertainty": {"enum": ["low", "moderate", "high"], "type": "string"},
                "rationale": {"type": "string"},
            },
            "required": ["working_diagnoses", "data_sufficiency", "uncertainty", "rationale"],
            "type": "object",
        },
    },
    "required": [
        "cpa_slr",
        "problem_representation",
        "differential",
        "unexplained_check",
        "decision",
    ],
    "type": "object",
}


def load_student_prompt_spec(schema_path: str = DEFAULT_PROMPT_SCHEMA_FILE) -> Dict[str, Any]:
    """Loads `student_prompt` specification from `student_prompt_and_schema.json` with fallback."""
    if schema_path and os.path.isfile(schema_path):
        try:
            with open(schema_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            spec = data.get("student_prompt")
            if isinstance(spec, dict) and spec.get("system_prompt") and spec.get("json_schema_openai"):
                return spec
        except Exception:
            pass
    return {
        "system_prompt": _FALLBACK_SYSTEM_PROMPT,
        "user_prompt_template": "[PATIENT_RECORD]\n{input}\n\nRespond strictly with one JSON object matching the required schema.",
        "target_serialization": "json.dumps(row['output'], ensure_ascii=False)",
        "json_schema_openai": _FALLBACK_JSON_SCHEMA,
    }


_STUDENT_SPEC = load_student_prompt_spec()
DEFAULT_SYSTEM_PROMPT: str = _STUDENT_SPEC["system_prompt"]
DEFAULT_JSON_SCHEMA: Dict[str, Any] = _STUDENT_SPEC["json_schema_openai"]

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
    """
    Legacy helper: concatenates Subjective and Objective clinical fields in clinical order
    into clean prose without section headers or field prefixes.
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


def format_clinical_prompt(
    clinical_findings: str,
    retrieved_context: Optional[str] = None,
) -> str:
    """
    Builds the 4-field user prompt wrapping the raw pre-confirmatory patient record
    and optional retrieved reference context (omitted when empty/None).
    """
    patient_text = str(clinical_findings or "").strip()
    ctx_text = str(retrieved_context or "").strip()

    if ctx_text:
        return (
            f"[PATIENT_RECORD]\n"
            f"{patient_text}\n\n"
            f"[RETRIEVED_REFERENCE_CONTEXT]\n"
            f"The excerpts below come from different historical cases and may contain unrelated diseases or distractors.\n"
            f"Base your diagnosis and all verbatim `quote` fields strictly on [PATIENT_RECORD] above.\n"
            f"{ctx_text}\n\n"
            f"Respond strictly with one JSON object matching the required schema."
        )

    return (
        f"[PATIENT_RECORD]\n"
        f"{patient_text}\n\n"
        f"Respond strictly with one JSON object matching the required schema."
    )


def serialize_clinical_output(output_obj: Union[Dict[str, Any], str]) -> str:
    """Serializes the 5-section clinical assessment dict as compact UTF-8 JSON."""
    if isinstance(output_obj, dict):
        return json.dumps(output_obj, ensure_ascii=False)
    return str(output_obj or "").strip()


def build_clinical_messages(
    clinical_findings: str,
    retrieved_context: Optional[str] = None,
    system_prompt: Optional[str] = None,
    target_output: Optional[Union[Dict[str, Any], str]] = None,
) -> List[Dict[str, str]]:
    """Constructs ChatML messages for SFT, RAFT, DPO, and inference (static; no live RAG)."""
    sys_prompt = system_prompt if system_prompt is not None else DEFAULT_SYSTEM_PROMPT
    user_prompt = format_clinical_prompt(
        clinical_findings=clinical_findings,
        retrieved_context=retrieved_context,
    )
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_prompt},
    ]
    if target_output is not None:
        messages.append({
            "role": "assistant",
            "content": serialize_clinical_output(target_output),
        })
    return messages


def format_positive_diseases_prompt(
    clinical_findings: str,
    question_text: Optional[str] = None,
    target_disease: Optional[str] = None,
    include_candidate_hint: bool = False,
    retrieved_context: Optional[str] = None,
) -> str:
    """
    Backwards-compatible alias for `format_clinical_prompt()`.
    Ignores legacy closed-set `question_text` / `target_disease` hints in 4-field mode.
    """
    _ = (question_text, target_disease, include_candidate_hint)
    return format_clinical_prompt(
        clinical_findings=clinical_findings,
        retrieved_context=retrieved_context,
    )


def format_prompt(
    candidate_disease: str = "",
    claims: Optional[Union[List[Dict[str, Any]], str]] = None,
    question_text: Optional[str] = None,
    clinical_presentation: Optional[str] = None,
    include_candidate_hint: bool = False,
    retrieved_context: Optional[str] = None,
) -> str:
    """High-level prompt builder accepting either `clinical_presentation` or legacy `claims`."""
    _ = (candidate_disease, question_text, include_candidate_hint)
    if clinical_presentation:
        findings_text = clinical_presentation
    elif isinstance(claims, str):
        findings_text = claims
    elif isinstance(claims, list):
        findings_text = "\n".join(c.get("text", "") for c in claims if isinstance(c, dict) and c.get("text"))
    else:
        findings_text = ""

    return format_clinical_prompt(
        clinical_findings=findings_text,
        retrieved_context=retrieved_context,
    )


def format_target_output(
    output_or_label: Union[Dict[str, Any], str],
    target_disease: Optional[str] = None,
    assessment: Optional[str] = None,
) -> str:
    """
    Formats the ground-truth completion:
    - If passed a 5-section dict (or single string), serializes as compact JSON.
    - If passed legacy 3-part arguments `(clinical_label, target_disease, assessment)`,
      formats the legacy 3-part string for backwards compatibility.
    """
    if isinstance(output_or_label, dict) or (target_disease is None and assessment is None):
        return serialize_clinical_output(output_or_label)
    return (
        f"Clinical Label: {output_or_label}\n"
        f"Target Disease: {target_disease}\n"
        f"Assessment & Confirmation: {assessment}"
    )


def extract_claims_from_presentation(clinical_presentation: str) -> List[Dict[str, str]]:
    """
    Extracts atomic clinical sentences/statements from the clinical presentation prose.
    """
    claims: List[Dict[str, str]] = []
    if not clinical_presentation or not str(clinical_presentation).strip():
        return claims

    for paragraph in str(clinical_presentation).splitlines():
        paragraph = paragraph.strip()
        if not paragraph or paragraph in ("[SUBJECTIVE]", "[OBJECTIVE]"):
            continue
        if paragraph.startswith("- "):
            paragraph = paragraph[2:].strip()
            if ":" in paragraph:
                paragraph = paragraph.split(":", 1)[1].strip()
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", paragraph)
        for sent in sentences:
            cleaned = sent.strip()
            if len(cleaned) > 3:
                claims.append({"text": cleaned, "source": "record"})
    return claims
