import os
import sys
import json
import random
import argparse
from pathlib import Path
from collections import defaultdict, Counter
from typing import Dict, List, Any, Tuple, Optional, Set

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from finetune.evaluate_model import parse_structured_3part_output


def extract_message_text(field: Any) -> str:
    """
    Extracts text content from TRL conversational format
    ([{"role": "assistant", "content": "..."}]) or a plain string.
    """
    if isinstance(field, str):
        return field.strip()
    if isinstance(field, list) and field:
        first = field[0]
        if isinstance(first, dict):
            return str(first.get("content") or "").strip()
    if isinstance(field, dict):
        return str(field.get("content") or "").strip()
    return ""


def validate_dpo_record(
    record: Dict[str, Any],
    min_length_ratio: float = 0.5,
    max_length_ratio: float = 2.0,
    allow_broken_format_rejected: bool = False,
) -> Tuple[bool, str]:
    """
    Validates a raw DPO pair record against quality gates:
      1. Required input field (`input` SOAP presentation or legacy `prompt`), `chosen`, `rejected`.
      2. 3-part format check on `chosen`, and on `rejected` (unless
         `allow_broken_format_rejected=True` and `error_mode == "BROKEN_FORMAT"`).
      3. Error mode verification (`FLIP_TO_POSITIVE`, `FLIP_TO_NEGATIVE`, `UNGROUNDED_POSITIVE`,
         `UNGROUNDED_REASONING`, `WRONG_TARGET_DISEASE`, `BROKEN_FORMAT`)
         and non-identical `rejected` vs `chosen`.
      4. Word-count length ratio within `[min_length_ratio, max_length_ratio]`.
    Returns `(is_valid, reason)`.
    """
    soap_input = record.get("input")
    prompt = record.get("prompt")
    has_input = isinstance(soap_input, str) and bool(soap_input.strip())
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

    parsed_chosen = parse_structured_3part_output(chosen_text)
    if not parsed_chosen["has_3part_format"]:
        return False, "chosen_missing_3part_format"

    error_mode = str(record.get("error_mode") or "").strip().upper()

    parsed_rejected = parse_structured_3part_output(rejected_text)
    if not parsed_rejected["has_3part_format"]:
        if not (allow_broken_format_rejected and error_mode == "BROKEN_FORMAT"):
            return False, "rejected_missing_3part_format"

    rejected_label = parsed_rejected["clinical_label"]
    gt_label = str(record.get("clinical_label") or parsed_chosen["clinical_label"] or "").strip().upper()

    if error_mode == "FLIP_TO_POSITIVE" and rejected_label != "POSITIVE":
        return False, "error_mode_mismatch_expected_positive"
    if error_mode == "FLIP_TO_NEGATIVE" and rejected_label != "NEGATIVE":
        return False, "error_mode_mismatch_expected_negative"
    if error_mode == "UNGROUNDED_POSITIVE" and rejected_label != "POSITIVE":
        return False, "error_mode_mismatch_expected_ungrounded_positive"
    if error_mode == "UNGROUNDED_REASONING":
        if gt_label in ("POSITIVE", "NEGATIVE") and rejected_label != gt_label:
            return False, "error_mode_mismatch_expected_same_label"
    if error_mode == "BROKEN_FORMAT" and not allow_broken_format_rejected:
        return False, "broken_format_rejected_disabled"

    chosen_words = len(chosen_text.split())
    rejected_words = len(rejected_text.split())
    if chosen_words == 0:
        return False, "empty_chosen"

    ratio = rejected_words / chosen_words
    if ratio < min_length_ratio:
        return False, "rejected_too_short"
    if ratio > max_length_ratio:
        return False, "rejected_too_long"

    return True, "ok"


def load_test_case_ids(test_file: Optional[str]) -> Set[str]:
    """Loads `case_id`s from `test_benchmark.jsonl` (if present) to guard against leakage."""
    ids: Set[str] = set()
    if not test_file or not os.path.exists(test_file):
        return ids
    with open(test_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                cid = obj.get("case_id")
                if cid:
                    ids.add(str(cid))
            except json.JSONDecodeError:
                continue
    return ids


def group_case_key(record: Dict[str, Any], idx: int) -> str:
    """Returns canonical patient group key (`case_id`, falling back to `pair_id` or row index)."""
    cid = str(record.get("case_id") or "").strip()
    if cid:
        return cid
    pid = str(record.get("pair_id") or "").strip()
    if pid:
        return pid.split("::", 1)[0]
    return f"row_{idx}"


def balance_positive_cases(
    records: List[Dict[str, Any]],
    max_positive_ratio: float,
    seed: int = 42,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Optionally caps POSITIVE records to `max_positive_ratio * num_negative` while
    preserving all NEGATIVE records and keeping patient `case_id` groups intact.
    """
    if max_positive_ratio <= 0:
        return records, 0

    neg_count = sum(1 for r in records if str(r.get("clinical_label", "")).upper() == "NEGATIVE")
    if neg_count == 0:
        return records, 0

    target_pos_max = int(round(neg_count * max_positive_ratio))

    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for idx, rec in enumerate(records):
        groups[group_case_key(rec, idx)].append(rec)

    # Always keep every case_id group that contains at least one NEGATIVE record
    kept: List[Dict[str, Any]] = []
    pos_only_groups: List[List[Dict[str, Any]]] = []
    kept_pos = 0

    for cid in sorted(groups.keys()):
        grp = groups[cid]
        has_neg = any(str(r.get("clinical_label", "")).upper() == "NEGATIVE" for r in grp)
        if has_neg:
            kept.extend(grp)
            kept_pos += sum(1 for r in grp if str(r.get("clinical_label", "")).upper() == "POSITIVE")
        else:
            pos_only_groups.append(grp)

    rng = random.Random(seed)
    rng.shuffle(pos_only_groups)

    dropped_pos = 0
    for grp in pos_only_groups:
        if kept_pos < target_pos_max:
            kept.extend(grp)
            kept_pos += len(grp)
        else:
            dropped_pos += len(grp)

    return kept, dropped_pos


def split_by_case_id(
    records: List[Dict[str, Any]],
    val_ratio: float = 0.1,
    seed: int = 42,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Splits preference pairs into train and val grouped strictly by `case_id`
    (zero patient leakage), stratified by whether the case group contains NEGATIVE records.
    """
    if not records:
        return [], []
    if val_ratio <= 0.0:
        return list(records), []

    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for idx, rec in enumerate(records):
        groups[group_case_key(rec, idx)].append(rec)

    neg_case_ids: List[str] = []
    pos_only_case_ids: List[str] = []
    for cid in sorted(groups.keys()):
        if any(str(r.get("clinical_label", "")).upper() == "NEGATIVE" for r in groups[cid]):
            neg_case_ids.append(cid)
        else:
            pos_only_case_ids.append(cid)

    rng = random.Random(seed)
    rng.shuffle(neg_case_ids)
    rng.shuffle(pos_only_case_ids)

    def _take_val(cids: List[str]) -> Tuple[Set[str], Set[str]]:
        if len(cids) <= 1:
            return set(cids), set()
        n_val = max(1, int(round(len(cids) * val_ratio)))
        n_val = min(n_val, len(cids) - 1)
        return set(cids[n_val:]), set(cids[:n_val])

    train_neg_ids, val_neg_ids = _take_val(neg_case_ids)
    train_pos_ids, val_pos_ids = _take_val(pos_only_case_ids)

    train_ids = train_neg_ids | train_pos_ids
    val_ids = val_neg_ids | val_pos_ids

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
    labels = Counter(str(r.get("clinical_label", "UNKNOWN")).upper() for r in records)
    modes = Counter(str(r.get("error_mode", "UNKNOWN")).upper() for r in records)
    case_ids = {group_case_key(r, i) for i, r in enumerate(records)}
    summary: Dict[str, Any] = {
        "total_records": len(records),
        "unique_case_ids": len(case_ids),
        "positive_records": labels.get("POSITIVE", 0),
        "negative_records": labels.get("NEGATIVE", 0),
        "error_modes": dict(sorted(modes.items())),
    }
    if any(r.get("selection_source") for r in records):
        sources = Counter(str(r.get("selection_source") or "unknown") for r in records)
        summary["selection_sources"] = dict(sorted(sources.items()))
    return summary


def write_jsonl(path: Path, records: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def prepare_dpo_dataset(
    input_file: str,
    train_output: str,
    val_output: str,
    summary_output: Optional[str] = None,
    test_benchmark_file: Optional[str] = "dataset/test_benchmark.jsonl",
    val_ratio: float = 0.1,
    min_length_ratio: float = 0.5,
    max_length_ratio: float = 2.0,
    max_positive_ratio: float = 0.0,
    allow_broken_format_rejected: bool = False,
    seed: int = 42,
) -> Dict[str, Any]:
    in_path = Path(input_file)
    if not in_path.exists():
        raise FileNotFoundError(f"Raw DPO pairs file not found: {in_path}")

    test_case_ids = load_test_case_ids(test_benchmark_file)

    total_raw = 0
    drop_reasons: Counter = Counter()
    seen_pair_ids: Set[str] = set()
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

            pair_id = str(rec.get("pair_id") or "").strip()
            if pair_id and pair_id in seen_pair_ids:
                drop_reasons["duplicate_pair_id"] += 1
                continue

            case_id = str(rec.get("case_id") or "").strip()
            if case_id and case_id in test_case_ids:
                drop_reasons["test_benchmark_leakage_blocked"] += 1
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

            if pair_id:
                seen_pair_ids.add(pair_id)
            valid_records.append(rec)

    balanced_records, dropped_for_balance = balance_positive_cases(
        valid_records,
        max_positive_ratio=max_positive_ratio,
        seed=seed,
    )
    if dropped_for_balance > 0:
        drop_reasons["subsampled_positive_for_balance"] += dropped_for_balance

    train_records, val_records = split_by_case_id(
        balanced_records,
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
        "total_valid_before_balance": len(valid_records),
        "total_kept_records": len(balanced_records),
        "total_dropped_records": total_raw - len(balanced_records),
        "drop_reasons": dict(sorted(drop_reasons.items())),
        "patient_leakage_train_val": train_val_leakage,
        "patient_leakage_with_test_benchmark": test_leakage,
        "config": {
            "val_ratio": val_ratio,
            "min_length_ratio": min_length_ratio,
            "max_length_ratio": max_length_ratio,
            "max_positive_ratio": max_positive_ratio,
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
        description="Filter raw DPO pairs and create patient-leak-free train/val splits"
    )
    parser.add_argument("--input_file", default="dataset/raw_dpo_pairs.jsonl")
    parser.add_argument("--train_output", default="dataset/train_dpo.jsonl")
    parser.add_argument("--val_output", default="dataset/val_dpo.jsonl")
    parser.add_argument("--summary_output", default="dataset/dpo_split_summary.json")
    parser.add_argument(
        "--test_benchmark_file",
        default="dataset/test_benchmark.jsonl",
        help="Path to test_benchmark.jsonl used to verify zero patient leakage",
    )
    parser.add_argument("--val_ratio", type=float, default=0.1)
    parser.add_argument("--min_length_ratio", type=float, default=0.5)
    parser.add_argument("--max_length_ratio", type=float, default=2.0)
    parser.add_argument(
        "--max_positive_ratio",
        type=float,
        default=0.0,
        help="Optional cap on POSITIVE:NEGATIVE ratio (e.g., 1.2 keeps ~55/45 POS/NEG; 0.0 keeps all)",
    )
    parser.add_argument(
        "--allow_broken_format_rejected",
        action="store_true",
        help="Allow on-policy BROKEN_FORMAT rejected responses without all 3 required headers",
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
        max_positive_ratio=args.max_positive_ratio,
        allow_broken_format_rejected=args.allow_broken_format_rejected,
        seed=args.seed,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
