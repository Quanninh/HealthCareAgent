"""
test_qlora_pipeline.py

Unit test and verification suite for Supervised Fine-Tuning (SFT) using QLoRA
and Label-Aware Semantic Evaluation on `finetune/dataset/`.

Tests:
1. Headerless clinical presentation formatting (Subjective + Objective prose without field labels).
2. 3-part standardized ground truth formatting (`Clinical Label:`, `Target Disease:`, `Assessment & Confirmation:`).
3. Dataset loading (ChatML and Alpaca formats), `NEGATIVE` label preservation, and `label_filter`.
4. Pre-split leakage-free verification (`split_summary.json`, `train_sft.jsonl`, `test_benchmark.jsonl`, 17 diseases).
5. Filtering of unpopulated / empty templates & completion-only Cross-Entropy loss masking.
6. Label-aware evaluation (`POSITIVE` Sensitivity, `NEGATIVE` Specificity, Balanced Accuracy, Macro-F1) across all 17 diseases (including all 10 new diseases).
7. Semantic evaluation helpers (BERTScore with offline fallback, ROUGE-L Recall, and 4-criteria scorer).
"""

import os
import sys
import json
import unittest

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from finetune.dataset_loader import (
    load_dataset_from_path,
    load_clinical_soap_dataset,
    format_positive_diseases_prompt,
    format_soap_presentation,
    extract_claims_from_presentation,
    load_soap_record,
    DEFAULT_TRAIN_FILE,
    DEFAULT_TEST_FILE,
    DEFAULT_MANIFEST_FILE,
)

try:
    import torch
    import torch.nn.functional as F
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False


class TestQLoRAPipeline(unittest.TestCase):

    def test_soap_presentation_formatting(self):
        """Verifies that format_soap_presentation concatenates Subjective and Objective cleanly without headers or field labels."""
        sample_soap = {
            "subjective": {
                "chief_complaint": "30-year-old male with 5-day fever.",
                "history_of_present_illness": "Patient developed sudden high fever and joint pain.",
                "past_medical_history": "Travel to endemic area 2 weeks ago.",
                "review_of_systems": None,
            },
            "objective": {
                "physical_examination": "Temperature 39 C, maculopapular rash.",
                "routine_investigations": "Platelets 85,000/uL, WBC 3.2 x 10^9/L.",
                "advanced_workup": "   ",
            },
            "assessment_and_plan": {
                "assessment_and_confirmation": "Confirmed Dengue fever.",
            },
        }

        presentation = format_soap_presentation(sample_soap)

        # Must NOT include SOAP section headers or field prefixes
        for forbidden in (
            "[SUBJECTIVE]",
            "[OBJECTIVE]",
            "- Chief Complaint:",
            "- History of Present Illness:",
            "- Past Medical History",
            "- Review of Systems:",
            "- Physical Examination:",
            "- Routine Investigations:",
            "- Advanced Workup:",
        ):
            self.assertNotIn(forbidden, presentation)

        # Must concatenate all non-empty clinical text in order
        self.assertIn("30-year-old male with 5-day fever.", presentation)
        self.assertIn("Patient developed sudden high fever and joint pain.", presentation)
        self.assertIn("Travel to endemic area 2 weeks ago.", presentation)
        self.assertIn("Temperature 39 C, maculopapular rash.", presentation)
        self.assertIn("Platelets 85,000/uL, WBC 3.2 x 10^9/L.", presentation)
        self.assertNotIn("Confirmed Dengue fever", presentation)

        claims = extract_claims_from_presentation(presentation)
        self.assertGreaterEqual(len(claims), 5)

    def test_prompt_formatting(self):
        """Verifies candidate verification prompt (default include_candidate_hint=True) and open-ended mode (include_candidate_hint=False)."""
        findings = "A 42-year-old farmer presented with a 3-week history of fever and night sweats."

        prompt_hinted = format_positive_diseases_prompt(
            clinical_findings=findings,
            target_disease="Brucellosis",
            include_candidate_hint=True,
        )
        self.assertIn("Candidate Target Disease: Brucellosis", prompt_hinted)
        self.assertIn("Clinical Label: POSITIVE or NEGATIVE", prompt_hinted)
        self.assertIn("Target Disease: <Confirmed or Evaluated Disease>", prompt_hinted)
        self.assertIn("Assessment & Confirmation:", prompt_hinted)
        self.assertIn(findings, prompt_hinted)

        prompt_open = format_positive_diseases_prompt(
            clinical_findings=findings,
            question_text="Which diseases is the patient positive?",
            target_disease="Brucellosis",
            include_candidate_hint=False,
        )
        self.assertIn("Which diseases is the patient positive?", prompt_open)
        self.assertNotIn("Candidate Target Disease:", prompt_open)
        self.assertNotIn("Brucellosis", prompt_open)

    def test_dataset_loader_chatml_and_alpaca(self):
        """Verifies loading ChatML and Alpaca formats from train_sft.jsonl with NEGATIVE and POSITIVE labels."""
        ds_chat = load_dataset_from_path(data_path=DEFAULT_TRAIN_FILE, format_type="chatml", max_samples=10)
        self.assertEqual(len(ds_chat), 10)
        first_item = ds_chat[0]
        self.assertIn("messages", first_item)
        self.assertEqual(len(first_item["messages"]), 3)
        self.assertEqual(first_item["messages"][0]["role"], "system")
        self.assertEqual(first_item["messages"][1]["role"], "user")
        self.assertEqual(first_item["messages"][2]["role"], "assistant")

        assistant_content = first_item["messages"][2]["content"]
        self.assertIn("Clinical Label:", assistant_content)
        self.assertIn("Target Disease:", assistant_content)
        self.assertIn("Assessment & Confirmation:", assistant_content)
        self.assertIn(first_item["dataset_label"], ("POSITIVE", "NEGATIVE"))

        ds_alpaca = load_dataset_from_path(data_path=DEFAULT_TRAIN_FILE, format_type="alpaca", max_samples=5)
        self.assertEqual(len(ds_alpaca), 5)
        self.assertIn("instruction", ds_alpaca[0])
        self.assertIn("input", ds_alpaca[0])
        self.assertIn("output", ds_alpaca[0])
        self.assertIn("Clinical Label:", ds_alpaca[0]["output"])

    def test_negative_record_loading_and_label_filter(self):
        """Verifies NEGATIVE record loading, metadata preservation, and label_filter."""
        neg_ds = load_dataset_from_path(
            data_path=DEFAULT_TRAIN_FILE,
            label_filter="NEGATIVE",
            max_samples=8,
        )
        self.assertEqual(len(neg_ds), 8)
        for item in neg_ds:
            self.assertEqual(item["dataset_label"], "NEGATIVE")
            self.assertEqual(item["clinical_label"], "NEGATIVE")
            self.assertIn("Clinical Label: NEGATIVE", item["target_output"])
            self.assertIsNotNone(item["quality_ranking_score"])
            self.assertEqual(item["split"], "train")

        pos_ds = load_dataset_from_path(
            data_path=DEFAULT_TRAIN_FILE,
            label_filter="POSITIVE",
            max_samples=8,
        )
        self.assertEqual(len(pos_ds), 8)
        for item in pos_ds:
            self.assertEqual(item["dataset_label"], "POSITIVE")
            self.assertIn("Clinical Label: POSITIVE", item["target_output"])

    def test_unpopulated_template_filtering(self):
        """Verifies that empty/unpopulated SOAP templates are safely skipped."""
        unpopulated_record = {
            "case_id": "test_empty_01",
            "pair_id": "test_empty_01::Tuberculosis",
            "target_disease": "Tuberculosis",
            "clinical_label": "POSITIVE",
            "raw_case_text": "A brief text without structured extraction.",
            "soap_note": {
                "subjective": {"chief_complaint": None, "history_of_present_illness": None},
                "objective": {"physical_examination": None},
                "assessment_and_plan": {"assessment_and_confirmation": None},
            },
        }
        self.assertIsNone(load_soap_record(unpopulated_record))

    def test_sft_completion_loss_math(self):
        """Validates completion-only Cross-Entropy loss computation (-100 prompt token masking)."""
        if not TORCH_AVAILABLE:
            self.skipTest("PyTorch is not installed in the local environment.")

        batch_size = 2
        seq_len = 8
        vocab_size = 32

        torch.manual_seed(42)
        logits = torch.randn(batch_size, seq_len, vocab_size, requires_grad=True)

        labels = torch.full((batch_size, seq_len), -100, dtype=torch.long)
        labels[:, 4:] = torch.randint(0, vocab_size, (batch_size, 4))

        shift_logits = logits[..., :-1, :].contiguous()
        shift_labels = labels[..., 1:].contiguous()

        loss = F.cross_entropy(
            shift_logits.view(-1, vocab_size),
            shift_labels.view(-1),
            ignore_index=-100,
        )

        self.assertFalse(torch.isnan(loss))
        self.assertGreater(loss.item(), 0.0)

        loss.backward()
        self.assertIsNotNone(logits.grad)
        self.assertFalse(torch.isnan(logits.grad).any())
        self.assertTrue(torch.all(logits.grad[:, :3, :] == 0.0))

    def test_standardized_target_output_parsing(self):
        """Verifies that load_soap_record formats 3-part target_output consistently and avoids duplicate headers."""
        raw_rec = {
            "case_id": "PMC8675614_01",
            "pair_id": "PMC8675614_01::Aspergillosis",
            "target_disease": "Aspergillosis",
            "clinical_label": "NEGATIVE",
            "quality_ranking_score": 100.0,
            "split": "train",
            "soap_note": {
                "subjective": {"chief_complaint": "A 58-year-old male presented with exertional dyspnea."},
                "objective": {"advanced_workup": "Serum Aspergillus antigen was negative."},
                "assessment_and_plan": {
                    "assessment_and_confirmation": "Acute chemical-induced hypersensitivity pneumonitis; invasive aspergillosis ruled out."
                },
            },
        }
        parsed1 = load_soap_record(raw_rec)
        self.assertIsNotNone(parsed1)
        self.assertIn("Clinical Label: NEGATIVE", parsed1["target_output"])
        self.assertIn("Target Disease: Aspergillosis", parsed1["target_output"])
        self.assertIn(
            "Assessment & Confirmation: Acute chemical-induced hypersensitivity pneumonitis; invasive aspergillosis ruled out.",
            parsed1["target_output"],
        )
        self.assertEqual(parsed1["clinical_label"], "NEGATIVE")
        self.assertEqual(parsed1["quality_ranking_score"], 100.0)
        self.assertEqual(parsed1["split"], "train")

        # Backward compatibility with legacy ground_truth_reasoning
        legacy_rec = {
            "case_id": "PMC12345_02",
            "pair_id": "PMC12345_02::Dengue",
            "target_disease": "Dengue",
            "clinical_presentation": "Severe headache and thrombocytopenia.",
            "ground_truth_reasoning": "Definitive diagnosis: Dengue fever confirmed by NS1 antigen.",
        }
        parsed2 = load_soap_record(legacy_rec)
        self.assertIsNotNone(parsed2)
        self.assertIn("Clinical Label: POSITIVE", parsed2["target_output"])
        self.assertIn("Target Disease: Dengue", parsed2["target_output"])
        self.assertIn("Assessment & Confirmation: Definitive diagnosis: Dengue fever confirmed by NS1 antigen.", parsed2["target_output"])

    def test_all_17_diseases_and_label_aware_evaluation(self):
        """Tests all 10 new diseases, retained diseases, normalization variants, and POSITIVE/NEGATIVE scoring."""
        from finetune.evaluate_model import (
            DISEASE_ALIASES,
            normalize_disease_name,
            check_disease_match,
            parse_clinical_response,
            evaluate_open_differential_diagnosis,
            aggregate_clinical_evaluation_metrics,
            compute_rouge_scores,
        )

        self.assertEqual(len(DISEASE_ALIASES), 17)

        # Verify normalization of space/hyphen/underscore variants & all 10 new diseases
        self.assertEqual(normalize_disease_name("covid 19"), "covid-19")
        self.assertEqual(normalize_disease_name("COVID-19"), "covid-19")
        self.assertEqual(normalize_disease_name("hiv aids"), "hiv_aids")
        self.assertEqual(normalize_disease_name("HIV_AIDS"), "hiv_aids")

        new_disease_cases = [
            ("Aspergillosis", "Proven invasive aspergillosis caused by Aspergillus fumigatus."),
            ("Cryptococcosis", "Disseminated cryptococcal meningitis due to C. neoformans."),
            ("Cytomegalovirus", "Confirmed CMV colitis on colonic mucosal biopsy."),
            ("Echinococcosis", "Hepatic hydatid cyst caused by E. granulosus."),
            ("Histoplasmosis", "Disseminated H. capsulatum infection confirmed on bone marrow culture."),
            ("Leprosy", "Lepromatous Hansen's disease caused by Mycobacterium leprae."),
            ("Neurocysticercosis", "Parenchymal neurocysticercosis secondary to Taenia solium."),
            ("Nocardiosis", "Pulmonary nocardiosis with N. asteroides isolated from BAL."),
            ("Pneumocystis", "Severe PJP (Pneumocystis jirovecii pneumonia) in an immunocompromised host."),
            ("Syphilis", "Confirmed neurosyphilis with reactive CSF VDRL (Treponema pallidum)."),
        ]
        for target_dis, text_snippet in new_disease_cases:
            self.assertTrue(check_disease_match(text_snippet, target_dis), f"Failed alias match for {target_dis}")
            structured_pos = (
                f"Clinical Label: POSITIVE\n"
                f"Target Disease: {target_dis}\n"
                f"Assessment & Confirmation: {text_snippet} Treated with targeted antimicrobial therapy and discharged improved."
            )
            parsed = parse_clinical_response(structured_pos, target_dis, clinical_label="POSITIVE")
            self.assertTrue(parsed["label_correct"], f"POSITIVE adjudication failed for {target_dis}")
            self.assertTrue(parsed["has_3part_format"])
            self.assertTrue(parsed["fair_clinical_success"])

        # Test NEGATIVE case adjudication (both 3-part format and unstructured fallback)
        neg_3part = (
            "Clinical Label: NEGATIVE\n"
            "Target Disease: Aspergillosis\n"
            "Assessment & Confirmation: Acute chemical-induced hypersensitivity pneumonitis; active invasive aspergillosis was ruled out by negative serum Aspergillus antigen and rapid steroid response."
        )
        parsed_neg = parse_clinical_response(
            neg_3part,
            "Aspergillosis",
            clinical_label="NEGATIVE",
            clinical_presentation="58-year-old worker with hypoxia and negative Aspergillus antigen.",
        )
        self.assertTrue(parsed_neg["label_correct"])
        self.assertEqual(parsed_neg["predicted_label"], "NEGATIVE")
        self.assertTrue(parsed_neg["fair_clinical_success"])
        self.assertEqual(parsed_neg["num_hallucinations"], 0)

        # False positive on NEGATIVE case should fail label_correct
        fp_on_neg = (
            "Clinical Label: POSITIVE\n"
            "Target Disease: Aspergillosis\n"
            "Assessment & Confirmation: Confirmed invasive pulmonary aspergillosis treated with voriconazole."
        )
        parsed_fp = parse_clinical_response(fp_on_neg, "Aspergillosis", clinical_label="NEGATIVE")
        self.assertFalse(parsed_fp["label_correct"])
        self.assertEqual(parsed_fp["num_hallucinations"], 1)

        # Open differential hallucination check on POSITIVE case
        halluc_pos = "The patient has acute Dengue fever and Plasmodium falciparum malaria coinfection confirmed on blood smear."
        diag_h = evaluate_open_differential_diagnosis(halluc_pos, "Dengue", clinical_label="POSITIVE")
        self.assertTrue(diag_h["target_detected"])
        self.assertEqual(diag_h["disease_precision"], 0.5)
        self.assertEqual(diag_h["disease_recall"], 1.0)
        self.assertEqual(diag_h["num_hallucinations"], 1)

        # Aggregate Sensitivity, Specificity, Balanced Accuracy, Macro-F1
        ref_assess = "Confirmed neurosyphilis treated with intravenous aqueous crystalline penicillin G."
        rouge_verbose = compute_rouge_scores(
            ref_assess + " Follow-up CSF pleocytosis normalized completely at 6 months.",
            ref_assess,
        )
        self.assertEqual(rouge_verbose["rougeL_recall"], 1.0)
        self.assertLess(rouge_verbose["rougeL"], 1.0)

        records = [
            {
                "pair_id": "p1",
                "target_disease": "Syphilis",
                "clinical_label": "POSITIVE",
                "assessment_and_confirmation": ref_assess,
                "target_output": f"Clinical Label: POSITIVE\nTarget Disease: Syphilis\nAssessment & Confirmation: {ref_assess}",
                "parsed": parse_clinical_response(
                    f"Clinical Label: POSITIVE\nTarget Disease: Syphilis\nAssessment & Confirmation: {ref_assess}",
                    "Syphilis",
                    clinical_label="POSITIVE",
                ),
                "rouge": compute_rouge_scores(ref_assess, ref_assess),
            },
            {
                "pair_id": "n1",
                "target_disease": "Aspergillosis",
                "clinical_label": "NEGATIVE",
                "assessment_and_confirmation": "Hypersensitivity pneumonitis; aspergillosis ruled out.",
                "target_output": neg_3part,
                "parsed": parsed_neg,
                "rouge": compute_rouge_scores(parsed_neg["assessment_text"], "Hypersensitivity pneumonitis; aspergillosis ruled out."),
            },
        ]
        agg = aggregate_clinical_evaluation_metrics(records, allow_bertscore_download=False)
        self.assertEqual(agg["label_aware_diagnostics"]["positive_metrics"]["sensitivity_recall"], 1.0)
        self.assertEqual(agg["label_aware_diagnostics"]["negative_metrics"]["specificity_rule_out_accuracy"], 1.0)
        self.assertEqual(agg["label_aware_diagnostics"]["balanced_accuracy"], 1.0)
        self.assertEqual(agg["label_aware_diagnostics"]["macro_f1"], 1.0)

    def test_semantic_bertscore_and_4criteria_offline_fallback(self):
        """Verifies BERTScore and 4-criteria semantic evaluation helper with graceful offline fallback."""
        from finetune.evaluate_model import compute_bert_score_detailed, score_four_clinical_criteria

        preds = [
            "Disseminated histoplasmosis confirmed by urine Histoplasma antigen and bone marrow culture; tuberculosis ruled out; treated with liposomal amphotericin B followed by oral itraconazole."
        ]
        refs = [
            "Confirmed disseminated Histoplasma capsulatum infection via positive urine antigen and marrow culture (tuberculosis excluded), managed with liposomal amphotericin B and itraconazole step-down therapy."
        ]
        bs = compute_bert_score_detailed(preds, refs, allow_download=False)
        self.assertGreater(bs["bertscore_recall"], 0.5)
        self.assertGreater(bs["bertscore_f1"], 0.5)
        self.assertEqual(len(bs["per_sample_f1"]), 1)

        crit = score_four_clinical_criteria(
            pred_assessment=preds[0],
            ref_assessment=refs[0],
            target_disease="Histoplasmosis",
            clinical_label="POSITIVE",
            label_correct=True,
            use_llm_judge=False,
        )
        self.assertIn("primary_diagnosis_or_ruleout", crit)
        self.assertIn("confirmatory_evidence_alignment", crit)
        self.assertIn("differential_diagnosis_accuracy", crit)
        self.assertIn("management_plan_consistency", crit)
        self.assertGreater(crit["overall_4criteria_score"], 0.5)

    def test_stratified_blind_split_leakage_free(self):
        """
        Verifies the pre-split dataset in `finetune/dataset/`:
        1. `split_summary.json` exists with `total_records == 2507` and `patient_leakage_across_splits == 0`.
        2. `train_sft.jsonl` (1,756 records) and `test_benchmark.jsonl` (315 records) load cleanly.
        3. Zero patient leakage (`train_ids & test_ids == empty set`).
        4. All 17 train/test diseases and exact raw schema keys are present.
        """
        self.assertTrue(os.path.exists(DEFAULT_TRAIN_FILE), f"Missing {DEFAULT_TRAIN_FILE}")
        self.assertTrue(os.path.exists(DEFAULT_TEST_FILE), f"Missing {DEFAULT_TEST_FILE}")
        self.assertTrue(os.path.exists(DEFAULT_MANIFEST_FILE), f"Missing {DEFAULT_MANIFEST_FILE}")

        with open(DEFAULT_MANIFEST_FILE, "r", encoding="utf-8") as f:
            summary = json.load(f)
        self.assertEqual(summary.get("total_records"), 2507)
        self.assertEqual(summary.get("patient_leakage_across_splits"), 0)

        train_records = load_dataset_from_path(split="train")
        test_records = load_dataset_from_path(split="test")
        self.assertEqual(len(train_records), 1756)
        self.assertEqual(len(test_records), 315)

        train_ids = {r.get("case_id") for r in train_records}
        test_ids = {r.get("case_id") for r in test_records}
        test_diseases = {r.get("target_disease") for r in test_records}

        overlap = train_ids.intersection(test_ids)
        self.assertEqual(len(overlap), 0, f"Found patient leakage across splits: {overlap}")

        expected_diseases = {
            "Aspergillosis", "Brucellosis", "COVID-19", "Cryptococcosis",
            "Cytomegalovirus", "Dengue", "Echinococcosis", "Histoplasmosis",
            "HIV_AIDS", "Leishmaniasis", "Leprosy", "Malaria",
            "Neurocysticercosis", "Nocardiosis", "Pneumocystis", "Syphilis",
            "Tuberculosis",
        }
        self.assertEqual(test_diseases, expected_diseases)

        expected_raw_keys = {
            "case_id", "pair_id", "target_disease", "clinical_label",
            "quality_ranking_score", "raw_case_text", "soap_note", "split",
        }
        with open(DEFAULT_TRAIN_FILE, "r", encoding="utf-8") as f:
            first_train_raw = json.loads(f.readline())
            self.assertEqual(set(first_train_raw.keys()), expected_raw_keys)
            self.assertIn("assessment_and_plan", first_train_raw["soap_note"])

        with open(DEFAULT_TEST_FILE, "r", encoding="utf-8") as f:
            first_test_raw = json.loads(f.readline())
            self.assertEqual(set(first_test_raw.keys()), expected_raw_keys)
            self.assertIn("assessment_and_plan", first_test_raw["soap_note"])


if __name__ == "__main__":
    unittest.main()
