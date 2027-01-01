"""Unit tests for MedCaseReasoning-style Hybrid Reasoning Recall and post-hoc rescoring."""

import json
import os
import tempfile
import unittest
from types import SimpleNamespace

from core.evaluation.aggregator import (
    aggregate_clinical_evaluation_metrics,
    compute_model_comparison,
)
from core.evaluation.clinical_parser import parse_clinical_response
from core.evaluation.lexical import compute_rouge_scores
from core.evaluation.reasoning_recall import (
    DEFAULT_REASONING_RECALL_JUDGE_MODEL,
    ReasoningRecallScorer,
    extract_local_reasoning_steps,
    _parse_json_response,
)
from core.evaluation.reporter import (
    render_comparison_markdown,
    render_single_model_markdown,
)
from scripts.score_reasoning_recall import run_posthoc_scoring


SAMPLE_REF = (
    "Confirmed pulmonary tuberculosis based on positive sputum AFB smear and GeneXpert PCR. "
    "Bacterial pneumonia and lung malignancy were ruled out by negative blood cultures and biopsy. "
    "Patient was treated with standard RIPE therapy and discharged after clinical recovery."
)


class _MockJudgeScorer(ReasoningRecallScorer):
    """Test double that overrides `_generate_judge_text` without loading a GPU model."""

    def __init__(self, responses, cache_path=None):
        super().__init__(
            mode="judge",
            judge_model=DEFAULT_REASONING_RECALL_JUDGE_MODEL,
            cache_path=cache_path,
            allow_embeddings=False,
        )
        self._responses = list(responses)
        self.calls = 0

    def _generate_judge_text(self, messages, max_new_tokens=768):
        self.calls += 1
        return self._responses.pop(0)


class TestReasoningRecall(unittest.TestCase):
    def test_extract_local_reasoning_steps_facets(self):
        steps = extract_local_reasoning_steps(SAMPLE_REF)
        self.assertGreaterEqual(len(steps), 3)
        facets = {s["facet"] for s in steps}
        self.assertIn("evidence", facets)
        self.assertIn("differential", facets)
        self.assertIn("management", facets)

    def test_local_lexical_exact_partial_empty(self):
        scorer = ReasoningRecallScorer(mode="local", allow_embeddings=False)
        exact = scorer.score_case(SAMPLE_REF, SAMPLE_REF)
        self.assertEqual(exact["reasoning_recall"], 1.0)
        self.assertEqual(exact["strict_reasoning_recall"], 1.0)
        self.assertEqual(exact["backend"], "local_lexical_fallback")

        partial_pred = "Pulmonary tuberculosis confirmed by positive sputum AFB smear and GeneXpert PCR."
        partial = scorer.score_case(partial_pred, SAMPLE_REF)
        self.assertGreater(partial["reasoning_recall"], 0.0)
        self.assertLess(partial["reasoning_recall"], 1.0)

        empty = scorer.score_case("", SAMPLE_REF)
        self.assertEqual(empty["reasoning_recall"], 0.0)
        self.assertEqual(empty["num_missed"], empty["num_gold_steps"])

    def test_parse_json_response_fenced_and_repaired(self):
        fenced = '```json\n{"steps": [{"step": "TB confirmed", "facet": "diagnosis"}]}\n```'
        parsed = _parse_json_response(fenced)
        self.assertIsInstance(parsed, dict)
        self.assertEqual(parsed["steps"][0]["facet"], "diagnosis")

        trailing = 'Here is the JSON: {"verdicts": [{"index": 1, "status": "COVERED", "reason": "ok",}]}'
        parsed2 = _parse_json_response(trailing)
        self.assertIsInstance(parsed2, dict)
        self.assertEqual(parsed2["verdicts"][0]["status"], "COVERED")

    def test_mock_judge_scoring_and_disk_cache(self):
        decomp_json = json.dumps({
            "steps": [
                {"step": "Pulmonary tuberculosis confirmed", "facet": "diagnosis"},
                {"step": "Positive sputum AFB smear and GeneXpert PCR", "facet": "evidence"},
                {"step": "Bacterial pneumonia ruled out", "facet": "differential"},
                {"step": "Treated with RIPE therapy", "facet": "management"},
            ]
        })
        verdict_json = (
            "```json\n"
            + json.dumps({
                "verdicts": [
                    {"index": 1, "status": "COVERED", "reason": "stated"},
                    {"index": 2, "status": "PARTIAL", "reason": "only AFB mentioned"},
                    {"index": 3, "status": "MISSED", "reason": "omitted"},
                    {"index": 4, "status": "COVERED", "reason": "stated"},
                ]
            })
            + "\n```"
        )
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = os.path.join(tmp, "rr_cache.jsonl")
            scorer1 = _MockJudgeScorer([decomp_json, verdict_json], cache_path=cache_path)
            r1 = scorer1.score_case(
                "TB confirmed by AFB smear; treated with RIPE.",
                SAMPLE_REF,
                target_disease="Tuberculosis",
                clinical_label="POSITIVE",
            )
            self.assertEqual(r1["reasoning_recall"], 0.625)  # (1 + 0.5 + 0 + 1) / 4
            self.assertEqual(r1["strict_reasoning_recall"], 0.5)  # 2 / 4
            self.assertEqual(r1["num_covered"], 2)
            self.assertEqual(r1["num_partial"], 1)
            self.assertEqual(r1["num_missed"], 1)
            self.assertEqual(r1["facet_recall"]["evidence"], 0.5)
            self.assertEqual(r1["facet_recall"]["differential"], 0.0)
            self.assertEqual(scorer1.calls, 2)

            # Second scorer reads both gold steps & verdicts strictly from disk cache
            scorer2 = _MockJudgeScorer([], cache_path=cache_path)
            r2 = scorer2.score_case(
                "TB confirmed by AFB smear; treated with RIPE.",
                SAMPLE_REF,
                target_disease="Tuberculosis",
                clinical_label="POSITIVE",
            )
            self.assertEqual(r2["reasoning_recall"], 0.625)
            self.assertEqual(scorer2.calls, 0)
            self.assertEqual(scorer2.gold_cache_hits, 1)
            self.assertEqual(scorer2.verdict_cache_hits, 1)

    def test_mock_judge_graceful_fallback_on_bad_json(self):
        scorer = _MockJudgeScorer(["NOT VALID JSON AT ALL"])
        res = scorer.score_case(SAMPLE_REF, SAMPLE_REF)
        self.assertTrue(res["backend"].startswith("fallback:"))
        self.assertEqual(scorer.fallback_count, 1)
        self.assertEqual(res["reasoning_recall"], 1.0)

    def test_aggregator_and_reporter_integration(self):
        def _make_rec(pred_assess: str):
            text = (
                "Clinical Label: POSITIVE\n"
                "Target Disease: Tuberculosis\n"
                f"Assessment & Confirmation: {pred_assess}"
            )
            parsed = parse_clinical_response(
                text,
                target_disease="Tuberculosis",
                claims=[],
                clinical_label="POSITIVE",
                clinical_presentation=SAMPLE_REF,
            )
            return {
                "pair_id": "PMC1::Tuberculosis",
                "case_id": "PMC1",
                "target_disease": "Tuberculosis",
                "clinical_label": "POSITIVE",
                "generated_text": text,
                "assessment_and_confirmation": SAMPLE_REF,
                "target_output": (
                    "Clinical Label: POSITIVE\n"
                    "Target Disease: Tuberculosis\n"
                    f"Assessment & Confirmation: {SAMPLE_REF}"
                ),
                "parsed": parsed,
                "rouge": compute_rouge_scores(parsed["assessment_text"], SAMPLE_REF),
            }

        base_recs = [_make_rec("Suspected tuberculosis; monitor clinically.")]
        ft_recs = [_make_rec(SAMPLE_REF)]

        base_m = aggregate_clinical_evaluation_metrics(base_recs, allow_bertscore_download=False)
        ft_m = aggregate_clinical_evaluation_metrics(ft_recs, allow_bertscore_download=False)
        self.assertIsNotNone(ft_m["semantic_evaluation"]["reasoning_recall"])
        self.assertGreater(
            ft_m["semantic_evaluation"]["reasoning_recall"],
            base_m["semantic_evaluation"]["reasoning_recall"],
        )

        comp = compute_model_comparison(base_m, ft_m, base_recs, ft_recs)
        self.assertIn("Reasoning Recall (Clinical Steps)", comp["semantic_metrics"])
        self.assertIn("Strict Reasoning Recall", comp["semantic_metrics"])

        single_md = render_single_model_markdown(ft_m, metadata={"eval_mode": "finetuned"})
        self.assertIn("Reasoning Recall (Clinical Steps)", single_md)
        self.assertIn("Reasoning Recall by Clinical Facet", single_md)

        comp_md = render_comparison_markdown(
            {"comparison": comp, "base_metrics": base_m, "finetuned_metrics": ft_m},
            metadata={"eval_mode": "compare"},
        )
        self.assertIn("Reasoning Recall", comp_md)
        self.assertIn("Reasoning Recall by Clinical Facet", comp_md)

    def test_posthoc_script_both_schemas(self):
        with tempfile.TemporaryDirectory() as tmp:
            single_path = os.path.join(tmp, "eval_records_finetuned.jsonl")
            comp_path = os.path.join(tmp, "comparison_cases.jsonl")
            report_path = os.path.join(tmp, "rr_report.md")
            out_dir = os.path.join(tmp, "out")

            single_row = {
                "pair_id": "PMC1::Tuberculosis",
                "case_id": "PMC1",
                "target_disease": "Tuberculosis",
                "clinical_label": "POSITIVE",
                "generated_text": f"Clinical Label: POSITIVE\nTarget Disease: Tuberculosis\nAssessment & Confirmation: {SAMPLE_REF}",
                "assessment_and_confirmation": SAMPLE_REF,
                "target_output": f"Clinical Label: POSITIVE\nTarget Disease: Tuberculosis\nAssessment & Confirmation: {SAMPLE_REF}",
            }
            comp_row = {
                "pair_id": "PMC1::Tuberculosis",
                "case_id": "PMC1",
                "target_disease": "Tuberculosis",
                "clinical_label": "POSITIVE",
                "base_generated_text": "Clinical Label: POSITIVE\nTarget Disease: Tuberculosis\nAssessment & Confirmation: Possible TB.",
                "ft_generated_text": f"Clinical Label: POSITIVE\nTarget Disease: Tuberculosis\nAssessment & Confirmation: {SAMPLE_REF}",
                "target_output": f"Clinical Label: POSITIVE\nTarget Disease: Tuberculosis\nAssessment & Confirmation: {SAMPLE_REF}",
            }
            with open(single_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(single_row) + "\n")
            with open(comp_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(comp_row) + "\n")

            args = SimpleNamespace(
                inputs=[single_path, comp_path],
                auto_discover=False,
                eval_root=tmp,
                mode="local",
                judge_model=DEFAULT_REASONING_RECALL_JUDGE_MODEL,
                cache_path=os.path.join(tmp, "cache.jsonl"),
                no_4bit=True,
                no_embeddings=True,
                compare_side="both",
                max_samples=None,
                output_dir=out_dir,
                update_summaries=False,
                report_path=report_path,
                wandb_log=False,
                wandb_entity="HealthCareAgent",
                wandb_project="health_care_agent",
                wandb_run_name=None,
                wandb_tags=None,
            )
            entries = run_posthoc_scoring(args)
            self.assertEqual(len(entries), 3)  # single + comp(base) + comp(ft)
            self.assertTrue(os.path.isfile(report_path))
            with open(report_path, "r", encoding="utf-8") as f:
                md = f.read()
            self.assertIn("Reasoning Recall Comparison Report", md)
            self.assertIn("1.0000", md)


if __name__ == "__main__":
    unittest.main()
