"""Unit tests for OpenRouter LLM-as-a-Judge integration in clinical_parser, aggregator, and runner."""

import io
import json
import os
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from core.config import (
    DEFAULT_JUDGE_MAX_USD,
    DEFAULT_LLM_JUDGE_MODEL,
    OPENROUTER_BASE_URL,
    load_openrouter_api_key,
)
from core.evaluation.aggregator import aggregate_clinical_evaluation_metrics
from core.evaluation.clinical_parser import (
    FOUR_CRITERIA_KEYS,
    LLMJudgeManager,
    estimate_llm_judge_cost_usd,
    parse_clinical_response,
    score_four_clinical_criteria,
)
from core.evaluation.lexical import compute_rouge_scores
from core.evaluation.runner import build_eval_arg_parser


class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestOpenRouterLLMJudge(unittest.TestCase):
    def test_cli_defaults_and_flags(self):
        parser = build_eval_arg_parser()
        args = parser.parse_args(["--use_llm_judge"])
        self.assertTrue(args.use_llm_judge)
        self.assertEqual(args.judge_model, DEFAULT_LLM_JUDGE_MODEL)
        self.assertEqual(args.judge_model, "openai/gpt-4.1-mini")
        self.assertAlmostEqual(args.judge_max_usd, DEFAULT_JUDGE_MAX_USD)
        self.assertAlmostEqual(args.judge_max_usd, 3.0)
        self.assertIsNone(args.judge_cache_path)
        self.assertEqual(args.judge_base_url, OPENROUTER_BASE_URL)

        custom = parser.parse_args([
            "--use_llm_judge",
            "--judge_model", "openai/gpt-4.1-mini",
            "--judge_max_usd", "1.5",
            "--judge_cache_path", "/tmp/my_cache.jsonl",
        ])
        self.assertEqual(custom.judge_model, "openai/gpt-4.1-mini")
        self.assertAlmostEqual(custom.judge_max_usd, 1.5)
        self.assertEqual(custom.judge_cache_path, "/tmp/my_cache.jsonl")

    def test_load_openrouter_api_key_from_dotenv(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = os.path.join(tmpdir, ".env")
            with open(env_file, "w", encoding="utf-8") as f:
                f.write('export OPENROUTER_API_KEY="sk-or-test-key-123"\n')
            with patch.dict(os.environ, {}, clear=True):
                key = load_openrouter_api_key(env_path=env_file)
                self.assertEqual(key, "sk-or-test-key-123")
                self.assertEqual(os.environ.get("OPENROUTER_API_KEY"), "sk-or-test-key-123")

    def test_cost_estimation_reported_and_fallback(self):
        self.assertAlmostEqual(
            estimate_llm_judge_cost_usd("openai/gpt-4.1-mini", 1000, 500, reported_cost=0.00123),
            0.00123,
        )
        # openai/gpt-4.1-mini: $0.40/1M in, $1.60/1M out
        est = estimate_llm_judge_cost_usd("openai/gpt-4.1-mini", 1_000_000, 500_000)
        self.assertAlmostEqual(est, 0.40 + 0.80, places=6)
        self.assertEqual(estimate_llm_judge_cost_usd("some/model:free", 10000, 5000), 0.0)

    def test_openrouter_call_disk_cache_and_reload(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = os.path.join(tmpdir, "judge_cache.jsonl")
            captured_requests = []

            def fake_urlopen(req, timeout=30):
                captured_requests.append({
                    "url": req.full_url,
                    "auth": req.get_header("Authorization"),
                    "body": json.loads(req.data.decode("utf-8")),
                })
                return _FakeHTTPResponse({
                    "choices": [{
                        "message": {
                            "content": (
                                "```json\n"
                                '{"primary_diagnosis_or_ruleout": 0.95, '
                                '"confirmatory_evidence_alignment": 0.88, '
                                '"differential_diagnosis_accuracy": 0.80, '
                                '"management_plan_consistency": 0.92}\n'
                                "```"
                            )
                        }
                    }],
                    "usage": {
                        "prompt_tokens": 300,
                        "completion_tokens": 50,
                        "cost": 0.0002,
                    },
                })

            with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-unit-test"}, clear=True):
                with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    mgr = LLMJudgeManager(
                        judge_model="openai/gpt-4.1-mini",
                        max_usd=3.0,
                        cache_path=cache_path,
                    )
                    self.assertEqual(mgr.provider, "openrouter")

                    # First call hits OpenRouter API
                    s1 = score_four_clinical_criteria(
                        pred_assessment="Active Tuberculosis confirmed by sputum AFB smear and PCR; RIPE initiated.",
                        ref_assessment="Confirmed Mycobacterium tuberculosis via AFB culture and PCR; RIPE therapy started.",
                        target_disease="Tuberculosis",
                        clinical_label="POSITIVE",
                        label_correct=True,
                        use_llm_judge=True,
                        judge_model="openai/gpt-4.1-mini",
                        judge_manager=mgr,
                    )
                    self.assertEqual(len(captured_requests), 1)
                    self.assertEqual(captured_requests[0]["url"], f"{OPENROUTER_BASE_URL}/chat/completions")
                    self.assertEqual(captured_requests[0]["auth"], "Bearer sk-or-unit-test")
                    self.assertEqual(captured_requests[0]["body"]["model"], "openai/gpt-4.1-mini")
                    self.assertAlmostEqual(s1["primary_diagnosis_or_ruleout"], 0.95)
                    self.assertAlmostEqual(s1["overall_4criteria_score"], 0.8875)

                    # Second identical call hits in-memory cache (0 new API calls)
                    s2 = score_four_clinical_criteria(
                        pred_assessment="Active Tuberculosis confirmed by sputum AFB smear and PCR; RIPE initiated.",
                        ref_assessment="Confirmed Mycobacterium tuberculosis via AFB culture and PCR; RIPE therapy started.",
                        target_disease="Tuberculosis",
                        clinical_label="POSITIVE",
                        label_correct=True,
                        use_llm_judge=True,
                        judge_model="openai/gpt-4.1-mini",
                        judge_manager=mgr,
                    )
                    self.assertEqual(len(captured_requests), 1)
                    self.assertEqual(s1, s2)
                    summary1 = mgr.summary()
                    self.assertEqual(summary1["api_calls"], 1)
                    self.assertEqual(summary1["cache_hits"], 1)
                    self.assertAlmostEqual(summary1["spent_usd"], 0.0002, places=6)

                    # New manager instance reloads JSONL disk cache without calling API
                    mgr2 = LLMJudgeManager(
                        judge_model="openai/gpt-4.1-mini",
                        max_usd=0.0,  # even with $0 budget, disk cache hits succeed
                        cache_path=cache_path,
                    )
                    s3 = mgr2.score(
                        pred_assessment="Active Tuberculosis confirmed by sputum AFB smear and PCR; RIPE initiated.",
                        ref_assessment="Confirmed Mycobacterium tuberculosis via AFB culture and PCR; RIPE therapy started.",
                        target_disease="Tuberculosis",
                        clinical_label="POSITIVE",
                    )
                    self.assertEqual(len(captured_requests), 1)
                    self.assertEqual(s3, s1)
                    self.assertEqual(mgr2.summary()["cache_hits"], 1)

    def test_budget_limit_enforced_and_falls_back_cleanly(self):
        call_count = 0

        def fake_urlopen(req, timeout=30):
            nonlocal call_count
            call_count += 1
            return _FakeHTTPResponse({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "primary_diagnosis_or_ruleout": 0.9,
                            "confirmatory_evidence_alignment": 0.85,
                            "differential_diagnosis_accuracy": 0.8,
                            "management_plan_consistency": 0.9,
                        })
                    }
                }],
                "usage": {
                    "prompt_tokens": 500,
                    "completion_tokens": 80,
                    "cost": 0.05,
                },
            })

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-unit-test"}, clear=True):
            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                mgr = LLMJudgeManager(judge_model="openai/gpt-4.1-mini", max_usd=0.05)

                # Call 1 spends $0.05 -> hits max_usd cap
                s1 = score_four_clinical_criteria(
                    pred_assessment="Case 1 confirmed dengue via NS1 antigen.",
                    ref_assessment="Confirmed dengue fever via NS1 antigen; supportive fluids.",
                    target_disease="Dengue",
                    clinical_label="POSITIVE",
                    label_correct=True,
                    use_llm_judge=True,
                    judge_manager=mgr,
                )
                self.assertEqual(call_count, 1)
                self.assertAlmostEqual(s1["primary_diagnosis_or_ruleout"], 0.9)

                # Call 2 is different input, must be skipped due to budget and fall back offline
                s2 = score_four_clinical_criteria(
                    pred_assessment="Case 2 confirmed malaria via thick blood smear.",
                    ref_assessment="Confirmed Plasmodium falciparum malaria via smear; artesunate started.",
                    target_disease="Malaria",
                    clinical_label="POSITIVE",
                    label_correct=True,
                    use_llm_judge=True,
                    judge_manager=mgr,
                )
                self.assertEqual(call_count, 1)
                self.assertTrue(all(k in s2 for k in FOUR_CRITERIA_KEYS))
                self.assertIn("overall_4criteria_score", s2)
                summary = mgr.summary()
                self.assertTrue(summary["budget_exhausted"])
                self.assertEqual(summary["budget_skipped"], 1)
                self.assertEqual(summary["api_calls"], 1)

    def test_response_format_400_retry_without_response_format(self):
        seen_bodies = []

        def fake_urlopen(req, timeout=30):
            body = json.loads(req.data.decode("utf-8"))
            seen_bodies.append(body)
            if "response_format" in body:
                raise urllib.error.HTTPError(
                    req.full_url,
                    400,
                    "Bad Request",
                    hdrs={},
                    fp=io.BytesIO(b'{"error": "response_format is not supported by this model"}'),
                )
            return _FakeHTTPResponse({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "primary_diagnosis_or_ruleout": 1.0,
                            "confirmatory_evidence_alignment": 0.9,
                            "differential_diagnosis_accuracy": 0.8,
                            "management_plan_consistency": 0.9,
                        })
                    }
                }],
                "usage": {"prompt_tokens": 200, "completion_tokens": 40, "cost": 0.0001},
            })

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-unit-test"}, clear=True):
            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                mgr = LLMJudgeManager(judge_model="openai/gpt-4.1-mini", max_usd=1.0)
                scores = mgr.score("pred", "ref", "Malaria", "POSITIVE")
                self.assertIsNotNone(scores)
                self.assertEqual(len(seen_bodies), 2)
                self.assertIn("response_format", seen_bodies[0])
                self.assertNotIn("response_format", seen_bodies[1])

    def test_aggregator_with_use_llm_judge_and_shared_manager(self):
        def fake_urlopen(req, timeout=30):
            return _FakeHTTPResponse({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "primary_diagnosis_or_ruleout": 0.92,
                            "confirmatory_evidence_alignment": 0.88,
                            "differential_diagnosis_accuracy": 0.84,
                            "management_plan_consistency": 0.96,
                        })
                    }
                }],
                "usage": {"prompt_tokens": 250, "completion_tokens": 45, "cost": 0.00015},
            })

        gen_text = (
            "Clinical Label: POSITIVE\n"
            "Target Disease: Malaria\n"
            "Assessment & Confirmation: Active Plasmodium falciparum malaria confirmed by blood smear; IV artesunate started."
        )
        parsed = parse_clinical_response(gen_text, target_disease="Malaria", clinical_label="POSITIVE")
        rouge = compute_rouge_scores(parsed["assessment_text"], parsed["assessment_text"])
        records = [{
            "pair_id": "p1",
            "case_id": "c1",
            "target_disease": "Malaria",
            "clinical_label": "POSITIVE",
            "generated_text": gen_text,
            "assessment_and_confirmation": parsed["assessment_text"],
            "target_output": gen_text,
            "parsed": parsed,
            "rouge": rouge,
        }]

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-unit-test"}, clear=True):
            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                mgr = LLMJudgeManager(judge_model="openai/gpt-4.1-mini", max_usd=3.0)
                metrics = aggregate_clinical_evaluation_metrics(
                    records,
                    allow_bertscore_download=False,
                    use_llm_judge=True,
                    judge_model="openai/gpt-4.1-mini",
                    judge_manager=mgr,
                )
                sem = metrics["semantic_evaluation"]
                self.assertIsNotNone(sem["four_criteria_scores"])
                self.assertAlmostEqual(sem["four_criteria_scores"]["overall_4criteria_score"], 0.9)
                self.assertEqual(sem["llm_judge_stats"]["provider"], "openrouter")
                self.assertEqual(sem["llm_judge_stats"]["api_calls"], 1)
                self.assertAlmostEqual(sem["llm_judge_stats"]["spent_usd"], 0.00015, places=6)


if __name__ == "__main__":
    unittest.main()
