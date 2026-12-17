"""Autonomous clinical evaluation metrics for GraphRAG (Diag_Acc, Recall@k, MRR@k)."""

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from src.data_pipeline.dataset_loader import disease_matches, disease_search_terms


def compute_retrieval_ir_metrics(
    retrieved_cases: List[Dict[str, Any]],
    target_disease: str,
    case_id: str = "",
    k_list: List[int] = [1, 3, 5],
) -> Dict[str, float]:
    """Calculates Recall@k and MRR@k over top-k retrieved KB cases."""
    hits: List[bool] = []
    sub_terms, regex_terms = disease_search_terms(target_disease)
    case_id_low = (case_id or "").lower().strip()

    for rec in retrieved_cases:
        rec_dis = rec.get("target_disease", "")
        content = rec.get("content", "").lower()
        doc_id = str(rec.get("document_id", "")).lower()

        disease_hit = (
            disease_matches(rec_dis, target_disease)
            or any(t in content for t in sub_terms)
            or any(re.search(rx, content) for rx in regex_terms)
        )
        case_hit = bool(case_id_low) and ((case_id_low in content) or (case_id_low in doc_id))
        hits.append(bool(disease_hit or case_hit))

    metrics: Dict[str, float] = {}
    for k in k_list:
        sub_hits = hits[:k]
        metrics[f"recall@{k}"] = 1.0 if any(sub_hits) else 0.0
        mrr = 0.0
        for rank, hit in enumerate(sub_hits, start=1):
            if hit:
                mrr = 1.0 / rank
                break
        metrics[f"mrr@{k}"] = mrr
    return metrics


def compute_differential_ir_metrics(
    primary_diagnosis: str,
    differential_diagnoses: List[str],
    is_out_of_scope: bool,
    target_disease: str,
    k_list: List[int] = [1, 3, 5],
) -> Dict[str, float]:
    """Calculates Diff_Recall@k and Diff_MRR@k over the LLM's ranked differential candidates."""
    ranked: List[str] = []
    if not is_out_of_scope and primary_diagnosis and primary_diagnosis != "OUT_OF_SCOPE":
        ranked.append(primary_diagnosis)
    for d in differential_diagnoses or []:
        if d and not any(disease_matches(d, existing) for existing in ranked):
            ranked.append(d)

    hits = [disease_matches(cand, target_disease) for cand in ranked]
    metrics: Dict[str, float] = {}
    for k in k_list:
        sub_hits = hits[:k]
        metrics[f"diff_recall@{k}"] = 1.0 if any(sub_hits) else 0.0
        mrr = 0.0
        for rank, hit in enumerate(sub_hits, start=1):
            if hit:
                mrr = 1.0 / rank
                break
        metrics[f"diff_mrr@{k}"] = mrr
    return metrics


def evaluate_diag_accuracy(
    primary_diagnosis: str,
    is_out_of_scope: bool,
    target_disease: str,
    clinical_label: str,
) -> float:
    """Computes binary diagnostic accuracy handling both POSITIVE and NEGATIVE cases."""
    label = (clinical_label or "POSITIVE").upper().strip()
    if label == "NEGATIVE":
        return 1.0 if is_out_of_scope else 0.0
    return 1.0 if (not is_out_of_scope and disease_matches(primary_diagnosis, target_disease)) else 0.0


def score_prediction(pred: Dict[str, Any], k_list: List[int] = [1, 3, 5]) -> Dict[str, Any]:
    """Computes Diag_Acc, Retrieval Recall@k/MRR@k, and Differential Recall@k/MRR@k for one case."""
    target_disease = pred.get("canonical_disease") or pred.get("target_disease", "")
    clinical_label = pred.get("clinical_label", "POSITIVE")
    diag_correct = evaluate_diag_accuracy(
        primary_diagnosis=pred.get("primary_diagnosis", ""),
        is_out_of_scope=bool(pred.get("is_out_of_scope", False)),
        target_disease=target_disease,
        clinical_label=clinical_label,
    )
    ret_ir = compute_retrieval_ir_metrics(
        retrieved_cases=pred.get("retrieved_cases", []),
        target_disease=target_disease,
        case_id=pred.get("case_id", ""),
        k_list=k_list,
    )
    diff_ir = compute_differential_ir_metrics(
        primary_diagnosis=pred.get("primary_diagnosis", ""),
        differential_diagnoses=pred.get("differential_diagnoses", []),
        is_out_of_scope=bool(pred.get("is_out_of_scope", False)),
        target_disease=target_disease,
        k_list=k_list,
    )
    return {
        "case_id": pred.get("case_id", ""),
        "pair_id": pred.get("pair_id", ""),
        "target_disease": target_disease,
        "clinical_label": clinical_label,
        "split": pred.get("split", clinical_label.lower()),
        "primary_diagnosis": pred.get("primary_diagnosis", ""),
        "is_out_of_scope": bool(pred.get("is_out_of_scope", False)),
        "differential_diagnoses": "; ".join(pred.get("differential_diagnoses", [])),
        "reasoning": pred.get("reasoning", ""),
        "matched_query_entities": "; ".join(pred.get("matched_query_entities", [])),
        "retrieved_case_ids": "; ".join(c.get("pair_id", "") for c in pred.get("retrieved_cases", [])),
        "retrieved_disease_subgraph": "; ".join(d.get("disease", "") for d in pred.get("retrieved_diseases", [])),
        "diag_correct": diag_correct,
        **ret_ir,
        **diff_ir,
    }


def _summarize_subset(df: pd.DataFrame, stage_name: str, k_list: List[int]) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "Stage": stage_name,
        "Samples": int(len(df)),
        "Diag_Acc(%)": round(float(df["diag_correct"].mean()) * 100.0, 2) if len(df) else 0.0,
    }
    for k in k_list:
        row[f"Recall@{k}"] = round(float(df[f"recall@{k}"].mean()), 4) if len(df) else 0.0
    for k in k_list:
        row[f"MRR@{k}"] = round(float(df[f"mrr@{k}"].mean()), 4) if len(df) else 0.0
    for k in k_list:
        row[f"Diff_Recall@{k}"] = round(float(df[f"diff_recall@{k}"].mean()), 4) if len(df) else 0.0
    for k in k_list:
        row[f"Diff_MRR@{k}"] = round(float(df[f"diff_mrr@{k}"].mean()), 4) if len(df) else 0.0
    return row


def build_summary_dataframe(results_df: pd.DataFrame, k_list: List[int] = [1, 3, 5]) -> pd.DataFrame:
    """Builds stratified summary DataFrame (Positive, Negative, Overall)."""
    rows: List[Dict[str, Any]] = []
    pos_df = results_df[results_df["split"] == "positive"]
    neg_df = results_df[results_df["split"] == "negative"]

    if len(pos_df) > 0:
        rows.append(_summarize_subset(pos_df, "GraphRAG_Positive", k_list))
    if len(neg_df) > 0:
        rows.append(_summarize_subset(neg_df, "GraphRAG_Negative", k_list))
    rows.append(_summarize_subset(results_df, "GraphRAG_Overall", k_list))
    return pd.DataFrame(rows)


def _sanitize_run_tag(run_tag: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", run_tag.strip()).strip("_") if run_tag else ""


def export_evaluation_artifacts(
    results_df: pd.DataFrame,
    summary_df: pd.DataFrame,
    output_dir: str | Path = "output",
    model_id: str = "meta-llama/Llama-3.1-8B-Instruct",
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2",
    working_dir: str | Path = "graphrag_kb_wd",
    run_tag: str = "",
) -> Dict[str, Path]:
    """Exports detailed CSV and Markdown evaluation reports."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    ts = now.strftime("%Y%m%d_%H%M%S")
    safe_tag = _sanitize_run_tag(run_tag)
    suffix = f"_{safe_tag}" if safe_tag else ""

    csv_path = out_path / f"graphrag_benchmark{suffix}_detailed.csv"
    results_df.to_csv(csv_path, index=False)

    latest_md = out_path / f"graphrag_evaluation_report{suffix}.md"
    ts_md = out_path / f"graphrag_evaluation_report{suffix}_{ts}.md"

    lines: List[str] = [
        "# Clinical GraphRAG Evaluation Report",
        "",
        f"- **Generated At:** {now.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **Generator & Extractor Model:** `{model_id}`",
        f"- **Embedding Model:** `{embedding_model}`",
        f"- **Knowledge Graph Directory:** `{working_dir}`",
        "- **Setup:** Zero-Leakage KB (`dataset/rag_knowledge_base.jsonl`, 436 records) -> Held-out Eval (`dataset/test_benchmark.jsonl`, SOAP Subjective + Objective only)",
        "",
        "## 1. Executive Summary (`Diag_Acc(%)`, `Recall@1,3,5`, `MRR@1,3,5`)",
        "",
        summary_df.to_markdown(index=False),
        "",
        "## 2. Per-Disease Breakdown (Positive Test Cases)",
        "",
    ]

    pos_df = results_df[results_df["split"] == "positive"]
    if len(pos_df) > 0:
        lines.append("| Target Disease | N | Diag_Acc(%) | Recall@1 | Recall@3 | Recall@5 | MRR@5 | Diff_Recall@5 | Diff_MRR@5 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for dis, grp in pos_df.groupby("target_disease"):
            acc = grp["diag_correct"].mean() * 100.0
            r1 = grp["recall@1"].mean()
            r3 = grp["recall@3"].mean()
            r5 = grp["recall@5"].mean()
            m5 = grp["mrr@5"].mean()
            dr5 = grp["diff_recall@5"].mean()
            dm5 = grp["diff_mrr@5"].mean()
            lines.append(f"| **{dis}** | {len(grp)} | {acc:.2f} | {r1:.4f} | {r3:.4f} | {r5:.4f} | {m5:.4f} | {dr5:.4f} | {dm5:.4f} |")
    else:
        lines.append("No positive test cases evaluated.")

    lines.extend(["", "## 3. Qualitative Audit Samples (First 5 Cases)", ""])
    for idx, row in results_df.head(5).iterrows():
        status = "CORRECT" if row["diag_correct"] == 1.0 else "INCORRECT"
        lines.extend([
            f"### Sample {idx + 1}: `{row['pair_id']}` ({row['clinical_label']})",
            f"- **Target Disease:** `{row['target_disease']}` | **Predicted:** `{row['primary_diagnosis']}` | **Status:** `{status}`",
            f"- **Ranked Differentials:** `{row['differential_diagnoses']}`",
            f"- **Retrieval IR:** R@1=`{row['recall@1']}`, R@3=`{row['recall@3']}`, R@5=`{row['recall@5']}`, MRR@5=`{row['mrr@5']}`",
            f"- **Differential IR:** Diff_R@1=`{row['diff_recall@1']}`, Diff_R@3=`{row['diff_recall@3']}`, Diff_R@5=`{row['diff_recall@5']}`, Diff_MRR@5=`{row['diff_mrr@5']}`",
            f"- **Reasoning:** {row['reasoning']}",
            "",
        ])

    report_text = "\n".join(lines)
    latest_md.write_text(report_text, encoding="utf-8")
    ts_md.write_text(report_text, encoding="utf-8")

    print(f"[Evaluation] Saved CSV to: {csv_path}", flush=True)
    print(f"[Evaluation] Saved Markdown report to: {latest_md}", flush=True)
    return {"csv": csv_path, "report_latest": latest_md, "report_timestamped": ts_md}
