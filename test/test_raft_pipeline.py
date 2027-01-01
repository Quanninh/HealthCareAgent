"""Unit tests for the SFT-side RAFT pipeline (`core/prompts.py`, `raft/`)."""

import json
import os
import random
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import DEFAULT_KB_FILE, DEFAULT_TEST_FILE, DEFAULT_TRAIN_FILE
from core.dataset import load_cases_from_source, load_dataset_from_path
from core.diseases import check_disease_match, normalize_disease_name
from core.prompts import format_positive_diseases_prompt
from raft.build_distractor_eval_cache import (
    DEFAULT_INPUT_CACHE,
    build_distractor_eval_records,
)
from raft.build_raft_dataset import (
    BUCKET_A,
    BUCKET_B,
    BUCKET_C,
    build_empirical_confusion_map,
    build_raft_records,
    inject_oracle_into_context,
    pick_distractor_context,
    verify_zero_leakage,
)
from raft.train_raft_qlora import (
    configure_pad_token,
    parse_arguments as parse_train_args,
)


class TestRAFTPipeline(unittest.TestCase):

    def test_prompt_alignment_phase1(self):
        """Verifies Phase 1 prompt framing and context placement after Current Patient Clinical Presentation."""
        findings = "A 34-year-old male presented with 10 days of persistent fever and hepatosplenomegaly."
        ctx = "Historical case note discussing malaria and dengue."

        prompt_with_ctx = format_positive_diseases_prompt(
            clinical_findings=findings,
            target_disease="Leishmaniasis",
            include_candidate_hint=False,
            retrieved_context=ctx,
        )
        pres_header = "Current Patient Clinical Presentation:"
        ctx_header = "Retrieved Reference Context (Other Historical Patients — Supporting Background Only):"
        disclaimer = (
            "The excerpts below come from different historical cases and may contain unrelated diseases or distractors. "
            "Base your diagnosis strictly on the Current Patient Clinical Presentation above."
        )

        self.assertIn(pres_header, prompt_with_ctx)
        self.assertIn(ctx_header, prompt_with_ctx)
        self.assertIn(disclaimer, prompt_with_ctx)
        self.assertIn(findings, prompt_with_ctx)
        self.assertIn(ctx, prompt_with_ctx)
        self.assertLess(prompt_with_ctx.index(pres_header), prompt_with_ctx.index(ctx_header))
        self.assertLess(prompt_with_ctx.index(ctx_header), prompt_with_ctx.index("Question:"))
        self.assertNotIn("Candidate Target Disease:", prompt_with_ctx)

        prompt_no_ctx = format_positive_diseases_prompt(
            clinical_findings=findings,
            target_disease="Leishmaniasis",
            include_candidate_hint=False,
            retrieved_context="",
        )
        self.assertIn(pres_header, prompt_no_ctx)
        self.assertNotIn("Retrieved Reference Context", prompt_no_ctx)

    def test_zero_leakage_assertions(self):
        """Verifies leakage checks catch both test `case_id` and KB `document_id` overlaps."""
        train = [{"case_id": "PMC_A"}, {"case_id": "PMC_B"}]
        test_clean = [{"case_id": "PMC_C"}]
        kb_clean = [{"document_id": "PMC_D"}]

        report = verify_zero_leakage(train, test_clean, kb_clean)
        self.assertEqual(report["train_test_overlap"], 0)
        self.assertEqual(report["train_kb_overlap"], 0)

        with self.assertRaises(AssertionError):
            verify_zero_leakage(train, [{"case_id": "PMC_B"}], kb_clean)

        with self.assertRaises(AssertionError):
            verify_zero_leakage(train, test_clean, [{"document_id": "PMC_A"}])

    def test_empirical_confusion_map_from_train_data(self):
        """Verifies empirical confusion map covers all 17 diseases strictly from train data."""
        train_cases = load_cases_from_source(DEFAULT_TRAIN_FILE)
        cmap, meta = build_empirical_confusion_map(
            train_cases=train_cases,
            context_cache=None,
        )
        self.assertEqual(meta["method"], "empirical_train_only")
        self.assertFalse(meta["used_retrieval_contexts"])
        self.assertEqual(len(cmap), 17)
        self.assertEqual(meta["covered_diseases"], 17)

        for src, targets in cmap.items():
            self.assertNotIn(src, targets)
            self.assertGreater(len(targets), 0)

        self.assertEqual(next(iter(cmap["dengue"])), "malaria")
        self.assertEqual(next(iter(cmap["malaria"])), "dengue")
        self.assertEqual(next(iter(cmap["aspergillosis"])), "histoplasmosis")
        self.assertEqual(next(iter(cmap["neurocysticercosis"])), "echinococcosis")
        self.assertIn("hiv_aids", cmap["cryptococcosis"])
        self.assertIn("hiv_aids", cmap["pneumocystis"])

        # Verify retrieval miss signal increases score by rag_miss_weight (3.0)
        # using content-based matching (no target disease text in ctx) even if recall@5=1.0
        dengue_case = next(
            it for it in train_cases
            if normalize_disease_name(it["target_disease"]) == "dengue"
        )
        base_score = cmap["dengue"].get("malaria", 0.0)
        miss_cache = {
            dengue_case["pair_id"]: {
                "pair_id": dengue_case["pair_id"],
                "target_disease": dengue_case["target_disease"],
                "retrieved_context": "Historical case report describing malaria parasitemia.",
                "ir_metrics": {"recall@5": 1.0},
            }
        }
        cmap_rag, meta_rag = build_empirical_confusion_map(
            train_cases=train_cases,
            context_cache=miss_cache,
        )
        self.assertTrue(meta_rag["used_retrieval_contexts"])
        self.assertGreaterEqual(meta_rag["signals"]["rag_miss_events"], 1)
        self.assertAlmostEqual(cmap_rag["dengue"]["malaria"], base_score + 3.0, places=2)

        # Verify weighted sampling never returns target disease or text mentioning it
        ctx_by_d = {
            d: [{"retrieved_context": f"ctx for {d}"}]
            for d in cmap.keys()
        }
        rng = random.Random(42)
        for _ in range(25):
            chosen_ctx, chosen_d = pick_distractor_context("dengue", ctx_by_d, rng, confusion_map=cmap)
            self.assertNotEqual(chosen_d, "dengue")
            self.assertFalse(check_disease_match(chosen_ctx, "dengue"))
            self.assertIn(chosen_d, ctx_by_d)

    def test_build_raft_dataset_full_1756_and_buckets(self):
        """Tests end-to-end 60/25/15 RAFT construction on all 1,756 train records and loader compatibility."""
        train_cases = load_cases_from_source(DEFAULT_TRAIN_FILE)
        self.assertEqual(len(train_cases), 1756)

        with open(DEFAULT_KB_FILE, "r", encoding="utf-8") as f:
            kb_raw = [json.loads(line) for line in f if line.strip()]

        # Mixed hit/miss cache: make ~40% hits (mention target disease) and ~60% misses
        # (mention an unrelated disease) so BOTH oracle-injection and real-miss paths
        # are exercised across diseases via content-based hit/miss matching.
        all_norms = sorted({normalize_disease_name(it["target_disease"]) for it in train_cases})
        mixed_cache = {}
        for idx, item in enumerate(train_cases):
            pid = item["pair_id"]
            norm_d = normalize_disease_name(item["target_disease"])
            is_hit = (idx % 5) in (0, 1)  # 40% hits -> forces Bucket A oracle injections
            if is_hit:
                ctx_text = f"[Mock LightRAG ctx #{idx} mentioning {item['target_disease']}]"
            else:
                other_d = all_norms[(all_norms.index(norm_d) + 1) % len(all_norms)]
                ctx_text = f"[Mock LightRAG ctx #{idx} mentioning {other_d}]"
            mixed_cache[pid] = {
                "pair_id": pid,
                "case_id": item["case_id"],
                "target_disease": item["target_disease"],
                "clinical_label": item["clinical_label"],
                "retrieved_context": ctx_text,
                "ir_metrics": {"recall@5": 1.0 if is_hit else 0.0},
            }

        rows, stats = build_raft_records(
            train_cases=train_cases,
            kb_records=kb_raw,
            context_cache=mixed_cache,
            bucket_ratios=(0.60, 0.25, 0.15),
            seed=42,
            include_candidate_hint=False,
        )

        self.assertEqual(len(rows), 1756)
        self.assertEqual(stats["missing_from_context_cache"], 0)
        self.assertEqual(stats["bucket_b_target_disease_text_leaks"], 0)
        self.assertAlmostEqual(stats["bucket_counts"][BUCKET_A], round(1756 * 0.60), delta=1)
        self.assertAlmostEqual(stats["bucket_counts"][BUCKET_B], round(1756 * 0.25), delta=1)
        self.assertAlmostEqual(stats["bucket_counts"][BUCKET_C], round(1756 * 0.15), delta=1)
        self.assertGreater(stats["context_source_counts"].get("real_lightrag_hit", 0), 0)
        self.assertGreater(stats["context_source_counts"].get("oracle_plus_lightrag_miss", 0), 0)
        self.assertGreater(stats["context_source_counts"].get("real_lightrag_miss", 0), 0)
        self.assertEqual(stats["context_source_counts"].get("empty_no_rag", 0), stats["bucket_counts"][BUCKET_C])
        self.assertIn("confusion_map_diagnostics", stats)
        self.assertEqual(stats["confusion_map_diagnostics"]["covered_diseases"], 17)

        # Verify no synthetic [Oracle Reference Case tag, clean Bucket B, empty Bucket C
        oracle_rows = 0
        oracle_mentions_target = 0
        for r in rows:
            self.assertNotIn("[Oracle Reference Case", r["retrieved_context"])
            if r["raft_bucket"] == BUCKET_C:
                self.assertEqual(r["retrieved_context"], "")
                self.assertNotIn("Retrieved Reference Context", r["messages"][1]["content"])
            elif r["raft_bucket"] == BUCKET_B:
                self.assertFalse(
                    check_disease_match(
                        r["retrieved_context"],
                        normalize_disease_name(r["target_disease"]),
                    )
                )
            elif r["raft_context_source"] == "oracle_plus_lightrag_miss":
                oracle_rows += 1
                self.assertIn("[Reference Case]", r["retrieved_context"])
                self.assertIn("Current Patient Clinical Presentation:", r["messages"][1]["content"])
                self.assertIn("Retrieved Reference Context (Other Historical Patients", r["messages"][1]["content"])
                if check_disease_match(
                    r["retrieved_context"],
                    normalize_disease_name(r["target_disease"]),
                ):
                    oracle_mentions_target += 1
        self.assertGreater(oracle_rows, 0)
        # With gold_diagnosis preserved, >=95% of plain-text KB oracle bodies mention target_disease
        # (6/436 raw KB entries omit the canonical alias in body text; LightRAG JSON mode sets entity1).
        self.assertGreaterEqual(oracle_mentions_target / oracle_rows, 0.95)

        # Also exercise Bucket B wrong-disease swap path when all contexts mention target disease
        all_hit_cache = {
            pid: {
                **v,
                "retrieved_context": f"[Mock LightRAG ctx mentioning {v['target_disease']}]",
                "ir_metrics": {"recall@5": 1.0},
            }
            for pid, v in mixed_cache.items()
        }
        rows_hit, stats_hit = build_raft_records(
            train_cases=train_cases,
            kb_records=kb_raw,
            context_cache=all_hit_cache,
            bucket_ratios=(0.60, 0.25, 0.15),
            seed=42,
        )
        self.assertEqual(len(rows_hit), 1756)
        self.assertEqual(stats_hit["bucket_b_target_disease_text_leaks"], 0)
        self.assertEqual(
            stats_hit["context_source_counts"].get("swapped_confusion_distractor", 0),
            stats_hit["bucket_counts"][BUCKET_B],
        )
        for r in rows_hit:
            if r["raft_bucket"] == BUCKET_B:
                norm_t = normalize_disease_name(r["target_disease"])
                self.assertNotEqual(r["distractor_source_disease"], norm_t)
                self.assertFalse(check_disease_match(r["retrieved_context"], norm_t))

        # Verify core.dataset.load_dataset_from_path compatibility
        with tempfile.TemporaryDirectory() as tmpdir:
            raft_path = os.path.join(tmpdir, "train_raft.jsonl")
            with open(raft_path, "w", encoding="utf-8") as f:
                for r in rows[:20]:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            ds = load_dataset_from_path(data_path=raft_path, format_type="chatml")
            self.assertEqual(len(ds), 20)
            self.assertEqual(len(ds[0]["messages"]), 3)

    def test_build_distractor_eval_cache(self):
        """Verifies 315/315 wrong-disease distractor swaps on the cached LightRAG test outputs."""
        self.assertTrue(os.path.isfile(DEFAULT_INPUT_CACHE), f"Missing {DEFAULT_INPUT_CACHE}")
        with open(DEFAULT_INPUT_CACHE, "r", encoding="utf-8") as f:
            records = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(len(records), 315)

        swapped, summary = build_distractor_eval_records(records, seed=42)
        self.assertEqual(len(swapped), 315)
        self.assertEqual(summary["same_disease_violations"], 0)
        self.assertEqual(summary["target_disease_text_leaks"], 0)
        self.assertIn("confusion_map_diagnostics", summary)
        self.assertEqual(summary["confusion_map_diagnostics"]["covered_diseases"], 17)
        for rec in swapped:
            self.assertNotEqual(
                rec["distractor_source_disease"],
                rec["distractor_target_disease"],
            )
            self.assertFalse(
                check_disease_match(rec["retrieved_context"], rec["distractor_target_disease"])
            )
            self.assertEqual(rec["ir_metrics"]["recall@5"], 0.0)
            self.assertGreater(len(rec["retrieved_context"]), 0)

    def test_content_based_hit_miss_overrides_recall5(self):
        """Verifies hit/miss classification relies on actual context text, not ir_metrics['recall@5']."""
        train_cases = load_cases_from_source(DEFAULT_TRAIN_FILE)
        with open(DEFAULT_KB_FILE, "r", encoding="utf-8") as f:
            kb_raw = [json.loads(line) for line in f if line.strip()]

        # Select 4 tuberculosis cases to test false-hit and false-miss overrides
        tb_cases = [
            it for it in train_cases
            if normalize_disease_name(it["target_disease"]) == "tuberculosis"
        ][:4]
        other_cases = [
            it for it in train_cases
            if normalize_disease_name(it["target_disease"]) == "malaria"
        ][:4]
        subset = tb_cases + other_cases

        ctx_cache = {
            # False hit: recall@5=1.0, but text only mentions dengue (no tuberculosis)
            tb_cases[0]["pair_id"]: {
                "pair_id": tb_cases[0]["pair_id"],
                "target_disease": tb_cases[0]["target_disease"],
                "retrieved_context": "Historical note discussing acute dengue fever.",
                "ir_metrics": {"recall@5": 1.0},
            },
            # False miss: recall@5=0.0, but text mentions tuberculosis
            tb_cases[1]["pair_id"]: {
                "pair_id": tb_cases[1]["pair_id"],
                "target_disease": tb_cases[1]["target_disease"],
                "retrieved_context": "Historical note describing pulmonary tuberculosis.",
                "ir_metrics": {"recall@5": 0.0},
            },
            tb_cases[2]["pair_id"]: {
                "pair_id": tb_cases[2]["pair_id"],
                "target_disease": tb_cases[2]["target_disease"],
                "retrieved_context": "Historical note discussing acute dengue fever.",
                "ir_metrics": {"recall@5": 1.0},
            },
            tb_cases[3]["pair_id"]: {
                "pair_id": tb_cases[3]["pair_id"],
                "target_disease": tb_cases[3]["target_disease"],
                "retrieved_context": "Historical note describing pulmonary tuberculosis.",
                "ir_metrics": {"recall@5": 0.0},
            },
        }
        for oc in other_cases:
            ctx_cache[oc["pair_id"]] = {
                "pair_id": oc["pair_id"],
                "target_disease": oc["target_disease"],
                "retrieved_context": "Historical note discussing acute dengue fever.",
                "ir_metrics": {"recall@5": 0.0},
            }

        rows, stats = build_raft_records(
            train_cases=subset,
            kb_records=kb_raw,
            context_cache=ctx_cache,
            bucket_ratios=(0.50, 0.50, 0.0),
            seed=42,
        )
        self.assertEqual(stats["ir_recall5_false_hits"], 2)
        self.assertEqual(stats["ir_recall5_false_misses"], 2)
        self.assertEqual(stats["content_hit_count"], 2)
        self.assertEqual(stats["content_miss_count"], 6)
        self.assertEqual(stats["bucket_b_target_disease_text_leaks"], 0)
        self.assertEqual(len(rows), 8)

    def test_lightrag_native_oracle_injection_and_random_position(self):
        """Verifies LightRAG-native JSON oracle injection, no 'Oracle' tag, and randomized insertion index."""
        import re

        with open(DEFAULT_INPUT_CACHE, "r", encoding="utf-8") as f:
            sample_rec = json.loads(f.readline())
        raw_ctx = sample_rec["retrieved_context"]
        kb_rec = {
            "target_disease": "Tuberculosis",
            "retrieval_context": "Patient with chronic cough, weight loss, and cavitary apical lesion.",
            "gold_diagnosis": "Confirmed Mycobacterium tuberculosis via GeneXpert MTB/RIF.",
        }

        rel_re = re.compile(
            r"Knowledge Graph Data \(Relationship\):\s*```json\s*(.*?)\s*```",
            re.DOTALL,
        )
        # Use a context with several relationship lines to verify randomized positions
        with open(DEFAULT_INPUT_CACHE, "r", encoding="utf-8") as f:
            for line in f:
                cand = json.loads(line)
                m = rel_re.search(cand["retrieved_context"])
                if m and len([x for x in m.group(1).splitlines() if x.strip()]) >= 5:
                    raw_ctx = cand["retrieved_context"]
                    break

        inserted_indices = set()
        for seed in range(25):
            injected = inject_oracle_into_context(raw_ctx, kb_rec, rng=random.Random(seed), max_chars=800)
            self.assertNotIn("Oracle", injected)
            self.assertIn("GeneXpert MTB/RIF", injected)
            m = rel_re.search(injected)
            self.assertIsNotNone(m)
            lines = [ln for ln in m.group(1).splitlines() if ln.strip()]
            parsed_lines = [json.loads(ln) for ln in lines]
            for idx, obj in enumerate(parsed_lines):
                if "GeneXpert MTB/RIF" in str(obj.get("description", "")):
                    inserted_indices.add(idx)
                    self.assertEqual(obj["entity1"], "Tuberculosis")
                    self.assertEqual(obj["entity2"], "Patient")
        self.assertGreater(len(inserted_indices), 1, "Oracle insertion position should be randomized")

        # Verify plain-text / non-LightRAG fallback uses neutral header and random placement
        placements = set()
        for seed in range(20):
            injected_plain = inject_oracle_into_context(
                "Plain distractor note about dengue.",
                kb_rec,
                rng=random.Random(seed),
                max_chars=500,
            )
            self.assertNotIn("Oracle", injected_plain)
            self.assertIn("[Reference Case]", injected_plain)
            placements.add(injected_plain.startswith("[Reference Case]"))
        self.assertEqual(placements, {True, False})

    def test_configure_pad_token_prefers_finetune_right_pad(self):
        """Verifies Llama-3.1 dedicated pad token is selected instead of eos_token."""

        class _FakeTokenizer:
            def __init__(self, vocab, eos_token="<|eot_id|>", eos_id=128009, pad_token=None):
                self._vocab = vocab
                self.eos_token = eos_token
                self.eos_token_id = eos_id
                self._pad_token = pad_token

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

        llama31_tok = _FakeTokenizer(
            {"<|eot_id|>": 128009, "<|finetune_right_pad_id|>": 128004}
        )
        chosen = configure_pad_token(llama31_tok)
        self.assertEqual(chosen, "<|finetune_right_pad_id|>")
        self.assertEqual(llama31_tok.pad_token_id, 128004)
        self.assertNotEqual(llama31_tok.pad_token_id, llama31_tok.eos_token_id)

        # Fallback tokenizer with no dedicated pad token falls back to eos_token
        fallback_tok = _FakeTokenizer({"</s>": 2}, eos_token="</s>", eos_id=2)
        chosen_fb = configure_pad_token(fallback_tok)
        self.assertEqual(chosen_fb, "</s>")
        self.assertEqual(fallback_tok.pad_token_id, 2)

    def test_train_raft_defaults_and_dry_run(self):
        """Verifies Phase 3 QLoRA default hyperparameters and --dry_run execution."""
        args = parse_train_args([])
        self.assertEqual(args.model_name_or_path, "meta-llama/Llama-3.1-8B-Instruct")
        self.assertEqual(args.max_seq_length, 3072)
        self.assertEqual(args.batch_size, 2)
        self.assertEqual(args.gradient_accumulation_steps, 8)
        self.assertEqual(args.learning_rate, 1e-4)
        self.assertEqual(args.epochs, 2)
        self.assertEqual(args.warmup_ratio, 0.05)
        self.assertEqual(args.lr_scheduler_type, "cosine")
        self.assertEqual(args.lora_r, 16)
        self.assertEqual(args.lora_alpha, 32)
        self.assertEqual(args.lora_dropout, 0.05)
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
                    "--dry_run",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("[SUCCESS] RAFT dataset formatting and QLoRA configuration validated", res2.stdout)


if __name__ == "__main__":
    unittest.main()
