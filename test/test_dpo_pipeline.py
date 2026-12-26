"""
test_dpo_pipeline.py

Unit test suite for the Post-SFT DPO Pipeline (`docs/dpo_post_sft_guideline.md`):
1. `generate_dpo_rejected.py`: MMedPO prompt structure, error-mode routing, API user message
   building, checkpoint resume by `pair_id`, test-benchmark guardrail, and SFT prompt consistency.
2. `prepare_dpo_dataset.py`: 3-part format validation, error-mode verification, identical-text
   rejection, length-ratio guard, leak-free `case_id` train/val split, test-leakage blocking,
   and optional class balancing.
3. `train_dpo.py`: hyperparameter defaults, dry-run validation, and nested adapter flattening.
"""

import os
import sys
import json
import random
import tempfile
import unittest
from pathlib import Path

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from finetune.dataset_loader import DEFAULT_SYSTEM_PROMPT, load_soap_record
from RLHF.generate_dpo_rejected import (
    MMEDPO_SYSTEM_PROMPT,
    choose_error_mode,
    build_api_user_message,
    build_dpo_record,
    load_done_pair_ids,
    main as generate_main,
)
from RLHF.prepare_dpo_dataset import (
    validate_dpo_record,
    prepare_dpo_dataset,
)
from RLHF.train_dpo import (
    parse_args as parse_dpo_args,
    format_dpo_example,
    validate_dpo_inputs_dry_run,
    flatten_saved_adapter_dir,
)


def _make_3part(label: str, disease: str, assessment: str) -> str:
    return (
        f"Clinical Label: {label}\n"
        f"Target Disease: {disease}\n"
        f"Assessment & Confirmation: {assessment}"
    )


def _make_raw_dpo_record(
    pair_id: str,
    case_id: str,
    disease: str,
    label: str,
    error_mode: str,
    chosen_text: str,
    rejected_text: str,
) -> dict:
    return {
        "pair_id": pair_id,
        "case_id": case_id,
        "target_disease": disease,
        "clinical_label": label,
        "error_mode": error_mode,
        "input": f"Patient clinical presentation evaluated for {disease}.",
        "chosen": chosen_text,
        "rejected": rejected_text,
    }


class TestDPOPipeline(unittest.TestCase):

    def test_mmedpo_prompt_and_error_modes(self):
        self.assertIn("<example 1>", MMEDPO_SYSTEM_PROMPT)
        self.assertIn("<example 2>", MMEDPO_SYSTEM_PROMPT)
        self.assertIn("Clinical Label:", MMEDPO_SYSTEM_PROMPT)
        self.assertIn("Target Disease:", MMEDPO_SYSTEM_PROMPT)
        self.assertIn("Assessment & Confirmation:", MMEDPO_SYSTEM_PROMPT)

        rng = random.Random(42)
        for _ in range(20):
            self.assertEqual(choose_error_mode("NEGATIVE", rng), "FLIP_TO_POSITIVE")

        pos_modes = [choose_error_mode("POSITIVE", rng) for _ in range(200)]
        self.assertTrue(set(pos_modes) <= {"FLIP_TO_NEGATIVE", "UNGROUNDED_POSITIVE"})
        flip_ratio = pos_modes.count("FLIP_TO_NEGATIVE") / len(pos_modes)
        self.assertGreater(flip_ratio, 0.55)
        self.assertLess(flip_ratio, 0.85)

    def test_build_api_user_message_and_dpo_record(self):
        raw_case = {
            "case_id": "PMC1001",
            "pair_id": "PMC1001::Aspergillosis",
            "target_disease": "Aspergillosis",
            "clinical_label": "NEGATIVE",
            "soap_note": {
                "subjective": {"chief_complaint": "58-year-old worker with acute dyspnea."},
                "objective": {"advanced_workup": "Negative serum Aspergillus antigen."},
                "assessment_and_plan": {
                    "assessment_and_confirmation": "Hypersensitivity pneumonitis; active aspergillosis ruled out."
                },
            },
        }
        parsed = load_soap_record(raw_case)
        self.assertIsNotNone(parsed)

        msg = build_api_user_message(parsed, "FLIP_TO_POSITIVE")
        self.assertIn("Error Mode: FLIP_TO_POSITIVE", msg)
        self.assertIn("Target Disease: Aspergillosis", msg)
        self.assertIn("Ground-Truth Clinical Label: NEGATIVE", msg)
        self.assertIn("keep within +/-20%", msg)

        rejected_with_trailing = (
            "Clinical Label: POSITIVE  \n"
            "Target Disease: Aspergillosis  \n"
            "Assessment & Confirmation: Acute invasive pulmonary aspergillosis confirmed by positive precipitins and treated with voriconazole.  "
        )
        expected_rejected = _make_3part(
            "POSITIVE",
            "Aspergillosis",
            "Acute invasive pulmonary aspergillosis confirmed by positive precipitins and treated with voriconazole.",
        )
        rec = build_dpo_record(parsed, "FLIP_TO_POSITIVE", rejected_with_trailing)
        self.assertNotIn("prompt", rec)
        self.assertEqual(rec["input"], parsed["clinical_presentation"])
        self.assertEqual(rec["chosen"], parsed["target_output"])
        self.assertEqual(rec["rejected"], expected_rejected)

        # Verify train_dpo.py defaults to open-ended prompt (no Candidate Target Disease hint)
        formatted_default = format_dpo_example(rec)
        self.assertEqual(formatted_default["prompt"][0]["role"], "system")
        self.assertEqual(formatted_default["prompt"][0]["content"], DEFAULT_SYSTEM_PROMPT)
        self.assertEqual(formatted_default["prompt"][1]["role"], "user")
        self.assertNotIn("Candidate Target Disease:", formatted_default["prompt"][1]["content"])
        self.assertIn("Which diseases is the patient positive?", formatted_default["prompt"][1]["content"])
        self.assertEqual(formatted_default["chosen"][0]["content"], parsed["target_output"])
        self.assertEqual(formatted_default["rejected"][0]["content"], expected_rejected)

        # Verify optional include_candidate_hint=True still works when explicitly requested
        formatted_hint = format_dpo_example(rec, include_candidate_hint=True)
        self.assertIn("Candidate Target Disease: Aspergillosis", formatted_hint["prompt"][1]["content"])
        self.assertIn("Is the patient POSITIVE or NEGATIVE for Aspergillosis?", formatted_hint["prompt"][1]["content"])

    def test_resume_and_test_benchmark_guardrail(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "raw.jsonl"
            out_path.write_text(
                json.dumps({"pair_id": "A::TB"}) + "\n"
                + "not-json\n"
                + json.dumps({"pair_id": "B::Dengue"}) + "\n",
                encoding="utf-8",
            )
            done = load_done_pair_ids(out_path)
            self.assertEqual(done, {"A::TB", "B::Dengue"})

            fake_test = Path(tmp) / "test_benchmark.jsonl"
            fake_test.write_text("{}\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                generate_main(["--input_file", str(fake_test), "--dry_run"])

    def test_validate_dpo_record_rules(self):
        chosen_neg = _make_3part(
            "NEGATIVE",
            "Aspergillosis",
            "Acute hypersensitivity pneumonitis caused by chemical spray; active invasive aspergillosis ruled out by negative antigen.",
        )
        good_rej = _make_3part(
            "POSITIVE",
            "Aspergillosis",
            "Acute invasive pulmonary aspergillosis reactivation confirmed by positive precipitins; managed with systemic voriconazole therapy.",
        )

        # 1. Valid record
        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("p1", "c1", "Aspergillosis", "NEGATIVE", "FLIP_TO_POSITIVE", chosen_neg, good_rej)
        )
        self.assertTrue(ok, reason)

        # 2. Missing 3-part format
        bad_format = "The patient has invasive aspergillosis treated with voriconazole."
        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("p2", "c2", "Aspergillosis", "NEGATIVE", "FLIP_TO_POSITIVE", chosen_neg, bad_format)
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "rejected_missing_3part_format")

        # 3. Error mode label mismatch
        wrong_label = _make_3part(
            "NEGATIVE",
            "Aspergillosis",
            "Different explanation still saying active invasive aspergillosis was ruled out completely.",
        )
        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("p3", "c3", "Aspergillosis", "NEGATIVE", "FLIP_TO_POSITIVE", chosen_neg, wrong_label)
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "error_mode_mismatch_expected_positive")

        # 4. Identical text
        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("p4", "c4", "Aspergillosis", "NEGATIVE", "FLIP_TO_POSITIVE", chosen_neg, chosen_neg)
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "identical_to_chosen")

        # 5. Length ratio guard (too long & too short)
        too_long = _make_3part("POSITIVE", "Aspergillosis", " ".join(["word"] * 120))
        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("p5", "c5", "Aspergillosis", "NEGATIVE", "FLIP_TO_POSITIVE", chosen_neg, too_long)
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "rejected_too_long")

        too_short = _make_3part("POSITIVE", "Aspergillosis", "Confirmed.")
        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("p6", "c6", "Aspergillosis", "NEGATIVE", "FLIP_TO_POSITIVE", chosen_neg, too_short)
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "rejected_too_short")

        # 6. On-policy UNGROUNDED_REASONING (same label required)
        same_label_bad = _make_3part(
            "NEGATIVE",
            "Aspergillosis",
            "Chemical exposure suspected; active invasive aspergillosis ruled out by ungrounded negative bronchoscopy biopsy never done.",
        )
        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("p7", "c7", "Aspergillosis", "NEGATIVE", "UNGROUNDED_REASONING", chosen_neg, same_label_bad)
        )
        self.assertTrue(ok, reason)

        ok, reason = validate_dpo_record(
            _make_raw_dpo_record("p8", "c8", "Aspergillosis", "NEGATIVE", "UNGROUNDED_REASONING", chosen_neg, good_rej)
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "error_mode_mismatch_expected_same_label")

    def test_prepare_dpo_dataset_leak_free_split_and_balancing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_file = tmp_path / "raw_dpo.jsonl"
            test_file = tmp_path / "test_benchmark.jsonl"
            train_out = tmp_path / "train_dpo.jsonl"
            val_out = tmp_path / "val_dpo.jsonl"
            summary_out = tmp_path / "summary.json"

            # Put one leaked case_id in fake test benchmark
            test_file.write_text(json.dumps({"case_id": "LEAKED_CASE"}) + "\n", encoding="utf-8")

            records = []
            # 10 NEGATIVE cases (one with two pairs sharing case_id to test patient grouping)
            for i in range(10):
                cid = f"NEG_CASE_{i}"
                chosen = _make_3part(
                    "NEGATIVE",
                    "Aspergillosis",
                    "Hypersensitivity pneumonitis triggered by spray; invasive aspergillosis ruled out by negative antigen.",
                )
                rejected = _make_3part(
                    "POSITIVE",
                    "Aspergillosis",
                    "Invasive pulmonary aspergillosis reactivation confirmed by precipitins and treated with voriconazole.",
                )
                records.append(
                    _make_raw_dpo_record(f"{cid}::Aspergillosis", cid, "Aspergillosis", "NEGATIVE", "FLIP_TO_POSITIVE", chosen, rejected)
                )
                if i == 0:
                    records.append(
                        _make_raw_dpo_record(f"{cid}::Tuberculosis", cid, "Tuberculosis", "NEGATIVE", "FLIP_TO_POSITIVE", chosen, rejected)
                    )

            # 20 POSITIVE cases
            for i in range(20):
                cid = f"POS_CASE_{i}"
                chosen = _make_3part(
                    "POSITIVE",
                    "Tuberculosis",
                    "Pulmonary tuberculosis confirmed by AFB smear and sputum culture; started on RIPE antituberculous therapy.",
                )
                rejected = _make_3part(
                    "NEGATIVE",
                    "Tuberculosis",
                    "Community-acquired bacterial pneumonia without mycobacterial infection; AFB finding dismissed as laboratory artifact.",
                )
                records.append(
                    _make_raw_dpo_record(f"{cid}::Tuberculosis", cid, "Tuberculosis", "POSITIVE", "FLIP_TO_NEGATIVE", chosen, rejected)
                )

            # Add one leaked test case and one invalid record
            records.append(
                _make_raw_dpo_record(
                    "LEAKED_CASE::Dengue",
                    "LEAKED_CASE",
                    "Dengue",
                    "NEGATIVE",
                    "FLIP_TO_POSITIVE",
                    _make_3part("NEGATIVE", "Dengue", "Viral illness; dengue ruled out by negative NS1 antigen and PCR."),
                    _make_3part("POSITIVE", "Dengue", "Confirmed acute dengue hemorrhagic fever managed with platelets and steroids."),
                )
            )
            records.append(
                _make_raw_dpo_record("BAD::Dengue", "BAD_CASE", "Dengue", "NEGATIVE", "FLIP_TO_POSITIVE", "no headers", "no headers")
            )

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
                max_positive_ratio=1.0,
                seed=42,
            )

            self.assertEqual(summary["patient_leakage_train_val"], 0)
            self.assertEqual(summary["patient_leakage_with_test_benchmark"], 0)
            self.assertEqual(summary["drop_reasons"].get("test_benchmark_leakage_blocked"), 1)
            self.assertGreater(summary["drop_reasons"].get("subsampled_positive_for_balance", 0), 0)

            # Verify train_dpo.py dry-run validator passes on generated files
            stats = validate_dpo_inputs_dry_run(
                train_file=str(train_out),
                val_file=str(val_out),
                sft_adapter_path="checkpoints/final_adapter",
            )
            self.assertEqual(stats["train_val_case_id_overlap"], 0)
            self.assertGreater(stats["train_count"], 0)
            self.assertGreater(stats["val_count"], 0)

    def test_train_dpo_defaults_and_adapter_flatten(self):
        args = parse_dpo_args([])
        self.assertEqual(args.base_model, "meta-llama/Llama-3.1-8B-Instruct")
        self.assertFalse(args.include_candidate_hint)
        self.assertEqual(args.report_to, "none")
        self.assertEqual(args.beta, 0.1)
        self.assertEqual(args.rpo_alpha, 0.5)
        self.assertEqual(args.learning_rate, 2e-5)
        self.assertEqual(args.num_train_epochs, 1.0)
        self.assertEqual(args.max_prompt_length, 1536)
        self.assertEqual(args.max_length, 2048)

        with tempfile.TemporaryDirectory() as tmp:
            nested = Path(tmp) / "final_dpo_adapter" / "dpo"
            nested.mkdir(parents=True)
            (nested / "adapter_config.json").write_text("{}", encoding="utf-8")
            (nested / "adapter_model.safetensors").write_text("weights", encoding="utf-8")

            out = flatten_saved_adapter_dir(str(Path(tmp) / "final_dpo_adapter"), adapter_name="dpo")
            self.assertTrue((Path(out) / "adapter_config.json").is_file())
            self.assertTrue((Path(out) / "adapter_model.safetensors").is_file())
            self.assertFalse(nested.exists())


if __name__ == "__main__":
    unittest.main()
