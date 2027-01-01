"""
Unit test suite for the 4-Field On-Policy DPO Pipeline (`RLHF/`):
1. `RLHF/generate_sft_candidates.py`: test-file guardrail (`test.jsonl` & `test_benchmark`),
   4-field + RAFT record iteration, `retrieved_context` prompt alignment, resume loader, and `--dry_run`.
2. `RLHF/judge_onpolicy_dpo.py`: 4-tier deterministic triage (`BROKEN_JSON_OR_SCHEMA`,
   `EPISTEMIC_VIOLATION` including RAG cross-patient quote leakage, `DIAGNOSIS_OR_SUFFICIENCY_MISMATCH`,
   `REASONING_QUALITY`), divergence scoring, JSON verdict parser, Ground-Truth Anchor Rule,
   Option A swapped confirmation, Option B escalation, idempotent resume, and end-to-end integration
   with `prepare_dpo_dataset.py` and `train_dpo.py`.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import DEFAULT_TRAIN_FILE
from core.modeling import resolve_base_model_name
from core.prompts import DEFAULT_SYSTEM_PROMPT, serialize_clinical_output
from RLHF.generate_sft_candidates import (
    build_candidate_record,
    build_sft_messages,
    iter_valid_records,
    load_done_case_ids as load_done_candidate_ids,
    main as gen_candidates_main,
    parse_args as parse_gen_args,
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
from RLHF.train_dpo import format_dpo_example, validate_dpo_inputs_dry_run


PATIENT_TEXT = (
    "A 55-year-old woman was referred to the cardiac emergency department due to abdominal pain. "
    "CT scan reported multiple hydatid cysts of the liver and cardiac counseling was requested prior to surgery."
)

RAG_CONTEXT = (
    "Historical case: A 40-year-old male presented with fever and positive serum Brucella agglutination titer."
)


def _make_json_output(
    quote: str = "multiple hydatid cysts of the liver",
    polarity: str = "+",
    working_diagnoses=None,
    data_sufficiency: str = "sufficient",
    uncertainty: str = "low",
    rationale: str = "CT explicitly identifies multiple hydatid cysts of the liver explaining the abdominal pain.",
    prob_rep: str = "A 55-year-old woman with abdominal pain and CT-confirmed hepatic hydatid cysts.",
) -> str:
    if working_diagnoses is None:
        working_diagnoses = ["Hydatid disease (Echinococcosis)"]
    obj = {
        "cpa_slr": {
            "timeline": "Referred for abdominal pain; CT performed.",
            "symptoms_and_signs": ["abdominal pain"],
            "location_and_travel": [],
            "risk_factors_and_chronic_history": [],
            "unknown_items": ["duration of abdominal pain"],
        },
        "problem_representation": prob_rep,
        "differential": {
            "likely": list(working_diagnoses) or ["Hydatid disease (Echinococcosis)"],
            "less_likely": ["Simple hepatic cyst"],
            "must_not_miss": ["Biliary obstruction/cholangitis"],
            "evidence_matrix": [
                {
                    "disease_name": working_diagnoses[0] if working_diagnoses else "Hydatid disease",
                    "findings": [
                        {"polarity": polarity, "claim": "hepatic cysts", "quote": quote},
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
            "rationale": rationale,
        },
    }
    return serialize_clinical_output(obj)


def _make_cand_record(
    case_id: str,
    chosen: str,
    candidates: List[str],
    patient_input: str = PATIENT_TEXT,
    retrieved_context: str = RAG_CONTEXT,
    raft_bucket: str = "A_hit_oracle_distractor",
    split: str = "train_rag",
) -> Dict[str, Any]:
    return {
        "case_id": case_id,
        "split": split,
        "raft_bucket": raft_bucket,
        "input": patient_input,
        "retrieved_context": retrieved_context,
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

    def test_generate_sft_candidates_defaults_and_guardrails(self):
        args = parse_gen_args([])
        self.assertEqual(args.max_new_tokens, 2048)
        self.assertEqual(args.input_file, "dataset/raft_dataset/train_raft.jsonl")
        self.assertTrue(args.test_benchmark_file.endswith("test.jsonl"))

        self.assertEqual(resolve_base_model_name(None, "custom/model"), "custom/model")

        # Verify reading dataset/finetune.jsonl and building RAFT-aligned prompts
        train_path = Path(DEFAULT_TRAIN_FILE)
        self.assertTrue(train_path.exists())
        first_rec = next(iter_valid_records(train_path))
        self.assertEqual(first_rec["schema_format"], "4field")

        msgs_no_ctx = build_sft_messages(first_rec)
        self.assertEqual(msgs_no_ctx[0]["role"], "system")
        self.assertEqual(msgs_no_ctx[0]["content"], DEFAULT_SYSTEM_PROMPT)
        self.assertIn("[PATIENT_RECORD]", msgs_no_ctx[1]["content"])
        self.assertNotIn("[RETRIEVED_REFERENCE_CONTEXT]", msgs_no_ctx[1]["content"])

        rec_with_ctx = {**first_rec, "retrieved_context": RAG_CONTEXT, "raft_bucket": "A_hit_oracle_distractor"}
        msgs_with_ctx = build_sft_messages(rec_with_ctx)
        self.assertIn("[RETRIEVED_REFERENCE_CONTEXT]", msgs_with_ctx[1]["content"])
        self.assertIn(RAG_CONTEXT, msgs_with_ctx[1]["content"])

        cand_rec = build_candidate_record(
            parsed=rec_with_ctx,
            candidates=["{}"],
            adapter_path="checkpoints/raft_adapter",
            base_model="meta-llama/Llama-3.1-8B-Instruct",
            generation_config={"num_samples": 4},
        )
        self.assertEqual(cand_rec["raft_bucket"], "A_hit_oracle_distractor")
        self.assertEqual(cand_rec["retrieved_context"], RAG_CONTEXT)
        self.assertNotIn("target_disease", cand_rec)
        self.assertNotIn("clinical_label", cand_rec)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Test-file guardrail rejects both test.jsonl and test_benchmark.jsonl
            for bad_name in ("test.jsonl", "test_benchmark.jsonl"):
                fake_test = tmp_path / bad_name
                fake_test.write_text("{}\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    gen_candidates_main(["--input_file", str(fake_test), "--dry_run"])

            # Resume loader skips malformed lines
            cand_out = tmp_path / "cands.jsonl"
            cand_out.write_text(
                json.dumps({"case_id": "PMC_1"}) + "\nnot-json\n" + json.dumps({"case_id": "PMC_2"}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(load_done_candidate_ids(cand_out), {"PMC_1", "PMC_2"})

        # CLI dry-run on real dataset/finetune.jsonl succeeds
        gen_candidates_main(["--input_file", DEFAULT_TRAIN_FILE, "--limit", "2", "--dry_run"])

    def test_4tier_triage_priorities(self):
        chosen = _make_json_output()

        # Priority 1: BROKEN_JSON_OR_SCHEMA (truncated JSON)
        broken_json = '{"cpa_slr": {"timeline": "truncated'
        tri1 = triage_candidates(_make_cand_record("C1", chosen, [broken_json]))
        self.assertEqual(tri1["action"], "auto_pair")
        self.assertEqual(tri1["error_mode"], "BROKEN_JSON_OR_SCHEMA")
        self.assertEqual(tri1["selection_source"], "deterministic_json_schema")

        # Priority 2: EPISTEMIC_VIOLATION — quoting from retrieved_context instead of [PATIENT_RECORD]!
        rag_quoted = _make_json_output(quote="positive serum Brucella agglutination titer")
        tri2 = triage_candidates(
            _make_cand_record("C2", chosen, [rag_quoted], retrieved_context=RAG_CONTEXT)
        )
        self.assertEqual(tri2["action"], "auto_pair")
        self.assertEqual(tri2["error_mode"], "EPISTEMIC_VIOLATION")
        self.assertEqual(tri2["selection_source"], "deterministic_epistemic_check")

        # Priority 3: DIAGNOSIS_OR_SUFFICIENCY_MISMATCH
        wrong_diag = _make_json_output(working_diagnoses=["Acute bacterial cholangitis"])
        tri3 = triage_candidates(_make_cand_record("C3", chosen, [wrong_diag]))
        self.assertEqual(tri3["action"], "auto_pair")
        self.assertEqual(tri3["error_mode"], "DIAGNOSIS_OR_SUFFICIENCY_MISMATCH")
        self.assertEqual(tri3["selection_source"], "deterministic_diagnosis_or_sufficiency")

        wrong_suff = _make_json_output(data_sufficiency="insufficient_data")
        tri3b = triage_candidates(_make_cand_record("C3b", chosen, [wrong_suff]))
        self.assertEqual(tri3b["action"], "auto_pair")
        self.assertEqual(tri3b["error_mode"], "DIAGNOSIS_OR_SUFFICIENCY_MISMATCH")

        # Priority 4: REASONING_QUALITY -> picks most divergent grounded candidate for LLM judge
        near_dup = _make_json_output(
            rationale="CT explicitly identifies multiple hydatid cysts of the liver explaining abdominal pain."
        )
        divergent = _make_json_output(
            rationale="Hepatic cystic lesions observed on imaging correlate with surgical referral for echinococcal disease.",
            prob_rep="Middle-aged female evaluated preoperatively for hepatic cystic lesions causing abdominal pain.",
        )
        tri4 = triage_candidates(_make_cand_record("C4", chosen, [chosen, near_dup, divergent]))
        self.assertEqual(tri4["action"], "judge")
        self.assertEqual(tri4["error_mode"], "REASONING_QUALITY")
        self.assertEqual(tri4["candidate"], divergent)

        # Identical candidates -> discard
        tri_eq = triage_candidates(_make_cand_record("C5", chosen, [chosen, chosen]))
        self.assertEqual(tri_eq["action"], "discard")
        self.assertEqual(tri_eq["reason"], "all_candidates_identical_to_gt")

    def test_parse_judge_json_and_verdict_mapping(self):
        v = parse_judge_json(
            json.dumps(
                {
                    "winner": "a",
                    "margin": "CLEAR",
                    "hallucination_in_A": False,
                    "hallucination_in_B": True,
                    "reason": "Response B cites an ungrounded biopsy.",
                }
            )
        )
        self.assertEqual(v["winner"], "A")
        self.assertEqual(v["margin"], "clear")
        self.assertEqual(map_verdict_to_gt_sft({"winner": "A"}, "A"), "GT")
        self.assertEqual(map_verdict_to_gt_sft({"winner": "A"}, "B"), "SFT")
        self.assertEqual(decide_from_verdict("GT", "clear"), "keep")
        self.assertEqual(decide_from_verdict("GT", "slight"), "discard_slight")
        self.assertEqual(decide_from_verdict("TIE", "clear"), "discard_tie")
        self.assertEqual(decide_from_verdict("SFT", "clear"), "quarantine_sft_preferred")

    def test_option_a_swapped_confirmation_and_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cand_file = tmp_path / "cands.jsonl"
            out_file = tmp_path / "raw_onpolicy.jsonl"
            audit_file = tmp_path / "audit.jsonl"
            log_file = tmp_path / "log.jsonl"
            sum_file = tmp_path / "summary.json"

            gt = _make_json_output()
            cand_div = _make_json_output(
                rationale="Imaging findings indicate hepatic cystic disease requiring preoperative cardiac review."
            )
            records = [
                _make_cand_record("AGREE_1", gt, [cand_div]),
                _make_cand_record("DISAGREE_2", gt, [cand_div]),
                _make_cand_record("SFTWIN_3", gt, [cand_div]),
            ]
            cand_file.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            gt_pos_agree = choose_gt_position(42, "AGREE_1", salt="pass1")
            gt_pos_disagree = choose_gt_position(42, "DISAGREE_2", salt="pass1")
            gt_pos_sftwin = choose_gt_position(42, "SFTWIN_3", salt="pass1")

            swapped_agree = "B" if gt_pos_agree == "A" else "A"
            sft_pos_sftwin = "B" if gt_pos_sftwin == "A" else "A"
            verdicts = [
                {"winner": gt_pos_agree, "margin": "clear", "hallucination_in_A": False, "hallucination_in_B": False, "reason": "GT grounded."},
                {"winner": swapped_agree, "margin": "clear", "hallucination_in_A": False, "hallucination_in_B": False, "reason": "GT grounded swapped."},
                {"winner": gt_pos_disagree, "margin": "clear", "hallucination_in_A": False, "hallucination_in_B": False, "reason": "GT grounded."},
                {"winner": "TIE", "margin": "slight", "hallucination_in_A": False, "hallucination_in_B": False, "reason": "Unclear swapped."},
                {"winner": sft_pos_sftwin, "margin": "clear", "hallucination_in_A": False, "hallucination_in_B": False, "reason": "SFT preferred."},
            ]

            client = _FakeOpenAIClient(lambda _kw, i: json.dumps(verdicts[i - 1]))
            summary = run_triage_and_judge(
                input_file=str(cand_file),
                output_file=str(out_file),
                audit_file=str(audit_file),
                log_file=str(log_file),
                summary_file=str(sum_file),
                test_benchmark_file=None,
                confirm_swapped=True,
                seed=42,
                client=client,
            )
            self.assertEqual(len(client.completions.calls), 5)
            self.assertEqual(summary["decisions_this_run"]["keep"], 1)
            self.assertEqual(summary["decisions_this_run"]["discard_swapped_disagreed"], 1)
            self.assertEqual(summary["decisions_this_run"]["quarantine_sft_preferred"], 1)

            kept = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0]["case_id"], "AGREE_1")
            self.assertEqual(kept[0]["retrieved_context"], RAG_CONTEXT)
            self.assertEqual(kept[0]["raft_bucket"], "A_hit_oracle_distractor")
            self.assertEqual(kept[0]["error_mode"], "REASONING_QUALITY")

            # Idempotent resume makes 0 API calls
            client2 = _FakeOpenAIClient(lambda _kw, _i: self.fail("Should not call API on resumed case"))
            summary2 = run_triage_and_judge(
                input_file=str(cand_file),
                output_file=str(out_file),
                audit_file=str(audit_file),
                log_file=str(log_file),
                summary_file=str(sum_file),
                test_benchmark_file=None,
                confirm_swapped=True,
                seed=42,
                client=client2,
            )
            self.assertEqual(summary2["processed_now"], 0)
            self.assertEqual(summary2["skipped_existing"], 3)

    def test_end_to_end_pipeline_integration(self):
        """Mock candidates -> judge_onpolicy_dpo -> prepare_dpo_dataset -> train_dpo dry-run & prompt formatting."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cand_file = tmp_path / "cands.jsonl"
            raw_onpolicy = tmp_path / "raw_dpo_onpolicy.jsonl"
            audit_file = tmp_path / "audit.jsonl"
            log_file = tmp_path / "log.jsonl"
            test_file = tmp_path / "test.jsonl"
            train_out = tmp_path / "train_dpo_onpolicy.jsonl"
            val_out = tmp_path / "val_dpo_onpolicy.jsonl"
            split_sum = tmp_path / "dpo_split_summary.json"

            test_file.write_text(json.dumps({"case_id": "LEAKED"}) + "\n", encoding="utf-8")

            gt = _make_json_output()
            ep_bad = _make_json_output(quote="positive serum Brucella agglutination titer")
            diag_bad = _make_json_output(working_diagnoses=["Pyogenic liver abscess"])
            reas_bad = _make_json_output(
                rationale="Imaging findings indicate hepatic cystic disease requiring preoperative cardiac review."
            )

            records = [
                _make_cand_record("C1", gt, [ep_bad], raft_bucket="A_hit_oracle_distractor", retrieved_context=RAG_CONTEXT),
                _make_cand_record("C2", gt, [ep_bad], raft_bucket="A_hit_oracle_distractor", retrieved_context=RAG_CONTEXT),
                _make_cand_record("C3", gt, [diag_bad], raft_bucket="B_distractor_only", retrieved_context=RAG_CONTEXT),
                _make_cand_record("C4", gt, [diag_bad], raft_bucket="B_distractor_only", retrieved_context=RAG_CONTEXT),
                _make_cand_record("C5", gt, [reas_bad], raft_bucket="C_no_rag", retrieved_context=""),
                _make_cand_record("C6", gt, [reas_bad], raft_bucket="C_no_rag", retrieved_context=""),
                _make_cand_record("LEAKED", gt, [ep_bad], raft_bucket="A_hit_oracle_distractor"),
            ]
            cand_file.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            judged_gt_pos = [
                choose_gt_position(42, "C5", salt="pass1"),
                choose_gt_position(42, "C6", salt="pass1"),
            ]
            client = _FakeOpenAIClient(
                lambda _kw, i: json.dumps(
                    {
                        "winner": judged_gt_pos[i - 1],
                        "margin": "clear",
                        "hallucination_in_A": False,
                        "hallucination_in_B": False,
                        "reason": "GT rationale is stronger.",
                    }
                )
            )
            judge_sum = run_triage_and_judge(
                input_file=str(cand_file),
                output_file=str(raw_onpolicy),
                audit_file=str(audit_file),
                log_file=str(log_file),
                summary_file=None,
                test_benchmark_file=str(test_file),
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
            self.assertEqual(split_summary["patient_leakage_with_test"], 0)

            all_modes = set(split_summary["splits"]["train_dpo"]["error_modes"]) | set(
                split_summary["splits"]["val_dpo"]["error_modes"]
            )
            self.assertEqual(
                all_modes,
                {"EPISTEMIC_VIOLATION", "DIAGNOSIS_OR_SUFFICIENCY_MISMATCH", "REASONING_QUALITY"},
            )

            dry_stats = validate_dpo_inputs_dry_run(
                train_file=str(train_out),
                val_file=str(val_out),
                sft_adapter_path="checkpoints/raft_adapter",
            )
            self.assertEqual(dry_stats["train_val_case_id_overlap"], 0)
            self.assertIn("length_diagnostics", dry_stats)

            # Verify format_dpo_example preserves retrieved_context for Bucket A/B and omits for Bucket C
            train_rows = [json.loads(ln) for ln in train_out.read_text(encoding="utf-8").splitlines() if ln.strip()]
            for row in train_rows:
                formatted = format_dpo_example(row)
                user_msg = formatted["prompt"][1]["content"]
                if row["raft_bucket"] == "C_no_rag":
                    self.assertNotIn("[RETRIEVED_REFERENCE_CONTEXT]", user_msg)
                else:
                    self.assertIn("[RETRIEVED_REFERENCE_CONTEXT]", user_msg)


if __name__ == "__main__":
    unittest.main()
