"""Stream 2 (Clinical Logic) of the Dual-Stream SLM-E evaluator."""

from dataclasses import dataclass, field
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from config import DISEASE_POOL
from schemas import CaseInput, GeneratorOutput, RetrievedChunk


VALID_DIFFERENTIAL_QUALITIES = {"COMPLETE", "PARTIAL", "MISSING"}
VALID_SEVERITIES = {"high", "medium", "low"}


@dataclass
class Stream2Result:
    """Structured output of Stream 2 (Clinical Logic & Safety Review)."""

    inter_disease_valid: bool
    constraint_violations: List[str] = field(default_factory=list)
    contraindications: List[str] = field(default_factory=list)
    safety_flag: bool = False
    safety_reason: str = ""
    differential_quality: str = "MISSING"
    missing_differentials: List[str] = field(default_factory=list)
    localized_errors: List[Dict[str, Any]] = field(default_factory=list)
    required_evidence: List[str] = field(default_factory=list)
    confidence: float = 0.0
    raw_output: str = ""


def extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """Extract the first valid JSON object from fenced code blocks or raw text."""
    if not raw_text or not isinstance(raw_text, str):
        return None

    stripped = raw_text.strip()
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # Check fenced markdown code blocks first (```json ... ``` or ``` ... ```)
    fence_pattern = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
    for match in fence_pattern.finditer(stripped):
        candidate = match.group(1).strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    # Fallback: scan for balanced JSON object substrings using raw_decode
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(stripped):
        if ch != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(stripped, idx)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    return None


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _as_str_list(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    result: List[str] = []
    for item in value:
        text = str(item).strip()
        if text:
            result.append(text)
    return result


def _clamp_confidence(value: Any, default: float = 0.0) -> float:
    try:
        score = float(value)
    except (TypeError, ValueError):
        score = default
    return max(0.0, min(1.0, score))


def _normalize_differential_quality(value: Any) -> str:
    if isinstance(value, str):
        normalized = value.strip().upper()
        if normalized in VALID_DIFFERENTIAL_QUALITIES:
            return normalized
    return "MISSING"


def _normalize_localized_errors(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    normalized: List[Dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        claim_id = str(item.get("claim_id") or "HEADER").strip() or "HEADER"
        error_type = str(item.get("error_type") or "clinical_logic_error").strip() or "clinical_logic_error"
        severity = str(item.get("severity") or "medium").strip().lower()
        if severity not in VALID_SEVERITIES:
            severity = "medium"
        reason = str(item.get("reason") or "").strip()
        normalized.append(
            {
                "claim_id": claim_id,
                "stream": "clinical_logic",
                "error_type": error_type,
                "severity": severity,
                "reason": reason,
            }
        )
    return normalized


class ClinicalLogicStream:
    """Stream 2 evaluator verifying clinical logic, constraints, safety, and differentials."""

    def __init__(self, llm_call: Callable[[str, str], str]) -> None:
        self.llm_call = llm_call

    def build_prompts(
        self,
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
        generator_output: GeneratorOutput,
    ) -> Tuple[str, str]:
        """Construct (system_prompt, user_prompt) for clinical logic & safety review."""
        disease_pool_str = ", ".join(DISEASE_POOL)

        system_prompt = (
            "You are an independent senior infectious-disease clinical logic and patient-safety reviewer "
            "evaluating a candidate diagnostic assessment produced by another model.\n"
            "Output ONLY a single valid JSON object with no markdown prose outside the JSON.\n\n"
            f"Target 21-disease pool: {disease_pool_str}.\n"
            "Conditions outside this 21-disease pool must be classified as OUT_OF_SCOPE.\n\n"
            "Evaluate the candidate assessment across all four clinical logic dimensions:\n"
            "1. Inter-disease constraints & pathological compatibility: Check mutual exclusivity, "
            "pathophysiological compatibility with the patient's presentation/demographics/immunostatus, "
            "and consistency between the predicted label (POSITIVE vs OUT_OF_SCOPE) and candidate disease "
            "relative to the 21-disease pool.\n"
            "2. Contraindications: Identify any diagnostic procedures or management/treatment recommendations "
            "that are contraindicated given the patient's history, comorbidities, labs, or medications.\n"
            "3. Risk & time-critical safety flag: Set safety_flag=true if a misdiagnosis, delayed workup, "
            "missed urgent/life-threatening condition (e.g., sepsis, meningitis, septic shock, acute "
            "respiratory failure, hemorrhagic fever, rabies), or inappropriate toxic therapy carries high "
            "clinical harm. Explain concisely in safety_reason.\n"
            "4. Differential completeness: Rate differential_quality as 'COMPLETE', 'PARTIAL', or 'MISSING' "
            "based on whether clinically relevant competing diagnoses were appropriately considered or ruled out, "
            "and list ONLY clinically plausible omitted diagnoses for this specific patient's presentation in "
            "missing_differentials (do NOT list unrelated diseases such as Ebola Filovirus or Yellow Fever "
            "without matching clinical/epidemiological clues).\n\n"
            "5. Confidence calibration rubric (NEVER leave confidence at placeholder 0.0 unless severe violation):\n"
            "- 0.85 to 1.0: Sound clinical logic, no contraindications/safety risk, adequate differential.\n"
            "- 0.50 to 0.75: Minor omissions (e.g., partial differential) but no major logic/safety violation.\n"
            "- 0.05 to 0.35: Clear constraint violation, contraindication, or serious safety risk.\n\n"
            "Tie every clinical logic or safety error in localized_errors to a specific claim_id "
            "('C1', 'C2', ..., or 'DIFFERENTIAL' / 'HEADER').\n\n"
            "Return strictly this JSON schema:\n"
            "{\n"
            '  "inter_disease_valid": true,\n'
            '  "constraint_violations": ["string"],\n'
            '  "contraindications": ["string"],\n'
            '  "safety_flag": false,\n'
            '  "safety_reason": "string",\n'
            '  "differential_quality": "COMPLETE | PARTIAL | MISSING",\n'
            '  "missing_differentials": ["string"],\n'
            '  "localized_errors": [\n'
            "    {\n"
            '      "claim_id": "C1 | C2 | DIFFERENTIAL | HEADER",\n'
            '      "stream": "clinical_logic",\n'
            '      "error_type": "string",\n'
            '      "severity": "high | medium | low",\n'
            '      "reason": "string"\n'
            "    }\n"
            "  ],\n"
            '  "required_evidence": ["string"],\n'
            '  "confidence": 0.75\n'
            "}"
        )

        if retrieved_chunks:
            chunks_block = "\n\n".join(
                chunk.format_for_prompt(rank=idx)
                for idx, chunk in enumerate(retrieved_chunks, start=1)
            )
        else:
            chunks_block = "(No reference cases retrieved.)"

        if generator_output.trace:
            claims_block = "\n".join(
                f"- {claim.claim_id}: {claim.text}" for claim in generator_output.trace
            )
        else:
            claims_block = "(No atomic claims parsed; reference 'HEADER' or 'DIFFERENTIAL'.)"

        differential_block = (
            ", ".join(generator_output.differential)
            if generator_output.differential
            else "(None listed)"
        )

        user_prompt = (
            "=== PATIENT CLINICAL PRESENTATION ===\n"
            f"{case.clinical_presentation}\n\n"
            "=== RETRIEVED REFERENCE CASES ===\n"
            f"{chunks_block}\n\n"
            "=== CANDIDATE GENERATOR OUTPUT ===\n"
            f"Clinical Label: {generator_output.clinical_label}\n"
            f"Candidate Diagnosis: {generator_output.candidate}\n"
            f"Stated Differentials: {differential_block}\n\n"
            "Atomic Claims:\n"
            f"{claims_block}\n\n"
            "Full Clinical Assessment:\n"
            f"{generator_output.raw_assessment or generator_output.raw_output}\n\n"
            "Perform the Stream 2 clinical logic, contraindication, safety, and differential review, "
            "and respond with the strict JSON object only."
        )

        return system_prompt, user_prompt

    def evaluate(
        self,
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
        generator_output: GeneratorOutput,
    ) -> Stream2Result:
        """Run Stream 2 evaluation and return a normalized Stream2Result."""
        system_prompt, user_prompt = self.build_prompts(case, retrieved_chunks, generator_output)
        raw_output = self.llm_call(system_prompt, user_prompt)
        parsed = extract_json_object(raw_output)

        if parsed is None:
            return Stream2Result(
                inter_disease_valid=False,
                constraint_violations=[],
                contraindications=[],
                safety_flag=True,
                safety_reason="Stream 2 evaluator output could not be parsed as valid JSON.",
                differential_quality="MISSING",
                missing_differentials=[],
                localized_errors=[
                    {
                        "claim_id": "HEADER",
                        "stream": "clinical_logic",
                        "error_type": "parse_error",
                        "severity": "high",
                        "reason": "Failed to parse JSON object from Stream 2 clinical logic evaluator output.",
                    }
                ],
                required_evidence=[],
                confidence=0.2,
                raw_output=raw_output if isinstance(raw_output, str) else str(raw_output),
            )

        return Stream2Result(
            inter_disease_valid=_as_bool(parsed.get("inter_disease_valid"), default=True),
            constraint_violations=_as_str_list(parsed.get("constraint_violations")),
            contraindications=_as_str_list(parsed.get("contraindications")),
            safety_flag=_as_bool(parsed.get("safety_flag"), default=False),
            safety_reason=str(parsed.get("safety_reason") or "").strip(),
            differential_quality=_normalize_differential_quality(parsed.get("differential_quality")),
            missing_differentials=_as_str_list(parsed.get("missing_differentials")),
            localized_errors=_normalize_localized_errors(parsed.get("localized_errors")),
            required_evidence=_as_str_list(parsed.get("required_evidence")),
            confidence=_clamp_confidence(parsed.get("confidence"), default=0.5),
            raw_output=raw_output,
        )
