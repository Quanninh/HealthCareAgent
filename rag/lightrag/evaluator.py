"""LightRAG standalone benchmark evaluation (IR metrics, Ragas judge, Markdown reports)."""

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from core.diseases import check_disease_match
from rag.lightrag.indexer import (
    CLINICAL_SYSTEM_PROMPT,
    CLINICAL_USER_QUERY_TEMPLATE,
    DEFAULT_LIGHTRAG_WORKING_DIR,
)
from rag.lightrag.model_manager import SequentialModelManager, build_ragas_judge_chat
from hybrid_eval.lightrag_retriever import compute_retrieval_ir_metrics


def extract_diagnosis_text(response_text: str) -> str:
    """Extracts the primary diagnosis line from a structured DIAGNOSIS:/REASONING: response."""
    if not response_text:
        return ""
    m = re.search(r"^\s*\*{0,2}\s*DIAGNOSIS\s*\*{0,2}\s*:\s*(.+)$", response_text, flags=re.IGNORECASE | re.MULTILINE)
    if m:
        return m.group(1).strip()
    return response_text.strip()


def is_out_of_scope_diagnosis(response_text: str) -> bool:
    diag_text = extract_diagnosis_text(response_text)
    return bool(re.search(r"\b(?:out[\s_-]*of[\s_-]*scope|oos)\b", diag_text, flags=re.IGNORECASE))


def _sanitize_run_tag(run_tag: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", run_tag.strip()).strip("_") if run_tag else ""


def generate_markdown_report(
    summary_df: pd.DataFrame,
    detailed_dfs: Dict[str, pd.DataFrame],
    output_dir: Path,
    model_manager: SequentialModelManager,
    working_dir: Optional[Path] = None,
    query_mode: str = "mix",
    run_tag: str = "",
) -> Path:
    """Generates timestamped and latest Markdown evaluation reports in `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    safe_tag = _sanitize_run_tag(run_tag)
    tag_prefix = f"_{safe_tag}" if safe_tag else ""
    report_filename = output_dir / f"evaluation_report{tag_prefix}_{now.strftime('%Y%m%d_%H%M%S')}.md"
    latest_filename = output_dir / f"evaluation_report{tag_prefix}.md"

    effective_kb = working_dir or DEFAULT_LIGHTRAG_WORKING_DIR
    lines = [
        "# LightRAG Clinical Evaluation Report\n",
        f"- **Generated At**: {now.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **Generator Model**: `{model_manager.llm_model}`",
        f"- **Judge Model**: `{model_manager.judge_model}`",
        f"- **Embedding Model**: `{model_manager.embedding_model_name}`",
        f"- **Knowledge Base**: `{effective_kb}`",
        f"- **Query Mode**: `{query_mode}`\n",
        "## 1. Executive Summary Table\n",
        summary_df.to_markdown(index=False),
        "\n\n## 2. Detailed Breakdown\n",
    ]

    def _quote(text: Any) -> str:
        raw_lines = str(text).strip().splitlines()
        return "\n".join(f"> {l}" for l in raw_lines) if raw_lines else "> N/A"

    for stage, df in detailed_dfs.items():
        lines.append(f"### Stage: `{stage}`\n")
        lines.append(f"- **Samples Evaluated**: {len(df)}")
        for col in ("recall@1", "recall@3", "recall@5", "mrr@1", "mrr@3", "mrr@5", "context_recall", "faithfulness", "answer_relevancy", "answer_correctness"):
            if col in df.columns:
                lines.append(f"- **Mean {col}**: `{df[col].mean():.4f}`")
        lines.append("")

        for idx, row in df.iterrows():
            lines.append(f"#### Sample {idx + 1}\n")
            lines.append(f"**Question Asked:**\n{_quote(row.get('user_input', row.get('question', 'N/A')))}\n")
            lines.append(f"**Ground Truth Target:**\n{_quote(row.get('reference', row.get('ground_truth', 'N/A')))}\n")
            ans_text = row.get("response", row.get("answer", "N/A"))
            lines.append(f"**LightRAG Response:**\n```text\n{ans_text}\n```\n")
            diag_label = "CORRECT" if row.get("diag_correct", 0) == 1 else "INCORRECT"
            lines.append(
                f"- **Diag Match**: `{diag_label}` | **R@1**: `{row.get('recall@1', 'N/A')}` | "
                f"**R@5**: `{row.get('recall@5', 'N/A')}` | **MRR@5**: `{row.get('mrr@5', 'N/A')}`\n"
            )
            lines.append("---\n")

    content = "\n".join(lines)
    report_filename.write_text(content, encoding="utf-8")
    latest_filename.write_text(content, encoding="utf-8")
    print(f"\n[Report] Markdown report saved to:\n  - {report_filename}\n  - {latest_filename}")
    return latest_filename


def _summarize_df(df: pd.DataFrame, stage_label: str) -> Dict[str, Any]:
    return {
        "Stage": stage_label,
        "Samples": len(df),
        "Diag_Acc(%)": round(df["diag_correct"].mean() * 100.0, 2),
        "Recall@1": round(df["recall@1"].mean(), 4),
        "Recall@3": round(df["recall@3"].mean(), 4),
        "Recall@5": round(df["recall@5"].mean(), 4),
        "MRR@1": round(df["mrr@1"].mean(), 4),
        "MRR@3": round(df["mrr@3"].mean(), 4),
        "MRR@5": round(df["mrr@5"].mean(), 4),
        "Context_Precision": round(df["context_precision"].mean(), 4) if "context_precision" in df else 0.0,
        "Context_Recall": round(df["context_recall"].mean(), 4) if "context_recall" in df else 0.0,
        "Faithfulness": round(df["faithfulness"].mean(), 4) if "faithfulness" in df else 0.0,
        "Answer_Relevancy": round(df["answer_relevancy"].mean(), 4) if "answer_relevancy" in df else 0.0,
        "Answer_Correctness": round(df["answer_correctness"].mean(), 4) if "answer_correctness" in df else 0.0,
    }


async def evaluate_benchmark(
    stage: str,
    rag: Any,
    cases: List[Dict[str, Any]],
    model_manager: SequentialModelManager,
    num_samples: int = -1,
    output_dir: Path = Path("output"),
    working_dir: Optional[Path] = None,
    query_mode: str = "mix",
    run_tag: str = "",
) -> Tuple[Dict[str, Any], pd.DataFrame]:
    """Runs LightRAG diagnostic querying followed by sequential Ragas judge evaluation."""
    from datasets import Dataset
    from langchain_community.embeddings import HuggingFaceEmbeddings
    from lightrag import QueryParam
    from ragas import evaluate
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import (
        answer_correctness,
        answer_relevancy,
        context_precision,
        context_recall,
        faithfulness,
    )
    from ragas.run_config import RunConfig

    output_dir.mkdir(parents=True, exist_ok=True)
    sample_cases = cases if num_samples <= 0 else cases[:num_samples]
    total = len(sample_cases)
    print(f"\n==================== Running Stage {stage} Querying ({total} Samples) ====================")

    model_manager.load_generator()
    questions, answers, contexts, ground_truths = [], [], [], []
    retrieval_records, diag_correct_records = [], []

    for i, c in enumerate(sample_cases, start=1):
        print(f"  [Stage {stage}: Querying {i}/{total}]", flush=True)
        question_text = str(c.get("benchmark_prompt", "")).strip()
        q = (
            f"Clinical Case Presentation:\n\n{question_text}\n\n"
            f"Based on the clinical presentation and findings, what is the most likely diagnosis "
            f"and what evidence supports it?"
        )
        target_disease = c.get("target_disease", "Unknown")
        case_id = c.get("case_id", "")
        clinical_label = str(c.get("clinical_label", "POSITIVE")).upper().strip()
        reference_str = c.get("gold_reasoning", "") or f"Target Disease: {target_disease} ({clinical_label})"

        retrieved_context = await rag.aquery(
            question_text, param=QueryParam(mode=query_mode, only_need_context=True)
        )
        user_prompt = CLINICAL_USER_QUERY_TEMPLATE.format(
            context=retrieved_context if isinstance(retrieved_context, str) else str(retrieved_context or ""),
            question=question_text,
        )
        res = await model_manager.generate_async(
            prompt=user_prompt,
            system_prompt=CLINICAL_SYSTEM_PROMPT,
            append_default_sys=False,
        )
        vdb_res = await rag.chunks_vdb.query(q, top_k=5)
        retrieved_texts = [r.get("content", r.get("text", "")) for r in vdb_res]

        pred_is_oos = is_out_of_scope_diagnosis(res)
        pred_matches_target = check_disease_match(extract_diagnosis_text(res), target_disease)
        is_diag_correct = (1.0 if pred_is_oos else 0.0) if clinical_label == "NEGATIVE" else (
            1.0 if (not pred_is_oos and pred_matches_target) else 0.0
        )

        diag_correct_records.append(is_diag_correct)
        retrieval_records.append(compute_retrieval_ir_metrics(vdb_res, target_disease, case_id))
        questions.append(q)
        answers.append(res)
        contexts.append(retrieved_texts)
        ground_truths.append(reference_str)

    model_manager.unload()
    print(f"\n==================== Running Stage {stage} Judge Evaluation ({model_manager.judge_model}) ====================")
    model_manager.load_judge()

    ragas_llm = LangchainLLMWrapper(build_ragas_judge_chat(model_manager))
    ragas_embeddings = HuggingFaceEmbeddings(
        model_name=model_manager.embedding_model_name,
        model_kwargs={"device": model_manager.device},
    )
    eval_ds = Dataset.from_dict({
        "question": questions,
        "answer": answers,
        "contexts": contexts,
        "ground_truth": ground_truths,
    })
    ragas_results = evaluate(
        dataset=eval_ds,
        metrics=[context_precision, context_recall, faithfulness, answer_relevancy, answer_correctness],
        llm=ragas_llm,
        embeddings=ragas_embeddings,
        run_config=RunConfig(timeout=300, max_workers=1),
    )

    df = ragas_results.to_pandas()
    df["diag_correct"] = diag_correct_records
    ir_df = pd.DataFrame(retrieval_records)
    for col in ir_df.columns:
        df[col] = ir_df[col]
    df["case_id"] = [c.get("case_id", "") for c in sample_cases]
    df["pair_id"] = [c.get("pair_id", "") for c in sample_cases]
    df["clinical_label"] = [c.get("clinical_label", "POSITIVE") for c in sample_cases]
    df["predicted_diagnosis"] = [extract_diagnosis_text(a) for a in answers]
    df["split"] = [c.get("split", "all") for c in sample_cases]

    safe_tag = _sanitize_run_tag(run_tag)
    csv_suffix = f"_{safe_tag}" if safe_tag else ""
    stage_csv = output_dir / f"{stage}{csv_suffix}_detailed.csv"
    df.to_csv(stage_csv, index=False)
    print(f"  [Saved] Detailed results: {stage_csv}")

    overall_summary = _summarize_df(df, stage)
    rows = []
    splits_present = set(df["split"].unique()) - {"all", "unknown"}
    if {"positive", "negative"} <= splits_present:
        for s_val, s_label in (("positive", f"{stage}_Positive"), ("negative", f"{stage}_Negative")):
            sub = df[df["split"] == s_val]
            if len(sub) > 0:
                rows.append(_summarize_df(sub, s_label))
        rows.append({**overall_summary, "Stage": f"{stage}_Overall"})
    else:
        rows.append(overall_summary)

    stage_summary_df = pd.DataFrame(rows)
    print(f"\n==================== Stage {stage} Metric Summary ====================")
    print(stage_summary_df.to_string(index=False))
    generate_markdown_report(
        summary_df=stage_summary_df,
        detailed_dfs={stage: df},
        output_dir=output_dir,
        model_manager=model_manager,
        working_dir=working_dir,
        query_mode=query_mode,
        run_tag=run_tag,
    )

    model_manager.unload()
    return overall_summary, df
