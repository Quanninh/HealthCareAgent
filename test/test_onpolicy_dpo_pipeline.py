"""
Unit test suite for the On-Policy DPO Pipeline (`docs/on_policy_dpo_judge_guideline.md`):
1. `RLHF/generate_sft_candidates.py`: test-benchmark guardrail, comment-skipping JSONL reader,
   adapter base-model auto-resolution, SFT prompt parity, resume loader, and `--dry_run`.
2. `RLHF/judge_onpolicy_dpo.py`: deterministic triage priorities, divergence scoring,
   JSON verdict parser, Ground-Truth Anchor Rule verdict mapping, Option A swapped confirmation,
   Option B escalation, hard USD budget stop, idempotent resume, and end-to-end integration
   with `prepare_dpo_dataset.py` and `train_dpo.py`.
"""

import os
import sys
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from finetune.dataset_loader import DEFAULT_SYSTEM_PROMPT
from RLHF.generate_sft_candidates import (
    build_candidate_record,
    build_sft_messages,
    iter_valid_soap_records,
    load_done_pair_ids as load_done_candidate_ids,
    main as gen_candidates_main,
    resolve_base_model_name,
)
from RLHF.judge_onpolicy_dpo import (
    choose_gt_position,
    decide_from_verdict,
    map_verdict_to_gt_sft,
    parse_judge_json,
    run_triage_and_judge,
    triage_candidates,
)
from RLHF.prepare_dpo_dataset import prepare_dpo_dataset
from RLHF.train_dpo import validate_dpo_inputs_dry_run


def _make_3part(label: str, disease: str, assessment: str) -> str:
    return (
        f"Clinical Label: {label}\n"
        f"Target Disease: {disease}\n"
        f"Assessment & Confirmation: {assessment}"
    )


def _make_cand_record(
    pair_id: str,
    case_id: str,
    disease: str,
    label: str,
    chosen: str,
    candidates: List[str],
    soap_input: str = "Patient clinical SOAP presentation with laboratory and imaging workup.",
) -> Dict[str, Any]:
    return {
        "pair_id": pair_id,
        "case_id": case_id,
        "target_disease": disease,
        "clinical_label": label,
        "input": soap_input,
        "chosen": chosen,
        "candidates": candidates,
    }


class _FakeCompletions:
    def __init__(self, handler):
        self._handler = handler
        self.calls: List[Dict[str, Any]] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        content = self._handler(kwargs, len(self.calls))
        msg = SimpleNamespace(content=content)
        choice = SimpleNamespace(message=msg)
        return SimpleNamespace(choices=[choice])


class _FakeOpenAIClient:
    def __init__(self, handler):
        self.completions = _FakeCompletions(handler)
        self.chat = SimpleNamespace(completions=self.completions)


class TestOnPolicyDPOPipeline(unittest.TestCase):

    def test_generate_sft_candidates_helpers_and_guardrails(self):
        # 1. Auto-resolve base model from real adapter_config.json
        base = resolve_base_model_name("checkpoints/final_adapter")
        self.assertEqual(base, "meta-llama/Llama-3.1-8B-Instruct")
        self.assertEqual(resolve_base_model_name("checkpoints/final_adapter", "custom/model"), "custom/model")

        # 2. Reading dataset/train_sft.jsonl loads all valid SOAP records cleanly
        train_path = Path("dataset/train_sft.jsonl")
        if train_path.exists():
            records = list(iter_valid_soap_records(train_path))
            self.assertGreaterEqual(len(records), 1755)

            msgs_default = build_sft_messages(records[0])
            self.assertEqual(msgs_default[0]["role"], "system")
            self.assertEqual(msgs_default[0]["content"], DEFAULT_SYSTEM_PROMPT)
            self.assertNotIn("Candidate Target Disease:", msgs_default[1]["content"])

            msgs_hint = build_sft_messages(records[0], include_candidate_hint=True)
            self.assertIn("Candidate Target Disease:", msgs_hint[1]["content"])

            rec_out = build_candidate_record(
                parsed=records[0],
                candidates=["  cand1  \nline2  "],
                adapter_path="checkpoints/final_adapter",
                base_model=base,
                generation_config={"num_samples": 4},
            )
            self.assertEqual(rec_out["candidates"], ["cand1\nline2"])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # 2b. Verify iter_valid_soap_records skips `//` commented & malformed lines
            commented_file = tmp_path / "commented.jsonl"
            sample_row = {
                "case_id": "C1",
                "pair_id": "C1::TB",
                "target_disease": "Tuberculosis",
                "clinical_label": "POSITIVE",
                "clinical_presentation": "Fever and cough.",
                "assessment_and_confirmation": "Confirmed TB.",
            }
            commented_file.write_text(
                "// " + json.dumps(sample_row) + "\nnot-json\n" + json.dumps(sample_row) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(len(list(iter_valid_soap_records(commented_file))), 1)
            # 3. Test-benchmark guardrail
            fake_test = tmp_path / "test_benchmark.jsonl"
            fake_test.write_text("{}\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                gen_candidates_main(["--input_file", str(fake_test), "--dry_run"])

            # 4. Resume loader skips malformed lines
            cand_out = tmp_path / "cands.jsonl"
            cand_out.write_text(
                json.dumps({"pair_id": "P1::TB"}) + "\n"
                + "bad-json\n"
                + json.dumps({"pair_id": "P2::Dengue"}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(load_done_candidate_ids(cand_out), {"P1::TB", "P2::Dengue"})

        # 5. CLI dry-run on real dataset/train_sft.jsonl succeeds
        if train_path.exists():
            gen_candidates_main(
                [
                    "--input_file",
                    "dataset/train_sft.jsonl",
                    "--adapter_path",
                    "checkpoints/final_adapter",
                    "--limit",
                    "2",
                    "--dry_run",
                ]
            )

    def test_triage_priorities_and_divergence(self):
        chosen_neg = _make_3part(
            "NEGATIVE",
            "Aspergillosis",
            "Acute chemical hypersensitivity pneumonitis from occupational spray; active invasive aspergillosis ruled out by negative antigen.",
        )

        # Priority 1: Prefers valid 3-part label flip over broken label flip
        broken_flip = "Clinical Label: POSITIVE\nAspergillosis confirmed."
        good_flip = _make_3part(
            "POSITIVE",
            "Aspergillosis",
            "Active invasive pulmonary aspergillosis reactivation confirmed by positive precipitins and worsening bilateral infiltrates.",
        )
        tri1 = triage_candidates(
            _make_cand_record("p1", "c1", "Aspergillosis", "NEGATIVE", chosen_neg, [broken_flip, good_flip])
        )
        self.assertEqual(tri1["action"], "auto_pair")
        self.assertEqual(tri1["error_mode"], "FLIP_TO_POSITIVE")
        self.assertEqual(tri1["selection_source"], "deterministic_label_mismatch")
        self.assertEqual(tri1["candidate"], good_flip)

        # Priority 1 for POSITIVE -> FLIP_TO_NEGATIVE
        chosen_pos = _make_3part(
            "POSITIVE",
            "Tuberculosis",
            "Pulmonary tuberculosis definitively confirmed by positive sputum AFB smear and Mycobacterium tuberculosis culture.",
        )
        flip_to_neg = _make_3part(
            "NEGATIVE",
            "Tuberculosis",
            "Bacterial community-acquired pneumonia without active tuberculosis; sputum smear dismissed as laboratory artifact.",
        )
        tri_pos = triage_candidates(
            _make_cand_record("p2", "c2", "Tuberculosis", "POSITIVE", chosen_pos, [flip_to_neg])
        )
        self.assertEqual(tri_pos["action"], "auto_pair")
        self.assertEqual(tri_pos["error_mode"], "FLIP_TO_NEGATIVE")
        self.assertEqual(tri_pos["selection_source"], "deterministic_label_mismatch")

        # Priority 2: Prefers WRONG_TARGET_DISEASE with intact 3-part format over BROKEN_FORMAT
        broken_fmt = "The patient has no aspergillosis at all."
        wrong_dis = _make_3part(
            "NEGATIVE",
            "Tuberculosis",
            "Acute chemical hypersensitivity pneumonitis from occupational spray; active tuberculosis ruled out by negative smear.",
        )
        tri2 = triage_candidates(
            _make_cand_record("p3", "c3", "Aspergillosis", "NEGATIVE", chosen_neg, [broken_fmt, wrong_dis])
        )
        self.assertEqual(tri2["action"], "auto_pair")
        self.assertEqual(tri2["error_mode"], "WRONG_TARGET_DISEASE")
        self.assertEqual(tri2["selection_source"], "deterministic_format_or_disease")
        self.assertEqual(tri2["candidate"], wrong_dis)

        # Priority 2 fallback: BROKEN_FORMAT when only format fails
        tri2b = triage_candidates(
            _make_cand_record("p4", "c4", "Aspergillosis", "NEGATIVE", chosen_neg, [broken_fmt])
        )
        self.assertEqual(tri2b["action"], "auto_pair")
        self.assertEqual(tri2b["error_mode"], "BROKEN_FORMAT")
        self.assertEqual(tri2b["selection_source"], "deterministic_format_or_disease")

        # Priority 3: Discards when all candidates identical to GT
        tri_eq = triage_candidates(
            _make_cand_record("p5", "c5", "Aspergillosis", "NEGATIVE", chosen_neg, [chosen_neg, chosen_neg])
        )
        self.assertEqual(tri_eq["action"], "discard")
        self.assertEqual(tri_eq["reason"], "all_candidates_identical_to_gt")

        # Priority 3: Picks lowest-overlap candidate (most divergent) skipping exact GT copy
        near_dup = _make_3part(
            "NEGATIVE",
            "Aspergillosis",
            "Acute chemical hypersensitivity pneumonitis from spray; active invasive aspergillosis ruled out by negative antigen.",
        )
        divergent = _make_3part(
            "NEGATIVE",
            "Aspergillosis",
            "Interstitial edema secondary to occupational toxin exposure; fungal etiology excluded after negative serum galactomannan and clinical recovery.",
        )
        tri3 = triage_candidates(
            _make_cand_record("p6", "c6", "Aspergillosis", "NEGATIVE", chosen_neg, [chosen_neg, near_dup, divergent])
        )
        self.assertEqual(tri3["action"], "judge")
        self.assertEqual(tri3["candidate"], divergent)

    def test_parse_judge_json_and_verdict_mapping(self):
        # Raw JSON
        v = parse_judge_json(
            json.dumps(
                {
                    "winner": "a",
                    "margin": "CLEAR",
                    "hallucination_in_A": False,
                    "hallucination_in_B": True,
                    "reason": "Response B cites an unsupported biopsy.",
                }
            )
        )
        self.assertEqual(v["winner"], "A")
        self.assertEqual(v["margin"], "clear")
        self.assertFalse(v["hallucination_in_A"])
        self.assertTrue(v["hallucination_in_B"])

        # Markdown-fenced JSON
        fenced = '```json\n{"winner":"TIE","margin":"slight","hallucination_in_A":false,"hallucination_in_B":false,"reason":"Equivalent."}\n```'
        v2 = parse_judge_json(fenced)
        self.assertEqual(v2["winner"], "TIE")

        # Invalid winner / missing keys
        with self.assertRaises(ValueError):
            parse_judge_json('{"winner":"C","margin":"clear","hallucination_in_A":false,"hallucination_in_B":false,"reason":"x"}')
        with self.assertRaises(ValueError):
            parse_judge_json('{"winner":"A"}')

        # Mapping table & Ground-Truth Anchor Rule
        self.assertEqual(map_verdict_to_gt_sft({"winner": "A"}, "A"), "GT")
        self.assertEqual(map_verdict_to_gt_sft({"winner": "A"}, "B"), "SFT")
        self.assertEqual(map_verdict_to_gt_sft({"winner": "TIE"}, "A"), "TIE")

        self.assertEqual(decide_from_verdict("GT", "clear"), "keep")
        self.assertEqual(decide_from_verdict("GT", "slight"), "discard_slight")
        self.assertEqual(decide_from_verdict("TIE", "clear"), "discard_tie")
        self.assertEqual(decide_from_verdict("TIE", "slight"), "discard_tie")
        self.assertEqual(decide_from_verdict("SFT", "clear"), "quarantine_sft_preferred")
        self.assertEqual(decide_from_verdict("SFT", "slight"), "quarantine_sft_preferred")

    def test_option_a_swapped_confirmation_and_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cand_file = tmp_path / "cands.jsonl"
            out_file = tmp_path / "raw_onpolicy.jsonl"
            audit_file = tmp_path / "audit.jsonl"
            log_file = tmp_path / "log.jsonl"
            sum_file = tmp_path / "summary.json"

            gt = _make_3part(
                "NEGATIVE",
                "Aspergillosis",
                "Chemical hypersensitivity pneumonitis confirmed by exposure history and steroid response; aspergillosis excluded by negative antigen.",
            )
            sft_bad = _make_3part(
                "NEGATIVE",
                "Aspergillosis",
                "Viral bronchitis resolved spontaneously; fungal etiology ruled out by ungrounded negative bronchoscopy biopsy never performed.",
            )
            records = [
                _make_cand_record("agree::Asp", "C1", "Aspergillosis", "NEGATIVE", gt, [sft_bad]),
                _make_cand_record("disagree::Asp", "C2", "Aspergillosis", "NEGATIVE", gt, [sft_bad]),
                _make_cand_record("sftwin::Asp", "C3", "Aspergillosis", "NEGATIVE", gt, [sft_bad]),
            ]
            cand_file.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            gt_pos_agree = choose_gt_position(42, "agree::Asp", salt="pass1")
            gt_pos_disagree = choose_gt_position(42, "disagree::Asp", salt="pass1")
            gt_pos_sftwin = choose_gt_position(42, "sftwin::Asp", salt="pass1")

            # Calls sequence:
            # 1: agree pass1 -> GT clear
            # 2: agree pass2 (swapped) -> GT clear  ==> KEEP
            # 3: disagree pass1 -> GT clear
            # 4: disagree pass2 (swapped) -> TIE   ==> DISCARD
            # 5: sftwin pass1 -> SFT clear         ==> QUARANTINE
            swapped_agree = "B" if gt_pos_agree == "A" else "A"
            sft_pos_sftwin = "B" if gt_pos_sftwin == "A" else "A"
            verdicts = [
                {"winner": gt_pos_agree, "margin": "clear", "hallucination_in_A": False, "hallucination_in_B": False, "reason": "GT grounded."},
                {"winner": swapped_agree, "margin": "clear", "hallucination_in_A": False, "hallucination_in_B": False, "reason": "GT grounded swapped."},
                {"winner": gt_pos_disagree, "margin": "clear", "hallucination_in_A": False, "hallucination_in_B": False, "reason": "GT grounded."},
                {"winner": "TIE", "margin": "slight", "hallucination_in_A": False, "hallucination_in_B": False, "reason": "Unclear swapped."},
                {"winner": sft_pos_sftwin, "margin": "clear", "hallucination_in_A": False, "hallucination_in_B": False, "reason": "SFT preferred."},
            ]

            def handler(_kwargs, call_idx):
                return json.dumps(verdicts[call_idx - 1])

            client = _FakeOpenAIClient(handler)
            summary = run_triage_and_judge(
                input_file=str(cand_file),
                output_file=str(out_file),
                audit_file=str(audit_file),
                log_file=str(log_file),
                summary_file=str(sum_file),
                test_benchmark_file=None,
                model="openai/gpt-4.1-mini",
                confirm_swapped=True,
                seed=42,
                client=client,
            )
            self.assertEqual(len(client.completions.calls), 5)
            self.assertEqual(summary["decisions_this_run"]["keep"], 1)
            self.assertEqual(summary["decisions_this_run"]["discard_swapped_disagreed"], 1)
            self.assertEqual(summary["decisions_this_run"]["quarantine_sft_preferred"], 1)

            # Verify output keeps ONLY agree::Asp with chosen == GT (never flipped!)
            kept = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0]["pair_id"], "agree::Asp")
            self.assertEqual(kept[0]["chosen"], gt)
            self.assertEqual(kept[0]["selection_source"], "llm_judge_swapped_confirmed")

            # Verify quarantine file holds sftwin::Asp
            audit = [json.loads(line) for line in audit_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(audit), 1)
            self.assertEqual(audit[0]["pair_id"], "sftwin::Asp")

            # Re-running with same log_file must make 0 additional API calls (idempotent resume)
            client2 = _FakeOpenAIClient(lambda _kw, _i: self.fail("Should not call API on resumed pair"))
            summary2 = run_triage_and_judge(
                input_file=str(cand_file),
                output_file=str(out_file),
                audit_file=str(audit_file),
                log_file=str(log_file),
                summary_file=str(sum_file),
                test_benchmark_file=None,
                model="openai/gpt-4.1-mini",
                confirm_swapped=True,
                seed=42,
                client=client2,
            )
            self.assertEqual(summary2["processed_now"], 0)
            self.assertEqual(summary2["skipped_existing"], 3)

    def test_option_b_escalation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cand_file = tmp_path / "cands.jsonl"
            out_file = tmp_path / "raw_onpolicy.jsonl"
            audit_file = tmp_path / "audit.jsonl"
            log_file = tmp_path / "log.jsonl"

            gt = _make_3part(
                "POSITIVE",
                "Tuberculosis",
                "Pulmonary tuberculosis confirmed by AFB smear and sputum culture; initiated RIPE therapy with improvement.",
            )
            sft_cand = _make_3part(
                "POSITIVE",
                "Tuberculosis",
                "Pulmonary tuberculosis diagnosed on chest imaging alone with ungrounded rifampin resistance claim and no culture.",
            )
            records = [
                _make_cand_record("esc1::TB", "E1", "Tuberculosis", "POSITIVE", gt, [sft_cand]),
                _make_cand_record("esc2::TB", "E2", "Tuberculosis", "POSITIVE", gt, [sft_cand]),
            ]
            cand_file.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            p1_esc1 = choose_gt_position(42, "esc1::TB", salt="pass1")
            pe_esc1 = choose_gt_position(42, "esc1::TB", salt="escalation")
            p1_esc2 = choose_gt_position(42, "esc2::TB", salt="pass1")
            pe_esc2 = choose_gt_position(42, "esc2::TB", salt="escalation")
            sft_p1_esc2 = "B" if p1_esc2 == "A" else "A"
            sft_pe_esc2 = "B" if pe_esc2 == "A" else "A"

            # esc1: pass1 GT slight -> escalated to gpt-4.1 -> GT clear (KEEP)
            # esc2: pass1 SFT clear -> escalated to gpt-4.1 -> SFT clear (still QUARANTINE!)
            verdicts = [
                (p1_esc1, "slight", "Slight gap."),
                (pe_esc1, "clear", "Escalation confirmed GT grounded."),
                (sft_p1_esc2, "clear", "Pass1 preferred SFT."),
                (sft_pe_esc2, "clear", "Escalation still preferred SFT."),
            ]

            def handler(_kwargs, call_idx):
                w, m, r = verdicts[call_idx - 1]
                payload = {
                    "winner": w,
                    "margin": m,
                    "hallucination_in_A": False,
                    "hallucination_in_B": False,
                    "reason": r,
                }
                return json.dumps(payload)

            client = _FakeOpenAIClient(handler)
            summary = run_triage_and_judge(
                input_file=str(cand_file),
                output_file=str(out_file),
                audit_file=str(audit_file),
                log_file=str(log_file),
                summary_file=None,
                test_benchmark_file=None,
                model="openai/gpt-4.1-mini",
                escalation_model="openai/gpt-4.1",
                seed=42,
                client=client,
            )
            self.assertEqual(summary["escalations_used_now"], 2)
            self.assertEqual(len(client.completions.calls), 4)
            self.assertEqual(client.completions.calls[1]["model"], "openai/gpt-4.1")
            self.assertEqual(client.completions.calls[3]["model"], "openai/gpt-4.1")
            self.assertEqual(summary["decisions_this_run"]["keep"], 1)
            self.assertEqual(summary["decisions_this_run"]["quarantine_sft_preferred"], 1)

    def test_end_to_end_pipeline_integration(self):
        """Mock candidates -> judge_onpolicy_dpo -> prepare_dpo_dataset -> train_dpo dry-run validator."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cand_file = tmp_path / "cands.jsonl"
            raw_onpolicy = tmp_path / "raw_dpo_onpolicy.jsonl"
            audit_file = tmp_path / "audit.jsonl"
            log_file = tmp_path / "log.jsonl"
            test_file = tmp_path / "test_benchmark.jsonl"
            train_out = tmp_path / "train_dpo.jsonl"
            val_out = tmp_path / "val_dpo.jsonl"
            split_sum = tmp_path / "dpo_split_summary.json"

            test_file.write_text(json.dumps({"case_id": "LEAKED"}) + "\n", encoding="utf-8")

            neg_gt = _make_3part(
                "NEGATIVE",
                "Aspergillosis",
                "Hypersensitivity pneumonitis from chemical spray exposure; active invasive aspergillosis ruled out by negative antigen.",
            )
            neg_flip = _make_3part(
                "POSITIVE",
                "Aspergillosis",
                "Active invasive pulmonary aspergillosis reactivation confirmed by positive precipitins and treated with voriconazole.",
            )
            neg_same_bad = _make_3part(
                "NEGATIVE",
                "Aspergillosis",
                "Acute toxin-mediated alveolitis resolved with bronchodilators; fungal infection ruled out by negative ungrounded biopsy.",
            )
            neg_wrong_dis = _make_3part(
                "NEGATIVE",
                "Nocardiosis",
                "Hypersensitivity pneumonitis from chemical spray exposure; active nocardiosis ruled out by negative antigen.",
            )
            pos_gt = _make_3part(
                "POSITIVE",
                "Tuberculosis",
                "Pulmonary tuberculosis confirmed by positive sputum AFB smear and culture; initiated RIPE therapy with improvement.",
            )
            pos_flip = _make_3part(
                "NEGATIVE",
                "Tuberculosis",
                "Bacterial pneumonia without active tuberculosis; positive AFB smear dismissed as environmental lab contamination.",
            )
            pos_same_bad = _make_3part(
                "POSITIVE",
                "Tuberculosis",
                "Pulmonary tuberculosis presumed solely from fever with ungrounded multidrug-resistant GeneXpert finding and no culture.",
            )

            records = [
                _make_cand_record("N1::Asp", "N1", "Aspergillosis", "NEGATIVE", neg_gt, [neg_flip]),
                _make_cand_record("N2::Asp", "N2", "Aspergillosis", "NEGATIVE", neg_gt, [neg_same_bad]),
                _make_cand_record("N3::Asp", "N3", "Aspergillosis", "NEGATIVE", neg_gt, [neg_wrong_dis]),
                _make_cand_record("P1::TB", "P1", "Tuberculosis", "POSITIVE", pos_gt, [pos_flip]),
                _make_cand_record("P2::TB", "P2", "Tuberculosis", "POSITIVE", pos_gt, [pos_same_bad]),
                _make_cand_record("P3::TB", "P3", "Tuberculosis", "POSITIVE", pos_gt, [pos_flip]),
                _make_cand_record("LEAKED::TB", "LEAKED", "Tuberculosis", "POSITIVE", pos_gt, [pos_flip]),
            ]
            cand_file.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            # For every judged call, return GT clear win
            judged_gt_positions = [
                choose_gt_position(42, "N2::Asp", salt="pass1"),
                choose_gt_position(42, "P2::TB", salt="pass1"),
            ]

            def handler(_kwargs, call_idx):
                payload = {
                    "winner": judged_gt_positions[call_idx - 1],
                    "margin": "clear",
                    "hallucination_in_A": False,
                    "hallucination_in_B": False,
                    "reason": "SFT cites ungrounded evidence.",
                }
                return json.dumps(payload)

            client = _FakeOpenAIClient(handler)
            judge_sum = run_triage_and_judge(
                input_file=str(cand_file),
                output_file=str(raw_onpolicy),
                audit_file=str(audit_file),
                log_file=str(log_file),
                summary_file=None,
                test_benchmark_file=str(test_file),
                model="openai/gpt-4.1-mini",
                seed=42,
                client=client,
            )
            self.assertEqual(judge_sum["skipped_leakage"], 1)
            self.assertEqual(judge_sum["judge_calls_made_now"], 2)

            split_summary = prepare_dpo_dataset(
                input_file=str(raw_onpolicy),
                train_output=str(train_out),
                val_output=str(val_out),
                summary_output=str(split_sum),
                test_benchmark_file=str(test_file),
                val_ratio=0.33,
                seed=42,
            )
            self.assertEqual(split_summary["total_kept_records"], 6)
            self.assertEqual(split_summary["patient_leakage_train_val"], 0)
            self.assertEqual(split_summary["patient_leakage_with_test_benchmark"], 0)

            all_modes = set(split_summary["splits"]["train_dpo"]["error_modes"]) | set(
                split_summary["splits"]["val_dpo"]["error_modes"]
            )
            self.assertEqual(
                all_modes,
                {"FLIP_TO_POSITIVE", "FLIP_TO_NEGATIVE", "UNGROUNDED_REASONING", "WRONG_TARGET_DISEASE"},
            )
            self.assertIn("selection_sources", split_summary["splits"]["train_dpo"])

            dry_stats = validate_dpo_inputs_dry_run(
                train_file=str(train_out),
                val_file=str(val_out),
                sft_adapter_path="checkpoints/final_adapter",
            )
            self.assertEqual(dry_stats["train_val_case_id_overlap"], 0)
            self.assertTrue(dry_stats["sft_adapter_ready"])


if __name__ == "__main__":
    unittest.main()
