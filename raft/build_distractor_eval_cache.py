"""Build a deterministic wrong-disease LightRAG context cache for Phase 4 Experiment 3 (RAFT + Distractor-Only).

Reads `eval_results/lightrag_hybrid/retrieved_contexts.jsonl` and assigns every test case a
cached LightRAG context belonging to a *different* disease (prioritizing high-confusion pairs).
Asserts 100% wrong-disease assignment and sets all `ir_metrics` to 0.0.
"""

import argparse
import json
import os
import random
import sys
from collections import Counter, defaultdict
from typing import Any, Dict, List, Mapping, Optional, Tuple

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import DEFAULT_TRAIN_FILE
from core.dataset import load_cases_from_source
from core.diseases import check_disease_match, normalize_disease_name
from raft.build_raft_dataset import (
    DEFAULT_CONFUSION_TOP_K,
    DEFAULT_CONTEXTS_PATH,
    build_empirical_confusion_map,
    load_context_cache,
    pick_distractor_context,
)

DEFAULT_INPUT_CACHE = "eval_results/lightrag_hybrid/retrieved_contexts.jsonl"
DEFAULT_OUTPUT_CACHE = "dataset/raft_dataset/test_distractor_only_contexts.jsonl"


def build_distractor_eval_records(
    records: List[Dict[str, Any]],
    seed: int = 42,
    confusion_map: Optional[Mapping[str, Any]] = None,
    train_path: str = DEFAULT_TRAIN_FILE,
    train_contexts_path: Optional[str] = DEFAULT_CONTEXTS_PATH,
    confusion_top_k: int = DEFAULT_CONFUSION_TOP_K,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    rng = random.Random(seed)

    if confusion_map is None:
        train_cases = load_cases_from_source(train_path)
        train_ctx_cache = (
            load_context_cache(train_contexts_path)
            if train_contexts_path and os.path.isfile(train_contexts_path)
            else None
        )
        resolved_confusion_map, confusion_meta = build_empirical_confusion_map(
            train_cases=train_cases,
            context_cache=train_ctx_cache,
            top_k=confusion_top_k,
        )
    else:
        resolved_confusion_map = confusion_map
        confusion_meta = {
            "method": "custom_override",
            "covered_diseases": len(confusion_map),
        }

    contexts_by_disease: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for rec in records:
        ctx_str = str(rec.get("retrieved_context") or "").strip()
        if not ctx_str:
            continue
        norm_d = normalize_disease_name(str(rec.get("target_disease") or ""))
        if norm_d:
            contexts_by_disease[norm_d].append(rec)

    swapped: List[Dict[str, Any]] = []
    pair_counts: Counter = Counter()

    for rec in records:
        target_disease = str(rec.get("target_disease") or "")
        target_norm = normalize_disease_name(target_disease)
        distractor_ctx, src_norm = pick_distractor_context(
            target_norm_disease=target_norm,
            contexts_by_disease=contexts_by_disease,
            rng=rng,
            confusion_map=resolved_confusion_map,
        )
        assert src_norm != target_norm, (
            f"Distractor swap leaked same disease '{target_norm}' for pair_id={rec.get('pair_id')}"
        )
        assert not check_disease_match(distractor_ctx, target_norm), (
            f"Distractor context text mentioned target disease '{target_norm}' for pair_id={rec.get('pair_id')}"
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
            "distractor_source_disease": src_norm,
            "distractor_target_disease": target_norm,
        }
        swapped.append(new_rec)
        pair_counts[f"{target_norm}<-{src_norm}"] += 1

    summary = {
        "total_cases": len(swapped),
        "same_disease_violations": sum(
            1 for r in swapped if r["distractor_source_disease"] == r["distractor_target_disease"]
        ),
        "target_disease_text_leaks": sum(
            1
            for r in swapped
            if check_disease_match(r["retrieved_context"], r["distractor_target_disease"])
        ),
        "unique_swap_pairs": len(pair_counts),
        "top_swap_pairs": pair_counts.most_common(10),
        "confusion_map_diagnostics": confusion_meta,
    }
    return swapped, summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate wrong-disease distractor-only LightRAG context cache for test ablation."
    )
    parser.add_argument("--input_cache", type=str, default=DEFAULT_INPUT_CACHE)
    parser.add_argument("--output_cache", type=str, default=DEFAULT_OUTPUT_CACHE)
    parser.add_argument("--train_path", type=str, default=DEFAULT_TRAIN_FILE)
    parser.add_argument("--train_contexts_path", type=str, default=DEFAULT_CONTEXTS_PATH)
    parser.add_argument("--confusion_top_k", type=int, default=DEFAULT_CONFUSION_TOP_K)
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not os.path.isfile(args.input_cache):
        raise FileNotFoundError(f"Input LightRAG test context cache not found: {args.input_cache}")

    records: List[Dict[str, Any]] = []
    with open(args.input_cache, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))

    swapped, summary = build_distractor_eval_records(
        records,
        seed=args.seed,
        train_path=args.train_path,
        train_contexts_path=args.train_contexts_path,
        confusion_top_k=args.confusion_top_k,
    )
    assert summary["same_disease_violations"] == 0
    assert summary["target_disease_text_leaks"] == 0

    os.makedirs(os.path.dirname(os.path.abspath(args.output_cache)), exist_ok=True)
    with open(args.output_cache, "w", encoding="utf-8") as f:
        for rec in swapped:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    cmap_diag = summary["confusion_map_diagnostics"]
    print("=" * 75)
    print(" Built Distractor-Only Test Context Cache")
    print(f" Input Cache:             {args.input_cache}")
    print(f" Output Cache:            {args.output_cache}")
    print(f" Total Cases:             {summary['total_cases']}")
    print(f" Same-Disease Violations: {summary['same_disease_violations']}")
    print(f" Target-Disease Text Leaks: {summary['target_disease_text_leaks']}")
    print(f" Unique Swap Pairs:       {summary['unique_swap_pairs']}")
    print(f" Confusion Method:        {cmap_diag.get('method')}")
    print(f" Covered Diseases:        {cmap_diag.get('covered_diseases')}")
    print(f" Used Train RAG Contexts: {cmap_diag.get('used_retrieval_contexts')}")
    if "signals" in cmap_diag:
        print(f" Confusion Signals:       {cmap_diag['signals']}")
    print("=" * 75)


if __name__ == "__main__":
    main()
