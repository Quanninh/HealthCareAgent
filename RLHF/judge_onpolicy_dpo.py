import os
import sys
import re
import json
import time
import random
import hashlib
import argparse
from pathlib import Path
from collections import Counter
from typing import Any, Dict, List, Optional, Set, Tuple

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from finetune.evaluate_model import (
    check_disease_match,
    normalize_text_for_eval,
    parse_structured_3part_output,
)
from RLHF.prepare_dpo_dataset import load_test_case_ids

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def normalize_multiline_text(text: str) -> str:
    """Strips trailing whitespace on every line to avoid spurious whitespace shortcuts in DPO."""
    return "\n".join(line.rstrip() for line in str(text or "").splitlines()).strip()


def load_openrouter_api_key(env_path: Optional[str] = None) -> Optional[str]:
    """
    Loads OPENROUTER_API_KEY from environment variables or a local .env file
    (checking explicit env_path, `RLHF/.env`, `finetune/.env`, and repo root `.env`).
    """
    api_key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if api_key:
        return api_key

    candidate_paths = []
    if env_path:
        candidate_paths.append(env_path)
    else:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        repo_root = os.path.dirname(script_dir)
        candidate_paths.extend([
            os.path.join(script_dir, ".env"),
            os.path.join(repo_root, "finetune", ".env"),
            os.path.join(repo_root, ".env"),
        ])

    for path in candidate_paths:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    if line.startswith("export "):
                        line = line[len("export "):].strip()
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip('"').strip("'")
                    if key == "OPENROUTER_API_KEY" and val:
                        os.environ.setdefault("OPENROUTER_API_KEY", val)
                        return val
        except OSError:
            continue

    return None

JUDGE_SYSTEM_PROMPT = """You are a senior infectious disease clinician evaluating two 3-part clinical adjudication responses (Response A and Response B) for the same patient SOAP note.

Evaluate strictly on clinical accuracy and factual grounding against the SOAP note:
1. Factual Grounding: Penalize any hallucinated lab values, microbiology, imaging findings, or treatments not supported by the SOAP note.
2. Confirmatory Evidence & Rule-Out Reasoning: Reward accurate citation of definitive confirmatory tests (culture, PCR, histopathology, serology) or valid rule-out reasoning (distinguishing colonization/historical antibodies from active disease).
3. Clinical Precision: Ignore verbosity or writing flair—a concise, factually grounded response is better than a longer response with unsupported claims.

Return ONLY a valid JSON object with no markdown fences or extra text:
{
  "winner": "A" | "B" | "TIE",
  "margin": "clear" | "slight",
  "hallucination_in_A": true | false,
  "hallucination_in_B": true | false,
  "reason": "One concise sentence explaining the clinical difference."
}"""

JUDGE_USER_PROMPT_TEMPLATE = """=== TARGET DISEASE ===
{target_disease}

=== CLINICAL PRESENTATION (SOAP NOTE) ===
{clinical_presentation}

=== RESPONSE A ===
{response_a}

=== RESPONSE B ===
{response_b}

Compare Response A and Response B and return the JSON verdict now:"""


def compute_candidate_divergence(candidate_text: str, chosen_text: str) -> Tuple[float, int]:
    """
    Computes token Jaccard overlap on `Assessment & Confirmation`.
    Returns `(overlap_score, -word_count)` so sorting ascending picks the lowest
    overlap (most divergent) candidate and breaks ties by longest response.
    """
    cand_assess = parse_structured_3part_output(candidate_text)["assessment_text"]
    gt_assess = parse_structured_3part_output(chosen_text)["assessment_text"]

    cand_toks = set(normalize_text_for_eval(cand_assess).split())
    gt_toks = set(normalize_text_for_eval(gt_assess).split())

    if not cand_toks and not gt_toks:
        jaccard = 1.0
    elif not cand_toks or not gt_toks:
        jaccard = 0.0
    else:
        jaccard = len(cand_toks & gt_toks) / max(1, len(cand_toks | gt_toks))

    return (jaccard, -len(candidate_text.split()))


def _in_length_ratio(candidate_text: str, chosen_text: str, min_ratio: float, max_ratio: float) -> bool:
    gt_words = len(chosen_text.split())
    cand_words = len(candidate_text.split())
    if gt_words == 0 or cand_words == 0:
        return False
    ratio = cand_words / gt_words
    return min_ratio <= ratio <= max_ratio


def triage_candidates(
    record: Dict[str, Any],
    min_length_ratio: float = 0.5,
    max_length_ratio: float = 2.0,
) -> Dict[str, Any]:
    """
    Step 2 deterministic clinical triage:
      - Priority 1: Label mismatch (`FLIP_TO_POSITIVE` / `FLIP_TO_NEGATIVE`).
      - Priority 2: Wrong Target Disease or broken 3-part format
        (`WRONG_TARGET_DISEASE` / `BROKEN_FORMAT`).
      - Priority 3: Same-label & format -> pick most divergent non-identical
        candidate for LLM-as-a-Judge (or discard if all match GT identically).
    """
    chosen = normalize_multiline_text(record.get("chosen", ""))
    gt_label = str(record.get("clinical_label") or "").strip().upper()
    if gt_label not in ("POSITIVE", "NEGATIVE"):
        parsed_gt = parse_structured_3part_output(chosen)
        gt_label = str(parsed_gt["clinical_label"] or "").strip().upper()
    target_disease = str(record.get("target_disease") or "").strip()

    raw_candidates = record.get("candidates") or []
    cleaned_candidates = [normalize_multiline_text(c) for c in raw_candidates if normalize_multiline_text(c)]
    if not cleaned_candidates:
        return {
            "action": "discard",
            "reason": "no_non_empty_candidates",
            "selection_source": "deterministic_empty",
            "candidate": None,
        }

    label_flips: List[Tuple[Tuple[int, int, float, int], str, str]] = []
    wrong_disease: List[Tuple[Tuple[int, float, int], str]] = []
    broken_format: List[Tuple[Tuple[int, float, int], str]] = []
    same_label_non_identical: List[Tuple[Tuple[int, float, int], str]] = []

    for cand in cleaned_candidates:
        if cand == chosen:
            continue

        parsed_c = parse_structured_3part_output(cand)
        pred_label = parsed_c["clinical_label"]
        has_3part = bool(parsed_c["has_3part_format"])
        pred_disease = parsed_c["target_disease"] or ""
        disease_ok = bool(pred_disease) and (
            check_disease_match(pred_disease, target_disease) if target_disease else True
        )
        in_len = _in_length_ratio(cand, chosen, min_length_ratio, max_length_ratio)
        overlap, neg_len = compute_candidate_divergence(cand, chosen)

        if pred_label in ("POSITIVE", "NEGATIVE") and gt_label in ("POSITIVE", "NEGATIVE") and pred_label != gt_label:
            # Prefer valid 3-part format and length-ratio compliant label flips
            rank = (0 if has_3part else 1, 0 if in_len else 1, overlap, neg_len)
            label_flips.append((rank, cand, pred_label))
        elif has_3part and not disease_ok:
            rank = (0 if in_len else 1, overlap, neg_len)
            wrong_disease.append((rank, cand))
        elif not has_3part:
            rank = (0 if in_len else 1, overlap, neg_len)
            broken_format.append((rank, cand))
        else:
            rank = (0 if in_len else 1, overlap, neg_len)
            same_label_non_identical.append((rank, cand))

    # Priority 1: Label Flip Failure
    if label_flips:
        label_flips.sort(key=lambda item: item[0])
        _, best_cand, pred_label = label_flips[0]
        error_mode = "FLIP_TO_POSITIVE" if gt_label == "NEGATIVE" else "FLIP_TO_NEGATIVE"
        return {
            "action": "auto_pair",
            "candidate": best_cand,
            "error_mode": error_mode,
            "selection_source": "deterministic_label_mismatch",
            "judge_model": None,
            "judge_reason": f"SFT predicted {pred_label} on a {gt_label} ground-truth case.",
        }

    # Priority 2: Wrong Target Disease or Broken 3-Part Format
    if wrong_disease:
        wrong_disease.sort(key=lambda item: item[0])
        _, best_cand = wrong_disease[0]
        pred_dis = parse_structured_3part_output(best_cand)["target_disease"] or "UNKNOWN"
        return {
            "action": "auto_pair",
            "candidate": best_cand,
            "error_mode": "WRONG_TARGET_DISEASE",
            "selection_source": "deterministic_format_or_disease",
            "judge_model": None,
            "judge_reason": f"SFT predicted wrong target disease '{pred_dis}' (expected '{target_disease}').",
        }

    if broken_format:
        broken_format.sort(key=lambda item: item[0])
        _, best_cand = broken_format[0]
        return {
            "action": "auto_pair",
            "candidate": best_cand,
            "error_mode": "BROKEN_FORMAT",
            "selection_source": "deterministic_format_or_disease",
            "judge_model": None,
            "judge_reason": "SFT output failed 3-part format compliance.",
        }

    # Priority 3: All non-empty candidates match GT label, disease, and format
    if not same_label_non_identical:
        return {
            "action": "discard",
            "reason": "all_candidates_identical_to_gt",
            "selection_source": "deterministic_identical",
            "candidate": None,
        }

    same_label_non_identical.sort(key=lambda item: item[0])
    _, best_cand = same_label_non_identical[0]
    return {
        "action": "judge",
        "candidate": best_cand,
        "error_mode": "UNGROUNDED_REASONING",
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

    hall_a = _coerce_bool(data["hallucination_in_A"], "hallucination_in_A")
    hall_b = _coerce_bool(data["hallucination_in_B"], "hallucination_in_B")
    reason = str(data["reason"]).strip()

    return {
        "winner": winner,
        "margin": margin,
        "hallucination_in_A": hall_a,
        "hallucination_in_B": hall_b,
        "reason": reason,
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
    Applies the Ground-Truth Anchor Rule from Guideline Section 3:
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
    target_disease: str,
    clinical_presentation: str,
    response_a: str,
    response_b: str,
) -> str:
    return JUDGE_USER_PROMPT_TEMPLATE.format(
        target_disease=target_disease,
        clinical_presentation=clinical_presentation,
        response_a=response_a,
        response_b=response_b,
    )


def choose_gt_position(seed: int, pair_id: str, salt: str = "pass1") -> str:
    """Deterministic per-pair randomization of GT position ('A' or 'B')."""
    digest = hashlib.sha256(f"{seed}:{salt}:{pair_id}".encode("utf-8")).hexdigest()
    return "A" if int(digest[:8], 16) % 2 == 0 else "B"


def _is_unsupported_param_error(exc: Exception, keyword: str) -> bool:
    msg = str(exc).lower()
    return keyword.lower() in msg and any(
        hint in msg for hint in ("unsupported", "not support", "unknown", "invalid", "400", "unrecognized")
    )


def call_judge_api(
    client: Any,
    model: str,
    target_disease: str,
    clinical_presentation: str,
    response_a: str,
    response_b: str,
    max_tokens: int = 200,
    max_retries: int = 5,
    disable_reasoning: bool = True,
) -> Dict[str, Any]:
    """
    Calls OpenRouter chat completions with temperature=0.0 and validates JSON verdict.
    Gracefully drops `response_format` or `extra_body.reasoning` if a provider rejects them.
    """
    user_prompt = build_judge_user_prompt(
        target_disease=target_disease,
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


def load_done_pair_ids(
    log_path: Path,
    output_path: Path,
    audit_path: Path,
) -> Set[str]:
    """Loads already-processed `pair_id`s for idempotent resume."""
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
                    pid = obj.get("pair_id")
                    if pid:
                        done_ids.add(str(pid))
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
    output_file: str = "dataset/raw_dpo_onpolicy.jsonl",
    audit_file: str = "dataset/dpo_dataset/dpo_logs/judge_sft_preferred_audit.jsonl",
    log_file: str = "dataset/dpo_dataset/dpo_logs/judge_onpolicy_log.jsonl",
    summary_file: Optional[str] = "dataset/dpo_dataset/dpo_logs/onpolicy_dpo_summary.json",
    test_benchmark_file: Optional[str] = "dataset/test_benchmark.jsonl",
    model: str = "openai/gpt-4.1-mini",
    confirm_swapped: bool = False,
    escalation_model: Optional[str] = None,
    max_escalations: int = 0,
    max_tokens: int = 200,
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
    """Executes Step 2 deterministic triage and Step 3 LLM-as-a-Judge with idempotent resume."""
    in_path = Path(input_file)
    if not in_path.exists():
        raise FileNotFoundError(f"Candidates input file not found: {in_path}")

    if "test_benchmark" in in_path.name.lower():
        raise ValueError(
            f"Refusing to run triage/judge on test benchmark file '{in_path}'. "
            "Use dataset/sft_onpolicy_candidates.jsonl generated from dataset/train_sft.jsonl."
        )

    test_case_ids = load_test_case_ids(test_benchmark_file)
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
                    gt_pos = choose_gt_position(seed, str(rec.get("pair_id", "")), salt="pass1")
                    resp_a, resp_b = (chosen, cand) if gt_pos == "A" else (cand, chosen)
                    sample_prompt = build_judge_user_prompt(
                        target_disease=str(rec.get("target_disease", "")),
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

    done_ids = load_done_pair_ids(
        log_path=log_path,
        output_path=out_path,
        audit_path=audit_path,
    )
    if done_ids:
        print(f"Resuming: {len(done_ids)} pair_ids already processed.")

    decisions: Counter = Counter()
    kept_labels: Counter = Counter()
    kept_error_modes: Counter = Counter()
    selection_sources: Counter = Counter()

    processed_now = 0
    skipped_done = 0
    skipped_leak = 0
    escalations_used = 0
    judge_calls_made = 0

    def _run_one_call(
        call_model: str,
        target_disease: str,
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
            target_disease=target_disease,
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
            cid = str(rec.get("case_id") or "")
            if cid and cid in test_case_ids:
                skipped_leak += 1
                continue

            pair_id = str(rec.get("pair_id") or "").strip()
            if pair_id and pair_id in done_ids:
                skipped_done += 1
                continue

            chosen = normalize_multiline_text(rec.get("chosen", ""))
            soap_input = normalize_multiline_text(rec.get("input", ""))
            target_disease = str(rec.get("target_disease") or "").strip()
            gt_label = str(rec.get("clinical_label") or "").strip().upper()
            if gt_label not in ("POSITIVE", "NEGATIVE"):
                gt_label = str(parse_structured_3part_output(chosen)["clinical_label"] or "").strip().upper()

            tri = triage_candidates(
                rec,
                min_length_ratio=min_length_ratio,
                max_length_ratio=max_length_ratio,
            )

            log_entry: Dict[str, Any] = {
                "case_id": cid,
                "pair_id": pair_id,
                "target_disease": target_disease,
                "clinical_label": gt_label,
                "selection_source": tri.get("selection_source"),
            }

            if tri["action"] == "auto_pair":
                dpo_rec = {
                    "case_id": cid,
                    "pair_id": pair_id,
                    "target_disease": target_disease,
                    "clinical_label": gt_label,
                    "error_mode": tri["error_mode"],
                    "selection_source": tri["selection_source"],
                    "judge_model": None,
                    "judge_reason": tri["judge_reason"],
                    "input": soap_input,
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
                kept_labels[gt_label] += 1
                kept_error_modes[tri["error_mode"]] += 1
                selection_sources[tri["selection_source"]] += 1

            elif tri["action"] == "discard":
                log_entry["decision"] = f"discard:{tri['reason']}"
                flog.write(json.dumps(log_entry, ensure_ascii=False) + "\n")
                flog.flush()
                decisions[f"discard:{tri['reason']}"] += 1
                selection_sources[tri["selection_source"]] += 1

            else:
                # Action == "judge"
                if triage_only:
                    continue

                cand = tri["candidate"]
                gt_pos_1 = choose_gt_position(seed, pair_id, salt="pass1")
                v1, m1, d1 = _run_one_call(
                    call_model=model,
                    target_disease=target_disease,
                    clinical_presentation=soap_input,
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

                # Option A: Swapped confirmation on GT clear wins
                if confirm_swapped and d1 == "keep":
                    gt_pos_2 = "B" if gt_pos_1 == "A" else "A"
                    v2, m2, d2 = _run_one_call(
                        call_model=model,
                        target_disease=target_disease,
                        clinical_presentation=soap_input,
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

                # Option B: Escalate borderline (slight) or SFT-preferred cases
                elif (
                    escalation_model
                    and d1 in ("discard_slight", "quarantine_sft_preferred")
                    and (max_escalations <= 0 or escalations_used < max_escalations)
                ):
                    gt_pos_esc = choose_gt_position(seed, pair_id, salt="escalation")
                    ve, me, de = _run_one_call(
                        call_model=escalation_model,
                        target_disease=target_disease,
                        clinical_presentation=soap_input,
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
                        "pair_id": pair_id,
                        "target_disease": target_disease,
                        "clinical_label": gt_label,
                        "error_mode": "UNGROUNDED_REASONING",
                        "selection_source": final_source,
                        "judge_model": final_model,
                        "judge_reason": final_verdict["reason"],
                        "input": soap_input,
                        "chosen": chosen,
                        "rejected": cand,
                    }
                    fout.write(json.dumps(dpo_rec, ensure_ascii=False) + "\n")
                    fout.flush()
                    kept_labels[gt_label] += 1
                    kept_error_modes["UNGROUNDED_REASONING"] += 1
                elif final_decision == "quarantine_sft_preferred":
                    audit_rec = {
                        "case_id": cid,
                        "pair_id": pair_id,
                        "target_disease": target_disease,
                        "clinical_label": gt_label,
                        "gt_position": final_gt_pos,
                        "judge_model": final_model,
                        "verdict": final_verdict,
                        "input": soap_input,
                        "chosen": chosen,
                        "candidate": cand,
                    }
                    faudit.write(json.dumps(audit_rec, ensure_ascii=False) + "\n")
                    faudit.flush()

                flog.write(json.dumps(log_entry, ensure_ascii=False) + "\n")
                flog.flush()

                decisions[final_decision] += 1
                selection_sources[final_source] += 1

            if pair_id:
                done_ids.add(pair_id)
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
        "kept_labels_this_run": dict(sorted(kept_labels.items())),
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
        description="Deterministic clinical triage & OpenRouter LLM-as-a-Judge for on-policy DPO"
    )
    parser.add_argument("--input_file", default="dataset/sft_onpolicy_candidates.jsonl")
    parser.add_argument("--output_file", default="dataset/raw_dpo_onpolicy.jsonl")
    parser.add_argument("--audit_file", default="dataset/dpo_dataset/dpo_logs/judge_sft_preferred_audit.jsonl")
    parser.add_argument("--log_file", default="dataset/dpo_dataset/dpo_logs/judge_onpolicy_log.jsonl")
    parser.add_argument("--summary_file", default="dataset/dpo_dataset/dpo_logs/onpolicy_dpo_summary.json")
    parser.add_argument("--test_benchmark_file", default="dataset/test_benchmark.jsonl")
    parser.add_argument(
        "--model",
        default="openai/gpt-4.1-mini",
        help="Primary OpenRouter judge model slug (e.g., openai/gpt-4.1-mini, deepseek/deepseek-chat-v3)",
    )
    parser.add_argument("--base_url", default=OPENROUTER_BASE_URL)
    parser.add_argument(
        "--confirm_swapped",
        action="store_true",
        help="Option A: Run a swapped A/B confirmation pass on GT clear wins",
    )
    parser.add_argument(
        "--escalation_model",
        default=None,
        help="Option B: Stage-2 escalation model for slight/SFT-preferred verdicts (e.g., openai/gpt-4.1)",
    )
    parser.add_argument(
        "--max_escalations",
        type=int,
        default=0,
        help="0 = unlimited escalations (set a positive integer to cap)",
    )
    parser.add_argument("--max_tokens", type=int, default=200)
    parser.add_argument("--max_retries", type=int, default=5)
    parser.add_argument("--min_length_ratio", type=float, default=0.5)
    parser.add_argument("--max_length_ratio", type=float, default=2.0)
    parser.add_argument("--limit", type=int, default=0, help="0 = process all records")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--allow_reasoning",
        action="store_true",
        help="Allow hidden reasoning tokens on Gemini models (disabled by default)",
    )
    parser.add_argument(
        "--triage_only",
        action="store_true",
        help="Write deterministic auto-pairs only without calling the Judge API",
    )
    parser.add_argument(
        "--dry_run",
        action="store_true",
        help="Run Step 2 triage in memory and preview a randomized A/B judge prompt",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    client = None
    if not args.dry_run and not args.triage_only:
        api_key = load_openrouter_api_key()
        if not api_key:
            raise ValueError(
                "Missing OPENROUTER_API_KEY. Export it in your shell or add it to "
                "`.env`, `RLHF/.env`, or `finetune/.env`."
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
