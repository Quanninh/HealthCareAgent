"""SOLID CLI entrypoint for NaiveRAG v3 aligned with the team's `core/evaluation` pipeline.

Produces `naive_rag_results.jsonl` (3-part clinical format) ready to be scored directly
by the team's shared `core/evaluation` suite (`evaluate_predictions.py`).

Examples:
    # Fast CPU smoke test (no GPU/models required)
    python naive_rag_v3.py --mock --test-file test_benchmark.jsonl --max-cases 5

    # Standard 8B NaiveRAG run reusing pre-computed chroma_db/ (zero KB re-embedding)
    python naive_rag_v3.py \
        --model meta-llama/Llama-3.1-8B-Instruct \
        --test-file test_benchmark.jsonl \
        --persist-dir chroma_db \
        --output-dir results_naiverag_8b
"""

import argparse
from dataclasses import asdict
import json
import os
import sys
from typing import Any, Dict, List, Optional

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if THIS_DIR not in sys.path:
    sys.path.insert(0, THIS_DIR)

from config import NaiveRAGConfig
from interfaces import Generator, RetrievedChunk, Retriever, TestCase
from preprocessor import SoapPreprocessor, load_test_cases


class NaiveRAGPipeline:
    """Orchestrates Retrieval + Generation cleanly via injected interfaces (DIP)."""

    def __init__(self, retriever: Retriever, generator: Generator, top_k: int = 5):
        self.retriever = retriever
        self.generator = generator
        self.top_k = top_k

    def run_case(self, case: TestCase) -> Dict[str, Any]:
        chunks = self.retriever.retrieve(case.clinical_presentation, top_k=self.top_k)
        prompt, generated_text = self.generator.generate(case=case, retrieved_chunks=chunks)
        return {
            "pair_id": case.pair_id,
            "case_id": case.case_id,
            "target_disease": case.target_disease,
            "clinical_label": case.clinical_label,
            "prompt": prompt,
            "generated_text": generated_text,
            "assessment_and_confirmation": case.assessment_and_confirmation,
            "target_output": case.target_output,
            "retrieved_contexts": [c.format_for_prompt(i) for i, c in enumerate(chunks, start=1)],
            "retrieved_chunks": [asdict(c) for c in chunks],
        }

    def run_batch(
        self,
        cases: List[TestCase],
        output_jsonl: str,
        log_every: int = 10,
    ) -> List[Dict[str, Any]]:
        records: List[Dict[str, Any]] = []
        total = len(cases)
        with open(output_jsonl, "w", encoding="utf-8") as f:
            for idx, case in enumerate(cases, start=1):
                if idx == 1 or idx % log_every == 0 or idx == total:
                    print(f"[{idx:03d}/{total}] NaiveRAG predicting {case.pair_id} ({case.clinical_label})...")
                rec = self.run_case(case)
                records.append(rec)
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
        return records


def _build_mock_components() -> tuple[Retriever, Generator]:
    class _MockRetriever(Retriever):
        def retrieve(self, query: str, top_k: int = 5) -> List[RetrievedChunk]:
            return [
                RetrievedChunk(
                    chunk_id="mock_0",
                    text="Fever, cough, and apical cavitary lesion.",
                    disease="Tuberculosis",
                    clinical_label="POSITIVE",
                    case_id="MOCK_KB_1",
                    gold_diagnosis="Confirmed Tuberculosis",
                    distance=0.21,
                )
            ][:top_k]

    class _MockGenerator(Generator):
        def generate(self, case: TestCase, retrieved_chunks: List[RetrievedChunk]) -> tuple[str, str]:
            gen_text = (
                f"Clinical Label: {case.clinical_label or 'POSITIVE'}\n"
                f"Target Disease: {case.target_disease or 'Tuberculosis'}\n"
                f"Assessment & Confirmation: Mock 3-part assessment for {case.target_disease}."
            )
            return "MOCK_PROMPT", gen_text

    return _MockRetriever(), _MockGenerator()


def parse_args() -> argparse.Namespace:
    cfg = NaiveRAGConfig()
    parser = argparse.ArgumentParser(description="NaiveRAG v3 (SOLID, HF + persistent ChromaDB)")
    parser.add_argument("--model", default=cfg.model_name, help="HuggingFace model ID (default: meta-llama/Llama-3.1-8B-Instruct)")
    parser.add_argument("--adapter", default=cfg.adapter_path, help="Optional LoRA adapter path (default: None for base model)")
    parser.add_argument("--kb-file", default=cfg.kb_path, help="Path to rag_knowledge_base.jsonl (only needed if chroma_db is not built)")
    parser.add_argument("--test-file", default=cfg.test_path, help="Path to test_benchmark.jsonl")
    parser.add_argument("--persist-dir", default=cfg.persist_dir, help="Directory holding pre-computed ChromaDB index")
    parser.add_argument("--collection", default=cfg.collection_name, help="ChromaDB collection name")
    parser.add_argument("--embed-model", default=cfg.embed_model_name, help="Embedding model name (default: BAAI/bge-m3)")
    parser.add_argument("--embed-device", default=cfg.embed_device, help="Embedding device: cpu or cuda (default: cpu)")
    parser.add_argument("--top-k", type=int, default=cfg.top_k, help="Number of chunks to retrieve (default: 5)")
    parser.add_argument("--force-rebuild-kb", action="store_true", help="Force re-embedding KB even if persist-dir exists")
    parser.add_argument("--include-candidate-hint", action="store_true", default=cfg.include_candidate_hint)
    parser.add_argument(
        "--4bit",
        dest="load_in_4bit",
        action=argparse.BooleanOptionalAction,
        default=cfg.load_in_4bit,
        help="Load generator in 4-bit NF4 (default: True; pass --no-4bit for bf16 on A100)",
    )
    parser.add_argument("--max-new-tokens", type=int, default=cfg.max_new_tokens)
    parser.add_argument("--temperature", type=float, default=cfg.temperature)
    parser.add_argument("--only-positive", action="store_true", help="Filter clinical_label == POSITIVE only")
    parser.add_argument("--start-case", type=int, default=1, help="1-indexed start case (inclusive)")
    parser.add_argument("--end-case", type=int, default=None, help="1-indexed end case (inclusive)")
    parser.add_argument("--max-cases", type=int, default=None, help="Optional limit on number of cases")
    parser.add_argument("--skip-ir-metrics", action="store_true", help="Skip separate IR Recall@k / MRR@k pass")
    parser.add_argument("--output-dir", default="results_naiverag", help="Output directory for JSONL & metadata")
    parser.add_argument("--mock", action="store_true", help="Run fast CPU mock test without loading GPU models")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    os.makedirs(args.output_dir, exist_ok=True)

    preprocessor = SoapPreprocessor()
    all_cases = load_test_cases(
        test_path=args.test_file,
        preprocessor=preprocessor,
        only_positive=args.only_positive,
    )
    start_idx = max(0, args.start_case - 1)
    end_idx = args.end_case if args.end_case is not None else len(all_cases)
    cases = all_cases[start_idx:end_idx]
    if args.max_cases is not None:
        cases = cases[:args.max_cases]
    if not cases:
        raise RuntimeError(f"No valid test cases found in '{args.test_file}'.")

    print(
        f"[OK] Loaded {len(cases)} test cases from '{args.test_file}' "
        f"(cases {start_idx + 1}..{start_idx + len(cases)} of {len(all_cases)})."
    )

    ir_metrics: Optional[Dict[str, float]] = None
    if args.mock:
        print("[MOCK] Running without GPU/models.")
        retriever, generator = _build_mock_components()
    else:
        from generator import HuggingFaceGenerator
        from retriever import ChromaNaiveRetriever

        retriever = ChromaNaiveRetriever(
            embed_model_name=args.embed_model,
            collection_name=args.collection,
            device=args.embed_device,
            persist_dir=args.persist_dir,
        )
        n_chunks = retriever.ensure_indexed(args.kb_file, force_rebuild=args.force_rebuild_kb)
        print(
            f"[OK] ChromaDB ready at '{args.persist_dir}' "
            f"(chunks={n_chunks}, unique_docs={len(retriever.kb_case_ids)}, rebuilt={args.force_rebuild_kb})."
        )

        if not args.skip_ir_metrics:
            ir_metrics = retriever.evaluate_ir(cases, top_k=args.top_k)
            print("[IR METRICS]", ir_metrics)

        generator = HuggingFaceGenerator(
            model_name=args.model,
            adapter_path=args.adapter,
            include_candidate_hint=args.include_candidate_hint,
            max_new_tokens=args.max_new_tokens,
            temperature=args.temperature,
            load_in_4bit=args.load_in_4bit,
        )

    pipeline = NaiveRAGPipeline(retriever=retriever, generator=generator, top_k=args.top_k)
    out_jsonl = os.path.join(args.output_dir, "naive_rag_results.jsonl")
    records = pipeline.run_batch(cases, output_jsonl=out_jsonl, log_every=max(1, min(10, len(cases))))

    meta_path = os.path.join(args.output_dir, "run_metadata.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "model": args.model,
                "adapter": args.adapter,
                "load_in_4bit": args.load_in_4bit,
                "embed_model": args.embed_model,
                "persist_dir": args.persist_dir,
                "top_k": args.top_k,
                "test_file": args.test_file,
                "total_cases": len(records),
                "ir_metrics": ir_metrics,
            },
            f,
            indent=2,
            ensure_ascii=False,
        )

    print(f"[DONE] Saved {len(records)} predictions -> {out_jsonl}")
    print(f"[DONE] Saved run metadata -> {meta_path}")


if __name__ == "__main__":
    main()
