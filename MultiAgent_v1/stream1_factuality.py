"""Stream 1 (Factuality) of the Dual-Stream SLM-E clinical evaluator."""

from dataclasses import dataclass, field
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from schemas import CaseInput, GeneratorOutput, RetrievedChunk


VALID_CLAIM_STATUSES = {"supported", "contradicted", "unsupported", "unknown"}
VALID_SEVERITIES = {"high", "medium", "low"}

STREAM1_SYSTEM_PROMPT = """You are Stream 1 (Factuality) of an independent Dual-Stream Clinical Evaluator (SLM-E).
Your job is to rigorously verify the factual grounding, diagnostic evidence alignment, and internal consistency of a candidate clinical assessment produced by a generator model (SLM-G).

STRICT VERIFICATION RULES:
1. Patient S+O Grounding First:
   - Ground every atomic claim [C1], [C2], ... STRICTLY against the Patient Clinical Presentation (S+O) first.
   - Reference Knowledge Base (KB) chunks are BACKGROUND CONTEXT ONLY — they describe other patients, NOT the current patient.
   - Any laboratory test, culture, PCR, biopsy, imaging finding, vital sign, or clinical history copied from a Reference KB chunk that is NOT present in the Patient Clinical Presentation (S+O) MUST be flagged as "contradicted" (if it conflicts with S+O) or "unsupported" (hallucinated patient fact), and logged in `localized_errors` with `stream: "factuality"`.

2. Claim Status Definitions:
   - "supported": Directly supported by the Patient Clinical Presentation (S+O), or general medical knowledge accurately applied to S+O without fabricating patient facts.
   - "contradicted": Directly negated by or conflicting with facts stated in the Patient Clinical Presentation (S+O), or attributing a negated/absent finding as positive.
   - "unsupported": Claimed patient finding, test result, or conclusion is missing from S+O/KB. Do NOT automatically mark a general medical claim as "contradicted" solely because the KB does not mention it — use "unsupported" unless patient data directly contradicts it.
   - Note on Management & Outcome: The generator's 3-part format includes a brief treatment plan / expected outcome sentence, which naturally does NOT appear in Patient S+O. Do NOT flag standard management or outcome statements as "medium" `unsupported_claim` errors unless they fabricate diagnostic test results or directly contradict medications/allergies/status stated in S+O.
   - "unknown": Insufficient clinical information to determine truth value.

3. Backward Verification:
   - Starting from SLM-G's candidate diagnosis (`Target Disease`), list the key expected clinical/diagnostic findings (`expected_findings`).
   - Partition them into `present_in_case` (explicitly supported by Patient S+O) vs `missing_from_case` (absent or not reported in Patient S+O).
   - List critical missing tests or clinical facts needed to confirm/rule out the diagnosis in `required_evidence`.

4. Reasoning-Output Consistency Check:
   - Verify whether `Assessment & Confirmation` actually supports BOTH `Clinical Label` and `Target Disease`.
   - If there is a mismatch (e.g., header says POSITIVE for Disease X while the assessment concludes Disease Y, says OUT_OF_SCOPE, or cites a negative confirmatory test for Disease X), set `reasoning_output_consistent` to false, explain in `consistency_note`, and add an entry to `localized_errors` with `claim_id: "HEADER"`, `stream: "factuality"`, `error_type: "header_reasoning_mismatch"`, `severity: "high"`.

5. Confidence Calibration Rubric (NEVER leave confidence at placeholder 0.0 unless truly contradicted):
   - 0.85 to 1.0: All key diagnostic claims are directly supported by Patient S+O, backward verification aligns, and header matches assessment.
   - 0.50 to 0.75: Diagnosis is plausible and uncontradicted, but some supporting tests/evidence are missing or minor non-critical gaps exist.
   - 0.05 to 0.35: Clear contradiction, hallucinated patient lab/imaging results, or header-reasoning mismatch.

OUTPUT FORMAT:
Return ONLY a single strict JSON object (no markdown commentary outside the JSON) matching this exact schema:
{
  "claim_verdicts": [
    {
      "claim_id": "C1",
      "status": "supported | contradicted | unsupported | unknown",
      "reason": "Concise grounding explanation referencing Patient S+O."
    }
  ],
  "backward_verification": {
    "diagnosis": "Candidate diagnosis evaluated",
    "expected_findings": ["finding 1", "finding 2"],
    "present_in_case": ["finding present in patient S+O"],
    "missing_from_case": ["expected finding absent from patient S+O"]
  },
  "reasoning_output_consistent": true,
  "consistency_note": "Brief explanation of whether Assessment & Confirmation matches Clinical Label and Target Disease.",
  "localized_errors": [
    {
      "claim_id": "C1 or HEADER",
      "stream": "factuality",
      "error_type": "hallucinated_finding | contradiction | kb_copy_hallucination | unsupported_claim | header_reasoning_mismatch",
      "severity": "high | medium | low",
      "reason": "Specific description of the factual error."
    }
  ],
  "required_evidence": ["missing diagnostic test or clinical finding needed"],
  "confidence": 0.75,
  "has_contradiction": false
}
"""


@dataclass
class Stream1Result:
    """Structured output of Stream 1 (Factuality) evaluation."""

    claim_verdicts: List[Dict[str, Any]] = field(default_factory=list)
    backward_verification: Dict[str, Any] = field(default_factory=dict)
    reasoning_output_consistent: bool = True
    consistency_note: str = ""
    localized_errors: List[Dict[str, Any]] = field(default_factory=list)
    required_evidence: List[str] = field(default_factory=list)
    confidence: float = 0.0
    has_contradiction: bool = False
    raw_output: str = ""


def extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """Extract the first valid JSON object from fenced markdown or raw text."""
    if not raw_text or not isinstance(raw_text, str):
        return None

    # 1. Try fenced ```json ... ``` or ``` ... ``` blocks first.
    fence_pattern = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
    for match in fence_pattern.finditer(raw_text):
        candidate = match.group(1).strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    # 2. Try parsing the entire trimmed string directly.
    stripped = raw_text.strip()
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 3. Scan for embedded JSON objects using JSONDecoder.raw_decode.
    decoder = json.JSONDecoder()
    idx = 0
    while idx < len(raw_text):
        brace_pos = raw_text.find("{", idx)
        if brace_pos == -1:
            break
        try:
            parsed, _ = decoder.raw_decode(raw_text, brace_pos)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        idx = brace_pos + 1

    return None


def _clamp_confidence(value: Any, default: float = 0.5) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, num))


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
    return default


def _coerce_str_list(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if item is not None and str(item).strip()]


class FactualityStream:
    """Stream 1 evaluator: claim grounding, backward verification, and header consistency."""

    def __init__(self, llm_call: Callable[[str, str], str]) -> None:
        self.llm_call = llm_call

    def build_prompts(
        self,
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
        generator_output: GeneratorOutput,
    ) -> Tuple[str, str]:
        """Construct the (system_prompt, user_prompt) pair for Stream 1 factuality verification."""
        if retrieved_chunks:
            kb_block = "\n\n".join(
                chunk.format_for_prompt(rank=idx)
                for idx, chunk in enumerate(retrieved_chunks, start=1)
            )
        else:
            kb_block = "None retrieved."

        if generator_output.trace:
            claims_block = "\n".join(
                f"[{claim.claim_id}] {claim.text}"
                for claim in generator_output.trace
            )
        else:
            claims_block = (
                "(No atomic claims extracted; evaluate the Assessment & Confirmation "
                "text and header directly.)"
            )

        user_prompt = (
            "=== PATIENT CLINICAL PRESENTATION (S+O — PRIMARY SOURCE OF TRUTH) ===\n"
            f"{case.clinical_presentation.strip()}\n\n"
            "=== REFERENCE KNOWLEDGE BASE CHUNKS (BACKGROUND CONTEXT ONLY — NOT PATIENT DATA) ===\n"
            f"{kb_block}\n\n"
            "=== GENERATOR OUTPUT (SLM-G) TO EVALUATE ===\n"
            f"Clinical Label: {generator_output.clinical_label}\n"
            f"Target Disease: {generator_output.candidate}\n"
            f"Assessment & Confirmation:\n{generator_output.raw_assessment.strip()}\n\n"
            "=== ATOMIC CLAIMS EXTRACTED FROM ASSESSMENT ===\n"
            f"{claims_block}\n\n"
            "Verify every claim against the Patient Clinical Presentation (S+O), perform "
            "backward verification for the Target Disease, check consistency between the "
            "header (Clinical Label + Target Disease) and Assessment & Confirmation, and "
            "return ONLY the required JSON object."
        )
        return STREAM1_SYSTEM_PROMPT, user_prompt

    def evaluate(
        self,
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
        generator_output: GeneratorOutput,
    ) -> Stream1Result:
        """Run Stream 1 factuality evaluation and return a normalized Stream1Result."""
        system_prompt, user_prompt = self.build_prompts(case, retrieved_chunks, generator_output)
        raw_output = self.llm_call(system_prompt, user_prompt)
        parsed = extract_json_object(raw_output)

        if parsed is None:
            return self._parse_error_fallback(generator_output, raw_output)

        return self._normalize_result(parsed, generator_output, raw_output)

    def _normalize_result(
        self,
        parsed: Dict[str, Any],
        generator_output: GeneratorOutput,
        raw_output: str,
    ) -> Stream1Result:
        claim_verdicts: List[Dict[str, Any]] = []
        raw_verdicts = parsed.get("claim_verdicts")
        if isinstance(raw_verdicts, list):
            for idx, item in enumerate(raw_verdicts, start=1):
                if not isinstance(item, dict):
                    continue
                status = str(item.get("status", "unknown")).strip().lower()
                if status not in VALID_CLAIM_STATUSES:
                    status = "unknown"
                claim_verdicts.append(
                    {
                        "claim_id": str(item.get("claim_id") or f"C{idx}").strip(),
                        "status": status,
                        "reason": str(item.get("reason", "")).strip(),
                    }
                )

        raw_bv = parsed.get("backward_verification")
        bv_dict = raw_bv if isinstance(raw_bv, dict) else {}
        backward_verification = {
            "diagnosis": str(bv_dict.get("diagnosis") or generator_output.candidate).strip(),
            "expected_findings": _coerce_str_list(bv_dict.get("expected_findings")),
            "present_in_case": _coerce_str_list(bv_dict.get("present_in_case")),
            "missing_from_case": _coerce_str_list(bv_dict.get("missing_from_case")),
        }

        reasoning_output_consistent = _coerce_bool(
            parsed.get("reasoning_output_consistent"),
            default=True,
        )
        consistency_note = str(parsed.get("consistency_note", "")).strip()

        localized_errors: List[Dict[str, Any]] = []
        raw_errors = parsed.get("localized_errors")
        if isinstance(raw_errors, list):
            for item in raw_errors:
                if not isinstance(item, dict):
                    continue
                severity = str(item.get("severity", "medium")).strip().lower()
                if severity not in VALID_SEVERITIES:
                    severity = "medium"
                localized_errors.append(
                    {
                        "claim_id": str(item.get("claim_id", "UNKNOWN")).strip(),
                        "stream": "factuality",
                        "error_type": str(item.get("error_type", "factual_error")).strip(),
                        "severity": severity,
                        "reason": str(item.get("reason", "")).strip(),
                    }
                )

        if not reasoning_output_consistent and not any(
            err["claim_id"].upper() == "HEADER" for err in localized_errors
        ):
            localized_errors.append(
                {
                    "claim_id": "HEADER",
                    "stream": "factuality",
                    "error_type": "header_reasoning_mismatch",
                    "severity": "high",
                    "reason": consistency_note
                    or "Assessment & Confirmation does not support Clinical Label and Target Disease.",
                }
            )

        required_evidence = _coerce_str_list(parsed.get("required_evidence"))
        confidence = _clamp_confidence(parsed.get("confidence"), default=0.5)

        has_contradiction = _coerce_bool(parsed.get("has_contradiction"), default=False) or any(
            verdict["status"] == "contradicted" for verdict in claim_verdicts
        )

        return Stream1Result(
            claim_verdicts=claim_verdicts,
            backward_verification=backward_verification,
            reasoning_output_consistent=reasoning_output_consistent,
            consistency_note=consistency_note,
            localized_errors=localized_errors,
            required_evidence=required_evidence,
            confidence=confidence,
            has_contradiction=has_contradiction,
            raw_output=raw_output,
        )

    @staticmethod
    def _parse_error_fallback(
        generator_output: GeneratorOutput,
        raw_output: str,
    ) -> Stream1Result:
        return Stream1Result(
            claim_verdicts=[],
            backward_verification={
                "diagnosis": generator_output.candidate,
                "expected_findings": [],
                "present_in_case": [],
                "missing_from_case": [],
            },
            reasoning_output_consistent=False,
            consistency_note="Failed to parse Stream 1 factuality JSON output.",
            localized_errors=[
                {
                    "claim_id": "PARSE_ERROR",
                    "stream": "factuality",
                    "error_type": "json_parse_error",
                    "severity": "high",
                    "reason": "Stream 1 evaluator returned non-JSON or malformed JSON output.",
                }
            ],
            required_evidence=[],
            confidence=0.2,
            has_contradiction=False,
            raw_output=raw_output,
        )
