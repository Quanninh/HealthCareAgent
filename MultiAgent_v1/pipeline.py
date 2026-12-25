"""Orchestrator connecting Pre-processor -> KB Retriever -> SLM-G.

SLM-E (dual-stream Evaluator) and LoopController will plug into this module
next without changing Pre-processor, Retriever, or Generator code.
"""

from dataclasses import asdict
import json
from typing import List, Optional

from config import check_prediction_correct
from interfaces import Generator, Retriever
from schemas import CaseInput, GenerationResult, RetrievedChunk


class GenerationPipeline:
    """Runs retrieval (optional) and SLM-G generation on pre-processed CaseInputs."""

    def __init__(
        self,
        generator: Generator,
        retriever: Optional[Retriever] = None,
        top_k: int = 5,
    ):
        self.generator = generator
        self.retriever = retriever
        self.top_k = top_k

    def run_case(self, case: CaseInput) -> GenerationResult:
        chunks: List[RetrievedChunk] = []
        if self.retriever is not None:
            chunks = self.retriever.retrieve(case.clinical_presentation, top_k=self.top_k)

        gen_output = self.generator.generate(case=case, retrieved_chunks=chunks)

        is_label_ok = None
        if case.ground_truth_label:
            is_label_ok = gen_output.clinical_label == case.ground_truth_label

        is_disease_ok = None
        if case.ground_truth_disease:
            disease_matched = check_prediction_correct(
                gen_output.candidate, case.ground_truth_disease
            )
            is_disease_ok = (
                disease_matched if is_label_ok is None else (is_label_ok and disease_matched)
            )

        return GenerationResult(
            case=case,
            retrieved_chunks=chunks,
            generator_output=gen_output,
            is_label_correct=is_label_ok,
            is_disease_correct=is_disease_ok,
        )

    def run_batch(self, cases: List[CaseInput], log_every: int = 25) -> List[GenerationResult]:
        results: List[GenerationResult] = []
        total = len(cases)
        for idx, case in enumerate(cases, start=1):
            if idx == 1 or idx % log_every == 0 or idx == total:
                print(f"[{idx:03d}/{total}] Running SLM-G on {case.pair_id}...")
            results.append(self.run_case(case))
        return results


def save_results_jsonl(results: List[GenerationResult], output_path: str) -> None:
    """Persist GenerationResult list as JSONL for downstream SLM-E evaluation."""
    with open(output_path, "w", encoding="utf-8") as f:
        for res in results:
            f.write(json.dumps(asdict(res), ensure_ascii=False) + "\n")
