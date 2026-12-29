"""Zero-Shot No-RAG v3 Clinical Decision Support Baseline CLI."""

import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

import torch

from core.config import DEFAULT_TEST_FILE
from rag.data import load_test_set, resolve_file_path
from rag.pipeline import run_diagnosis_benchmark


def main() -> None:
    parser = argparse.ArgumentParser(description="Zero-Shot No-RAG v3 Clinical Baseline")
    parser.add_argument("--test-file", default=None, help="Path to test_benchmark.jsonl")
    parser.add_argument("--output-dir", default=".", help="Directory to save CSV/JSON outputs")
    parser.add_argument("--only-positive", action="store_true", help="Filter clinical_label == POSITIVE only")
    parser.add_argument("--max-cases", type=int, default=None, help="Optional pilot limit")
    parser.add_argument("--max-workers", type=int, default=4, help="Ragas parallel workers")
    parser.add_argument("--skip-ragas", action="store_true", help="Skip Ragas LLM-as-a-Judge step")
    args = parser.parse_args()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[*] Device: {device.upper()}")

    test_file = resolve_file_path(
        [args.test_file, DEFAULT_TEST_FILE, "test_benchmark.jsonl"],
        "test_benchmark.jsonl",
    )
    eval_df = load_test_set(test_file, only_positive=args.only_positive, max_cases=args.max_cases)
    print(f"[OK] Loaded Test: {len(eval_df)} records ({eval_df['case_id'].nunique()} patients).")

    suffix = "v3_positive" if args.only_positive else "v3"
    run_diagnosis_benchmark(
        eval_df=eval_df,
        output_dir=args.output_dir,
        run_name=f"{suffix}_llama32_3b",
        device=device,
        retriever=None,
        max_workers=args.max_workers,
        skip_ragas=args.skip_ragas,
    )


if __name__ == "__main__":
    main()
