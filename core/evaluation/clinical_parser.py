"""3-part clinical response parsing, negation detection, label adjudication, and 4-criteria scoring."""

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from core.config import (
    DEFAULT_JUDGE_MAX_USD,
    DEFAULT_LLM_JUDGE_MODEL,
    OPENROUTER_BASE_URL,
    load_openrouter_api_key,
)
from core.diseases import (
    DISEASE_ALIASES,
    LEGACY_DISEASE_ALIASES,
    check_disease_match,
    get_disease_aliases,
    normalize_disease_name,
)
from core.evaluation.lexical import compute_token_f1
from core.evaluation.semantic import (
    _contextual_char_ngram_scores,
    compute_bert_score_detailed,
    compute_presentation_grounding,
)

# ================= 5. 3-Part Response Parsing & Negation / Label Adjudication =================
def parse_structured_3part_output(response_text: str) -> Dict[str, Any]:
    """
    Extracts the 3-part output fields if present:
        Clinical Label: <POSITIVE or NEGATIVE>
        Target Disease: <disease>
        Assessment & Confirmation: <prose>
    Falls back cleanly when headers are partially or wholly absent.
    """
    text = (response_text or "").strip()

    lbl_match = re.search(
        r"(?:^|\n)\s*\*{0,2}Clinical\s+Label\*{0,2}\s*:\s*\*{0,2}(POSITIVE|NEGATIVE)\b",
        text,
        flags=re.IGNORECASE,
    )
    dis_match = re.search(
        r"(?:^|\n)\s*\*{0,2}Target\s+Disease\*{0,2}\s*:\s*\*{0,2}([^\n*]+)",
        text,
        flags=re.IGNORECASE,
    )
    assess_match = re.search(
        r"(?:^|\n)\s*\*{0,2}Assessment\s*(?:&|and)\s*Confirmation\*{0,2}\s*:\s*(.+)$",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )

    clinical_label = lbl_match.group(1).upper() if lbl_match else None
    target_disease = dis_match.group(1).strip() if dis_match else None
    has_assessment_header = bool(assess_match)

    if assess_match:
        assessment_text = assess_match.group(1).strip()
    else:
        # Strip leading Clinical Label / Target Disease lines if present
        cleaned_lines = []
        for line in text.splitlines():
            if re.match(r"^\s*\*{0,2}(?:Clinical\s+Label|Target\s+Disease)\*{0,2}\s*:", line, flags=re.IGNORECASE):
                continue
            cleaned_lines.append(line)
        assessment_text = "\n".join(cleaned_lines).strip() or text

    return {
        "clinical_label": clinical_label,
        "target_disease": target_disease,
        "assessment_text": assessment_text,
        "has_clinical_label_header": bool(lbl_match),
        "has_target_disease_header": bool(dis_match),
        "has_assessment_header": has_assessment_header,
        "has_3part_format": bool(lbl_match and dis_match and has_assessment_header),
    }


_CLAUSE_NEGATION_RE = re.compile(
    r"\b("
    r"ruled\s+out|rule\s+out|rules\s+out|excluded|excludes|excluding|"
    r"negative|not\s+detected|undetectable|non[\s-]reactive|seronegative|"
    r"unlikely|no\s+evidence\s+of|without\s+evidence\s+of|not\s+have|"
    r"incidental|colonization|colonizer|contaminant|contamination|"
    r"misinterpretation|misreported|false[\s-]positive|"
    r"resolved\s+prior|prior\s+resolved|past\s+exposure|historical\s+sensitization|"
    r"mimicking|vaccine|booster|prophylaxis"
    r")\b",
    flags=re.IGNORECASE,
)

_EXPLICIT_POSITIVE_DIAG_RE_TMPL = (
    r"\b(?:confirmed|proven|probable|definitive\s+diagnosis\s*:?\s*|diagnosed\s+with\s+|"
    r"active\s+|acute\s+|disseminated\s+)(?:[a-z0-9\-_,\s]{{0,35}}?){alias}\b"
)


def is_target_disease_negated(text: str, target_disease: str) -> bool:
    """
    Determines whether `target_disease` is negated/ruled out in `text`.
    Checks structured `Clinical Label: NEGATIVE` first, then clause-level
    clinical exclusion cues while avoiding false negation from ruled-out differentials.
    """
    if not text or not target_disease:
        return False

    structured = parse_structured_3part_output(text)
    if structured["clinical_label"] == "NEGATIVE":
        if not structured["target_disease"] or check_disease_match(structured["target_disease"], target_disease):
            return True
    if structured["clinical_label"] == "POSITIVE" and structured["target_disease"]:
        if check_disease_match(structured["target_disease"], target_disease):
            return False

    aliases = get_disease_aliases(target_disease)
    body = structured["assessment_text"]
    clauses = [c.strip() for c in re.split(r"[;\n]|(?<=[.!?])\s+", body) if c.strip()]

    mentioned_clauses = []
    affirmed_in_any_clause = False
    negated_in_any_clause = False

    for clause in clauses:
        c_low = clause.lower()
        matched_alias = None
        for alias in aliases:
            clean_a = alias.replace("_", " ")
            if re.search(r"(?:\b|_)" + re.escape(clean_a) + r"(?:\b|_)", c_low):
                matched_alias = clean_a
                break
        if matched_alias is None:
            continue

        mentioned_clauses.append(c_low)
        # Check if clause is a "Differentials ruled out:" line
        if re.match(r"^\s*(?:differentials?(?:\s+ruled\s+out)?|ruled\s+out|alternative\s+diagnos)", c_low):
            negated_in_any_clause = True
            continue

        has_neg = bool(_CLAUSE_NEGATION_RE.search(c_low))
        aff_pat = _EXPLICIT_POSITIVE_DIAG_RE_TMPL.format(alias=re.escape(matched_alias))
        has_explicit_aff = bool(re.search(aff_pat, c_low)) and not re.search(
            rf"\b{re.escape(matched_alias)}[^.;]{{0,40}}\b(?:ruled\s+out|excluded|negative|colonization|misinterpretation)\b",
            c_low,
        )

        if has_explicit_aff and not re.search(rf"\b(?:ruled\s+out|excluded|negative\s+for|no\s+evidence\s+of)\s+[^.;]{{0,30}}{re.escape(matched_alias)}\b", c_low):
            affirmed_in_any_clause = True
        elif has_neg:
            negated_in_any_clause = True
        else:
            affirmed_in_any_clause = True

    if negated_in_any_clause and not affirmed_in_any_clause:
        return True

    overall_neg = [
        r"\bpatient\s+is\s+negative\b",
        r"\bdiagnosis\s*:\s*negative\b",
        r"\bclinical\s+label\s*:\s*negative\b",
    ]
    if any(re.search(pat, text.lower()) for pat in overall_neg) and not affirmed_in_any_clause:
        return True

    return False


def extract_predicted_positive_diseases(text: str) -> List[str]:
    """
    Extracts canonical keys from the 17-disease catalog that the response
    positively diagnoses (excluding diseases labeled NEGATIVE or ruled out).
    """
    if not text:
        return []

    structured = parse_structured_3part_output(text)
    body = structured["assessment_text"]

    # Remove explicit "Differentials ruled out: ..." segments before scanning positive diagnoses
    diff_patterns = [
        r"(?:differentials?(?:\s+ruled\s+out)?|differential\s+diagnos(?:is|es)|alternative\s+diagnos(?:is|es))\s*:\s*(.*?)(?=(?:\n|\.|\;)\s*(?:plan|treatment|management|outcome|assessment|definitive)|$)",
        r"\bruled\s+out\s*:\s*(.*?)(?=(?:\n|\.|\;)\s*(?:plan|treatment|management|outcome|assessment|definitive)|$)",
    ]
    main_text = body.lower()
    for pat in diff_patterns:
        main_text = re.sub(pat, " ", main_text, flags=re.IGNORECASE | re.DOTALL)

    predicted = set()

    # If 3-part header explicitly declares POSITIVE for a catalog disease, include it
    if structured["clinical_label"] == "POSITIVE" and structured["target_disease"]:
        norm_hdr_dis = normalize_disease_name(structured["target_disease"])
        if norm_hdr_dis in DISEASE_ALIASES:
            predicted.add(norm_hdr_dis)

    for dis_key, aliases in DISEASE_ALIASES.items():
        # If 3-part header explicitly declares NEGATIVE for this target disease, do not add it
        if structured["clinical_label"] == "NEGATIVE" and structured["target_disease"]:
            if normalize_disease_name(structured["target_disease"]) == dis_key:
                continue

        matched_in_main = False
        for alias in aliases:
            clean_a = alias.replace("_", " ")
            pat = r"(?:\b|_)" + re.escape(clean_a) + r"(?:\b|_)"
            if re.search(pat, main_text):
                matched_in_main = True
                break

        if matched_in_main and not is_target_disease_negated(text, dis_key):
            predicted.add(dis_key)

    return sorted(predicted)


def adjudicate_target_label(
    response_text: str,
    target_disease: str,
    ground_truth_label: str = "POSITIVE",
) -> Dict[str, Any]:
    """
    Determines the model's binary verdict (`POSITIVE` vs `NEGATIVE`) with respect
    to `target_disease`, using the 3-part header first and semantic fallback second.
    """
    gt_label = (ground_truth_label or "POSITIVE").strip().upper()
    structured = parse_structured_3part_output(response_text)
    gt_norm = normalize_disease_name(target_disease)
    predicted_pos_diseases = extract_predicted_positive_diseases(response_text)

    hdr_label = structured["clinical_label"]
    hdr_disease = structured["target_disease"]
    hdr_matches_target = check_disease_match(hdr_disease, target_disease) if hdr_disease else False

    target_negated = is_target_disease_negated(response_text, target_disease)
    target_mentioned = check_disease_match(response_text, target_disease)
    target_in_positive_set = gt_norm in predicted_pos_diseases or (
        target_mentioned and not target_negated and hdr_label != "NEGATIVE"
    )

    # Determine predicted binary label wrt target_disease
    if hdr_label == "POSITIVE":
        if hdr_matches_target or (not hdr_disease and target_in_positive_set):
            predicted_label = "POSITIVE" if not is_target_disease_negated(structured["assessment_text"], target_disease) or hdr_matches_target else "NEGATIVE"
        elif hdr_disease and not hdr_matches_target:
            # Model named a different primary disease as POSITIVE (e.g. open-ended mode on a NEGATIVE case)
            predicted_label = "POSITIVE" if target_in_positive_set else "NEGATIVE"
        else:
            predicted_label = "POSITIVE" if target_in_positive_set else "NEGATIVE"
    elif hdr_label == "NEGATIVE":
        if hdr_matches_target or not hdr_disease or not target_in_positive_set:
            predicted_label = "NEGATIVE"
        else:
            predicted_label = "POSITIVE"
    else:
        # Semantic fallback when Clinical Label header is absent
        if target_in_positive_set and not target_negated:
            predicted_label = "POSITIVE"
        elif len((response_text or "").split()) >= 5:
            predicted_label = "NEGATIVE"
        else:
            predicted_label = "UNCERTAIN"

    label_correct = (predicted_label == gt_label)
    explicit_rule_out = bool(hdr_label == "NEGATIVE" or target_negated)

    return {
        "ground_truth_label": gt_label,
        "predicted_label": predicted_label,
        "label_correct": label_correct,
        "target_affirmed_positive": (predicted_label == "POSITIVE"),
        "target_ruled_out": (predicted_label == "NEGATIVE"),
        "explicit_rule_out": explicit_rule_out,
        "structured": structured,
        "predicted_positive_diseases": predicted_pos_diseases,
    }


def evaluate_open_differential_diagnosis(
    response_text: str,
    target_disease: str,
    clinical_label: str = "POSITIVE",
) -> Dict[str, Any]:
    """
    Label-aware evaluation of disease identification across all 17 catalog diseases:
      - For POSITIVE cases: `target_disease` is the ground-truth positive set `{gt_clean}`.
        Computes TP/FP/FN precision, recall, F1, exact match, and false-positive hallucinations.
      - For NEGATIVE cases: `target_disease` was ruled out (`gt_clean` must NOT be predicted positive).
        Rule-out accuracy is 1.0 when `gt_clean` is excluded from positive predictions, and 0.0
        (with `gt_clean` recorded as a false-positive hallucination) if falsely asserted positive.
    """
    gt_clean = normalize_disease_name(target_disease)
    gt_label = (clinical_label or "POSITIVE").strip().upper()
    adjudication = adjudicate_target_label(response_text, target_disease, gt_label)
    predicted = adjudication["predicted_positive_diseases"]
    pred_set = set(predicted)

    if gt_label == "NEGATIVE":
        falsely_positive = (adjudication["predicted_label"] == "POSITIVE") or (gt_clean in pred_set)
        rule_out_ok = not falsely_positive
        fp_list = [gt_clean] if falsely_positive else []
        score = 1.0 if rule_out_ok else 0.0
        return {
            "clinical_label": gt_label,
            "predicted_label": adjudication["predicted_label"],
            "label_correct": adjudication["label_correct"],
            "predicted_diseases": predicted,
            "ground_truth_disease": gt_clean,
            "target_detected": not rule_out_ok,
            "target_ruled_out": rule_out_ok,
            "disease_precision": score,
            "disease_recall": score,
            "disease_f1": score,
            "exact_match": score,
            "false_positive_hallucinations": fp_list,
            "num_hallucinations": len(fp_list),
        }

    # POSITIVE case
    # Also support non-catalog legacy diseases (e.g., unit tests passing "Cholera")
    if gt_clean not in DISEASE_ALIASES and adjudication["predicted_label"] == "POSITIVE":
        pred_set = set(pred_set) | {gt_clean}
        predicted = sorted(pred_set)

    gt_set = {gt_clean}
    tp = len(pred_set & gt_set)
    fp_set = pred_set - gt_set
    fp = len(fp_set)
    fn = len(gt_set - pred_set)

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    exact_match = 1.0 if (pred_set == gt_set) else 0.0

    return {
        "clinical_label": gt_label,
        "predicted_label": adjudication["predicted_label"],
        "label_correct": adjudication["label_correct"],
        "predicted_diseases": predicted,
        "ground_truth_disease": gt_clean,
        "target_detected": (gt_clean in pred_set),
        "target_ruled_out": (gt_clean not in pred_set),
        "disease_precision": round(precision, 4),
        "disease_recall": round(recall, 4),
        "disease_f1": round(f1, 4),
        "exact_match": exact_match,
        "false_positive_hallucinations": sorted(fp_set),
        "num_hallucinations": fp,
    }


# ================= 6. Optional 4-Criteria Semantic Scorer (Embedding / LLM-Judge) =================
FOUR_CRITERIA_KEYS = (
    "primary_diagnosis_or_ruleout",
    "confirmatory_evidence_alignment",
    "differential_diagnosis_accuracy",
    "management_plan_consistency",
)

# Approximate USD per 1M tokens (input, output) for fallback cost accounting when
# a provider does not return `usage.cost` directly in the OpenRouter response.
OPENROUTER_MODEL_PRICING_PER_1M: Dict[str, Tuple[float, float]] = {
    "openai/gpt-4.1-mini": (0.40, 1.60),
    "openai/gpt-4.1-nano": (0.10, 0.40),
    "openai/gpt-4.1": (2.00, 8.00),
    "openai/gpt-4o-mini": (0.15, 0.60),
    "openai/gpt-4o": (2.50, 10.00),
    "google/gemini-2.0-flash-001": (0.10, 0.40),
    "google/gemini-2.0-flash": (0.10, 0.40),
    "google/gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "anthropic/claude-3.5-haiku": (0.80, 4.00),
    "anthropic/claude-3.5-sonnet": (3.00, 15.00),
    "deepseek/deepseek-chat-v3": (0.27, 1.10),
    "deepseek/deepseek-chat": (0.27, 1.10),
}
_DEFAULT_FALLBACK_PRICING_PER_1M = (1.00, 3.00)

_FOUR_CRITERIA_SYSTEM_PROMPT = (
    "You are an expert infectious disease board examiner. Score the Candidate Assessment "
    "against the Reference Assessment on 4 clinical criteria from 0.0 to 1.0. "
    "Return ONLY a valid JSON object with no markdown fences or extra text containing the keys: "
    "primary_diagnosis_or_ruleout, confirmatory_evidence_alignment, "
    "differential_diagnosis_accuracy, management_plan_consistency."
)


def estimate_llm_judge_cost_usd(
    judge_model: str,
    prompt_tokens: int,
    completion_tokens: int,
    reported_cost: Optional[float] = None,
) -> float:
    """Returns exact provider-reported USD cost when available, else estimates from token usage."""
    if reported_cost is not None:
        try:
            cost_val = float(reported_cost)
            if cost_val >= 0.0:
                return cost_val
        except (TypeError, ValueError):
            pass

    model_key = (judge_model or "").strip().lower()
    if model_key.endswith(":free"):
        return 0.0
    base_key = model_key.split(":", 1)[0]
    in_price, out_price = OPENROUTER_MODEL_PRICING_PER_1M.get(
        model_key,
        OPENROUTER_MODEL_PRICING_PER_1M.get(base_key, _DEFAULT_FALLBACK_PRICING_PER_1M),
    )
    return (max(0, int(prompt_tokens)) * in_price + max(0, int(completion_tokens)) * out_price) / 1_000_000.0


def _strip_json_fences(text: str) -> str:
    cleaned = (text or "").strip()
    fence_match = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", cleaned, flags=re.IGNORECASE | re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _parse_four_criteria_json(raw_text: str) -> Optional[Dict[str, float]]:
    cleaned = _strip_json_fences(raw_text)
    if not cleaned:
        return None
    try:
        parsed_json = json.loads(cleaned)
    except json.JSONDecodeError:
        # Attempt to salvage a JSON object embedded in prose
        obj_match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not obj_match:
            return None
        try:
            parsed_json = json.loads(obj_match.group(0))
        except json.JSONDecodeError:
            return None
    if not isinstance(parsed_json, dict):
        return None
    if not any(k in parsed_json for k in FOUR_CRITERIA_KEYS):
        return None
    scores: Dict[str, float] = {}
    for k in FOUR_CRITERIA_KEYS:
        try:
            val = float(parsed_json.get(k, 0.0))
        except (TypeError, ValueError):
            val = 0.0
        scores[k] = round(max(0.0, min(1.0, val)), 4)
    scores["overall_4criteria_score"] = round(sum(scores[k] for k in FOUR_CRITERIA_KEYS) / 4.0, 4)
    return scores


class LLMJudgeManager:
    """
    Stateful OpenRouter (with direct Gemini fallback) 4-criteria LLM judge manager
    providing deterministic SHA-256 disk/memory caching and a hard USD budget cap.
    """

    def __init__(
        self,
        judge_model: str = DEFAULT_LLM_JUDGE_MODEL,
        max_usd: Optional[float] = DEFAULT_JUDGE_MAX_USD,
        cache_path: Optional[str] = None,
        base_url: str = OPENROUTER_BASE_URL,
        api_key: Optional[str] = None,
        timeout: int = 30,
        max_retries: int = 3,
    ) -> None:
        self.judge_model = (judge_model or DEFAULT_LLM_JUDGE_MODEL).strip()
        self.max_usd = None if max_usd is None else max(0.0, float(max_usd))
        self.cache_path = cache_path
        self.base_url = (base_url or OPENROUTER_BASE_URL).rstrip("/")
        self.timeout = int(timeout)
        self.max_retries = max(1, int(max_retries))

        self.openrouter_api_key = (api_key or "").strip() or load_openrouter_api_key()
        self.gemini_api_key = (
            os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""
        ).strip() or None

        if self.openrouter_api_key:
            self.provider = "openrouter"
        elif (
            self.gemini_api_key
            and "/" not in self.judge_model
            and self.judge_model.lower().startswith("gemini")
        ):
            self.provider = "gemini"
        else:
            self.provider = "offline_fallback"

        self._cache: Dict[str, Dict[str, float]] = {}
        self.spent_usd: float = 0.0
        self.api_calls: int = 0
        self.cache_hits: int = 0
        self.fallback_calls: int = 0
        self.budget_skipped: int = 0
        self.error_calls: int = 0
        self.prompt_tokens: int = 0
        self.completion_tokens: int = 0
        self._budget_warning_emitted: bool = False

        self._load_disk_cache()

    def _load_disk_cache(self) -> None:
        if not self.cache_path or not os.path.isfile(self.cache_path):
            return
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    key = entry.get("cache_key")
                    scores = entry.get("scores")
                    if (
                        isinstance(key, str)
                        and isinstance(scores, dict)
                        and all(k in scores for k in FOUR_CRITERIA_KEYS)
                    ):
                        clean_scores = {
                            k: round(max(0.0, min(1.0, float(scores[k]))), 4)
                            for k in FOUR_CRITERIA_KEYS
                        }
                        clean_scores["overall_4criteria_score"] = round(
                            sum(clean_scores[k] for k in FOUR_CRITERIA_KEYS) / 4.0, 4
                        )
                        self._cache[key] = clean_scores
        except OSError:
            pass

    def _append_disk_cache(
        self,
        cache_key: str,
        scores: Dict[str, float],
        cost_usd: float,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> None:
        if not self.cache_path:
            return
        try:
            parent = os.path.dirname(os.path.abspath(self.cache_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            record = {
                "cache_key": cache_key,
                "judge_model": self.judge_model,
                "provider": self.provider,
                "scores": scores,
                "cost_usd": round(cost_usd, 8),
                "prompt_tokens": int(prompt_tokens),
                "completion_tokens": int(completion_tokens),
            }
            with open(self.cache_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def make_cache_key(
        self,
        target_disease: str,
        clinical_label: str,
        ref_assessment: str,
        pred_assessment: str,
    ) -> str:
        payload = json.dumps(
            [
                self.judge_model,
                str(target_disease or "").strip(),
                str(clinical_label or "").strip().upper(),
                str(ref_assessment or "").strip(),
                str(pred_assessment or "").strip(),
            ],
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _build_user_prompt(
        self,
        target_disease: str,
        clinical_label: str,
        ref_assessment: str,
        pred_assessment: str,
    ) -> str:
        return (
            f"Target Disease: {target_disease} (Ground Truth Label: {clinical_label})\n"
            f"Reference Assessment: {ref_assessment}\n"
            f"Candidate Assessment: {pred_assessment}"
        )

    def _call_openrouter(
        self,
        user_prompt: str,
    ) -> Tuple[Optional[Dict[str, float]], float, int, int]:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.openrouter_api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/HealthCareAgent",
            "X-Title": "HealthCareAgent Clinical Evaluation Judge",
        }
        use_response_format = True

        for attempt in range(self.max_retries):
            req_body: Dict[str, Any] = {
                "model": self.judge_model,
                "temperature": 0.0,
                "max_tokens": 256,
                "usage": {"include": True},
                "messages": [
                    {"role": "system", "content": _FOUR_CRITERIA_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if use_response_format:
                req_body["response_format"] = {"type": "json_object"}

            req = urllib.request.Request(
                url,
                data=json.dumps(req_body).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                choices = body.get("choices") or []
                msg = choices[0].get("message", {}) if choices else {}
                content = msg.get("content", "")
                if isinstance(content, list):
                    content = "".join(
                        part.get("text", "") for part in content if isinstance(part, dict)
                    )
                usage = body.get("usage") or {}
                p_toks = int(usage.get("prompt_tokens") or max(1, len(user_prompt) // 4))
                c_toks = int(usage.get("completion_tokens") or max(1, len(str(content)) // 4))
                cost_usd = estimate_llm_judge_cost_usd(
                    self.judge_model,
                    p_toks,
                    c_toks,
                    reported_cost=usage.get("cost"),
                )
                scores = _parse_four_criteria_json(str(content))
                if scores is not None:
                    return scores, cost_usd, p_toks, c_toks
            except urllib.error.HTTPError as exc:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="ignore")
                except Exception:
                    pass
                if (
                    exc.code == 400
                    and use_response_format
                    and "response_format" in err_body.lower()
                ):
                    use_response_format = False
                    continue
                if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < self.max_retries:
                    time.sleep(min(2.0 ** attempt, 8.0))
                    continue
                return None, 0.0, 0, 0
            except Exception:
                if attempt + 1 < self.max_retries:
                    time.sleep(min(2.0 ** attempt, 4.0))
                    continue
                return None, 0.0, 0, 0

        return None, 0.0, 0, 0

    def _call_gemini(
        self,
        user_prompt: str,
    ) -> Tuple[Optional[Dict[str, float]], float, int, int]:
        full_prompt = f"{_FOUR_CRITERIA_SYSTEM_PROMPT}\n{user_prompt}"
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.judge_model}:generateContent?key={self.gemini_api_key}"
        )
        payload = json.dumps({
            "contents": [{"parts": [{"text": full_prompt}]}],
            "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
        }).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            txt = body["candidates"][0]["content"]["parts"][0]["text"]
            meta = body.get("usageMetadata") or {}
            p_toks = int(meta.get("promptTokenCount") or max(1, len(full_prompt) // 4))
            c_toks = int(meta.get("candidatesTokenCount") or max(1, len(str(txt)) // 4))
            cost_usd = estimate_llm_judge_cost_usd(self.judge_model, p_toks, c_toks)
            scores = _parse_four_criteria_json(str(txt))
            return scores, cost_usd, p_toks, c_toks
        except Exception:
            return None, 0.0, 0, 0

    def score(
        self,
        pred_assessment: str,
        ref_assessment: str,
        target_disease: str,
        clinical_label: str,
    ) -> Optional[Dict[str, float]]:
        cache_key = self.make_cache_key(
            target_disease=target_disease,
            clinical_label=clinical_label,
            ref_assessment=ref_assessment,
            pred_assessment=pred_assessment,
        )
        if cache_key in self._cache:
            self.cache_hits += 1
            return dict(self._cache[cache_key])

        if self.provider == "offline_fallback":
            self.fallback_calls += 1
            return None

        if self.max_usd is not None and self.spent_usd >= self.max_usd:
            self.budget_skipped += 1
            self.fallback_calls += 1
            if not self._budget_warning_emitted:
                self._budget_warning_emitted = True
                print(
                    f"[WARNING] LLM judge budget limit (${self.max_usd:.2f}) reached "
                    f"(spent=${self.spent_usd:.4f}); falling back to offline semantic rubric "
                    f"for remaining uncached samples."
                )
            return None

        user_prompt = self._build_user_prompt(
            target_disease=target_disease,
            clinical_label=clinical_label,
            ref_assessment=ref_assessment,
            pred_assessment=pred_assessment,
        )
        if self.provider == "openrouter":
            scores, cost_usd, p_toks, c_toks = self._call_openrouter(user_prompt)
        else:
            scores, cost_usd, p_toks, c_toks = self._call_gemini(user_prompt)

        if scores is None:
            self.error_calls += 1
            self.fallback_calls += 1
            return None

        self.api_calls += 1
        self.prompt_tokens += p_toks
        self.completion_tokens += c_toks
        self.spent_usd += cost_usd
        self._cache[cache_key] = dict(scores)
        self._append_disk_cache(cache_key, scores, cost_usd, p_toks, c_toks)
        return dict(scores)

    def summary(self) -> Dict[str, Any]:
        remaining = None if self.max_usd is None else round(max(0.0, self.max_usd - self.spent_usd), 6)
        return {
            "provider": self.provider,
            "judge_model": self.judge_model,
            "base_url": self.base_url if self.provider == "openrouter" else None,
            "cache_path": self.cache_path,
            "cached_entries": len(self._cache),
            "max_usd": self.max_usd,
            "spent_usd": round(self.spent_usd, 6),
            "remaining_usd": remaining,
            "budget_exhausted": bool(self.max_usd is not None and self.spent_usd >= self.max_usd),
            "api_calls": self.api_calls,
            "cache_hits": self.cache_hits,
            "budget_skipped": self.budget_skipped,
            "error_calls": self.error_calls,
            "fallback_calls": self.fallback_calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
        }


def _split_clinical_facets(assessment_text: str) -> Dict[str, str]:
    """Heuristically partitions a clinical assessment into diagnostic, evidence, differential, and plan sentences."""
    sents = [s.strip() for s in re.split(r"(?<=[.!?;])\s+|\n+", assessment_text or "") if s.strip()]
    if not sents:
        return {k: "" for k in FOUR_CRITERIA_KEYS}

    diag_s, evid_s, diff_s, plan_s = [sents[0]], [], [], []
    for s in sents:
        low = s.lower()
        if any(w in low for w in ("culture", "pcr", "biopsy", "ct", "mri", "serolog", "titer", "antigen", "smear", "confirmed", "NGS", "mngs", "assay")):
            evid_s.append(s)
        if any(w in low for w in ("ruled out", "excluded", "negative", "differential", "colonization", "misinterpretation", "unlikely")):
            diff_s.append(s)
        if any(w in low for w in ("treated", "therapy", "mg", "daily", "oral", "intravenous", "iv ", "discharged", "resolved", "taper", "regimen", "recovery", "outcome", "follow-up")):
            plan_s.append(s)

    return {
        "primary_diagnosis_or_ruleout": " ".join(diag_s),
        "confirmatory_evidence_alignment": " ".join(evid_s) if evid_s else assessment_text,
        "differential_diagnosis_accuracy": " ".join(diff_s) if diff_s else assessment_text,
        "management_plan_consistency": " ".join(plan_s) if plan_s else assessment_text,
    }


def score_four_clinical_criteria(
    pred_assessment: str,
    ref_assessment: str,
    target_disease: str,
    clinical_label: str,
    label_correct: bool,
    use_llm_judge: bool = False,
    judge_model: str = DEFAULT_LLM_JUDGE_MODEL,
    embedding_model: Optional[str] = None,
    judge_manager: Optional[LLMJudgeManager] = None,
    judge_cache_path: Optional[str] = None,
    judge_max_usd: Optional[float] = DEFAULT_JUDGE_MAX_USD,
    judge_base_url: str = OPENROUTER_BASE_URL,
) -> Dict[str, float]:
    """
    Scores clinical content across 4 semantic criteria on [0.0, 1.0]:
      (a) Primary diagnosis / rule-out correctness
      (b) Confirmatory evidence alignment
      (c) Differential diagnosis accuracy
      (d) Management plan consistency
    Uses OpenRouter LLM-as-a-Judge (automatically loading `OPENROUTER_API_KEY`, with
    disk/memory caching and a `judge_max_usd` budget cap) when `use_llm_judge=True`,
    with direct Gemini API fallback if only `GEMINI_API_KEY` is configured,
    or `sentence_transformers` embeddings when `embedding_model` is provided,
    and deterministic contextual semantic similarity fallback offline.
    """
    if use_llm_judge:
        manager = judge_manager
        if manager is None:
            manager = LLMJudgeManager(
                judge_model=judge_model,
                max_usd=judge_max_usd,
                cache_path=judge_cache_path,
                base_url=judge_base_url,
            )
        llm_scores = manager.score(
            pred_assessment=pred_assessment,
            ref_assessment=ref_assessment,
            target_disease=target_disease,
            clinical_label=clinical_label,
        )
        if llm_scores is not None:
            return llm_scores

    pred_facets = _split_clinical_facets(pred_assessment)
    ref_facets = _split_clinical_facets(ref_assessment)

    if embedding_model:
        try:
            from sentence_transformers import SentenceTransformer, util
            if not hasattr(score_four_clinical_criteria, "_st_cache"):
                score_four_clinical_criteria._st_cache = {}
            if embedding_model not in score_four_clinical_criteria._st_cache:
                score_four_clinical_criteria._st_cache[embedding_model] = SentenceTransformer(embedding_model)
            st_model = score_four_clinical_criteria._st_cache[embedding_model]
            p_texts = [pred_facets[k] or pred_assessment or "none" for k in FOUR_CRITERIA_KEYS]
            r_texts = [ref_facets[k] or ref_assessment or "none" for k in FOUR_CRITERIA_KEYS]
            p_emb = st_model.encode(p_texts, convert_to_tensor=True, normalize_embeddings=True)
            r_emb = st_model.encode(r_texts, convert_to_tensor=True, normalize_embeddings=True)
            sims = [max(0.0, float(util.cos_sim(p_emb[i], r_emb[i]).item())) for i in range(4)]
            diag_score = 0.5 * (1.0 if label_correct else 0.0) + 0.5 * sims[0]
            scores = {
                "primary_diagnosis_or_ruleout": round(diag_score, 4),
                "confirmatory_evidence_alignment": round(sims[1], 4),
                "differential_diagnosis_accuracy": round(sims[2], 4),
                "management_plan_consistency": round(sims[3], 4),
            }
            scores["overall_4criteria_score"] = round(sum(scores.values()) / 4.0, 4)
            return scores
        except Exception:
            pass

    # Deterministic facet-level contextual recall (checks how thoroughly pred_assessment covers each reference clinical facet)
    full_preds = [pred_assessment or "" for _ in FOUR_CRITERIA_KEYS]
    r_texts = [ref_facets[k] or ref_assessment or "" for k in FOUR_CRITERIA_KEYS]
    _, r_sims, _ = _contextual_char_ngram_scores(full_preds, r_texts)
    diag_score = 0.6 * (1.0 if label_correct else 0.0) + 0.4 * r_sims[0]
    scores = {
        "primary_diagnosis_or_ruleout": round(diag_score, 4),
        "confirmatory_evidence_alignment": round(r_sims[1], 4),
        "differential_diagnosis_accuracy": round(r_sims[2], 4),
        "management_plan_consistency": round(r_sims[3], 4),
    }
    scores["overall_4criteria_score"] = round(sum(scores.values()) / 4.0, 4)
    return scores


# ================= 7. Clinical Response Parser =================
def parse_clinical_response(
    response_text: str,
    target_disease: str,
    claims: Optional[List[Dict[str, Any]]] = None,
    clinical_label: str = "POSITIVE",
    clinical_presentation: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Label-aware parser for the 3-part clinical adjudication output (`Clinical Label:`,
    `Target Disease:`, `Assessment & Confirmation:`) with semantic fallback for
    unstructured prose. Replaces brittle numbered-step and `-> POSITIVE` regexes.
    """
    text = (response_text or "").strip()
    text_lower = text.lower()
    gt_label = (clinical_label or "POSITIVE").strip().upper()

    structured = parse_structured_3part_output(text)
    assessment_text = structured["assessment_text"]

    open_diag = evaluate_open_differential_diagnosis(
        response_text=text,
        target_disease=target_disease,
        clinical_label=gt_label,
    )
    adjudication = adjudicate_target_label(text, target_disease, gt_label)

    label_correct = adjudication["label_correct"]
    predicted_label = adjudication["predicted_label"]
    disease_name_correct = open_diag["target_detected"] if gt_label == "POSITIVE" else open_diag["target_ruled_out"]

    header_ref = structured["target_disease"] or (text.splitlines()[0] if text else "")
    disease_in_header = check_disease_match(header_ref, target_disease)

    has_subtype = bool(re.search(r"\([^)]+\)", assessment_text)) or bool(
        re.search(
            r"\b(species|fumigatus|melitensis|abortus|falciparum|vivax|neoformans|gattii|"
            r"capsulatum|leprae|solium|asteroides|brasiliensis|jirovecii|pallidum|tuberculosis|"
            r"sars-cov-2|cmv|denv|granulosus|multilocularis|donovani)\b",
            assessment_text,
            re.IGNORECASE,
        )
    )

    word_count = len(assessment_text.split())
    clinical_keywords = (
        "confirmed", "ruled out", "negative", "positive", "culture", "pcr", "serology",
        "antigen", "biopsy", "ct", "mri", "treated", "therapy", "diagnosis", "mg",
        "infection", "titer", "resolved", "discharged", "stain", "histopathology",
    )
    evidence_grounded_reasoning = (word_count >= 10) and any(kw in text_lower for kw in clinical_keywords)

    # Semantic presentation grounding against concatenated presentation (replaces 4-word literal claim match)
    pres_text = clinical_presentation
    if not pres_text and claims:
        pres_text = " ".join(c.get("text", "") for c in claims if isinstance(c, dict))
    presentation_grounding = compute_presentation_grounding(assessment_text, pres_text) if pres_text else 0.0

    has_3part_format = structured["has_3part_format"]
    clinical_success = label_correct and evidence_grounded_reasoning
    format_and_label_success = label_correct and has_3part_format and evidence_grounded_reasoning

    return {
        "ground_truth_label": gt_label,
        "predicted_label": predicted_label,
        "label_correct": label_correct,
        "explicit_rule_out": adjudication["explicit_rule_out"],
        "assessment_text": assessment_text,
        "header_diagnosis": header_ref[:120],
        "has_clinical_label_header": structured["has_clinical_label_header"],
        "has_target_disease_header": structured["has_target_disease_header"],
        "has_assessment_header": structured["has_assessment_header"],
        "has_3part_format": has_3part_format,
        "disease_name_correct": disease_name_correct,
        "disease_in_header": disease_in_header,
        "disease_precision": open_diag["disease_precision"],
        "disease_recall": open_diag["disease_recall"],
        "disease_f1": open_diag["disease_f1"],
        "open_exact_match": open_diag["exact_match"],
        "predicted_diseases": open_diag["predicted_diseases"],
        "num_hallucinations": open_diag["num_hallucinations"],
        "false_positive_hallucinations": open_diag["false_positive_hallucinations"],
        "has_subtype": has_subtype,
        "evidence_grounded_reasoning": evidence_grounded_reasoning,
        "presentation_grounding_score": presentation_grounding,
        "fair_clinical_success": clinical_success,
        # Backward-compatible aliases (brittle numbered steps / `-> POSITIVE` deprecated)
        "claim_coverage_rate": presentation_grounding,
        "has_structured_reasoning": has_3part_format or evidence_grounded_reasoning,
        "num_reasoning_steps": 3 if has_3part_format else (1 if evidence_grounded_reasoning else 0),
        "determination_correct": label_correct,
        "positive_determination_semantic": label_correct,
        "strict_protocol_success": format_and_label_success,
        "joint_success": clinical_success,
        "word_count": word_count,
    }


