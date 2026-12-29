"""Naive RAG v3 Clinical Decision Support Evaluation CLI."""

import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

import torch

from core.config import DEFAULT_KB_FILE, DEFAULT_TEST_FILE
from rag.data import load_knowledge_base, load_test_set, resolve_file_path
from rag.pipeline import run_diagnosis_benchmark
from rag.retriever import ChromaNaiveRetriever


def main() -> None:
    parser = argparse.ArgumentParser(description="Naive RAG v3 Clinical Evaluation")
    parser.add_argument("--kb-file", default=None, help="Path to rag_knowledge_base.jsonl")
    parser.add_argument("--test-file", default=None, help="Path to test_benchmark.jsonl")
    parser.add_argument("--output-dir", default=".", help="Directory to save CSV/JSON outputs")
    parser.add_argument("--top-k", type=int, default=5, help="Number of chunks to retrieve")
    parser.add_argument("--max-cases", type=int, default=None, help="Optional pilot limit")
    parser.add_argument("--max-workers", type=int, default=4, help="Ragas parallel workers")
    parser.add_argument("--skip-ragas", action="store_true", help="Skip Ragas LLM-as-a-Judge steps")
    args = parser.parse_args()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[*] Device: {device.upper()}")

    kb_file = resolve_file_path(
        [args.kb_file, DEFAULT_KB_FILE, "rag_knowledge_base.jsonl"],
        "rag_knowledge_base.jsonl",
    )
    test_file = resolve_file_path(
        [args.test_file, DEFAULT_TEST_FILE, "test_benchmark.jsonl"],
        "test_benchmark.jsonl",
    )

    df_cases = load_knowledge_base(kb_file)
    kb_case_ids = set(df_cases["case_id"])
    print(f"[OK] Loaded KB: {len(df_cases)} records ({len(kb_case_ids)} patients).")

    eval_df = load_test_set(test_file, kb_case_ids=kb_case_ids, max_cases=args.max_cases)
    print(f"[OK] Loaded Test: {len(eval_df)} records ({eval_df['case_id'].nunique()} patients).")

    retriever = ChromaNaiveRetriever(df_cases=df_cases, device=device)
    ir_metrics = retriever.evaluate_ir(eval_df, k=args.top_k)
    print("[IR METRICS]", ir_metrics)

    run_diagnosis_benchmark(
        eval_df=eval_df,
        output_dir=args.output_dir,
        run_name="v3_llama32_3b",
        device=device,
        retriever=retriever,
        top_k=args.top_k,
        max_workers=args.max_workers,
        skip_ragas=args.skip_ragas,
    )


if __name__ == "__main__":
    main()
