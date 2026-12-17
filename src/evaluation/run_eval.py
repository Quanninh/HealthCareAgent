"""CLI entrypoint for Clinical GraphRAG indexing and benchmark evaluation."""

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from src.data_pipeline.dataset_loader import (
    load_rag_knowledge_base,
    load_test_benchmark,
    verify_zero_leakage,
)
from src.evaluation.clinical_metrics import (
    build_summary_dataframe,
    export_evaluation_artifacts,
    score_prediction,
)
from src.graph.kg_builder import build_knowledge_graph
from src.graph.nx_knowledge_graph import ClinicalKnowledgeGraph
from src.graphrag.graph_rag_engine import GraphRAGEngine
from src.graphrag.graph_retriever import GraphRetriever
from src.models.llama_loader import LlamaEngine


def main() -> None:
    parser = argparse.ArgumentParser(description="Clinical GraphRAG Indexing & Evaluation CLI")
    parser.add_argument("--mode", type=str, default="all", choices=["index", "evaluate", "all"])
    parser.add_argument("--kb_path", type=str, default="dataset/rag_knowledge_base.jsonl")
    parser.add_argument("--test_path", type=str, default="dataset/test_benchmark.jsonl")
    parser.add_argument("--working_dir", type=str, default="graphrag_kb_wd")
    parser.add_argument("--output_dir", type=str, default="output")
    parser.add_argument("--llm_model", type=str, default="meta-llama/Llama-3.1-8B-Instruct")
    parser.add_argument("--embedding_model", type=str, default="sentence-transformers/all-MiniLM-L6-v2")
    parser.add_argument("--num_samples", type=int, default=-1, help="Number of test samples (-1 for all)")
    parser.add_argument("--kb_limit", type=int, default=-1, help="Optional limit on KB records for quick tests")
    parser.add_argument("--top_k", type=int, default=5)
    parser.add_argument("--use_4bit", action="store_true")
    parser.add_argument("--no_llm_query_extract", action="store_true")
    parser.add_argument("--mock", action="store_true", help="Offline mock LLM + mock embeddings")
    parser.add_argument("--run_tag", type=str, default="")
    args = parser.parse_args()

    k_list = [1, 3, 5]
    kb_records = load_rag_knowledge_base(args.kb_path)
    test_records = load_test_benchmark(args.test_path)
    verify_zero_leakage(kb_records, test_records)
    print(
        f"[Dataset] Verified 0 patient leakage | KB: {len(kb_records)} records | Test: {len(test_records)} records",
        flush=True,
    )

    engine = LlamaEngine(model_id=args.llm_model, use_4bit=args.use_4bit, mock_mode=args.mock)
    engine.load_model()

    try:
        if args.mode in ("index", "all"):
            print("\n=== [Phase 1] Building Clinical Knowledge Graph ===", flush=True)
            kg = build_knowledge_graph(
                kb_path=args.kb_path,
                working_dir=args.working_dir,
                llama_engine=engine,
                embedding_model=args.embedding_model,
                limit=(args.kb_limit if args.kb_limit > 0 else None),
                mock_mode=args.mock,
            )
            if args.mode == "index":
                print("Indexing complete. Exiting as requested by --mode index.")
                return
        else:
            kg = ClinicalKnowledgeGraph.load(
                working_dir=args.working_dir,
                embedding_model_name=args.embedding_model,
                mock_embeddings=args.mock,
            )
            print(f"[ClinicalKG] Loaded existing KG from {args.working_dir}: {kg.get_stats()}", flush=True)

        print("\n=== [Phase 2] Running GraphRAG Evaluation ===", flush=True)
        eval_cases = test_records if args.num_samples <= 0 else test_records[: args.num_samples]
        retriever = GraphRetriever(
            kg=kg,
            entity_extractor=(None if args.no_llm_query_extract else engine),
        )
        rag_engine = GraphRAGEngine(
            retriever=retriever,
            model_engine=engine,
            top_k_cases=args.top_k,
            top_k_diseases=args.top_k,
        )

        scored_rows: List[Dict[str, Any]] = []
        total = len(eval_cases)
        for idx, case in enumerate(eval_cases, start=1):
            pred = rag_engine.diagnose(case)
            scored = score_prediction(pred, k_list=k_list)
            scored_rows.append(scored)
            if idx % 10 == 0 or idx == total:
                running_acc = sum(r["diag_correct"] for r in scored_rows) / len(scored_rows) * 100.0
                print(
                    f"  [Eval {idx}/{total}] Running Diag_Acc: {running_acc:.2f}% | "
                    f"Last: {scored['pair_id']} -> {scored['primary_diagnosis']}",
                    flush=True,
                )

        results_df = pd.DataFrame(scored_rows)
        summary_df = build_summary_dataframe(results_df, k_list=k_list)

        print("\n==================== GraphRAG Metric Summary ====================")
        print(summary_df.to_string(index=False))
        print("=================================================================")

        export_evaluation_artifacts(
            results_df=results_df,
            summary_df=summary_df,
            output_dir=args.output_dir,
            model_id=args.llm_model,
            embedding_model=args.embedding_model,
            working_dir=args.working_dir,
            run_tag=args.run_tag,
        )
    finally:
        engine.unload_model()


if __name__ == "__main__":
    main()
