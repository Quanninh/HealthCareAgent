"""Validate and split raw 4-field JSON DPO preference pairs with zero patient leakage."""

import argparse
import json
import os
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import DEFAULT_TEST_FILE
from core.dataset import load_case_ids, write_jsonl as _core_write_jsonl
from core.evaluation.json_validator import validate_clinical_json
from core.prompts import serialize_clinical_output

VALID_ERROR_MODES = {
    "BROKEN_JSON_OR_SCHEMA",
    "EPISTEMIC_VIOLATION",
    "DIAGNOSIS_OR_SUFFICIENCY_MISMATCH",
    "REASONING_QUALITY",
}


def extract_message_text(field: Any) -> str:
    """Extracts text content from TRL conversational format, dict, or plain string."""
    if isinstance(field, str):
        return field.strip()
    if isinstance(field, dict):
        if "content" in field:
            return str(field.get("content") or "").strip()
        return serialize_clinical_output(field)
    if isinstance(field, list) and field:
        first = field[0]
        if isinstance(first, dict):
            return str(first.get("content") or "").strip()
    return ""


def validate_dpo_record(
    record: Dict[str, Any],
    min_length_ratio: float = 0.5,
    max_length_ratio: float = 2.0,
    allow_broken_format_rejected: bool = False,
) -> Tuple[bool, str]:
    """
    Validates a raw 4-field DPO preference record:
      1. Required `input` (or legacy `prompt`), `chosen`, `rejected`.
      2. `chosen` must pass `json_schema_openai` validation.
      3. `rejected` must differ from `chosen` and pass `json_schema_openai` validation
         (unless `allow_broken_format_rejected=True` and `error_mode == "BROKEN_JSON_OR_SCHEMA"`).
      4. `error_mode` (when present) must be one of the 4 canonical modes.
      5. Character-count length ratio `len(rejected) / len(chosen)` within `[min_length_ratio, max_length_ratio]`
         (skipped for `BROKEN_JSON_OR_SCHEMA` when `allow_broken_format_rejected=True` to allow truncated JSON).
    """
    patient_input = record.get("input")
    prompt = record.get("prompt")
    has_input = isinstance(patient_input, str) and bool(patient_input.strip())
    has_prompt = bool(prompt) and (not isinstance(prompt, list) or len(prompt) > 0)
    if not has_input and not has_prompt:
        return False, "missing_input"

    chosen_text = extract_message_text(record.get("chosen"))
    rejected_text = extract_message_text(record.get("rejected"))
    if not chosen_text:
        return False, "empty_chosen"
    if not rejected_text:
        return False, "empty_rejected"

    if rejected_text.strip() == chosen_text.strip():
        return False, "identical_to_chosen"

    chosen_val = validate_clinical_json(chosen_text)
    if not chosen_val["valid"]:
        return False, "chosen_invalid_clinical_json"

    error_mode = str(record.get("error_mode") or "").strip().upper()
    if error_mode and error_mode not in VALID_ERROR_MODES:
        return False, f"unknown_error_mode:{error_mode}"

    if error_mode == "BROKEN_JSON_OR_SCHEMA" and not allow_broken_format_rejected:
        return False, "broken_json_rejected_disabled"

    rejected_val = validate_clinical_json(rejected_text)
    if not rejected_val["valid"]:
        if not (allow_broken_format_rejected and error_mode == "BROKEN_JSON_OR_SCHEMA"):
            return False, "rejected_invalid_clinical_json"

    # Character-count length ratio check (compact JSON has few whitespace delimiters)
    chosen_chars = len(chosen_text)
    rejected_chars = len(rejected_text)
    if chosen_chars == 0:
        return False, "empty_chosen"

    if not (allow_broken_format_rejected and error_mode == "BROKEN_JSON_OR_SCHEMA"):
        ratio = rejected_chars / chosen_chars
        if ratio < min_length_ratio:
            return False, "rejected_too_short"
        if ratio > max_length_ratio:
            return False, "rejected_too_long"

    return True, "ok"


def load_test_case_ids(test_file: Optional[str]) -> Set[str]:
    """Loads `case_id`s from `dataset/test.jsonl` to guard against patient leakage."""
    return load_case_ids(test_file or "")


def group_case_key(record: Dict[str, Any], idx: int) -> str:
    """Returns canonical patient group key (`case_id`, falling back to `pair_id` or row index)."""
    cid = str(record.get("case_id") or "").strip()
    if cid:
        return cid
    pid = str(record.get("pair_id") or "").strip()
    if pid:
        return pid.split("::", 1)[0]
    return f"row_{idx}"


def split_by_case_id(
    records: List[Dict[str, Any]],
    val_ratio: float = 0.1,
    seed: int = 42,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Splits preference pairs into train and val grouped strictly by `case_id`
    (zero patient leakage), stratified by `(raft_bucket, error_mode)` (or `(split, error_mode)`).
    """
    if not records:
        return [], []
    if val_ratio <= 0.0:
        return list(records), []

    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for idx, rec in enumerate(records):
        groups[group_case_key(rec, idx)].append(rec)

    strata: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for cid in sorted(groups.keys()):
        first = groups[cid][0]
        primary_key = str(first.get("raft_bucket") or first.get("split") or "default").strip()
        mode_key = str(first.get("error_mode") or "UNKNOWN").strip().upper()
        strata[(primary_key, mode_key)].append(cid)

    rng = random.Random(seed)
    train_ids: Set[str] = set()
    val_ids: Set[str] = set()

    for key in sorted(strata.keys()):
        cids = list(strata[key])
        rng.shuffle(cids)
        if len(cids) <= 1:
            train_ids.update(cids)
            continue
        n_val = max(1, int(round(len(cids) * val_ratio)))
        n_val = min(n_val, len(cids) - 1)
        val_ids.update(cids[:n_val])
        train_ids.update(cids[n_val:])

    assert train_ids.isdisjoint(val_ids), "Patient leakage detected between train and val splits!"

    train_records: List[Dict[str, Any]] = []
    val_records: List[Dict[str, Any]] = []
    for cid in sorted(train_ids):
        train_records.extend(groups[cid])
    for cid in sorted(val_ids):
        val_records.extend(groups[cid])

    rng.shuffle(train_records)
    rng.shuffle(val_records)
    return train_records, val_records


def _summarize_split(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    splits = Counter(str(r.get("split") or "unknown") for r in records)
    buckets = Counter(str(r.get("raft_bucket") or "unknown") for r in records)
    modes = Counter(str(r.get("error_mode") or "UNKNOWN").upper() for r in records)
    case_ids = {group_case_key(r, i) for i, r in enumerate(records)}
    summary: Dict[str, Any] = {
        "total_records": len(records),
        "unique_case_ids": len(case_ids),
        "splits": dict(sorted(splits.items())),
        "raft_buckets": dict(sorted(buckets.items())),
        "error_modes": dict(sorted(modes.items())),
    }
    if any(r.get("selection_source") for r in records):
        sources = Counter(str(r.get("selection_source") or "unknown") for r in records)
        summary["selection_sources"] = dict(sorted(sources.items()))
    return summary


def write_jsonl(path: Path, records: List[Dict[str, Any]]) -> None:
    _core_write_jsonl(str(path), records)


def prepare_dpo_dataset(
    input_file: str,
    train_output: str,
    val_output: str,
    summary_output: Optional[str] = None,
    test_benchmark_file: Optional[str] = DEFAULT_TEST_FILE,
    val_ratio: float = 0.1,
    min_length_ratio: float = 0.5,
    max_length_ratio: float = 2.0,
    allow_broken_format_rejected: bool = False,
    seed: int = 42,
) -> Dict[str, Any]:
    in_path = Path(input_file)
    if not in_path.exists():
        raise FileNotFoundError(f"Raw DPO pairs file not found: {in_path}")

    test_case_ids = load_test_case_ids(test_benchmark_file)

    total_raw = 0
    drop_reasons: Counter = Counter()
    seen_case_ids: Set[str] = set()
    valid_records: List[Dict[str, Any]] = []

    with in_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            total_raw += 1
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                drop_reasons["json_decode_error"] += 1
                continue

            cid = str(rec.get("case_id") or rec.get("pair_id") or "").strip()
            if cid and cid in seen_case_ids:
                drop_reasons["duplicate_case_id"] += 1
                continue

            if cid and cid in test_case_ids:
                drop_reasons["test_leakage_blocked"] += 1
                continue

            ok, reason = validate_dpo_record(
                rec,
                min_length_ratio=min_length_ratio,
                max_length_ratio=max_length_ratio,
                allow_broken_format_rejected=allow_broken_format_rejected,
            )
            if not ok:
                drop_reasons[reason] += 1
                continue

            if cid:
                seen_case_ids.add(cid)
            # Ensure retrieved_context and raft_bucket are preserved cleanly
            rec.setdefault("retrieved_context", "")
            rec.setdefault("raft_bucket", "C_no_rag")
            valid_records.append(rec)

    train_records, val_records = split_by_case_id(
        valid_records,
        val_ratio=val_ratio,
        seed=seed,
    )

    train_cids = {group_case_key(r, i) for i, r in enumerate(train_records)}
    val_cids = {group_case_key(r, i) for i, r in enumerate(val_records)}
    train_val_leakage = len(train_cids & val_cids)
    test_leakage = len((train_cids | val_cids) & test_case_ids)

    write_jsonl(Path(train_output), train_records)
    write_jsonl(Path(val_output), val_records)

    summary = {
        "input_file": str(in_path),
        "total_raw_records": total_raw,
        "total_kept_records": len(valid_records),
        "total_dropped_records": total_raw - len(valid_records),
        "drop_reasons": dict(sorted(drop_reasons.items())),
        "patient_leakage_train_val": train_val_leakage,
        "patient_leakage_with_test": test_leakage,
        "config": {
            "val_ratio": val_ratio,
            "min_length_ratio": min_length_ratio,
            "max_length_ratio": max_length_ratio,
            "allow_broken_format_rejected": allow_broken_format_rejected,
            "seed": seed,
        },
        "splits": {
            "train_dpo": _summarize_split(train_records),
            "val_dpo": _summarize_split(val_records),
        },
    }

    if summary_output:
        sum_path = Path(summary_output)
        sum_path.parent.mkdir(parents=True, exist_ok=True)
        with sum_path.open("w", encoding="utf-8") as sf:
            json.dump(summary, sf, indent=2)

    return summary


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Filter raw 4-field DPO pairs and create patient-leak-free train/val splits"
    )
    parser.add_argument("--input_file", default="dataset/dpo_dataset/raw_dpo_onpolicy.jsonl")
    parser.add_argument("--train_output", default="dataset/dpo_dataset/train_dpo_onpolicy.jsonl")
    parser.add_argument("--val_output", default="dataset/dpo_dataset/val_dpo_onpolicy.jsonl")
    parser.add_argument("--summary_output", default="dataset/dpo_dataset/dpo_split_summary.json")
    parser.add_argument(
        "--test_benchmark_file",
        default=DEFAULT_TEST_FILE,
        help="Path to dataset/test.jsonl used to verify zero patient leakage",
    )
    parser.add_argument("--val_ratio", type=float, default=0.1)
    parser.add_argument("--min_length_ratio", type=float, default=0.5)
    parser.add_argument("--max_length_ratio", type=float, default=2.0)
    parser.add_argument(
        "--allow_broken_format_rejected",
        action="store_true",
        help="Allow on-policy BROKEN_JSON_OR_SCHEMA rejected responses",
    )
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    summary = prepare_dpo_dataset(
        input_file=args.input_file,
        train_output=args.train_output,
        val_output=args.val_output,
        summary_output=args.summary_output,
        test_benchmark_file=args.test_benchmark_file,
        val_ratio=args.val_ratio,
        min_length_ratio=args.min_length_ratio,
        max_length_ratio=args.max_length_ratio,
        allow_broken_format_rejected=args.allow_broken_format_rejected,
        seed=args.seed,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
