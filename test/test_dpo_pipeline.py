"""
test_dpo_pipeline.py

Unit test suite for the 4-Field DPO Pipeline (`RLHF/`):
1. `generate_dpo_rejected.py`: 5-section JSON off-policy prompt, error-mode routing,
   checkpoint resume by `case_id`, test-file guardrail.
2. `prepare_dpo_dataset.py`: 5-section JSON schema validation, character-count length ratio,
   `allow_broken_format_rejected`, leak-free `case_id` train/val split stratified by
   `(raft_bucket, error_mode)`, and test-leakage blocking.
3. `train_dpo.py`: RAFT-DPO defaults (`max_prompt_length=3584`, `max_length=5632`),
   `format_dpo_example` with/without `retrieved_context`, dry-run diagnostics, and adapter flattening.
"""

import json
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.dataset import load_4field_record
from core.modeling import flatten_saved_adapter_dir
from core.prompts import DEFAULT_SYSTEM_PROMPT, serialize_clinical_output
from RLHF.generate_dpo_rejected import (
    MMEDPO_SYSTEM_PROMPT,
    build_api_user_message,
    build_dpo_record,
    choose_error_mode,
    load_done_case_ids,
    main as generate_main,
    parse_args as parse_offpolicy_args,
)
from RLHF.prepare_dpo_dataset import prepare_dpo_dataset, validate_dpo_record
from RLHF.train_dpo import (
    format_dpo_example,
    parse_args as parse_dpo_args,
    validate_dpo_inputs_dry_run,
)


def _make_json_obj(
    working_diagnoses=None,
    quote: str = "multiple hydatid cysts of the liver",
    rationale: str = "CT shows multiple hydatid cysts of the liver.",
):
    if working_diagnoses is None:
        working_diagnoses = ["Hydatid disease (Echinococcosis)"]
    return {
        "cpa_slr": {
            "timeline": "Referred for abdominal pain; CT performed.",
            "symptoms_and_signs": ["abdominal pain"],
            "location_and_travel": [],
            "risk_factors_and_chronic_history": [],
            "unknown_items": ["duration of pain"],
        },
        "problem_representation": "A 55-year-old woman with abdominal pain and hepatic hydatid cysts.",
        "differential": {
            "likely": list(working_diagnoses),
            "less_likely": ["Simple cyst"],
            "must_not_miss": ["Cholangitis"],
            "evidence_matrix": [
                {
                    "disease_name": working_diagnoses[0],
                    "findings": [
                        {"polarity": "+", "claim": "hepatic cysts", "quote": quote},
                        {"polarity": "?", "claim": "travel history", "quote": ""},
                    ],
                }
            ],
        },
        "unexplained_check": {
            "abnormal_findings": ["hepatic cysts"],
            "accounted_findings": ["hepatic cysts"],
            "unexplained_findings": [],
        },
        "decision": {
            "working_diagnoses": working_diagnoses,
            "data_sufficiency": "sufficient",
            "uncertainty": "low",
            "rationale": rationale,
        },
    }


def _make_raw_dpo_record(
    case_id: str,
    error_mode: str,
    chosen_text: str,
    rejected_text: str,
    raft_bucket: str = "A_hit_oracle_distractor",
    retrieved_context: str = "Historical context snippet.",
    split: str = "train_rag",
) -> dict:
    return {
        "case_id": case_id,
        "split": split,
        "raft_bucket": raft_bucket,
        "error_mode": error_mode,
        "selection_source": "deterministic_epistemic_check",
        "input": "A 55-year-old woman with abdominal pain and multiple hydatid cysts of the liver.",
        "retrieved_context": retrieved_context,
        "chosen": chosen_text,
        "rejected": rejected_text,
    }


class TestDPOPipeline(unittest.TestCase):

    def test_offpolicy_prompt_and_error_modes(self):
        self.assertIn("EPISTEMIC_VIOLATION", MMEDPO_SYSTEM_PROMPT)
        self.assertIn("DIAGNOSIS_OR_SUFFICIENCY_MISMATCH", MMEDPO_SYSTEM_PROMPT)
        self.assertIn("REASONING_QUALITY", MMEDPO_SYSTEM_PROMPT)

        args = parse_offpolicy_args([])
        self.assertEqual(args.max_tokens, 2560)

        rng = random.Random(42)
        self.assertEqual(choose_error_mode("insufficient_data", rng), "DIAGNOSIS_OR_SUFFICIENCY_MISMATCH")
        modes = {choose_error_mode("sufficient", rng) for _ in range(100)}
        self.assertEqual(modes, {"EPISTEMIC_VIOLATION", "DIAGNOSIS_OR_SUFFICIENCY_MISMATCH", "REASONING_QUALITY"})

    def test_build_api_user_message_and_dpo_record(self):
        raw_case = {
            "case_id": "PMC1001",
            "split": "train_rag",
            "input": "A 55-year-old woman with abdominal pain and multiple hydatid cysts of the liver.",
            "output": _make_json_obj(),
            "raft_bucket": "A_hit_oracle_distractor",
            "retrieved_context": "Historical case context.",
        }
        parsed = load_4field_record(raw_case)
        self.assertIsNotNone(parsed)

        msg = build_api_user_message(parsed, "EPISTEMIC_VIOLATION")
        self.assertIn("Error Mode: EPISTEMIC_VIOLATION", msg)
        self.assertIn("[PATIENT_RECORD]", msg)

        rejected_str = serialize_clinical_output(_make_json_obj(quote="fabricated lab result"))
        rec = build_dpo_record(parsed, "EPISTEMIC_VIOLATION", rejected_str)
        self.assertEqual(rec["case_id"], "PMC1001")
        self.assertEqual(rec["retrieved_context"], "Historical case context.")
        self.assertEqual(rec["raft_bucket"], "A_hit_oracle_distractor")

        formatted = format_dpo_example(rec)
        self.assertEqual(formatted["prompt"][0]["role"], "system")
        self.assertEqual(formatted["prompt"][0]["content"], DEFAULT_SYSTEM_PROMPT)
        self.assertIn("[PATIENT_RECORD]", formatted["prompt"][1]["content"])
        self.assertIn("[RETRIEVED_REFERENCE_CONTEXT]", formatted["prompt"][1]["content"])

    def test_resume_and_test_file_guardrail(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "raw.jsonl"
            out_path.write_text(
                json.dumps({"case_id": "PMC_A"}) + "\nnot-json\n" + json.dumps({"case_id": "PMC_B"}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(load_done_case_ids(out_path), {"PMC_A", "PMC_B"})

            fake_test = Path(tmp) / "test.jsonl"
            fake_test.write_text("{}\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                generate_main(["--input_file", str(fake_test), "--dry_run"])

    def test_validate_dpo_record_rules_4field(self):
        chosen = serialize_clinical_output(_make_json_obj())
        good_rej = serialize_clinical_output(_make_json_obj(quote="fabricated quote not in input"))

        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("C1", "EPISTEMIC_VIOLATION", chosen, good_rej)
        )
        self.assertTrue(ok, reason)

        # Identical rejected rejected
        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("C2", "EPISTEMIC_VIOLATION", chosen, chosen)
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "identical_to_chosen")

        # Broken JSON rejected when disabled vs enabled
        broken = '{"cpa_slr": {"timeline": "cut off'
        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("C3", "BROKEN_JSON_OR_SCHEMA", chosen, broken),
            allow_broken_format_rejected=False,
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "broken_json_rejected_disabled")

        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("C3", "BROKEN_JSON_OR_SCHEMA", chosen, broken),
            allow_broken_format_rejected=True,
        )
        self.assertTrue(ok, reason)

        # Character-count length ratio guard (too long)
        too_long = serialize_clinical_output(_make_json_obj(rationale="x" * 3000))
        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("C4", "REASONING_QUALITY", chosen, too_long)
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "rejected_too_long")

    def test_prepare_dpo_dataset_leak_free_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_file = tmp_path / "raw_dpo.jsonl"
            test_file = tmp_path / "test.jsonl"
            train_out = tmp_path / "train_dpo.jsonl"
            val_out = tmp_path / "val_dpo.jsonl"
            summary_out = tmp_path / "summary.json"

            test_file.write_text(json.dumps({"case_id": "LEAKED_CASE"}) + "\n", encoding="utf-8")

            chosen = serialize_clinical_output(_make_json_obj())
            rej_ep = serialize_clinical_output(_make_json_obj(quote="fabricated quote"))
            rej_diag = serialize_clinical_output(_make_json_obj(working_diagnoses=["Pyogenic abscess"]))

            records = []
            for i in range(10):
                records.append(
                    _make_raw_dpo_record(
                        f"CASE_A_{i}",
                        "EPISTEMIC_VIOLATION",
                        chosen,
                        rej_ep,
                        raft_bucket="A_hit_oracle_distractor",
                    )
                )
            for i in range(10):
                records.append(
                    _make_raw_dpo_record(
                        f"CASE_C_{i}",
                        "DIAGNOSIS_OR_SUFFICIENCY_MISMATCH",
                        chosen,
                        rej_diag,
                        raft_bucket="C_no_rag",
                        retrieved_context="",
                    )
                )
            records.append(_make_raw_dpo_record("LEAKED_CASE", "EPISTEMIC_VIOLATION", chosen, rej_ep))
            records.append(_make_raw_dpo_record("BAD_CASE", "EPISTEMIC_VIOLATION", "not json", "also not json"))

            with raw_file.open("w", encoding="utf-8") as f:
                for rec in records:
                    f.write(json.dumps(rec) + "\n")

            summary = prepare_dpo_dataset(
                input_file=str(raw_file),
                train_output=str(train_out),
                val_output=str(val_out),
                summary_output=str(summary_out),
                test_benchmark_file=str(test_file),
                val_ratio=0.2,
                seed=42,
            )
            self.assertEqual(summary["total_kept_records"], 20)
            self.assertEqual(summary["patient_leakage_train_val"], 0)
            self.assertEqual(summary["patient_leakage_with_test"], 0)
            self.assertEqual(summary["drop_reasons"].get("test_leakage_blocked"), 1)
            self.assertEqual(summary["drop_reasons"].get("chosen_invalid_clinical_json"), 1)

            stats = validate_dpo_inputs_dry_run(
                train_file=str(train_out),
                val_file=str(val_out),
                sft_adapter_path="checkpoints/raft_adapter",
            )
            self.assertEqual(stats["train_val_case_id_overlap"], 0)
            self.assertGreater(stats["train_count"], 0)
            self.assertGreater(stats["val_count"], 0)

    def test_train_dpo_defaults_and_adapter_flatten(self):
        args = parse_dpo_args([])
        self.assertEqual(args.base_model, "meta-llama/Llama-3.1-8B-Instruct")
        self.assertEqual(args.max_prompt_length, 3584)
        self.assertEqual(args.max_length, 5632)
        self.assertEqual(args.beta, 0.2)
        self.assertEqual(args.rpo_alpha, 0.1)

        with tempfile.TemporaryDirectory() as tmp:
            nested = Path(tmp) / "final_dpo_adapter" / "dpo"
            nested.mkdir(parents=True)
            (nested / "adapter_config.json").write_text("{}", encoding="utf-8")
            (nested / "adapter_model.safetensors").write_text("weights", encoding="utf-8")

            flatten_saved_adapter_dir(str(Path(tmp) / "final_dpo_adapter"), preferred_names=("dpo", "default"))
            self.assertTrue((Path(tmp) / "final_dpo_adapter" / "adapter_config.json").is_file())
            self.assertTrue((Path(tmp) / "final_dpo_adapter" / "adapter_model.safetensors").is_file())
            self.assertFalse(nested.exists())


if __name__ == "__main__":
    unittest.main()
