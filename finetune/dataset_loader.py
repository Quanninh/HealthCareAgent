"""Backwards-compatible wrapper for `core.dataset` and `core.prompts` (default: open-ended / no candidate hint)."""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import (
    DEFAULT_DATA_DIR,
    DEFAULT_MANIFEST_FILE,
    DEFAULT_SOAP_DIR,
    DEFAULT_TEST_FILE,
    DEFAULT_TRAIN_FILE,
    load_hf_token,
)
from core.dataset import (
    Dataset,
    load_cases_from_source,
    load_dataset_from_path,
    load_soap_record,
)
from core.prompts import (
    DEFAULT_QUESTION_OPEN,
    DEFAULT_SYSTEM_PROMPT,
    OBJECTIVE_KEYS,
    SUBJECTIVE_KEYS,
    extract_claims_from_presentation,
    format_positive_diseases_prompt,
    format_soap_presentation,
    format_target_output,
)

__all__ = [
    "Dataset",
    "DEFAULT_DATA_DIR",
    "DEFAULT_MANIFEST_FILE",
    "DEFAULT_SOAP_DIR",
    "DEFAULT_TEST_FILE",
    "DEFAULT_TRAIN_FILE",
    "DEFAULT_QUESTION_OPEN",
    "DEFAULT_SYSTEM_PROMPT",
    "OBJECTIVE_KEYS",
    "SUBJECTIVE_KEYS",
    "load_hf_token",
    "format_soap_presentation",
    "format_positive_diseases_prompt",
    "format_target_output",
    "extract_claims_from_presentation",
    "load_soap_record",
    "load_dataset_from_path",
    "load_cases_from_source",
]


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Test clinical dataset loader")
    parser.add_argument("--data_path", default=DEFAULT_TRAIN_FILE, help="Path to JSONL dataset or SOAP directory")
    parser.add_argument("--format", default="chatml", choices=["chatml", "alpaca"])
    parser.add_argument("--include_candidate_hint", action="store_true", help="Include candidate target disease hint (default: False)")
    parser.add_argument("--no_candidate_hint", action="store_true", help="Omit candidate target disease hint (default behavior)")
    parser.add_argument("--label_filter", default="all", choices=["all", "POSITIVE", "NEGATIVE"])
    parser.add_argument("--limit", type=int, default=2)
    args = parser.parse_args()

    ds = load_dataset_from_path(
        data_path=args.data_path,
        format_type=args.format,
        include_candidate_hint=args.include_candidate_hint and not args.no_candidate_hint,
        label_filter=args.label_filter,
        max_samples=args.limit,
    )
    print(f"\nLoaded {len(ds)} samples.")
