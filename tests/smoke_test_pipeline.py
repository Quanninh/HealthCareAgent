"""Offline end-to-end smoke test for the rebuilt NetworkX + Embedding Clinical GraphRAG pipeline."""

import os
import sys
import tempfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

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


def run_smoke_test() -> None:
    print("=" * 65)
    print("CLINICAL GRAPHRAG OFFLINE SMOKE TEST")
    print("=" * 65)

    # 1. Dataset loading & zero-leakage check
    kb_records = load_rag_knowledge_base("dataset/rag_knowledge_base.jsonl")
    test_records = load_test_benchmark("dataset/test_benchmark.jsonl")
    verify_zero_leakage(kb_records, test_records)
    assert len(kb_records) == 436, f"Expected 436 KB records, got {len(kb_records)}"
    assert len(test_records) == 315, f"Expected 315 test records, got {len(test_records)}"
    for rec in test_records:
        assert "assessment_and_confirmation" not in rec["benchmark_prompt"].lower()
        if rec["gold_reasoning"]:
            assert rec["gold_reasoning"] not in rec["benchmark_prompt"]
    print(f"[1/4] Dataset OK: {len(kb_records)} KB, {len(test_records)} Test, 0 patient leakage.")

    # Select balanced 30 KB subset (positive + negative) and 10 test subset (positive + negative)
    kb_pos = [r for r in kb_records if r["clinical_label"] == "POSITIVE"][:20]
    kb_neg = [r for r in kb_records if r["clinical_label"] == "NEGATIVE"][:10]
    kb_subset = kb_pos + kb_neg

    test_pos = [r for r in test_records if r["clinical_label"] == "POSITIVE"][:6]
    test_neg = [r for r in test_records if r["clinical_label"] == "NEGATIVE"][:4]
    test_subset = test_pos + test_neg

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        kb_tmp = tmp_path / "kb_subset.jsonl"
        with kb_tmp.open("w", encoding="utf-8") as f:
            import json
            for r in kb_subset:
                f.write(json.dumps({
                    "document_id": r["document_id"],
                    "pair_id": r["pair_id"],
                    "target_disease": r["target_disease"],
                    "clinical_label": r["clinical_label"],
                    "quality_ranking_score": r["quality_ranking_score"],
                    "retrieval_context": r["retrieval_context"],
                    "gold_diagnosis": r["gold_diagnosis"],
                }) + "\n")

        kg_dir = tmp_path / "kg_wd"
        out_dir = tmp_path / "output"

        # 2. Build & persist KG in mock mode, then reload from disk
        engine = LlamaEngine(mock_mode=True)
        engine.load_model()
        kg = build_knowledge_graph(
            kb_path=kb_tmp,
            working_dir=kg_dir,
            llama_engine=engine,
            mock_mode=True,
        )
        orig_stats = kg.get_stats()
        assert orig_stats["cases"] == 30
        assert orig_stats["confirms_edges"] == 20
        assert orig_stats["rules_out_edges"] == 10
        assert orig_stats["entities"] > 0

        loaded_kg = ClinicalKnowledgeGraph.load(kg_dir, mock_embeddings=True)
        assert loaded_kg.get_stats() == orig_stats
        assert loaded_kg.case_embeddings.shape == kg.case_embeddings.shape
        assert loaded_kg.entity_embeddings.shape == kg.entity_embeddings.shape
        print(f"[2/4] NetworkX + Embedding KG build/save/load OK: {orig_stats}")

        # 3. Run GraphRAGEngine on 10 real test cases (6 positive, 4 negative)
        retriever = GraphRetriever(kg=loaded_kg, entity_extractor=engine)
        rag = GraphRAGEngine(retriever=retriever, model_engine=engine, top_k_cases=5, top_k_diseases=5)

        k_list = [1, 3, 5]
        scored_rows = []
        for case in test_subset:
            pred = rag.diagnose(case)
            assert pred["primary_diagnosis"]
            assert isinstance(pred["differential_diagnoses"], list)
            scored_rows.append(score_prediction(pred, k_list=k_list))

        results_df = pd.DataFrame(scored_rows)
        summary_df = build_summary_dataframe(results_df, k_list=k_list)
        assert len(summary_df) == 3  # Positive, Negative, Overall
        for col in [
            "Stage", "Samples", "Diag_Acc(%)",
            "Recall@1", "Recall@3", "Recall@5",
            "MRR@1", "MRR@3", "MRR@5",
            "Diff_Recall@1", "Diff_Recall@3", "Diff_Recall@5",
            "Diff_MRR@1", "Diff_MRR@3", "Diff_MRR@5",
        ]:
            assert col in summary_df.columns, f"Missing summary column: {col}"

        artifacts = export_evaluation_artifacts(
            results_df=results_df,
            summary_df=summary_df,
            output_dir=out_dir,
            working_dir=kg_dir,
            run_tag="smoke",
        )
        assert artifacts["csv"].exists()
        assert artifacts["report_latest"].exists()
        assert artifacts["report_timestamped"].exists()
        print("[3/4] GraphRAG Inference + Metrics + Report Export OK.")
        print("\n--- Smoke Summary Table ---")
        print(summary_df.to_string(index=False))

    print("\n[4/4] ALL OFFLINE SMOKE CHECKS PASSED!")
    print("=" * 65)


if __name__ == "__main__":
    run_smoke_test()
