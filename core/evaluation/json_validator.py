"""5-section clinical JSON schema validator, epistemic grounding checker, and open-world diagnosis matcher."""

import json
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from core.prompts import DEFAULT_JSON_SCHEMA

_DIAGNOSIS_STOPWORDS: Set[str] = {
    "a", "an", "and", "as", "at", "by", "due", "for", "from", "in", "into",
    "of", "on", "or", "secondary", "the", "to", "with", "without", "associated",
    "related", "induced", "disease", "syndrome", "disorder", "infection",
    "acute", "chronic", "subacute", "primary", "suspected", "probable",
    "possible", "unspecified", "other", "type", "stage",
}

_FABRICATED_NEG_PATTERNS = (
    re.compile(r"\bno\s+[a-z0-9\-]+(?:\s+[a-z0-9\-]+){0,3}\s+test(?:s|ing)?\b", re.IGNORECASE),
    re.compile(r"\b[a-z0-9\-]+(?:\s+[a-z0-9\-]+){0,2}\s+(?:was|were|is|are)?\s*negative\b", re.IGNORECASE),
)


def normalize_for_quote_match(text: str) -> str:
    """Case- and whitespace-normalized text for verbatim quote verification."""
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def normalize_diagnosis_text(text: str) -> str:
    """Normalizes free-text diagnosis strings for open-world comparison."""
    cleaned = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _diagnosis_variants(diag: str) -> List[str]:
    """Extracts full normalized diagnosis plus parenthetical/outer variants (e.g. 'Hydatid disease (Echinococcosis)')."""
    raw = str(diag or "").strip()
    if not raw:
        return []
    variants: List[str] = []
    full_norm = normalize_diagnosis_text(raw)
    if full_norm:
        variants.append(full_norm)
    # Extract parenthetical contents and outer text
    parens = re.findall(r"\(([^)]+)\)", raw)
    outer = re.sub(r"\([^)]*\)", " ", raw)
    for part in [outer, *parens]:
        norm = normalize_diagnosis_text(part)
        if norm and len(norm) >= 3 and norm not in variants:
            variants.append(norm)
    return variants


def _diagnosis_tokens(text: str) -> Set[str]:
    norm = normalize_diagnosis_text(text)
    tokens = {t for t in norm.split() if len(t) >= 3 and t not in _DIAGNOSIS_STOPWORDS}
    if not tokens and norm:
        tokens = {t for t in norm.split() if len(t) >= 2}
    return tokens


def _validate_against_schema(
    obj: Any,
    schema: Dict[str, Any],
    path: str = "$",
) -> List[str]:
    """Lightweight strict JSON Schema validator covering the subset used by `json_schema_openai`."""
    errors: List[str] = []
    expected_type = schema.get("type")

    if expected_type == "object":
        if not isinstance(obj, dict):
            return [f"{path}: expected object, got {type(obj).__name__}"]
        required = schema.get("required", [])
        props = schema.get("properties", {})
        for key in required:
            if key not in obj:
                errors.append(f"{path}: missing required key '{key}'")
        if schema.get("additionalProperties") is False:
            extra = sorted(set(obj.keys()) - set(props.keys()))
            if extra:
                errors.append(f"{path}: unexpected keys {extra}")
        for key, val in obj.items():
            if key in props:
                errors.extend(_validate_against_schema(val, props[key], f"{path}.{key}"))
    elif expected_type == "array":
        if not isinstance(obj, list):
            return [f"{path}: expected array, got {type(obj).__name__}"]
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(obj):
                errors.extend(_validate_against_schema(item, item_schema, f"{path}[{idx}]"))
    elif expected_type == "string":
        if not isinstance(obj, str):
            return [f"{path}: expected string, got {type(obj).__name__}"]
        enum_vals = schema.get("enum")
        if enum_vals is not None and obj not in enum_vals:
            errors.append(f"{path}: value '{obj}' not in allowed enum {enum_vals}")
    return errors


def validate_clinical_json(
    text_or_obj: Union[str, Dict[str, Any]],
    schema: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Validates that a completion is strictly one valid JSON object matching
    `student_prompt.json_schema_openai` (no markdown fences or extra prose).
    """
    active_schema = schema if schema is not None else DEFAULT_JSON_SCHEMA
    parsed: Optional[Dict[str, Any]] = None

    if isinstance(text_or_obj, dict):
        parsed = text_or_obj
    elif isinstance(text_or_obj, str):
        raw = text_or_obj.strip()
        if not raw:
            return {"valid": False, "parsed": None, "errors": ["empty output"]}
        if raw.startswith("```") or raw.endswith("```"):
            return {"valid": False, "parsed": None, "errors": ["markdown code fences are not allowed"]}
        if not (raw.startswith("{") and raw.endswith("}")):
            return {"valid": False, "parsed": None, "errors": ["output must be strictly one JSON object"]}
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError as e:
            return {"valid": False, "parsed": None, "errors": [f"json parse error: {e}"]}
        if not isinstance(loaded, dict):
            return {"valid": False, "parsed": None, "errors": ["top-level JSON value must be an object"]}
        parsed = loaded
    else:
        return {"valid": False, "parsed": None, "errors": [f"unsupported input type: {type(text_or_obj).__name__}"]}

    errors = _validate_against_schema(parsed, active_schema)
    return {
        "valid": len(errors) == 0,
        "parsed": parsed,
        "errors": errors,
    }


def extract_working_diagnoses(output_obj: Union[Dict[str, Any], str, None]) -> List[str]:
    """Extracts `decision.working_diagnoses` as a list of non-empty strings."""
    if output_obj is None:
        return []
    parsed: Optional[Dict[str, Any]] = None
    if isinstance(output_obj, dict):
        parsed = output_obj
    elif isinstance(output_obj, str):
        res = validate_clinical_json(output_obj)
        parsed = res.get("parsed")
        if parsed is None:
            try:
                loaded = json.loads(output_obj.strip())
                if isinstance(loaded, dict):
                    parsed = loaded
            except Exception:
                return []
    if not isinstance(parsed, dict):
        return []
    decision = parsed.get("decision")
    if not isinstance(decision, dict):
        return []
    wds = decision.get("working_diagnoses")
    if not isinstance(wds, list):
        return []
    return [str(d).strip() for d in wds if str(d).strip()]


def check_epistemic_grounding(
    output_obj: Union[Dict[str, Any], str],
    patient_record: str,
) -> Dict[str, Any]:
    """
    Verifies epistemic quote grounding strictly against `patient_record` (`input`):
    - polarity in ("+", "-"): `quote` must be non-empty and a case/whitespace-normalized
      substring of `patient_record`.
    - polarity == "?": `quote` must be `""`.
    - Advisory-only check flags suspicious fabricated negative phrases absent from `patient_record`.
    """
    parsed: Optional[Dict[str, Any]] = None
    if isinstance(output_obj, dict):
        parsed = output_obj
    elif isinstance(output_obj, str):
        val = validate_clinical_json(output_obj)
        if not val["valid"] or not isinstance(val["parsed"], dict):
            return {
                "valid": False,
                "violations": ["cannot check epistemic grounding: invalid clinical JSON"],
                "advisory_warnings": [],
                "checked_quotes": 0,
                "failed_quotes": 0,
            }
        parsed = val["parsed"]

    if not isinstance(parsed, dict):
        return {
            "valid": False,
            "violations": ["cannot check epistemic grounding: missing dict"],
            "advisory_warnings": [],
            "checked_quotes": 0,
            "failed_quotes": 0,
        }

    norm_record = normalize_for_quote_match(patient_record)
    violations: List[str] = []
    advisory_warnings: List[str] = []
    checked_quotes = 0
    failed_quotes = 0

    diff = parsed.get("differential") or {}
    evidence_matrix = diff.get("evidence_matrix") if isinstance(diff, dict) else []
    if isinstance(evidence_matrix, list):
        for entry_idx, entry in enumerate(evidence_matrix):
            if not isinstance(entry, dict):
                continue
            disease_name = entry.get("disease_name", f"entry_{entry_idx}")
            findings = entry.get("findings") or []
            if not isinstance(findings, list):
                continue
            for f_idx, finding in enumerate(findings):
                if not isinstance(finding, dict):
                    continue
                polarity = str(finding.get("polarity", "")).strip()
                quote = str(finding.get("quote", ""))
                if polarity in ("+", "-"):
                    checked_quotes += 1
                    norm_quote = normalize_for_quote_match(quote)
                    if not norm_quote:
                        failed_quotes += 1
                        violations.append(
                            f"evidence_matrix[{disease_name}].findings[{f_idx}]: polarity '{polarity}' requires non-empty verbatim quote"
                        )
                    elif norm_quote not in norm_record:
                        failed_quotes += 1
                        violations.append(
                            f"evidence_matrix[{disease_name}].findings[{f_idx}]: quote not found verbatim in [PATIENT_RECORD]: {quote[:80]!r}"
                        )
                elif polarity == "?":
                    if quote.strip() != "":
                        failed_quotes += 1
                        violations.append(
                            f"evidence_matrix[{disease_name}].findings[{f_idx}]: polarity '?' must have empty quote, got {quote[:60]!r}"
                        )

    # Advisory-only fabricated negative phrasing check (never hard-rejects)
    decision = parsed.get("decision") or {}
    rationale = str(decision.get("rationale", "")) if isinstance(decision, dict) else ""
    prob_rep = str(parsed.get("problem_representation", ""))
    for field_name, text in (("problem_representation", prob_rep), ("decision.rationale", rationale)):
        for pat in _FABRICATED_NEG_PATTERNS:
            for match in pat.finditer(text):
                phrase = normalize_for_quote_match(match.group(0))
                if phrase and phrase not in norm_record:
                    advisory_warnings.append(
                        f"{field_name}: potential ungrounded negative phrase {match.group(0)!r}"
                    )

    return {
        "valid": len(violations) == 0,
        "violations": violations,
        "advisory_warnings": advisory_warnings,
        "checked_quotes": checked_quotes,
        "failed_quotes": failed_quotes,
    }


def _diagnoses_match(d1: str, d2: str) -> bool:
    """Checks whether two free-text diagnosis strings refer to the same condition."""
    vars1 = _diagnosis_variants(d1)
    vars2 = _diagnosis_variants(d2)
    if not vars1 or not vars2:
        return False

    for v1 in vars1:
        for v2 in vars2:
            if v1 == v2:
                return True
            if len(v1) >= 4 and len(v2) >= 4 and (v1 in v2 or v2 in v1):
                return True

    toks1 = _diagnosis_tokens(d1)
    toks2 = _diagnosis_tokens(d2)
    if not toks1 or not toks2:
        return False
    inter = toks1 & toks2
    if not inter:
        return False
    smaller = min(len(toks1), len(toks2))
    jaccard = len(inter) / len(toks1 | toks2)
    overlap_coef = len(inter) / smaller
    return jaccard >= 0.5 or (smaller >= 2 and overlap_coef >= 0.5) or (smaller == 1 and overlap_coef == 1.0)


def compute_diagnosis_overlap(
    pred_diagnoses: Sequence[str],
    gold_diagnoses: Sequence[str],
) -> Dict[str, Any]:
    """Computes open-world diagnosis overlap metrics between predicted and gold working_diagnoses."""
    preds = [str(d).strip() for d in pred_diagnoses if str(d).strip()]
    golds = [str(d).strip() for d in gold_diagnoses if str(d).strip()]

    if not preds and not golds:
        return {
            "has_overlap": True,
            "matched_pred": [],
            "matched_gold": [],
            "precision": 1.0,
            "recall": 1.0,
            "f1": 1.0,
        }
    if not preds or not golds:
        return {
            "has_overlap": False,
            "matched_pred": [],
            "matched_gold": [],
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
        }

    matched_pred: List[str] = []
    matched_gold_idx: Set[int] = set()
    for p in preds:
        hit = False
        for g_idx, g in enumerate(golds):
            if _diagnoses_match(p, g):
                hit = True
                matched_gold_idx.add(g_idx)
        if hit:
            matched_pred.append(p)

    matched_gold = [golds[i] for i in sorted(matched_gold_idx)]
    precision = len(matched_pred) / len(preds)
    recall = len(matched_gold) / len(golds)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    return {
        "has_overlap": len(matched_gold) > 0,
        "matched_pred": matched_pred,
        "matched_gold": matched_gold,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def context_mentions_any_diagnosis(
    context_text: str,
    diagnoses: Sequence[str],
) -> bool:
    """
    Returns True if `context_text` mentions any diagnosis (or parenthetical variant
    or distinctive clinical keyword set) from `diagnoses`.
    """
    if not context_text or not str(context_text).strip():
        return False
    norm_ctx = f" {normalize_diagnosis_text(context_text)} "
    if not norm_ctx.strip():
        return False

    ctx_tokens: Optional[Set[str]] = None
    for diag in diagnoses:
        for variant in _diagnosis_variants(diag):
            if len(variant) >= 4 and f" {variant} " in norm_ctx:
                return True
        toks = _diagnosis_tokens(diag)
        if len(toks) >= 2:
            if ctx_tokens is None:
                ctx_tokens = set(norm_ctx.split())
            if toks.issubset(ctx_tokens):
                return True
    return False
