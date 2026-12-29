"""Clinical prompt builders, SOAP presentation formatters, and 3-part target formatters."""

import re
from typing import Any, Dict, List, Optional, Union

DEFAULT_QUESTION_OPEN = "Which diseases is the patient positive?"

DEFAULT_SYSTEM_PROMPT = (
    "You are an expert infectious disease clinician and diagnostic adjudicator. "
    "Evaluate the patient's clinical presentation (history, physical examination, "
    "and diagnostic workup) to determine whether the target disease is confirmed "
    "(POSITIVE) or ruled out (NEGATIVE), establish the definitive diagnosis, cite "
    "confirmatory microbiological or clinical evidence, explain differential diagnoses "
    "ruled out, and summarize the management plan and clinical outcome.\n"
    "Respond strictly using this 3-part format:\n"
    "Clinical Label: <POSITIVE or NEGATIVE>\n"
    "Target Disease: <Confirmed or ruled-out disease>\n"
    "Assessment & Confirmation: <Definitive diagnosis, confirmatory evidence, differentials ruled out, and management/outcome>"
)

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
    Concatenates Subjective and Objective clinical fields in clinical order
    into clean prose WITHOUT section headers ([SUBJECTIVE], [OBJECTIVE]) or
    field prefixes (- Chief Complaint:, - Physical Examination:, etc.).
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


def format_positive_diseases_prompt(
    clinical_findings: str,
    question_text: Optional[str] = None,
    target_disease: Optional[str] = None,
    include_candidate_hint: bool = False,
    retrieved_context: Optional[str] = None,
) -> str:
    """
    Constructs the clinical evaluation user prompt for the concatenated presentation
    and instructs the model to produce the 3-part output format.
    """
    use_hint = bool(include_candidate_hint and target_disease)
    if question_text is None:
        if use_hint:
            question_text = f"Is the patient POSITIVE or NEGATIVE for {target_disease}?"
        else:
            question_text = DEFAULT_QUESTION_OPEN

    hint_line = f"Candidate Target Disease: {target_disease}\n\n" if use_hint else ""
    context_block = ""
    if retrieved_context and str(retrieved_context).strip():
        context_block = (
            "Retrieved Reference Context (from Clinical Knowledge Base):\n"
            "Use the following retrieved reference knowledge only as supporting clinical background. "
            "Prioritize the current patient's objective findings and confirm a disease only when "
            "the patient's own presentation and workup support it (rule out if contradicted or unsupported).\n"
            f"{str(retrieved_context).strip()}\n\n"
        )

    return (
        f"Instruction: Evaluate the clinical presentation below and answer the question: {question_text}\n"
        f"Provide your response in the exact 3-part format:\n"
        f"Clinical Label: POSITIVE or NEGATIVE\n"
        f"Target Disease: <Confirmed or Evaluated Disease>\n"
        f"Assessment & Confirmation: Definitive diagnosis, confirmatory evidence, differential diagnoses ruled out, and management/outcome.\n\n"
        f"{hint_line}"
        f"{context_block}"
        f"Clinical Presentation:\n{clinical_findings}\n\n"
        f"Question: {question_text}"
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
    if clinical_presentation:
        findings_text = clinical_presentation
    elif isinstance(claims, str):
        findings_text = claims
    elif isinstance(claims, list):
        findings_text = "\n".join(c.get("text", "") for c in claims if isinstance(c, dict) and c.get("text"))
    else:
        findings_text = ""

    return format_positive_diseases_prompt(
        clinical_findings=findings_text,
        question_text=question_text,
        target_disease=candidate_disease,
        include_candidate_hint=include_candidate_hint,
        retrieved_context=retrieved_context,
    )


def format_target_output(clinical_label: str, target_disease: str, assessment: str) -> str:
    """Formats the standardized 3-part ground truth target completion."""
    return (
        f"Clinical Label: {clinical_label}\n"
        f"Target Disease: {target_disease}\n"
        f"Assessment & Confirmation: {assessment}"
    )


def extract_claims_from_presentation(clinical_presentation: str) -> List[Dict[str, str]]:
    """
    Extracts atomic clinical sentences/statements from the concatenated clinical
    presentation prose (splitting by newlines and sentence boundaries).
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
                claims.append({"text": cleaned, "source": "soap"})
    return claims
