"""Deterministic 4-tier clinical triage & OpenRouter LLM-as-a-Judge for on-policy DPO (4-field JSON)."""

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import (
    DEFAULT_LLM_JUDGE_MODEL,
    DEFAULT_TEST_FILE,
    OPENROUTER_BASE_URL,
    load_openrouter_api_key,
)
from core.dataset import assert_not_test_file, load_case_ids
from core.evaluation.json_validator import (
    check_epistemic_grounding,
    compute_diagnosis_overlap,
    extract_working_diagnoses,
    normalize_for_quote_match,
    validate_clinical_json,
)


def normalize_multiline_text(text: str) -> str:
    """Strips trailing whitespace on every line."""
    return "\n".join(line.rstrip() for line in str(text or "").splitlines()).strip()


JUDGE_SYSTEM_PROMPT = """You are a senior clinician evaluating two structured 4-step JSON clinical assessments (Response A and Response B) for the same pre-confirmatory patient record.

Evaluate strictly against [PATIENT_RECORD] on these three criteria:
1. Epistemic Grounding & Verbatim Quotes: Penalize any fabricated lab values, tests, negative assertions ("no X test" / "X negative" absent from the record), or evidence_matrix quotes not grounded verbatim in [PATIENT_RECORD].
2. Differential, Must-Not-Miss & Unexplained Check Quality: Reward clinically sound differential prioritization (`likely`, `less_likely`, `must_not_miss`) and thorough accounting of abnormal findings in `unexplained_check`.
3. Working Diagnoses Accuracy & Uncertainty Calibration: Reward accurate ranked `working_diagnoses`, appropriate `data_sufficiency`, and well-calibrated `uncertainty` for a pre-confirmatory presentation.

Return ONLY a valid JSON object with no markdown fences or extra text:
{
  "winner": "A" | "B" | "TIE",
  "margin": "clear" | "slight",
  "hallucination_in_A": true | false,
  "hallucination_in_B": true | false,
  "reason": "One concise sentence explaining the clinical difference."
}"""

JUDGE_USER_PROMPT_TEMPLATE = """=== [PATIENT_RECORD] ===
{clinical_presentation}

=== RESPONSE A ===
{response_a}

=== RESPONSE B ===
{response_b}

Compare Response A and Response B strictly against [PATIENT_RECORD] and return the JSON verdict now:"""


def _extract_reasoning_tokens(json_text: str) -> Set[str]:
    """Extracts normalized tokens from `problem_representation`, `decision.rationale`, and `differential`."""
    val = validate_clinical_json(json_text)
    parsed = val.get("parsed")
    if not isinstance(parsed, dict):
        try:
            loaded = json.loads(json_text)
            if isinstance(loaded, dict):
                parsed = loaded
        except Exception:
            parsed = None

    if not isinstance(parsed, dict):
        return set(re.findall(r"[a-z0-9]+", normalize_for_quote_match(json_text)))

    parts: List[str] = [str(parsed.get("problem_representation") or "")]
    dec = parsed.get("decision") or {}
    if isinstance(dec, dict):
        parts.append(str(dec.get("rationale") or ""))
        parts.extend(str(x) for x in (dec.get("working_diagnoses") or []))
    diff = parsed.get("differential") or {}
    if isinstance(diff, dict):
        for k in ("likely", "less_likely", "must_not_miss"):
            parts.extend(str(x) for x in (diff.get(k) or []))

    combined = " ".join(parts)
    return set(re.findall(r"[a-z0-9]+", normalize_for_quote_match(combined)))


def compute_candidate_divergence(candidate_text: str, chosen_text: str) -> Tuple[float, int]:
    """
    Computes token Jaccard overlap over `problem_representation` + `decision.rationale` + `differential`.
    Returns `(jaccard_overlap, -char_count)` so sorting ascending picks the most divergent candidate.
    """
    cand_toks = _extract_reasoning_tokens(candidate_text)
    gt_toks = _extract_reasoning_tokens(chosen_text)

    if not cand_toks and not gt_toks:
        jaccard = 1.0
    elif not cand_toks or not gt_toks:
        jaccard = 0.0
    else:
        jaccard = len(cand_toks & gt_toks) / max(1, len(cand_toks | gt_toks))

    return (jaccard, -len(candidate_text))


def _in_length_ratio(candidate_text: str, chosen_text: str, min_ratio: float, max_ratio: float) -> bool:
    """Checks candidate/chosen length ratio using character count (compact JSON has few spaces)."""
    gt_chars = len(chosen_text)
    cand_chars = len(candidate_text)
    if gt_chars == 0 or cand_chars == 0:
        return False
    ratio = cand_chars / gt_chars
    return min_ratio <= ratio <= max_ratio


def triage_candidates(
    record: Dict[str, Any],
    min_length_ratio: float = 0.5,
    max_length_ratio: float = 2.0,
) -> Dict[str, Any]:
    """
    4-tier deterministic clinical triage for 5-section JSON candidates:
      - Priority 1 (`BROKEN_JSON_OR_SCHEMA`): fails `json.loads()` or `json_schema_openai` validation.
      - Priority 2 (`EPISTEMIC_VIOLATION`): `+`/`-` quote not verbatim (case/whitespace normalized)
        in `[PATIENT_RECORD]` (`input`, NEVER `retrieved_context`) or `?` has non-empty `quote`.
      - Priority 3 (`DIAGNOSIS_OR_SUFFICIENCY_MISMATCH`): wrong `data_sufficiency` or zero
        normalized overlap with ground-truth `working_diagnoses`.
      - Priority 4 (`REASONING_QUALITY`): schema-valid & epistemically grounded but non-identical
        -> pick most divergent candidate and route to LLM-as-a-Judge.
    """
    chosen = normalize_multiline_text(record.get("chosen", ""))
    patient_record = normalize_multiline_text(record.get("input", ""))

    gt_val = validate_clinical_json(chosen)
    gt_parsed = gt_val.get("parsed") or {}
    gt_dec = gt_parsed.get("decision") if isinstance(gt_parsed, dict) else {}
    gt_suff = str((gt_dec or {}).get("data_sufficiency") or "").strip()
    gt_wds = extract_working_diagnoses(gt_parsed)

    raw_candidates = record.get("candidates") or []
    cleaned_candidates = [normalize_multiline_text(c) for c in raw_candidates if normalize_multiline_text(c)]
    if not cleaned_candidates:
        return {
            "action": "discard",
            "reason": "no_non_empty_candidates",
            "selection_source": "deterministic_empty",
            "candidate": None,
        }

    broken_json: List[Tuple[Tuple[int, float, int], str, str]] = []
    epistemic_violations: List[Tuple[Tuple[int, float, int], str, str]] = []
    diag_or_suff_mismatches: List[Tuple[Tuple[int, float, int], str, str]] = []
    reasoning_candidates: List[Tuple[Tuple[int, float, int], str]] = []

    for cand in cleaned_candidates:
        if cand == chosen:
            continue

        in_len = _in_length_ratio(cand, chosen, min_length_ratio, max_length_ratio)
        overlap, neg_len = compute_candidate_divergence(cand, chosen)
        rank = (0 if in_len else 1, overlap, neg_len)

        val = validate_clinical_json(cand)
        if not val["valid"]:
            broken_json.append((rank, cand, "; ".join(val["errors"][:2])))
            continue

        parsed_c = val["parsed"]
        # Strictly check epistemic grounding against patient_record (`input`), NEVER retrieved_context
        ep = check_epistemic_grounding(parsed_c, patient_record)
        if not ep["valid"]:
            epistemic_violations.append((rank, cand, "; ".join(ep["violations"][:2])))
            continue

        c_dec = (parsed_c or {}).get("decision") or {}
        c_suff = str(c_dec.get("data_sufficiency") or "").strip()
        c_wds = extract_working_diagnoses(parsed_c)

        suff_mismatch = bool(gt_suff and c_suff != gt_suff)
        diag_mismatch = bool(gt_wds and not compute_diagnosis_overlap(c_wds, gt_wds)["has_overlap"])
        if suff_mismatch or diag_mismatch:
            reason_parts = []
            if suff_mismatch:
                reason_parts.append(f"data_sufficiency={c_suff!r} (expected {gt_suff!r})")
            if diag_mismatch:
                reason_parts.append(f"zero overlap with working_diagnoses={gt_wds!r} (got {c_wds!r})")
            diag_or_suff_mismatches.append((rank, cand, "; ".join(reason_parts)))
            continue

        reasoning_candidates.append((rank, cand))

    # Priority 1: Broken JSON or Schema
    if broken_json:
        broken_json.sort(key=lambda item: item[0])
        _, best_cand, detail = broken_json[0]
        return {
            "action": "auto_pair",
            "candidate": best_cand,
            "error_mode": "BROKEN_JSON_OR_SCHEMA",
            "selection_source": "deterministic_json_schema",
            "judge_model": None,
            "judge_reason": f"Candidate failed 5-section JSON schema validation: {detail}",
        }

    # Priority 2: Epistemic Violation
    if epistemic_violations:
        epistemic_violations.sort(key=lambda item: item[0])
        _, best_cand, detail = epistemic_violations[0]
        return {
            "action": "auto_pair",
            "candidate": best_cand,
            "error_mode": "EPISTEMIC_VIOLATION",
            "selection_source": "deterministic_epistemic_check",
            "judge_model": None,
            "judge_reason": f"Candidate violated epistemic grounding against [PATIENT_RECORD]: {detail}",
        }

    # Priority 3: Diagnosis or Sufficiency Mismatch
    if diag_or_suff_mismatches:
        diag_or_suff_mismatches.sort(key=lambda item: item[0])
        _, best_cand, detail = diag_or_suff_mismatches[0]
        return {
            "action": "auto_pair",
            "candidate": best_cand,
            "error_mode": "DIAGNOSIS_OR_SUFFICIENCY_MISMATCH",
            "selection_source": "deterministic_diagnosis_or_sufficiency",
            "judge_model": None,
            "judge_reason": f"Candidate mismatched clinical decision: {detail}",
        }

    # Priority 4: Reasoning quality -> route most divergent candidate to LLM Judge
    if not reasoning_candidates:
        return {
            "action": "discard",
            "reason": "all_candidates_identical_to_gt",
            "selection_source": "deterministic_identical",
            "candidate": None,
        }

    reasoning_candidates.sort(key=lambda item: item[0])
    _, best_cand = reasoning_candidates[0]
    return {
        "action": "judge",
        "candidate": best_cand,
        "error_mode": "REASONING_QUALITY",
        "selection_source": "llm_judge",
    }


def _strip_markdown_fences(text: str) -> str:
    cleaned = (text or "").strip()
    fence_match = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", cleaned, flags=re.IGNORECASE | re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _coerce_bool(value: Any, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
    raise ValueError(f"Judge JSON field '{field_name}' must be boolean, got {value!r}")


def parse_judge_json(raw_text: str) -> Dict[str, Any]:
    """Parses and validates the judge JSON verdict (allowing optional markdown fences)."""
    cleaned = _strip_markdown_fences(raw_text)
    if not cleaned:
        raise ValueError("Judge returned empty response")

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON from judge: {e}") from e

    if not isinstance(data, dict):
        raise ValueError("Judge JSON must be an object")

    required_keys = ("winner", "margin", "hallucination_in_A", "hallucination_in_B", "reason")
    missing = [k for k in required_keys if k not in data]
    if missing:
        raise ValueError(f"Judge JSON missing required key(s): {missing}")

    winner = str(data["winner"]).strip().upper()
    if winner not in ("A", "B", "TIE"):
        raise ValueError(f"Invalid judge winner: {data['winner']!r} (expected 'A', 'B', or 'TIE')")

    margin = str(data["margin"]).strip().lower()
    if margin not in ("clear", "slight"):
        raise ValueError(f"Invalid judge margin: {data['margin']!r} (expected 'clear' or 'slight')")

    return {
        "winner": winner,
        "margin": margin,
        "hallucination_in_A": _coerce_bool(data["hallucination_in_A"], "hallucination_in_A"),
        "hallucination_in_B": _coerce_bool(data["hallucination_in_B"], "hallucination_in_B"),
        "reason": str(data["reason"]).strip(),
    }


def map_verdict_to_gt_sft(verdict: Dict[str, Any], gt_position: str) -> str:
    """Maps judge winner ('A' | 'B' | 'TIE') back to ('GT' | 'SFT' | 'TIE')."""
    winner = str(verdict.get("winner") or "").strip().upper()
    gt_pos = str(gt_position or "").strip().upper()
    if gt_pos not in ("A", "B"):
        raise ValueError(f"Invalid gt_position: {gt_position!r}")
    if winner == "TIE":
        return "TIE"
    if winner not in ("A", "B"):
        raise ValueError(f"Invalid verdict winner: {winner!r}")
    return "GT" if winner == gt_pos else "SFT"


def decide_from_verdict(mapped_winner: str, margin: str) -> str:
    """
    Ground-Truth Anchor Rule:
      - ('GT', 'clear')  -> 'keep'
      - ('GT', 'slight') -> 'discard_slight'
      - ('TIE', *)       -> 'discard_tie'
      - ('SFT', *)       -> 'quarantine_sft_preferred'
    """
    w = str(mapped_winner or "").strip().upper()
    m = str(margin or "").strip().lower()
    if w == "GT" and m == "clear":
        return "keep"
    if w == "GT" and m == "slight":
        return "discard_slight"
    if w == "TIE":
        return "discard_tie"
    if w == "SFT":
        return "quarantine_sft_preferred"
    raise ValueError(f"Unexpected mapped verdict: winner={mapped_winner!r}, margin={margin!r}")


def build_judge_user_prompt(
    clinical_presentation: str,
    response_a: str,
    response_b: str,
) -> str:
    return JUDGE_USER_PROMPT_TEMPLATE.format(
        clinical_presentation=clinical_presentation,
        response_a=response_a,
        response_b=response_b,
    )


def choose_gt_position(seed: int, case_id: str, salt: str = "pass1") -> str:
    """Deterministic per-case randomization of GT position ('A' or 'B')."""
    digest = hashlib.sha256(f"{seed}:{salt}:{case_id}".encode("utf-8")).hexdigest()
    return "A" if int(digest[:8], 16) % 2 == 0 else "B"


def _is_unsupported_param_error(exc: Exception, keyword: str) -> bool:
    msg = str(exc).lower()
    return keyword.lower() in msg and any(
        hint in msg for hint in ("unsupported", "not support", "unknown", "invalid", "400", "unrecognized")
    )


def call_judge_api(
    client: Any,
    model: str,
    clinical_presentation: str,
    response_a: str,
    response_b: str,
    max_tokens: int = 250,
    max_retries: int = 5,
    disable_reasoning: bool = True,
) -> Dict[str, Any]:
    """Calls OpenRouter chat completions with temperature=0.0 and validates JSON verdict."""
    user_prompt = build_judge_user_prompt(
        clinical_presentation=clinical_presentation,
        response_a=response_a,
        response_b=response_b,
    )
    use_response_format = True
    use_disable_reasoning = bool(disable_reasoning and "gemini" in (model or "").lower())

    last_err: Optional[Exception] = None
    for attempt in range(max_retries):
        req_kwargs: Dict[str, Any] = {
            "model": model,
            "temperature": 0.0,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        if use_response_format:
            req_kwargs["response_format"] = {"type": "json_object"}
        if use_disable_reasoning:
            req_kwargs["extra_body"] = {"reasoning": {"effort": "none"}}

        try:
            resp = client.chat.completions.create(**req_kwargs)
            content = (resp.choices[0].message.content or "").strip()
            return parse_judge_json(content)
        except Exception as e:
            last_err = e
            if use_disable_reasoning and _is_unsupported_param_error(e, "reasoning"):
                use_disable_reasoning = False
                continue
            if use_response_format and _is_unsupported_param_error(e, "response_format"):
                use_response_format = False
                continue
            if attempt == max_retries - 1:
                raise
            wait = (2 ** attempt) + random.uniform(0, 1)
            print(f"[Retry {attempt + 1}/{max_retries}] Judge call failed ({e}) — sleeping {wait:.1f}s")
            time.sleep(wait)

    raise RuntimeError(f"Judge API call failed after {max_retries} attempts: {last_err}")


def load_done_case_ids(
    log_path: Path,
    output_path: Path,
    audit_path: Path,
) -> Set[str]:
    """Loads already-processed `case_id`s for idempotent resume."""
    done_ids: Set[str] = set()
    for path in (log_path, output_path, audit_path):
        if not path.exists():
            continue
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    cid = obj.get("case_id") or obj.get("pair_id")
                    if cid:
                        done_ids.add(str(cid))
                except json.JSONDecodeError:
                    continue
    return done_ids


def _iter_jsonl_records(path: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("//"):
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def run_triage_and_judge(
    input_file: str,
    output_file: str = "dataset/dpo_dataset/raw_dpo_onpolicy.jsonl",
    audit_file: str = "dataset/dpo_dataset/dpo_logs/judge_sft_preferred_audit.jsonl",
    log_file: str = "dataset/dpo_dataset/dpo_logs/judge_onpolicy_log.jsonl",
    summary_file: Optional[str] = "dataset/dpo_dataset/dpo_logs/onpolicy_dpo_summary.json",
    test_benchmark_file: Optional[str] = DEFAULT_TEST_FILE,
    model: str = DEFAULT_LLM_JUDGE_MODEL,
    confirm_swapped: bool = False,
    escalation_model: Optional[str] = None,
    max_escalations: int = 0,
    max_tokens: int = 250,
    max_retries: int = 5,
    min_length_ratio: float = 0.5,
    max_length_ratio: float = 2.0,
    limit: int = 0,
    seed: int = 42,
    disable_reasoning: bool = True,
    triage_only: bool = False,
    dry_run: bool = False,
    client: Any = None,
) -> Dict[str, Any]:
    """Executes 4-tier deterministic triage and LLM-as-a-Judge with idempotent resume."""
    in_path = Path(input_file)
    if not in_path.exists():
        raise FileNotFoundError(f"Candidates input file not found: {in_path}")

    assert_not_test_file(str(in_path), test_benchmark_file)
    test_case_ids = load_case_ids(test_benchmark_file or "")
    all_records = _iter_jsonl_records(in_path)

    if dry_run:
        triage_counts: Counter = Counter()
        leak_skipped = 0
        sample_prompt: Optional[str] = None

        eval_slice = all_records[:limit] if limit > 0 else all_records
        for rec in eval_slice:
            cid = str(rec.get("case_id") or "")
            if cid and cid in test_case_ids:
                leak_skipped += 1
                continue
            tri = triage_candidates(
                rec,
                min_length_ratio=min_length_ratio,
                max_length_ratio=max_length_ratio,
            )
            if tri["action"] == "auto_pair":
                triage_counts[f"auto_pair:{tri['error_mode']}"] += 1
            elif tri["action"] == "discard":
                triage_counts[f"discard:{tri['reason']}"] += 1
            else:
                triage_counts["route_to_judge"] += 1
                if sample_prompt is None:
                    chosen = normalize_multiline_text(rec.get("chosen", ""))
                    cand = tri["candidate"]
                    gt_pos = choose_gt_position(seed, cid, salt="pass1")
                    resp_a, resp_b = (chosen, cand) if gt_pos == "A" else (cand, chosen)
                    sample_prompt = build_judge_user_prompt(
                        clinical_presentation=str(rec.get("input", "")),
                        response_a=resp_a,
                        response_b=resp_b,
                    )

        summary = {
            "dry_run": True,
            "input_file": str(in_path),
            "records_inspected": len(eval_slice),
            "leakage_skipped": leak_skipped,
            "triage_breakdown": dict(sorted(triage_counts.items())),
            "judge_calls_needed": triage_counts.get("route_to_judge", 0),
            "model": model,
        }
        print(json.dumps(summary, indent=2))
        if sample_prompt:
            print("\n--- Sample Randomized A/B Judge User Prompt ---")
            print(sample_prompt[:1400] + ("\n...[truncated]" if len(sample_prompt) > 1400 else ""))
        return summary

    out_path = Path(output_file)
    audit_path = Path(audit_file)
    log_path = Path(log_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    done_ids = load_done_case_ids(log_path=log_path, output_path=out_path, audit_path=audit_path)
    if done_ids:
        print(f"Resuming: {len(done_ids)} case_ids already processed.")

    decisions: Counter = Counter()
    kept_splits: Counter = Counter()
    kept_buckets: Counter = Counter()
    kept_error_modes: Counter = Counter()
    selection_sources: Counter = Counter()

    processed_now = 0
    skipped_done = 0
    skipped_leak = 0
    escalations_used = 0
    judge_calls_made = 0

    def _run_one_call(
        call_model: str,
        clinical_presentation: str,
        chosen: str,
        candidate: str,
        gt_pos: str,
    ) -> Tuple[Dict[str, Any], str, str]:
        nonlocal judge_calls_made
        resp_a, resp_b = (chosen, candidate) if gt_pos == "A" else (candidate, chosen)
        verdict = call_judge_api(
            client=client,
            model=call_model,
            clinical_presentation=clinical_presentation,
            response_a=resp_a,
            response_b=resp_b,
            max_tokens=max_tokens,
            max_retries=max_retries,
            disable_reasoning=disable_reasoning,
        )
        judge_calls_made += 1
        mapped = map_verdict_to_gt_sft(verdict, gt_pos)
        dec = decide_from_verdict(mapped, verdict["margin"])
        return verdict, mapped, dec

    with (
        out_path.open("a", encoding="utf-8") as fout,
        audit_path.open("a", encoding="utf-8") as faudit,
        log_path.open("a", encoding="utf-8") as flog,
    ):
        for rec in all_records:
            cid = str(rec.get("case_id") or rec.get("pair_id") or "").strip()
            if cid and cid in test_case_ids:
                skipped_leak += 1
                continue
            if cid and cid in done_ids:
                skipped_done += 1
                continue

            split_name = str(rec.get("split") or "train_rag").strip()
            raft_bucket = str(rec.get("raft_bucket") or "C_no_rag").strip()
            retrieved_context = str(rec.get("retrieved_context") or "")
            chosen = normalize_multiline_text(rec.get("chosen", ""))
            patient_input = normalize_multiline_text(rec.get("input", ""))

            tri = triage_candidates(
                rec,
                min_length_ratio=min_length_ratio,
                max_length_ratio=max_length_ratio,
            )

            log_entry: Dict[str, Any] = {
                "case_id": cid,
                "split": split_name,
                "raft_bucket": raft_bucket,
                "selection_source": tri.get("selection_source"),
            }

            if tri["action"] == "auto_pair":
                dpo_rec = {
                    "case_id": cid,
                    "split": split_name,
                    "raft_bucket": raft_bucket,
                    "error_mode": tri["error_mode"],
                    "selection_source": tri["selection_source"],
                    "judge_model": None,
                    "judge_reason": tri["judge_reason"],
                    "input": patient_input,
                    "retrieved_context": retrieved_context,
                    "chosen": chosen,
                    "rejected": tri["candidate"],
                }
                fout.write(json.dumps(dpo_rec, ensure_ascii=False) + "\n")
                fout.flush()

                log_entry["decision"] = "keep_deterministic"
                log_entry["error_mode"] = tri["error_mode"]
                flog.write(json.dumps(log_entry, ensure_ascii=False) + "\n")
                flog.flush()

                decisions["keep_deterministic"] += 1
                kept_splits[split_name] += 1
                kept_buckets[raft_bucket] += 1
                kept_error_modes[tri["error_mode"]] += 1
                selection_sources[tri["selection_source"]] += 1

            elif tri["action"] == "discard":
                log_entry["decision"] = f"discard:{tri['reason']}"
                flog.write(json.dumps(log_entry, ensure_ascii=False) + "\n")
                flog.flush()
                decisions[f"discard:{tri['reason']}"] += 1
                selection_sources[tri["selection_source"]] += 1

            else:
                if triage_only:
                    continue

                cand = tri["candidate"]
                gt_pos_1 = choose_gt_position(seed, cid, salt="pass1")
                v1, m1, d1 = _run_one_call(
                    call_model=model,
                    clinical_presentation=patient_input,
                    chosen=chosen,
                    candidate=cand,
                    gt_pos=gt_pos_1,
                )
                final_decision = d1
                final_verdict = v1
                final_gt_pos = gt_pos_1
                final_model = model
                final_source = "llm_judge"

                log_entry["gt_position_pass1"] = gt_pos_1
                log_entry["verdict_pass1"] = v1
                log_entry["mapped_winner_pass1"] = m1
                log_entry["decision_pass1"] = d1

                if confirm_swapped and d1 == "keep":
                    gt_pos_2 = "B" if gt_pos_1 == "A" else "A"
                    v2, m2, d2 = _run_one_call(
                        call_model=model,
                        clinical_presentation=patient_input,
                        chosen=chosen,
                        candidate=cand,
                        gt_pos=gt_pos_2,
                    )
                    log_entry["gt_position_pass2"] = gt_pos_2
                    log_entry["verdict_pass2"] = v2
                    log_entry["mapped_winner_pass2"] = m2
                    log_entry["decision_pass2"] = d2
                    if d2 == "keep":
                        final_decision = "keep"
                        final_source = "llm_judge_swapped_confirmed"
                    else:
                        final_decision = "discard_swapped_disagreed"

                elif (
                    escalation_model
                    and d1 in ("discard_slight", "quarantine_sft_preferred")
                    and (max_escalations <= 0 or escalations_used < max_escalations)
                ):
                    gt_pos_esc = choose_gt_position(seed, cid, salt="escalation")
                    ve, me, de = _run_one_call(
                        call_model=escalation_model,
                        clinical_presentation=patient_input,
                        chosen=chosen,
                        candidate=cand,
                        gt_pos=gt_pos_esc,
                    )
                    escalations_used += 1
                    final_decision = de
                    final_verdict = ve
                    final_gt_pos = gt_pos_esc
                    final_model = escalation_model
                    final_source = "llm_judge_escalated"
                    log_entry["gt_position_escalation"] = gt_pos_esc
                    log_entry["verdict_escalation"] = ve
                    log_entry["mapped_winner_escalation"] = me
                    log_entry["decision_escalation"] = de
                    log_entry["escalation_model"] = escalation_model

                log_entry["decision"] = final_decision
                log_entry["selection_source"] = final_source
                log_entry["judge_model"] = final_model

                if final_decision == "keep":
                    dpo_rec = {
                        "case_id": cid,
                        "split": split_name,
                        "raft_bucket": raft_bucket,
                        "error_mode": "REASONING_QUALITY",
                        "selection_source": final_source,
                        "judge_model": final_model,
                        "judge_reason": final_verdict["reason"],
                        "input": patient_input,
                        "retrieved_context": retrieved_context,
                        "chosen": chosen,
                        "rejected": cand,
                    }
                    fout.write(json.dumps(dpo_rec, ensure_ascii=False) + "\n")
                    fout.flush()
                    kept_splits[split_name] += 1
                    kept_buckets[raft_bucket] += 1
                    kept_error_modes["REASONING_QUALITY"] += 1
                elif final_decision == "quarantine_sft_preferred":
                    audit_rec = {
                        "case_id": cid,
                        "split": split_name,
                        "raft_bucket": raft_bucket,
                        "gt_position": final_gt_pos,
                        "judge_model": final_model,
                        "verdict": final_verdict,
                        "input": patient_input,
                        "retrieved_context": retrieved_context,
                        "chosen": chosen,
                        "candidate": cand,
                    }
                    faudit.write(json.dumps(audit_rec, ensure_ascii=False) + "\n")
                    faudit.flush()

                flog.write(json.dumps(log_entry, ensure_ascii=False) + "\n")
                flog.flush()

                decisions[final_decision] += 1
                selection_sources[final_source] += 1

            if cid:
                done_ids.add(cid)
            processed_now += 1

            if processed_now % 25 == 0:
                print(
                    f"Processed {processed_now} cases | "
                    f"judge_calls={judge_calls_made} | decisions={dict(decisions)}"
                )

            if limit and processed_now >= limit:
                break

    summary = {
        "dry_run": False,
        "input_file": str(in_path),
        "output_file": str(out_path),
        "audit_file": str(audit_path),
        "log_file": str(log_path),
        "model": model,
        "confirm_swapped": confirm_swapped,
        "escalation_model": escalation_model,
        "triage_only": triage_only,
        "processed_now": processed_now,
        "skipped_existing": skipped_done,
        "skipped_leakage": skipped_leak,
        "judge_calls_made_now": judge_calls_made,
        "escalations_used_now": escalations_used,
        "decisions_this_run": dict(sorted(decisions.items())),
        "kept_splits_this_run": dict(sorted(kept_splits.items())),
        "kept_buckets_this_run": dict(sorted(kept_buckets.items())),
        "kept_error_modes_this_run": dict(sorted(kept_error_modes.items())),
        "selection_sources_this_run": dict(sorted(selection_sources.items())),
    }

    if summary_file:
        sum_path = Path(summary_file)
        sum_path.parent.mkdir(parents=True, exist_ok=True)
        with sum_path.open("w", encoding="utf-8") as sf:
            json.dump(summary, sf, indent=2)

    return summary


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Deterministic 4-tier triage & OpenRouter LLM-as-a-Judge for on-policy DPO (4-field JSON)"
    )
    parser.add_argument("--input_file", default="dataset/dpo_dataset/sft_onpolicy_candidates.jsonl")
    parser.add_argument("--output_file", default="dataset/dpo_dataset/raw_dpo_onpolicy.jsonl")
    parser.add_argument("--audit_file", default="dataset/dpo_dataset/dpo_logs/judge_sft_preferred_audit.jsonl")
    parser.add_argument("--log_file", default="dataset/dpo_dataset/dpo_logs/judge_onpolicy_log.jsonl")
    parser.add_argument("--summary_file", default="dataset/dpo_dataset/dpo_logs/onpolicy_dpo_summary.json")
    parser.add_argument("--test_benchmark_file", default=DEFAULT_TEST_FILE)
    parser.add_argument(
        "--model",
        default=DEFAULT_LLM_JUDGE_MODEL,
        help="Primary OpenRouter judge model slug",
    )
    parser.add_argument("--base_url", default=OPENROUTER_BASE_URL)
    parser.add_argument("--confirm_swapped", action="store_true")
    parser.add_argument("--escalation_model", default=None)
    parser.add_argument("--max_escalations", type=int, default=0)
    parser.add_argument("--max_tokens", type=int, default=250)
    parser.add_argument("--max_retries", type=int, default=5)
    parser.add_argument("--min_length_ratio", type=float, default=0.5)
    parser.add_argument("--max_length_ratio", type=float, default=2.0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--allow_reasoning", action="store_true")
    parser.add_argument("--triage_only", action="store_true")
    parser.add_argument("--dry_run", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    client = None
    if not args.dry_run and not args.triage_only:
        api_key = load_openrouter_api_key()
        if not api_key:
            raise ValueError(
                "Missing OPENROUTER_API_KEY. Export it in your shell or add it to `.env`, `RLHF/.env`, or `finetune/.env`."
            )
        from openai import OpenAI

        client = OpenAI(
            api_key=api_key,
            base_url=args.base_url,
            default_headers={
                "HTTP-Referer": "https://github.com/HealthCareAgent",
                "X-Title": "HealthCareAgent On-Policy DPO Judge",
            },
        )

    summary = run_triage_and_judge(
        input_file=args.input_file,
        output_file=args.output_file,
        audit_file=args.audit_file,
        log_file=args.log_file,
        summary_file=args.summary_file,
        test_benchmark_file=args.test_benchmark_file,
        model=args.model,
        confirm_swapped=args.confirm_swapped,
        escalation_model=args.escalation_model,
        max_escalations=args.max_escalations,
        max_tokens=args.max_tokens,
        max_retries=args.max_retries,
        min_length_ratio=args.min_length_ratio,
        max_length_ratio=args.max_length_ratio,
        limit=args.limit,
        seed=args.seed,
        disable_reasoning=not args.allow_reasoning,
        triage_only=args.triage_only,
        dry_run=args.dry_run,
        client=client,
    )
    if not args.dry_run:
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
