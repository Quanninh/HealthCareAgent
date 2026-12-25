"""Single Python entrypoint for the MultiAgent_v1 clinical diagnosis pipeline.

Replaces the notebook for reproducible runs:
    Pre-processor -> Persistent ChromaRetriever -> SLM-G -> Dual-Stream SLM-E -> LoopController

Examples:
    # Fast CPU smoke test (no GPU/models required)
    python run_pipeline.py --mock --test ../HealthCareAgent_SOAP/data/v3/test_benchmark.jsonl --max-cases 5

    # Full run on GPU reusing a pre-built ChromaDB directory (no KB re-embedding)
    python run_pipeline.py --persist-dir chroma_db --max-cases 5

    # Disable RAG (No-RAG baseline through the same MultiAgent_v1 loop)
    python run_pipeline.py --no-rag --max-cases 5
"""

import argparse
from collections import Counter
import json
import os
import sys
from typing import List, Optional

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if THIS_DIR not in sys.path:
    sys.path.insert(0, THIS_DIR)

from config import PipelineConfig
from controller import LoopController, save_loop_results_json
from evaluator import DualStreamEvaluator, save_evaluator_outputs_json
from parser import ThreePartOutputParser
from pipeline import GenerationPipeline, save_results_jsonl
from preprocessor import SoapPreprocessor, load_test_cases
from schemas import CaseInput, GeneratorOutput, RetrievedChunk


def _build_mock_components():
    """Return lightweight mock retriever, generator, and evaluator for CPU smoke tests."""

    class _MockRetriever:
        kb_case_ids = {"MOCK_KB_1"}

        def retrieve(self, query: str, top_k: int = 5) -> List[RetrievedChunk]:
            return [
                RetrievedChunk(
                    chunk_id="mock_0",
                    text="Fever, night sweats, and cavitary lung lesion.",
                    disease="Tuberculosis",
                    clinical_label="POSITIVE",
                    case_id="MOCK_KB_1",
                    gold_diagnosis="Confirmed Tuberculosis",
                    distance=0.22,
                )
            ][:top_k]

    class _MockGenerator:
        def __init__(self):
            self.parser = ThreePartOutputParser()

        def generate(
            self,
            case: CaseInput,
            retrieved_chunks: List[RetrievedChunk],
            feedback: Optional[str] = None,
        ) -> GeneratorOutput:
            label = case.ground_truth_label or "POSITIVE"
            disease = case.ground_truth_disease or "Tuberculosis"
            raw = (
                f"Clinical Label: {label}\n"
                f"Target Disease: {disease}\n"
                f"Assessment & Confirmation: Mock assessment for {disease}. "
                "Differential diagnoses considered include Dengue and Malaria."
            )
            return self.parser.parse(raw)

    def _mock_eval_llm(system_prompt: str, user_prompt: str) -> str:
        if "Stream 1 (Factuality)" in system_prompt:
            return json.dumps({
                "claim_verdicts": [{"claim_id": "C1", "status": "supported", "reason": "Mock ok."}],
                "backward_verification": {
                    "diagnosis": "Mock",
                    "expected_findings": [],
                    "present_in_case": [],
                    "missing_from_case": [],
                },
                "reasoning_output_consistent": True,
                "consistency_note": "Mock consistent.",
                "localized_errors": [],
                "required_evidence": [],
                "confidence": 0.85,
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

    return _MockRetriever(), _MockGenerator(), DualStreamEvaluator(llm_call=_mock_eval_llm)


def parse_args() -> argparse.Namespace:
    cfg = PipelineConfig()
    parser = argparse.ArgumentParser(description="Run MultiAgent_v1 end-to-end pipeline.")
    parser.add_argument("--kb", default=cfg.kb_path, help="Path to rag_knowledge_base.jsonl")
    parser.add_argument("--test", default=cfg.test_path, help="Path to test_benchmark.jsonl")
    parser.add_argument("--adapter", default=cfg.adapter_path, help="Path to SLM-G LoRA adapter dir")
    parser.add_argument("--base-model", default=cfg.base_model_name, help="SLM-G base model name")
    parser.add_argument("--evaluator-model", default=cfg.evaluator_model_name, help="SLM-E model name")
    parser.add_argument(
        "--persist-dir",
        default=cfg.persist_dir,
        help="Directory holding pre-built persistent ChromaDB index",
    )
    parser.add_argument("--collection", default=cfg.collection_name, help="ChromaDB collection name")
    parser.add_argument("--embed-model", default=cfg.embed_model_name, help="Embedding model name")
    parser.add_argument("--embed-device", default=cfg.embed_device, help="cpu or cuda (default: cpu)")
    parser.add_argument("--top-k", type=int, default=cfg.top_k, help="Number of retrieved KB chunks")
    parser.add_argument("--no-rag", action="store_true", help="Disable KB retrieval (No-RAG mode)")
    parser.add_argument(
        "--force-rebuild-kb",
        action="store_true",
        help="Force re-embedding KB even if persist-dir already exists",
    )
    parser.add_argument("--only-positive", action="store_true", help="Evaluate POSITIVE cases only")
    parser.add_argument("--max-cases", type=int, default=None, help="Limit number of test cases")
    parser.add_argument("--max-iterations", type=int, default=cfg.max_iterations)
    parser.add_argument("--confidence-threshold", type=float, default=cfg.evaluator_confidence_threshold)
    parser.add_argument("--min-score-delta", type=float, default=cfg.min_score_delta)
    parser.add_argument(
        "--evaluator-4bit",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Load SLM-E in 4-bit NF4 (recommended for L4/T4). Use --no-evaluator-4bit on A100.",
    )
    parser.add_argument("--include-candidate-hint", action="store_true", default=cfg.include_candidate_hint)
    parser.add_argument("--output-dir", default="results", help="Directory to write JSON/JSONL outputs")
    parser.add_argument("--mock", action="store_true", help="Run with mock components (no GPU needed)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    os.makedirs(args.output_dir, exist_ok=True)

    preprocessor = SoapPreprocessor()
    cases = load_test_cases(
        test_path=args.test,
        preprocessor=preprocessor,
        only_positive=args.only_positive,
        max_cases=args.max_cases,
    )
    if not cases:
        raise RuntimeError(f"No cases loaded from '{args.test}'.")
    print(f"Loaded {len(cases)} test cases from '{args.test}'.")

    enable_rag = not args.no_rag
    if args.mock:
        print("Running in --mock mode (no GPU / HuggingFace models loaded).")
        mock_retriever, generator, evaluator = _build_mock_components()
        retriever = mock_retriever if enable_rag else None
    else:
        from generator import LlamaLoRAGenerator
        from retriever import ChromaRetriever

        retriever = None
        if enable_rag:
            retriever = ChromaRetriever(
                embed_model_name=args.embed_model,
                collection_name=args.collection,
                device=args.embed_device,
                persist_dir=args.persist_dir,
            )
            n_chunks = retriever.ensure_indexed(args.kb, force_rebuild=args.force_rebuild_kb)
            print(
                f"ChromaDB ready at '{args.persist_dir}' "
                f"(chunks={n_chunks}, unique_docs={len(retriever.kb_case_ids)}, "
                f"rebuilt={args.force_rebuild_kb})."
            )

        generator = LlamaLoRAGenerator(
            base_model_name=args.base_model,
            adapter_path=args.adapter,
            include_candidate_hint=args.include_candidate_hint,
        )
        evaluator = DualStreamEvaluator(
            model_name=args.evaluator_model,
            load_in_4bit=args.evaluator_4bit,
            confidence_threshold=args.confidence_threshold,
        )

    # Stage 1: Retrieval + initial SLM-G generation
    gen_pipeline = GenerationPipeline(generator=generator, retriever=retriever, top_k=args.top_k)
    results = gen_pipeline.run_batch(cases, log_every=max(1, min(10, len(cases))))
    slmg_path = os.path.join(args.output_dir, "slmg_results.jsonl")
    save_results_jsonl(results, slmg_path)

    # Stage 2: Dual-Stream SLM-E evaluation
    eval_outputs = evaluator.evaluate_batch(results, log_every=max(1, min(5, len(results))))
    slme_path = os.path.join(args.output_dir, "slme_eval_results.json")
    save_evaluator_outputs_json(results, eval_outputs, slme_path)

    # Stage 3: Bounded LoopController revision loop
    controller = LoopController(
        generator=generator,
        evaluator=evaluator,
        max_iterations=args.max_iterations,
        confidence_threshold=args.confidence_threshold,
        min_score_delta=args.min_score_delta,
    )
    loop_results = controller.run_from_results(results, eval_outputs)
    final_path = os.path.join(args.output_dir, "multiagent_v1_results.json")
    save_loop_results_json(loop_results, final_path)

    # Print concise run summary
    n = len(loop_results)
    status_counts = Counter(lr.status for lr in loop_results)
    label_acc = sum(1 for lr in loop_results if lr.is_label_correct) / n
    disease_acc = sum(1 for lr in loop_results if lr.is_disease_correct) / n
    human_review = sum(1 for lr in loop_results if lr.needs_human_review)

    print("\n" + "=" * 60)
    print(f"MultiAgent_v1 Summary (N={n}, RAG={'ON' if enable_rag else 'OFF'})")
    print(f"  Label Accuracy   : {label_acc:.1%}")
    print(f"  Disease Accuracy : {disease_acc:.1%} (label + disease)")
    print(f"  Human Review     : {human_review}/{n}")
    print(f"  Status Breakdown : {dict(status_counts)}")
    print(f"  Saved outputs    : {slmg_path}, {slme_path}, {final_path}")
    print("=" * 60)


if __name__ == "__main__":
    main()
