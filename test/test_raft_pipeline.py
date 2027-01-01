"""Unit tests for the 4-field RAFT pipeline (`core/prompts.py`, `raft/`)."""

import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import DEFAULT_KB_FILE, DEFAULT_TEST_FILE, DEFAULT_TRAIN_FILE
from core.dataset import load_cases_from_source, load_dataset_from_path, read_jsonl
from core.evaluation.json_validator import (
    context_mentions_any_diagnosis,
    validate_clinical_json,
)
from core.modeling import configure_pad_token
from core.prompts import format_clinical_prompt
from raft.build_distractor_eval_cache import build_distractor_eval_records
from raft.build_raft_dataset import (
    BUCKET_A,
    BUCKET_B,
    BUCKET_C,
    build_kb_oracle_index,
    build_raft_records,
    find_matching_kb_oracles,
    inject_oracle_into_context,
    pick_distractor_context,
    verify_zero_leakage,
)
from raft.train_raft_qlora import parse_arguments as parse_train_args


class TestRAFTPipeline(unittest.TestCase):

    def test_prompt_alignment_4field(self):
        """Verifies [PATIENT_RECORD] and [RETRIEVED_REFERENCE_CONTEXT] placement."""
        findings = "A 34-year-old male presented with 10 days of persistent fever and hepatosplenomegaly."
        ctx = "Historical case note discussing malaria and dengue."

        prompt_with_ctx = format_clinical_prompt(
            clinical_findings=findings,
            retrieved_context=ctx,
        )
        self.assertIn("[PATIENT_RECORD]", prompt_with_ctx)
        self.assertIn("[RETRIEVED_REFERENCE_CONTEXT]", prompt_with_ctx)
        self.assertIn(findings, prompt_with_ctx)
        self.assertIn(ctx, prompt_with_ctx)
        self.assertLess(
            prompt_with_ctx.index("[PATIENT_RECORD]"),
            prompt_with_ctx.index("[RETRIEVED_REFERENCE_CONTEXT]"),
        )
        self.assertIn("Respond strictly with one JSON object matching the required schema.", prompt_with_ctx)

        prompt_no_ctx = format_clinical_prompt(clinical_findings=findings, retrieved_context="")
        self.assertIn("[PATIENT_RECORD]", prompt_no_ctx)
        self.assertNotIn("[RETRIEVED_REFERENCE_CONTEXT]", prompt_no_ctx)

    def test_zero_leakage_assertions(self):
        """Verifies leakage checks catch both test `case_id` and KB `case_id`/`document_id` overlaps."""
        train = [{"case_id": "PMC_A"}, {"case_id": "PMC_B"}]
        test_clean = [{"case_id": "PMC_C"}]
        kb_clean = [{"case_id": "PMC_D"}]

        report = verify_zero_leakage(train, test_clean, kb_clean)
        self.assertEqual(report["train_test_overlap"], 0)
        self.assertEqual(report["train_kb_overlap"], 0)

        with self.assertRaises(ValueError):
            verify_zero_leakage(train, [{"case_id": "PMC_B"}], kb_clean)

        with self.assertRaises(ValueError):
            verify_zero_leakage(train, test_clean, [{"document_id": "PMC_A"}])

    def test_build_raft_dataset_full_1744_and_buckets(self):
        """Tests end-to-end 60/25/15 RAFT construction on all 1,744 4-field train records."""
        train_cases = load_cases_from_source(DEFAULT_TRAIN_FILE)
        self.assertEqual(len(train_cases), 1744)

        kb_raw = read_jsonl(DEFAULT_KB_FILE)
        self.assertEqual(len(kb_raw), 408)

        mixed_cache = {}
        for idx, item in enumerate(train_cases):
            cid = item["case_id"]
            wds = item.get("working_diagnoses") or []
            is_hit = (idx % 5) in (0, 1) and bool(wds)
            if is_hit:
                ctx_text = f"[Mock LightRAG ctx #{idx} mentioning {wds[0]}]"
            else:
                ctx_text = f"[Mock LightRAG ctx #{idx} discussing unrelated syndrome XYZ_{idx % 17}]"
            mixed_cache[cid] = {
                "case_id": cid,
                "retrieved_context": ctx_text,
                "ir_metrics": {"recall@5": 1.0 if is_hit else 0.0},
            }

        rows, stats = build_raft_records(
            train_cases=train_cases,
            kb_records=kb_raw,
            context_cache=mixed_cache,
            bucket_ratios=(0.60, 0.25, 0.15),
            seed=42,
        )

        self.assertEqual(len(rows), 1744)
        self.assertEqual(stats["missing_from_context_cache"], 0)
        self.assertEqual(stats["bucket_b_working_diagnosis_leaks"], 0)
        self.assertAlmostEqual(stats["bucket_counts"][BUCKET_A], round(1744 * 0.60), delta=1)
        self.assertAlmostEqual(stats["bucket_counts"][BUCKET_B], round(1744 * 0.25), delta=1)
        self.assertAlmostEqual(stats["bucket_counts"][BUCKET_C], round(1744 * 0.15), delta=1)
        self.assertGreater(stats["context_source_counts"].get("real_lightrag_hit", 0), 0)
        self.assertGreater(stats["context_source_counts"].get("real_lightrag_miss", 0), 0)
        self.assertEqual(stats["context_source_counts"].get("empty_no_rag", 0), stats["bucket_counts"][BUCKET_C])
        self.assertEqual(stats["split_counts"].get("train"), 1744)

        for r in rows[:100]:
            self.assertNotIn("target_disease", r)
            self.assertNotIn("clinical_label", r)
            self.assertNotIn("[Oracle Reference Case", r["retrieved_context"])
            self.assertTrue(validate_clinical_json(r["messages"][2]["content"])["valid"])
            if r["raft_bucket"] == BUCKET_C:
                self.assertEqual(r["retrieved_context"], "")
                self.assertNotIn("[RETRIEVED_REFERENCE_CONTEXT]", r["messages"][1]["content"])
            elif r["raft_bucket"] == BUCKET_B:
                if r["working_diagnoses"]:
                    self.assertFalse(
                        context_mentions_any_diagnosis(r["retrieved_context"], r["working_diagnoses"])
                    )

        # Verify load_dataset_from_path compatibility on output rows
        with tempfile.TemporaryDirectory() as tmpdir:
            raft_path = os.path.join(tmpdir, "train_raft.jsonl")
            with open(raft_path, "w", encoding="utf-8") as f:
                for r in rows[:20]:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            ds = load_dataset_from_path(data_path=raft_path, format_type="chatml")
            self.assertEqual(len(ds), 20)
            self.assertEqual(len(ds[0]["messages"]), 3)
            self.assertNotIn("clinical_label", ds[0])

    def test_kb_oracle_graceful_fallback_and_lightrag_json_injection(self):
        """Verifies open-world KB oracle matching, graceful fallback on miss, and LightRAG-native JSON injection."""
        kb_rec = {
            "case_id": "KB_01",
            "split": "zebra_rag_only",
            "input": "A 45-year-old patient with chronic cough and cavitary apical lung lesion.",
            "output": {
                "problem_representation": "45-year-old with chronic cough and cavitary apical lesion.",
                "decision": {
                    "working_diagnoses": ["Pulmonary tuberculosis"],
                    "data_sufficiency": "sufficient",
                    "uncertainty": "moderate",
                    "rationale": "Cavitary apical lesion.",
                },
            },
        }
        kb_idx = build_kb_oracle_index([kb_rec])
        self.assertEqual(len(find_matching_kb_oracles(["Tuberculosis"], kb_idx)), 1)
        # Missing disease in KB returns empty list instead of raising ValueError
        self.assertEqual(len(find_matching_kb_oracles(["Rare Unknown Syndrome XYZ"], kb_idx)), 0)

        raw_ctx = (
            "Knowledge Graph Data (Relationship):\n"
            "```json\n"
            "{\"entity1\": \"Dengue\", \"entity2\": \"Patient\", \"description\": \"Fever\"}\n"
            "{\"entity1\": \"Malaria\", \"entity2\": \"Patient\", \"description\": \"Chills\"}\n"
            "```"
        )
        rel_re = re.compile(
            r"Knowledge Graph Data \(Relationship\):\s*```json\s*(.*?)\s*```",
            re.DOTALL,
        )
        inserted_indices = set()
        for seed in range(20):
            injected = inject_oracle_into_context(raw_ctx, kb_rec, rng=random.Random(seed), max_chars=800)
            self.assertNotIn("Oracle", injected)
            self.assertIn("Pulmonary tuberculosis", injected)
            m = rel_re.search(injected)
            self.assertIsNotNone(m)
            lines = [json.loads(ln) for ln in m.group(1).splitlines() if ln.strip()]
            for idx, obj in enumerate(lines):
                if obj.get("entity1") == "Pulmonary tuberculosis":
                    inserted_indices.add(idx)
                    self.assertEqual(obj["entity2"], "Patient")
        self.assertGreater(len(inserted_indices), 1)

    def test_build_distractor_eval_cache_open_world(self):
        """Verifies open-world disjoint distractor swapping for test evaluation cache."""
        records = [
            {
                "case_id": "C1",
                "working_diagnoses": ["Hydatid disease (Echinococcosis)"],
                "retrieved_context": "Historical case describing hepatic echinococcosis.",
            },
            {
                "case_id": "C2",
                "working_diagnoses": ["Pulmonary tuberculosis"],
                "retrieved_context": "Historical case describing cavitary pulmonary tuberculosis.",
            },
            {
                "case_id": "C3",
                "working_diagnoses": ["Dengue fever"],
                "retrieved_context": "Historical case describing acute dengue fever with thrombocytopenia.",
            },
        ]
        swapped, summary = build_distractor_eval_records(records, seed=42, test_cases=[])
        self.assertEqual(len(swapped), 3)
        self.assertEqual(summary["same_case_violations"], 0)
        self.assertEqual(summary["working_diagnosis_text_leaks"], 0)
        for rec in swapped:
            self.assertEqual(rec["ir_metrics"]["recall@5"], 0.0)
            self.assertFalse(
                context_mentions_any_diagnosis(rec["retrieved_context"], rec["working_diagnoses"])
            )

    def test_configure_pad_token_prefers_finetune_right_pad(self):
        """Verifies Llama-3.1 dedicated pad token is selected instead of eos_token."""

        class _FakeTokenizer:
            def __init__(self, vocab, eos_token="<|eot_id|>", eos_id=128009, pad_token=None):
                self._vocab = vocab
                self.eos_token = eos_token
                self.eos_token_id = eos_id
                self._pad_token = pad_token
                self.padding_side = "left"

            @property
            def pad_token(self):
                return self._pad_token

            @pad_token.setter
            def pad_token(self, value):
                self._pad_token = value

            @property
            def pad_token_id(self):
                return self._vocab.get(self._pad_token) if self._pad_token is not None else None

            def get_vocab(self):
                return dict(self._vocab)

        llama31_tok = _FakeTokenizer({"<|eot_id|>": 128009, "<|finetune_right_pad_id|>": 128004})
        configure_pad_token(llama31_tok, padding_side="right")
        self.assertEqual(llama31_tok.pad_token, "<|finetune_right_pad_id|>")
        self.assertEqual(llama31_tok.pad_token_id, 128004)
        self.assertEqual(llama31_tok.padding_side, "right")

    def test_train_raft_defaults_and_dry_run(self):
        """Verifies updated RAFT QLoRA defaults (max_seq_length=4096) and end-to-end --dry_run."""
        args = parse_train_args([])
        self.assertEqual(args.model_name_or_path, "meta-llama/Llama-3.1-8B-Instruct")
        self.assertEqual(args.max_seq_length, 4096)
        self.assertEqual(args.final_adapter_dir, "checkpoints/raft_adapter")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_raft = os.path.join(tmpdir, "train_raft.jsonl")
            out_stats = os.path.join(tmpdir, "raft_stats.json")
            res1 = subprocess.run(
                [
                    sys.executable,
                    "raft/build_raft_dataset.py",
                    "--dry_run",
                    "--contexts_path",
                    os.path.join(tmpdir, "nonexistent_contexts.jsonl"),
                    "--output_path",
                    out_raft,
                    "--stats_path",
                    out_stats,
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("[SUCCESS] Saved RAFT dataset", res1.stdout)
            self.assertTrue(os.path.isfile(out_raft))
            self.assertTrue(os.path.isfile(out_stats))

            res2 = subprocess.run(
                [
                    sys.executable,
                    "raft/train_raft_qlora.py",
                    "--dataset_path",
                    out_raft,
                    "--max_samples",
                    "50",
                    "--dry_run",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("[SUCCESS] RAFT dataset formatting and QLoRA configuration validated", res2.stdout)


if __name__ == "__main__":
    unittest.main()
