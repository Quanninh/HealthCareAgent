"""Backwards-compatible wrapper for `core.dataset` and `core.prompts`."""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import (
    DEFAULT_DATA_DIR,
    DEFAULT_KB_FILE,
    DEFAULT_MANIFEST_FILE,
    DEFAULT_PROMPT_SCHEMA_FILE,
    DEFAULT_SOAP_DIR,
    DEFAULT_TEST_FILE,
    DEFAULT_TRAIN_FILE,
    load_hf_token,
    load_openrouter_api_key,
)
from core.dataset import (
    Dataset,
    assert_not_test_file,
    assert_zero_leakage,
    load_4field_record,
    load_case_ids,
    load_cases_from_source,
    load_context_cache,
    load_dataset_from_path,
    load_soap_record,
    read_jsonl,
    write_jsonl,
)
from core.prompts import (
    DEFAULT_JSON_SCHEMA,
    DEFAULT_QUESTION_OPEN,
    DEFAULT_SYSTEM_PROMPT,
    OBJECTIVE_KEYS,
    SUBJECTIVE_KEYS,
    build_clinical_messages,
    extract_claims_from_presentation,
    format_clinical_prompt,
    format_positive_diseases_prompt,
    format_prompt,
    format_soap_presentation,
    format_target_output,
    serialize_clinical_output,
)

__all__ = [
    "Dataset",
    "DEFAULT_DATA_DIR",
    "DEFAULT_KB_FILE",
    "DEFAULT_MANIFEST_FILE",
    "DEFAULT_PROMPT_SCHEMA_FILE",
    "DEFAULT_SOAP_DIR",
    "DEFAULT_TEST_FILE",
    "DEFAULT_TRAIN_FILE",
    "DEFAULT_JSON_SCHEMA",
    "DEFAULT_QUESTION_OPEN",
    "DEFAULT_SYSTEM_PROMPT",
    "OBJECTIVE_KEYS",
    "SUBJECTIVE_KEYS",
    "load_hf_token",
    "load_openrouter_api_key",
    "read_jsonl",
    "write_jsonl",
    "load_context_cache",
    "load_case_ids",
    "assert_zero_leakage",
    "assert_not_test_file",
    "format_clinical_prompt",
    "build_clinical_messages",
    "serialize_clinical_output",
    "format_soap_presentation",
    "format_positive_diseases_prompt",
    "format_prompt",
    "format_target_output",
    "extract_claims_from_presentation",
    "load_4field_record",
    "load_soap_record",
    "load_dataset_from_path",
    "load_cases_from_source",
]


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Test clinical dataset loader")
    parser.add_argument("--data_path", default=DEFAULT_TRAIN_FILE, help="Path to JSONL dataset")
    parser.add_argument("--format", default="chatml", choices=["chatml", "alpaca"])
    parser.add_argument("--split_filter", default="all", help="Optional split filter (e.g. train_rag, multi_mismatch)")
    parser.add_argument("--sufficiency_filter", default="all", choices=["all", "sufficient", "insufficient_data"])
    parser.add_argument("--limit", type=int, default=2)
    args = parser.parse_args()

    ds = load_dataset_from_path(
        data_path=args.data_path,
        format_type=args.format,
        split_filter=args.split_filter,
        sufficiency_filter=args.sufficiency_filter,
        max_samples=args.limit,
    )
    print(f"\nLoaded {len(ds)} samples.")
