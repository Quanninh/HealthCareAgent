"""Build a deterministic disjoint distractor-only LightRAG context cache for RAFT evaluation ablation.

Assigns every test case a cached LightRAG context that does NOT mention any of the case's
open-world `working_diagnoses` (prioritizing contexts mentioning `less_likely` / `must_not_miss`
differentials when available), and sets all `ir_metrics` to 0.0.
"""

import argparse
import os
import random
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import DEFAULT_TEST_FILE
from core.dataset import load_cases_from_source, read_jsonl, write_jsonl
from core.evaluation.json_validator import (
    context_mentions_any_diagnosis,
    extract_working_diagnoses,
)
from raft.build_raft_dataset import (
    _extract_case_id,
    _extract_differential_candidates,
    pick_distractor_context,
)

DEFAULT_INPUT_CACHE = "eval_results/lightrag_hybrid/retrieved_contexts.jsonl"
DEFAULT_OUTPUT_CACHE = "dataset/raft_dataset/test_distractor_only_contexts.jsonl"


def build_distractor_eval_records(
    records: Sequence[Dict[str, Any]],
    seed: int = 42,
    test_cases: Optional[Sequence[Dict[str, Any]]] = None,
    test_path: Optional[str] = DEFAULT_TEST_FILE,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Assigns every record in `records` a disjoint distractor context whose text
    does NOT mention any diagnosis in the case's `working_diagnoses`.
    """
    rng = random.Random(seed)

    case_lookup: Dict[str, Dict[str, Any]] = {}
    if test_cases is not None:
        for tc in test_cases:
            cid = _extract_case_id(tc)
            if cid:
                case_lookup[cid] = tc
    elif test_path and os.path.isfile(test_path):
        for tc in load_cases_from_source(test_path):
            cid = _extract_case_id(tc)
            if cid:
                case_lookup[cid] = tc

    non_empty_pool = [
        rec for rec in records
        if str(rec.get("retrieved_context") or "").strip()
    ]

    swapped: List[Dict[str, Any]] = []
    leaks = 0
    same_case_violations = 0

    for rec in records:
        cid = _extract_case_id(rec)
        case_meta = case_lookup.get(cid, {})
        wds = (
            rec.get("working_diagnoses")
            or case_meta.get("working_diagnoses")
            or extract_working_diagnoses(rec.get("output"))
            or ([str(rec["target_disease"]).strip()] if rec.get("target_disease") else [])
        )
        diff_cands = _extract_differential_candidates(case_meta) if case_meta else []

        distractor_ctx, src_cid = pick_distractor_context(
            working_diagnoses=wds,
            context_pool=non_empty_pool,
            rng=rng,
            differential_candidates=diff_cands,
            exclude_case_id=cid or None,
        )
        if src_cid and cid and src_cid == cid:
            same_case_violations += 1
        if wds and context_mentions_any_diagnosis(distractor_ctx, wds):
            leaks += 1
            raise AssertionError(
                f"Distractor context leaked working_diagnoses={wds!r} for case_id={cid}"
            )

        new_rec = {
            **rec,
            "retrieved_context": distractor_ctx,
            "context_chars": len(distractor_ctx),
            "ir_metrics": {
                "recall@1": 0.0,
                "recall@3": 0.0,
                "recall@5": 0.0,
                "mrr@1": 0.0,
                "mrr@3": 0.0,
                "mrr@5": 0.0,
            },
            "distractor_source_case_id": src_cid,
        }
        swapped.append(new_rec)

    summary = {
        "total_cases": len(swapped),
        "same_case_violations": same_case_violations,
        "working_diagnosis_text_leaks": leaks,
    }
    return swapped, summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate open-world disjoint distractor-only LightRAG context cache for test ablation."
    )
    parser.add_argument("--input_cache", type=str, default=DEFAULT_INPUT_CACHE)
    parser.add_argument("--output_cache", type=str, default=DEFAULT_OUTPUT_CACHE)
    parser.add_argument("--test_path", type=str, default=DEFAULT_TEST_FILE)
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not os.path.isfile(args.input_cache):
        raise FileNotFoundError(f"Input LightRAG test context cache not found: {args.input_cache}")

    records = read_jsonl(args.input_cache)
    swapped, summary = build_distractor_eval_records(
        records,
        seed=args.seed,
        test_path=args.test_path,
    )
    assert summary["same_case_violations"] == 0
    assert summary["working_diagnosis_text_leaks"] == 0

    write_jsonl(args.output_cache, swapped)

    print("=" * 75)
    print(" Built Disjoint Distractor-Only Test Context Cache")
    print(f" Input Cache:                {args.input_cache}")
    print(f" Output Cache:               {args.output_cache}")
    print(f" Total Cases:                {summary['total_cases']}")
    print(f" Same-Case Violations:       {summary['same_case_violations']}")
    print(f" Working-Diagnosis Leaks:    {summary['working_diagnosis_text_leaks']}")
    print("=" * 75)


if __name__ == "__main__":
    main()
