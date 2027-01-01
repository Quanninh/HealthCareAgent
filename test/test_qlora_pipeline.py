"""
test_qlora_pipeline.py

Unit test and verification suite for Supervised Fine-Tuning (SFT) using QLoRA
and 4-Field Clinical JSON Data I/O on `dataset/{finetune,test,rag}.jsonl`.

Tests:
1. 4-field user prompt formatting (`[PATIENT_RECORD]` with and without `[RETRIEVED_REFERENCE_CONTEXT]`).
2. 5-section JSON schema validation & epistemic verbatim quote grounding (case/whitespace normalized).
3. Open-world diagnosis overlap matching and context diagnosis mention detection.
4. Dataset loading (ChatML and Alpaca formats), `split_filter`, `sufficiency_filter`, and pre-formatted RAFT fast-path without fake `clinical_label`.
5. Pre-split zero-leakage verification (`finetune.jsonl` 1,744, `test.jsonl` 570, `rag.jsonl` 408; zero `case_id` overlap).
6. Unpopulated/malformed record filtering & completion-only Cross-Entropy loss math.
7. Shared length diagnostics (`compute_percentiles`, `compute_length_diagnostics`).
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import DEFAULT_KB_FILE, DEFAULT_PROMPT_SCHEMA_FILE, DEFAULT_TEST_FILE, DEFAULT_TRAIN_FILE
from core.dataset import (
    assert_not_test_file,
    assert_zero_leakage,
    load_4field_record,
    load_case_ids,
    load_dataset_from_path,
    load_soap_record,
    read_jsonl,
    write_jsonl,
)
from core.diagnostics import compute_length_diagnostics, compute_percentiles
from core.evaluation.json_validator import (
    check_epistemic_grounding,
    compute_diagnosis_overlap,
    context_mentions_any_diagnosis,
    extract_working_diagnoses,
    validate_clinical_json,
)
from core.prompts import (
    DEFAULT_SYSTEM_PROMPT,
    build_clinical_messages,
    format_clinical_prompt,
    format_soap_presentation,
    serialize_clinical_output,
)

try:
    import torch
    import torch.nn.functional as F
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False


def _make_valid_output(
    quote: str = "multiple hydatid cysts of the liver were reported",
    polarity: str = "+",
    working_diagnoses=None,
    data_sufficiency: str = "sufficient",
    uncertainty: str = "low",
):
    if working_diagnoses is None:
        working_diagnoses = ["Hydatid disease (Echinococcosis)"]
    return {
        "cpa_slr": {
            "timeline": "Referred for abdominal pain; CT scan performed.",
            "symptoms_and_signs": ["abdominal pain"],
            "location_and_travel": [],
            "risk_factors_and_chronic_history": [],
            "unknown_items": ["duration of abdominal pain"],
        },
        "problem_representation": "A 55-year-old woman with abdominal pain and CT-confirmed hepatic hydatid cysts.",
        "differential": {
            "likely": ["Hydatid disease (Echinococcosis)"],
            "less_likely": ["Simple hepatic cyst"],
            "must_not_miss": ["Biliary obstruction/cholangitis"],
            "evidence_matrix": [
                {
                    "disease_name": "Hydatid disease (Echinococcosis)",
                    "findings": [
                        {"polarity": polarity, "claim": "hepatic hydatid cysts", "quote": quote},
                        {"polarity": "?", "claim": "livestock exposure", "quote": ""},
                    ],
                }
            ],
        },
        "unexplained_check": {
            "abnormal_findings": ["multiple hydatid cysts of the liver"],
            "accounted_findings": ["multiple hydatid cysts of the liver"],
            "unexplained_findings": [],
        },
        "decision": {
            "working_diagnoses": working_diagnoses,
            "data_sufficiency": data_sufficiency,
            "uncertainty": uncertainty,
            "rationale": "CT explicitly shows multiple hydatid cysts of the liver explaining the abdominal pain.",
        },
    }


class TestQLoRAPipeline(unittest.TestCase):

    def test_clinical_prompt_formatting(self):
        """Verifies [PATIENT_RECORD] formatting with and without [RETRIEVED_REFERENCE_CONTEXT]."""
        patient = "A 55-year-old woman presented with abdominal pain and multiple hydatid cysts of the liver."
        prompt_no_ctx = format_clinical_prompt(patient)
        self.assertIn("[PATIENT_RECORD]", prompt_no_ctx)
        self.assertIn(patient, prompt_no_ctx)
        self.assertNotIn("[RETRIEVED_REFERENCE_CONTEXT]", prompt_no_ctx)
        self.assertIn("Respond strictly with one JSON object matching the required schema.", prompt_no_ctx)

        ctx = "Historical case: hepatic echinococcosis confirmed on imaging."
        prompt_with_ctx = format_clinical_prompt(patient, retrieved_context=ctx)
        self.assertIn("[PATIENT_RECORD]", prompt_with_ctx)
        self.assertIn("[RETRIEVED_REFERENCE_CONTEXT]", prompt_with_ctx)
        self.assertIn(ctx, prompt_with_ctx)
        self.assertIn("Base your diagnosis and all verbatim `quote` fields strictly on [PATIENT_RECORD]", prompt_with_ctx)

        self.assertIn("Strict Epistemic Rules", DEFAULT_SYSTEM_PROMPT)
        self.assertTrue(os.path.isfile(DEFAULT_PROMPT_SCHEMA_FILE))

    def test_json_schema_and_epistemic_grounding(self):
        """Verifies 5-section JSON validation, quote normalization, and epistemic violations."""
        patient = "A 55-year-old woman had abdominal pain. Multiple   Hydatid Cysts of the liver were reported on CT."
        valid_obj = _make_valid_output(quote="multiple hydatid cysts of the liver were reported")
        serialized = serialize_clinical_output(valid_obj)

        res = validate_clinical_json(serialized)
        self.assertTrue(res["valid"], f"Expected valid JSON, got errors: {res['errors']}")

        # Case- and whitespace-normalized verbatim quote check must pass
        ep = check_epistemic_grounding(serialized, patient)
        self.assertTrue(ep["valid"], f"Expected grounded quotes, got violations: {ep['violations']}")
        self.assertEqual(ep["checked_quotes"], 1)

        # Markdown fences must be rejected
        fenced = f"```json\n{serialized}\n```"
        self.assertFalse(validate_clinical_json(fenced)["valid"])

        # Quote copied from RAG context instead of patient record must fail epistemic check
        bad_quote_obj = _make_valid_output(quote="positive serum brucella agglutination titer")
        ep_bad = check_epistemic_grounding(bad_quote_obj, patient)
        self.assertFalse(ep_bad["valid"])
        self.assertEqual(ep_bad["failed_quotes"], 1)

        # Polarity '?' with non-empty quote must fail epistemic check
        bad_q_obj = _make_valid_output()
        bad_q_obj["differential"]["evidence_matrix"][0]["findings"][1]["quote"] = "not assessed"
        ep_q = check_epistemic_grounding(bad_q_obj, patient)
        self.assertFalse(ep_q["valid"])

    def test_open_world_diagnosis_overlap_and_context_match(self):
        """Verifies open-world diagnosis matching and context mention detection."""
        ov = compute_diagnosis_overlap(
            ["Echinococcosis"],
            ["Hydatid disease (Echinococcosis)"],
        )
        self.assertTrue(ov["has_overlap"])
        self.assertEqual(ov["f1"], 1.0)

        ov_miss = compute_diagnosis_overlap(["Tuberculosis"], ["Hydatid disease (Echinococcosis)"])
        self.assertFalse(ov_miss["has_overlap"])

        self.assertTrue(
            context_mentions_any_diagnosis(
                "CT showed hepatic echinococcosis with daughter cysts.",
                ["Hydatid disease (Echinococcosis)"],
            )
        )
        self.assertFalse(
            context_mentions_any_diagnosis(
                "Patient had Plasmodium falciparum malaria with thrombocytopenia.",
                ["Hydatid disease (Echinococcosis)"],
            )
        )

    def test_dataset_loader_chatml_alpaca_and_filters(self):
        """Verifies loading ChatML and Alpaca formats from dataset/finetune.jsonl and filtering."""
        ds_chat = load_dataset_from_path(data_path=DEFAULT_TRAIN_FILE, format_type="chatml", max_samples=10)
        self.assertEqual(len(ds_chat), 10)
        first = ds_chat[0]
        self.assertIn("messages", first)
        self.assertEqual(len(first["messages"]), 3)
        self.assertEqual(first["messages"][0]["role"], "system")
        self.assertEqual(first["messages"][1]["role"], "user")
        self.assertEqual(first["messages"][2]["role"], "assistant")
        self.assertIn("[PATIENT_RECORD]", first["messages"][1]["content"])
        self.assertTrue(validate_clinical_json(first["messages"][2]["content"])["valid"])
        self.assertNotIn("clinical_label", first)

        ds_alpaca = load_dataset_from_path(data_path=DEFAULT_TRAIN_FILE, format_type="alpaca", max_samples=5)
        self.assertEqual(len(ds_alpaca), 5)
        self.assertTrue(validate_clinical_json(ds_alpaca[0]["output"])["valid"])

        ds_insuff = load_dataset_from_path(
            data_path=DEFAULT_TRAIN_FILE,
            sufficiency_filter="insufficient_data",
            max_samples=5,
        )
        self.assertEqual(len(ds_insuff), 5)
        for row in ds_insuff:
            self.assertEqual(row["data_sufficiency"], "insufficient_data")

        ds_train = load_dataset_from_path(
            data_path=DEFAULT_TRAIN_FILE,
            split_filter="train",
            max_samples=5,
        )
        self.assertEqual(len(ds_train), 5)
        for row in ds_train:
            self.assertEqual(row["split"], "train")

    def test_preformatted_raft_fast_path_no_fake_labels(self):
        """Verifies pre-formatted RAFT messages rows do not get fake POSITIVE clinical_label injected."""
        valid_out = _make_valid_output()
        raft_row = {
            "case_id": "PMC_TEST_01",
            "split": "train_rag",
            "raft_bucket": "A_hit_oracle_distractor",
            "retrieved_context": "Some context",
            "messages": build_clinical_messages(
                clinical_findings="A 55-year-old woman with abdominal pain.",
                retrieved_context="Some context",
                target_output=valid_out,
            ),
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            p = os.path.join(tmpdir, "raft_sample.jsonl")
            write_jsonl(p, [raft_row])
            ds = load_dataset_from_path(data_path=p, format_type="chatml")
            self.assertEqual(len(ds), 1)
            self.assertNotIn("clinical_label", ds[0])
            self.assertNotIn("dataset_label", ds[0])

            parsed = load_4field_record(raft_row)
            self.assertIsNotNone(parsed)
            self.assertEqual(parsed["case_id"], "PMC_TEST_01")
            self.assertEqual(parsed["working_diagnoses"], ["Hydatid disease (Echinococcosis)"])

    def test_unpopulated_record_filtering_and_legacy_soap(self):
        """Verifies malformed 4-field records are skipped and legacy SOAP formatter still works."""
        self.assertIsNone(load_4field_record({"case_id": "empty_01", "input": "", "output": {}}))
        self.assertIsNone(load_soap_record({"case_id": "empty_02", "soap_note": {"subjective": {}, "objective": {}, "assessment_and_plan": {}}}))

        sample_soap = {
            "subjective": {"chief_complaint": "30-year-old male with 5-day fever."},
            "objective": {"physical_examination": "Temperature 39 C."},
        }
        pres = format_soap_presentation(sample_soap)
        self.assertIn("30-year-old male with 5-day fever.", pres)
        self.assertIn("Temperature 39 C.", pres)

    def test_sft_completion_loss_math(self):
        """Validates completion-only Cross-Entropy loss computation (-100 prompt token masking)."""
        if not TORCH_AVAILABLE:
            self.skipTest("PyTorch is not installed in the local environment.")

        batch_size, seq_len, vocab_size = 2, 8, 32
        torch.manual_seed(42)
        logits = torch.randn(batch_size, seq_len, vocab_size, requires_grad=True)
        labels = torch.full((batch_size, seq_len), -100, dtype=torch.long)
        labels[:, 4:] = torch.randint(0, vocab_size, (batch_size, 4))

        loss = F.cross_entropy(
            logits[..., :-1, :].contiguous().view(-1, vocab_size),
            labels[..., 1:].contiguous().view(-1),
            ignore_index=-100,
        )
        self.assertFalse(torch.isnan(loss))
        loss.backward()
        self.assertTrue(torch.all(logits.grad[:, :3, :] == 0.0))

    def test_diagnostics_and_leakage_guards(self):
        """Verifies shared length diagnostics and leakage guard helpers."""
        pct = compute_percentiles([10, 20, 30, 40, 50])
        self.assertEqual(pct["count"], 5)
        self.assertEqual(pct["min"], 10.0)
        self.assertEqual(pct["max"], 50.0)

        with self.assertRaises(ValueError):
            assert_zero_leakage({"c1", "c2"}, {"c2", "c3"}, context="unit_test")
        with self.assertRaises(ValueError):
            assert_not_test_file(DEFAULT_TEST_FILE)
        with self.assertRaises(ValueError):
            assert_not_test_file("/tmp/test_benchmark.jsonl")

    def test_4field_dataset_splits_and_zero_leakage(self):
        """
        Verifies dataset/{finetune,test,rag}.jsonl:
        - Row counts: finetune=1,744, test=570, rag=408.
        - Zero patient overlap across all three splits.
        - Exact 4-field schema keys (`case_id`, `split`, `input`, `output`).
        """
        self.assertTrue(os.path.isfile(DEFAULT_TRAIN_FILE), f"Missing {DEFAULT_TRAIN_FILE}")
        self.assertTrue(os.path.isfile(DEFAULT_TEST_FILE), f"Missing {DEFAULT_TEST_FILE}")
        self.assertTrue(os.path.isfile(DEFAULT_KB_FILE), f"Missing {DEFAULT_KB_FILE}")

        train_ids = load_case_ids(DEFAULT_TRAIN_FILE)
        test_ids = load_case_ids(DEFAULT_TEST_FILE)
        rag_ids = load_case_ids(DEFAULT_KB_FILE)

        self.assertEqual(len(train_ids), 1744)
        self.assertEqual(len(test_ids), 570)
        self.assertEqual(len(rag_ids), 408)

        assert_zero_leakage(train_ids, test_ids, context="finetune_vs_test")
        assert_zero_leakage(train_ids, rag_ids, context="finetune_vs_rag")
        assert_zero_leakage(test_ids, rag_ids, context="test_vs_rag")

        expected_keys = {"case_id", "split", "input", "output"}
        for path in (DEFAULT_TRAIN_FILE, DEFAULT_TEST_FILE, DEFAULT_KB_FILE):
            first = read_jsonl(path)[0]
            self.assertEqual(set(first.keys()), expected_keys)
            val = validate_clinical_json(first["output"])
            self.assertTrue(val["valid"], f"Invalid output schema in {path}: {val['errors']}")
            ep = check_epistemic_grounding(first["output"], first["input"])
            self.assertTrue(ep["valid"], f"Epistemic grounding failed on first row of {path}: {ep['violations']}")
            self.assertGreaterEqual(len(extract_working_diagnoses(first["output"])), 0)

        sample_ds = load_dataset_from_path(DEFAULT_TRAIN_FILE, max_samples=20)
        diag = compute_length_diagnostics(list(sample_ds), thresholds=(4096, 6144))
        self.assertEqual(diag["num_records"], 20)
        self.assertGreater(diag["total_tokens"]["p50"], 500)


if __name__ == "__main__":
    unittest.main()
