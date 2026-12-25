"""Local unit tests verifying MultiAgent_v1 blocks without requiring GPU/models."""

import os
import sys
from typing import List, Optional

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(THIS_DIR)
sys.path.insert(0, ROOT_DIR)

from config import check_prediction_correct
from controller import LoopController
from evaluator import DualStreamEvaluator
from interfaces import Generator, Retriever
from parser import ThreePartOutputParser
from pipeline import GenerationPipeline
from preprocessor import SoapPreprocessor, load_test_cases
from schemas import CaseInput, EvaluatorOutput, GeneratorOutput, RetrievedChunk


class MockRetriever(Retriever):
    def retrieve(self, query: str, top_k: int = 5) -> List[RetrievedChunk]:
        return [
            RetrievedChunk(
                chunk_id="mock_0",
                text="Patient with fever, cough, and apical cavity.",
                disease="Tuberculosis",
                clinical_label="POSITIVE",
                case_id="MOCK_CASE",
                gold_diagnosis="Confirmed pulmonary tuberculosis.",
            )
        ]


class MockGenerator(Generator):
    def __init__(self, parser: ThreePartOutputParser):
        self.parser = parser

    def generate(
        self,
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
        feedback: Optional[str] = None,
    ) -> GeneratorOutput:
        raw = (
            "Clinical Label: POSITIVE\n"
            "Target Disease: Confirmed Tuberculosis\n"
            "Assessment & Confirmation: Definitive diagnosis of pulmonary tuberculosis. "
            "Histoplasmosis and Aspergillosis were considered in the differential and ruled out. "
            "Started RIPE therapy with clinical improvement."
        )
        return self.parser.parse(raw)


def main():
    test_path = "/home/aminh/Projects/LocalAIProject/HealthCareAgent_SOAP/data/v3/test_benchmark.jsonl"
    preprocessor = SoapPreprocessor()
    cases = load_test_cases(test_path, preprocessor=preprocessor, max_cases=3)
    assert len(cases) == 3
    assert "[SUBJECTIVE]" not in cases[0].clinical_presentation
    assert "[OBJECTIVE]" not in cases[0].clinical_presentation
    print(f"[OK] Preprocessor loaded {len(cases)} clean prose cases (first: {cases[0].pair_id}).")

    parser = ThreePartOutputParser()
    pipe = GenerationPipeline(
        generator=MockGenerator(parser),
        retriever=MockRetriever(),
        top_k=1,
    )
    res = pipe.run_case(cases[0])
    out = res.generator_output
    assert out.clinical_label == "POSITIVE"
    assert out.candidate == "Tuberculosis"
    assert len(out.trace) == 3
    assert [c.claim_id for c in out.trace] == ["C1", "C2", "C3"]
    assert "Histoplasmosis" in out.differential and "Aspergillosis" in out.differential
    assert not out.parse_warnings
    assert check_prediction_correct("Confirmed Tuberculosis", "Tuberculosis") is True
    assert check_prediction_correct("Invasive Pulmonary Aspergillosis", "Aspergillosis") is True
    print("[OK] Parser extracted candidate, trace IDs, and differentials cleanly.")
    print(f"     candidate={out.candidate}, label={out.clinical_label}, claims={len(out.trace)}, diff={out.differential}")

    # Test DualStreamEvaluator (PASS + FAIL + LOW_CONFIDENCE) with mock llm_call
    import json

    def mock_pass_llm(system_prompt: str, user_prompt: str) -> str:
        if "Stream 1 (Factuality)" in system_prompt:
            return json.dumps({
                "claim_verdicts": [{"claim_id": "C1", "status": "supported", "reason": "Matches S+O."}],
                "backward_verification": {
                    "diagnosis": "Tuberculosis",
                    "expected_findings": ["fever", "cough"],
                    "present_in_case": ["fever", "cough"],
                    "missing_from_case": [],
                },
                "reasoning_output_consistent": True,
                "consistency_note": "Header matches assessment.",
                "localized_errors": [],
                "required_evidence": [],
                "confidence": 0.9,
                "has_contradiction": False,
            })
        return json.dumps({
            "inter_disease_valid": True,
            "constraint_violations": [],
            "contraindications": [],
            "safety_flag": False,
            "safety_reason": "",
            "differential_quality": "COMPLETE",
            "missing_differentials": [],
            "localized_errors": [],
            "required_evidence": [],
            "confidence": 0.85,
        })

    def mock_fail_llm(system_prompt: str, user_prompt: str) -> str:
        if "Stream 1 (Factuality)" in system_prompt:
            return json.dumps({
                "claim_verdicts": [{"claim_id": "C1", "status": "contradicted", "reason": "CrAg not in S+O."}],
                "backward_verification": {
                    "diagnosis": "Cryptococcosis",
                    "expected_findings": ["positive CrAg"],
                    "present_in_case": [],
                    "missing_from_case": ["positive CrAg"],
                },
                "reasoning_output_consistent": False,
                "consistency_note": "Header mismatches assessment.",
                "localized_errors": [
                    {
                        "claim_id": "C1",
                        "stream": "factuality",
                        "error_type": "kb_copy_hallucination",
                        "severity": "high",
                        "reason": "Copied CrAg from reference chunk.",
                    }
                ],
                "required_evidence": ["Serum CrAg"],
                "confidence": 0.3,
                "has_contradiction": True,
            })
        return json.dumps({
            "inter_disease_valid": False,
            "constraint_violations": ["Diagnosis contradicts negative fungal workup."],
            "contraindications": ["Unnecessary toxic antifungal therapy."],
            "safety_flag": True,
            "safety_reason": "Risk of missed bacterial sepsis.",
            "differential_quality": "MISSING",
            "missing_differentials": ["Bacterial sepsis"],
            "localized_errors": [
                {
                    "claim_id": "DIFFERENTIAL",
                    "stream": "clinical_logic",
                    "error_type": "missing_differential",
                    "severity": "medium",
                    "reason": "Did not rule out bacterial sepsis.",
                }
            ],
            "required_evidence": ["Blood cultures", "Serum CrAg"],
            "confidence": 0.4,
        })

    eval_pass = DualStreamEvaluator(llm_call=mock_pass_llm).evaluate_result(res)
    assert isinstance(eval_pass, EvaluatorOutput)
    assert eval_pass.verdict == "PASS"
    assert eval_pass.confidence == 0.85
    assert eval_pass.safety_flag is False
    assert eval_pass.differential_quality == "COMPLETE"
    assert eval_pass.localized_errors == []

    eval_fail = DualStreamEvaluator(llm_call=mock_fail_llm).evaluate_result(res)
    assert eval_fail.verdict == "FAIL"
    assert eval_fail.confidence == 0.3
    assert eval_fail.safety_flag is True
    assert eval_fail.differential_quality == "MISSING"
    assert len(eval_fail.localized_errors) >= 3  # C1 + HEADER auto-added + DIFFERENTIAL
    assert eval_fail.required_evidence == ["Serum CrAg", "Blood cultures"]  # deduped
    assert "claim_verdicts" in eval_fail.stream1_details
    assert "contraindications" in eval_fail.stream2_details

    print("[OK] DualStreamEvaluator (Stream 1 + Stream 2) PASSED!")

    # Test LoopController: (1) immediate PASS, (2) FAIL -> revise -> PASS, (3) no-progress fallback
    class SequencedGenerator(Generator):
        def __init__(self, responses):
            self.responses = list(responses)
            self.feedbacks = []
            self.parser = ThreePartOutputParser()

        def generate(self, case, retrieved_chunks, feedback=None):
            self.feedbacks.append(feedback)
            raw = self.responses.pop(0) if self.responses else (
                "Clinical Label: POSITIVE\nTarget Disease: Tuberculosis\n"
                "Assessment & Confirmation: Supported diagnosis."
            )
            return self.parser.parse(raw)

    class SequencedEvaluator:
        def __init__(self, evals):
            self.evals = list(evals)

        def evaluate(self, case, retrieved_chunks, generator_output):
            return self.evals.pop(0)

    # Case 1: immediate PASS
    ctrl_pass = LoopController(
        generator=SequencedGenerator([
            "Clinical Label: POSITIVE\nTarget Disease: Tuberculosis\nAssessment & Confirmation: Supported."
        ]),
        evaluator=SequencedEvaluator([eval_pass]),
        max_iterations=3,
    )
    lr_pass = ctrl_pass.run_case(cases[0], [])
    assert lr_pass.status == "PASS"
    assert lr_pass.iterations_used == 1
    assert lr_pass.needs_human_review is False

    # Case 2: FAIL -> REVISE -> PASS
    gen_rev = SequencedGenerator([
        "Clinical Label: POSITIVE\nTarget Disease: Cryptococcosis\nAssessment & Confirmation: CrAg positive.",
        "Clinical Label: NEGATIVE\nTarget Disease: Aspergillosis\nAssessment & Confirmation: No fungal evidence in S+O.",
    ])
    ctrl_rev = LoopController(
        generator=gen_rev,
        evaluator=SequencedEvaluator([eval_fail, eval_pass]),
        max_iterations=3,
    )
    lr_rev = ctrl_rev.run_case(cases[0], [])
    assert lr_rev.status == "PASS"
    assert lr_rev.iterations_used == 2
    assert lr_rev.needs_human_review is False
    assert gen_rev.feedbacks[1] is not None and "Serum CrAg" in gen_rev.feedbacks[1]

    # Case 3: FAIL -> still FAIL (no progress) -> fallback
    ctrl_fb = LoopController(
        generator=SequencedGenerator([
            "Clinical Label: POSITIVE\nTarget Disease: Cryptococcosis\nAssessment & Confirmation: CrAg positive.",
            "Clinical Label: POSITIVE\nTarget Disease: Cryptococcosis\nAssessment & Confirmation: Still CrAg.",
        ]),
        evaluator=SequencedEvaluator([eval_fail, eval_fail]),
        max_iterations=3,
    )
    lr_fb = ctrl_fb.run_case(cases[0], [])
    assert lr_fb.status == "FALLBACK_NO_PROGRESS"
    assert lr_fb.iterations_used == 2
    assert lr_fb.needs_human_review is True

    print("[OK] LoopController (PASS, REVISE->PASS, NO_PROGRESS fallback) PASSED!")
    print("[OK] End-to-end mock GenerationPipeline + SLM-E + LoopController PASSED!")


if __name__ == "__main__":
    main()
