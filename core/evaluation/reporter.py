"""Generates Markdown evaluation reports from QLoRA clinical evaluation summaries."""

import argparse
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def _fmt_pct(val: Optional[float]) -> str:
    """Format a [0, 1] ratio as a percentage string, or em-dash if None."""
    if val is None:
        return "—"
    return f"{val * 100:.2f}%"


def _fmt_signed_pct(val: Optional[float]) -> str:
    """Format a signed ratio delta as percentage points."""
    if val is None:
        return "—"
    sign = "+" if val >= 0 else ""
    return f"{sign}{val * 100:.2f}%"


def _fmt_float(val: Optional[float], digits: int = 4) -> str:
    """Format a floating-point metric, or em-dash if None."""
    if val is None:
        return "—"
    return f"{val:.{digits}f}"


def _fmt_signed_float(val: Optional[float], digits: int = 4) -> str:
    """Format a signed floating-point delta."""
    if val is None:
        return "—"
    sign = "+" if val >= 0 else ""
    return f"{sign}{val:.{digits}f}"


def _fmt_rel_pct(val: Optional[float]) -> str:
    """Format a relative percentage change."""
    if val is None:
        return "—"
    sign = "+" if val >= 0 else ""
    return f"{sign}{val:.2f}%"


def _load_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_jsonl(path: Optional[str]) -> List[Dict[str, Any]]:
    if not path or not os.path.isfile(path):
        return []
    rows: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _confusion_row(label: str, lad: Dict[str, Any]) -> str:
    """Build one Markdown table row for the binary confusion matrix."""
    pos = lad.get("positive_metrics", {})
    neg = lad.get("negative_metrics", {})
    return (
        f"| {label} "
        f"| {pos.get('true_positives', 0)} "
        f"| {pos.get('false_negatives', 0)} "
        f"| {neg.get('true_negatives', 0)} "
        f"| {neg.get('false_positives', 0)} "
        f"| {_fmt_pct(pos.get('sensitivity_recall'))} "
        f"| {_fmt_pct(neg.get('specificity_rule_out_accuracy'))} "
        f"| {_fmt_pct(pos.get('precision_ppv'))} "
        f"| {_fmt_pct(neg.get('precision_npv'))} "
        f"| {_fmt_pct(lad.get('balanced_accuracy'))} "
        f"| {_fmt_pct(lad.get('macro_f1'))} |"
    )


def _render_metadata_section(
    total: int,
    pos_count: int,
    neg_count: int,
    bertscore_backend: str,
    metadata: Dict[str, Any],
) -> List[str]:
    """Render the Run Metadata Markdown table."""
    eval_mode = str(metadata.get("eval_mode") or "compare")
    base_model = metadata.get("base_model") or "—"
    adapter_path = metadata.get("adapter_path") or "—"
    dataset_path = metadata.get("dataset_path") or "—"
    timestamp = metadata.get("timestamp_utc") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    rows = [
        "## Run Metadata",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| **Evaluation Mode** | `{eval_mode}` |",
        f"| **Base Model** | `{base_model}` |",
        f"| **Fine-Tuned Adapter** | `{adapter_path}` |",
        f"| **Benchmark Dataset** | `{dataset_path}` |",
        f"| **Cases Evaluated** | {total} ({pos_count} `POSITIVE` / {neg_count} `NEGATIVE`) |",
        f"| **BERTScore Backend** | `{bertscore_backend}` |",
    ]
    if metadata.get("use_lightrag"):
        mode_val = metadata.get("lightrag_mode", "mix")
        max_tok = metadata.get("lightrag_max_total_tokens", "—")
        top_k = metadata.get("lightrag_top_k", "—")
        chunk_k = metadata.get("lightrag_chunk_top_k", "—")
        kb_dir = metadata.get("lightrag_working_dir", "—")
        rows.extend([
            "| **LightRAG Enabled** | `True` |",
            f"| **LightRAG Mode & Budget** | `mode={mode_val}`, `top_k={top_k}`, `chunk_top_k={chunk_k}`, `max_total_tokens={max_tok}` |",
            f"| **LightRAG Working Dir** | `{kb_dir}` |",
        ])
    if metadata.get("reasoning_recall_backend"):
        rows.append(f"| **Reasoning Recall Backend** | `{metadata['reasoning_recall_backend']}` |")
    rows.extend([
        f"| **Generated At** | {timestamp} |",
        "",
    ])
    return rows


def _render_reasoning_recall_facets_section(
    ft_rr_details: Optional[Dict[str, Any]],
    base_rr_details: Optional[Dict[str, Any]] = None,
    base_label: str = "Base",
    ft_label: str = "Fine-Tuned",
) -> List[str]:
    ft_facets = (ft_rr_details or {}).get("facet_recall") or {}
    base_facets = (base_rr_details or {}).get("facet_recall") or {}
    all_facets = [f for f in ("diagnosis", "evidence", "differential", "management", "general") if f in ft_facets or f in base_facets]
    if not all_facets:
        return []
    if base_rr_details is not None and base_facets:
        lines = [
            "### Reasoning Recall by Clinical Facet",
            "",
            f"| Facet | {base_label} | {ft_label} | Delta |",
            "| :--- | ---: | ---: | ---: |",
        ]
        for facet in all_facets:
            b_v = base_facets.get(facet)
            f_v = ft_facets.get(facet)
            delta = (f_v - b_v) if (b_v is not None and f_v is not None) else None
            lines.append(
                f"| {facet.title()} | {_fmt_float(b_v)} | {_fmt_float(f_v)} | {_fmt_signed_float(delta)} |"
            )
    else:
        lines = [
            "### Reasoning Recall by Clinical Facet",
            "",
            "| Facet | Recall |",
            "| :--- | ---: |",
        ]
        for facet in all_facets:
            lines.append(f"| {facet.title()} | {_fmt_float(ft_facets.get(facet))} |")
    lines.append("")
    return lines


def _render_retrieval_section(retrieval: Optional[Dict[str, Any]]) -> List[str]:
    """Render the LightRAG Retrieval Summary Markdown section when available."""
    if not retrieval:
        return []
    return [
        "## LightRAG Retrieval Summary",
        "",
        "| Recall@1 | Recall@3 | Recall@5 | MRR@1 | MRR@3 | MRR@5 | Avg Context Chars | Non-Empty Context Rate |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        f"| {_fmt_float(retrieval.get('recall@1'))} | {_fmt_float(retrieval.get('recall@3'))} "
        f"| {_fmt_float(retrieval.get('recall@5'))} | {_fmt_float(retrieval.get('mrr@1'))} "
        f"| {_fmt_float(retrieval.get('mrr@3'))} | {_fmt_float(retrieval.get('mrr@5'))} "
        f"| {_fmt_float(retrieval.get('avg_context_chars'), 1)} | {_fmt_pct(retrieval.get('non_empty_context_rate'))} |",
        "",
    ]


def render_comparison_markdown(
    data: Dict[str, Any],
    regressions: Optional[List[Dict[str, Any]]] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> str:
    """Render a full Base vs. Fine-Tuned comparison Markdown report."""
    comp = data["comparison"]
    base_m = data["base_metrics"]
    ft_m = data["finetuned_metrics"]
    meta: Dict[str, Any] = {**(data.get("metadata") or {}), **(metadata or {})}
    meta.setdefault("eval_mode", "compare")

    total = int(comp.get("total_evaluated", ft_m.get("total_evaluated", 0)))
    dist = ft_m.get("label_distribution", {})
    pos_count = int(dist.get("positive_cases", 0))
    neg_count = int(dist.get("negative_cases", 0))

    b_lad = base_m.get("label_aware_diagnostics", {})
    f_lad = ft_m.get("label_aware_diagnostics", {})
    b_sem = base_m.get("semantic_evaluation", {})
    f_sem = ft_m.get("semantic_evaluation", {})
    b_clin = base_m.get("clinical_semantic_evaluation", {})
    f_clin = ft_m.get("clinical_semantic_evaluation", {})
    b_lex = base_m.get("lexical_overlap", {})
    f_lex = ft_m.get("lexical_overlap", {})
    trans = comp.get("case_transitions", {})

    bert_backend = f_sem.get("bertscore_backend") or b_sem.get("bertscore_backend") or "unknown"
    use_rag = bool(meta.get("use_lightrag"))
    base_label = "Base + LightRAG" if use_rag else "Base Model"
    ft_label = "SFT + LightRAG" if use_rag else "Fine-Tuned"
    title = (
        "# Clinical LLM Hybrid LightRAG + SFT Evaluation Report"
        if use_rag
        else "# Clinical LLM Fine-Tuning Evaluation Report"
    )

    lines: List[str] = [
        title,
        "",
        f"{base_label} vs. {ft_label} comparison across 17 infectious diseases (`POSITIVE` and `NEGATIVE` diagnostic adjudication).",
        "",
    ]
    lines.extend(_render_metadata_section(total, pos_count, neg_count, bert_backend, meta))

    # Executive Summary
    perfect_diseases = [
        dis for dis, stats in sorted(comp.get("per_disease_comparison", {}).items())
        if stats.get("ft_label_acc") == 1.0
    ]
    perfect_str = ", ".join(f"`{d}`" for d in perfect_diseases) if perfect_diseases else "None"
    wins_cnt = trans.get("clinical_improved_count", 0)
    reg_cnt = trans.get("clinical_regressed_count", 0)
    net_gain = trans.get("net_clinical_gain", 0)
    net_gain_pct = trans.get("net_clinical_gain_pct", 0.0)

    lines.extend([
        "## Executive Summary",
        "",
        f"- **Balanced Accuracy:** {_fmt_pct(b_lad.get('balanced_accuracy'))} → **{_fmt_pct(f_lad.get('balanced_accuracy'))}** ({_fmt_signed_pct((f_lad.get('balanced_accuracy') or 0.0) - (b_lad.get('balanced_accuracy') or 0.0))})",
        f"- **Binary Macro-F1:** {_fmt_pct(b_lad.get('macro_f1'))} → **{_fmt_pct(f_lad.get('macro_f1'))}** ({_fmt_signed_pct((f_lad.get('macro_f1') or 0.0) - (b_lad.get('macro_f1') or 0.0))})",
        f"- **POSITIVE Sensitivity / Recall:** {_fmt_pct(b_lad.get('positive_metrics', {}).get('sensitivity_recall'))} → **{_fmt_pct(f_lad.get('positive_metrics', {}).get('sensitivity_recall'))}**",
        f"- **NEGATIVE Specificity (Rule-Out Accuracy):** {_fmt_pct(b_lad.get('negative_metrics', {}).get('specificity_rule_out_accuracy'))} → **{_fmt_pct(f_lad.get('negative_metrics', {}).get('specificity_rule_out_accuracy'))}**",
        f"- **Clinical Adjudication Success Rate:** {_fmt_pct(b_clin.get('fair_clinical_success_rate'))} → **{_fmt_pct(f_clin.get('fair_clinical_success_rate'))}** ({f_clin.get('fair_clinical_success_count', 0)}/{total})",
        f"- **Net Clinical Gain:** **{net_gain:+d} cases** ({net_gain_pct:+.2f}%) — {wins_cnt} wins vs. {reg_cnt} regressions",
        f"- **Semantic & Lexical Quality:** BERTScore F1 {_fmt_float(b_sem.get('bertscore_f1'))} → **{_fmt_float(f_sem.get('bertscore_f1'))}**; "
        f"Reasoning Recall {_fmt_float(b_sem.get('reasoning_recall'))} → **{_fmt_float(f_sem.get('reasoning_recall'))}**; "
        f"ROUGE-L Recall {_fmt_float(b_lex.get('mean_rougeL_recall'))} → **{_fmt_float(f_lex.get('mean_rougeL_recall'))}**; "
        f"ROUGE-L F1 {_fmt_float(b_lex.get('mean_rougeL'))} → **{_fmt_float(f_lex.get('mean_rougeL'))}**",
        f"- **Avg Hallucinations / Case:** {_fmt_float(b_clin.get('avg_hallucinations_per_case'), 2)} → **{_fmt_float(f_clin.get('avg_hallucinations_per_case'), 2)}**",
        f"- **100.0% {ft_label} Accuracy Diseases ({len(perfect_diseases)}):** {perfect_str}",
        "",
    ])
    lines.extend(_render_retrieval_section(data.get("retrieval_metrics")))

    # Track 1
    lines.extend([
        "## Track 1: Label-Aware Diagnostic Adjudication",
        "",
        f"| Metric | {base_label} | {ft_label} | Delta | Rel. Gain |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ])
    for metric_name, v in comp.get("clinical_metrics", {}).items():
        lines.append(
            f"| {metric_name} | {_fmt_pct(v.get('base'))} | {_fmt_pct(v.get('fine_tuned'))} "
            f"| {_fmt_signed_pct(v.get('delta'))} | {_fmt_rel_pct(v.get('relative_change_pct'))} |"
        )
    lines.extend([
        "",
        "### Confusion Matrix (POSITIVE vs. NEGATIVE)",
        "",
        "| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        _confusion_row(base_label, b_lad),
        _confusion_row(ft_label, f_lad),
        "",
    ])

    # Track 2
    lines.extend([
        "## Track 2: Semantic Similarity & Clinical Grounding",
        "",
        f"| Metric | {base_label} | {ft_label} | Delta | Rel. Gain |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ])
    for metric_name, v in comp.get("semantic_metrics", {}).items():
        lines.append(
            f"| {metric_name} | {_fmt_float(v.get('base'))} | {_fmt_float(v.get('fine_tuned'))} "
            f"| {_fmt_signed_float(v.get('delta'))} | {_fmt_rel_pct(v.get('relative_change_pct'))} |"
        )
    lines.extend([
        "",
        "### Open-Diagnosis & Grounding Breakdown",
        "",
        f"| Metric | {base_label} | {ft_label} | Delta |",
        "| :--- | ---: | ---: | ---: |",
    ])
    open_diag_rows = [
        ("Open Diagnosis Precision", "open_diagnosis_precision", True, 4),
        ("Open Diagnosis Recall", "open_diagnosis_recall", True, 4),
        ("Open Diagnosis F1", "open_diagnosis_f1", True, 4),
        ("Open Diagnosis Exact Match Rate", "open_diagnosis_exact_match_rate", True, 4),
        ("Avg Hallucinations per Case", "avg_hallucinations_per_case", False, 2),
        ("Evidence-Grounded Reasoning Rate", "evidence_grounded_reasoning_rate", True, 4),
    ]
    for label, key, is_pct, digits in open_diag_rows:
        b_val = b_clin.get(key)
        f_val = f_clin.get(key)
        delta = (f_val - b_val) if (b_val is not None and f_val is not None) else None
        if is_pct:
            lines.append(f"| {label} | {_fmt_pct(b_val)} | {_fmt_pct(f_val)} | {_fmt_signed_pct(delta)} |")
        else:
            lines.append(
                f"| {label} | {_fmt_float(b_val, digits)} | {_fmt_float(f_val, digits)} "
                f"| {_fmt_signed_float(delta, digits)} |"
            )
    lines.append("")
    lines.extend(
        _render_reasoning_recall_facets_section(
            f_sem.get("reasoning_recall_details"),
            b_sem.get("reasoning_recall_details"),
            base_label=base_label,
            ft_label=ft_label,
        )
    )

    # Track 3
    lines.extend([
        "## Track 3: 3-Part Protocol Adherence & Lexical Overlap",
        "",
        "### Protocol Adherence",
        "",
        f"| Metric | {base_label} | {ft_label} | Delta | Rel. Gain |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ])
    for metric_name, v in comp.get("protocol_metrics", {}).items():
        lines.append(
            f"| {metric_name} | {_fmt_pct(v.get('base'))} | {_fmt_pct(v.get('fine_tuned'))} "
            f"| {_fmt_signed_pct(v.get('delta'))} | {_fmt_rel_pct(v.get('relative_change_pct'))} |"
        )
    lines.extend([
        "",
        "### Lexical Overlap (ROUGE)",
        "",
        f"| Metric | {base_label} | {ft_label} | Delta | Rel. Gain |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ])
    for metric_name, v in comp.get("reasoning_text_deltas", {}).items():
        lines.append(
            f"| {metric_name} | {_fmt_float(v.get('base'))} | {_fmt_float(v.get('fine_tuned'))} "
            f"| {_fmt_signed_float(v.get('delta'))} | {_fmt_rel_pct(v.get('relative_change_pct'))} |"
        )
    lines.append("")

    # Case-level transitions
    tot_safe = max(1, total)
    ret_cnt = trans.get("clinical_retained_count", 0)
    both_err_cnt = trans.get("clinical_both_incorrect_count", 0)
    lines.extend([
        "## Case-Level Clinical Adjudication Transitions",
        "",
        "| Transition | Cases | Share |",
        "| :--- | ---: | ---: |",
        f"| Fine-Tuned Corrected Base (Wins) | {wins_cnt} | {wins_cnt / tot_safe * 100:.2f}% |",
        f"| Both Models Clinically Succeeded | {ret_cnt} | {ret_cnt / tot_safe * 100:.2f}% |",
        f"| Base Succeeded, Fine-Tuned Erred (Regressions) | {reg_cnt} | {reg_cnt / tot_safe * 100:.2f}% |",
        f"| Both Models Erred | {both_err_cnt} | {both_err_cnt / tot_safe * 100:.2f}% |",
        f"| **Net Clinical Diagnostic Gain** | **{net_gain:+d}** | **{net_gain_pct:+.2f}%** |",
        "",
    ])

    # Per-disease 17-disease breakdown
    ft_per_dis = ft_m.get("per_disease_breakdown", {})
    lines.extend([
        "## Per-Disease Breakdown (17 Diseases)",
        "",
        "| Disease | N (P/N) | Base Acc | FT Acc | Acc Delta | FT Sens | FT Spec | Base BS-F1 | FT BS-F1 | FT ROUGE-L Rec |",
        "| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for dis, s in sorted(comp.get("per_disease_comparison", {}).items()):
        ft_detail = ft_per_dis.get(dis, {})
        b_acc = s.get("base_label_acc")
        f_acc = s.get("ft_label_acc")
        acc_delta = (f_acc - b_acc) if (b_acc is not None and f_acc is not None) else None
        n_str = f"{s.get('samples', 0)} ({s.get('positive_samples', 0)}/{s.get('negative_samples', 0)})"
        lines.append(
            f"| {dis} | {n_str} | {_fmt_pct(b_acc)} | {_fmt_pct(f_acc)} | {_fmt_signed_pct(acc_delta)} "
            f"| {_fmt_pct(ft_detail.get('positive_sensitivity'))} | {_fmt_pct(ft_detail.get('negative_specificity'))} "
            f"| {_fmt_float(s.get('base_bertscore_f1'))} | {_fmt_float(s.get('ft_bertscore_f1'))} "
            f"| {_fmt_float(s.get('ft_rougeL_recall'))} |"
        )
    lines.append("")

    # Clinical Regressions Summary
    reg_list = regressions or []
    if reg_list:
        lines.extend([
            "## Clinical Regressions Summary",
            "",
            "| # | Pair ID | Target Disease | Ground Truth | Base Pred | Fine-Tuned Pred | FT BERTScore F1 |",
            "| ---: | :--- | :--- | :---: | :---: | :---: | ---: |",
        ])
        for idx, rec in enumerate(reg_list, 1):
            ft_bs_f1 = (rec.get("ft_bertscore") or {}).get("f1")
            lines.append(
                f"| {idx} | `{rec.get('pair_id', '—')}` | {rec.get('target_disease', '—')} "
                f"| {rec.get('clinical_label', '—')} | {rec.get('base_predicted_label', '—')} "
                f"| {rec.get('ft_predicted_label', '—')} | {_fmt_float(ft_bs_f1)} |"
            )
        lines.append("")

    return "\n".join(lines)


def render_single_model_markdown(
    metrics: Dict[str, Any],
    metadata: Optional[Dict[str, Any]] = None,
) -> str:
    """Render a standalone Markdown report for single-model (`finetuned` or `base`) evaluation."""
    meta: Dict[str, Any] = {**(metrics.get("metadata") or {}), **(metadata or {})}
    eval_mode = str(meta.get("eval_mode") or "finetuned")
    use_rag = bool(meta.get("use_lightrag"))
    if eval_mode == "finetuned":
        model_label = "SFT + LightRAG" if use_rag else "Fine-Tuned Model"
    else:
        model_label = "Base + LightRAG" if use_rag else "Base Model"

    total = int(metrics.get("total_evaluated", 0))
    dist = metrics.get("label_distribution", {})
    pos_count = int(dist.get("positive_cases", 0))
    neg_count = int(dist.get("negative_cases", 0))

    lad = metrics.get("label_aware_diagnostics", {})
    sem = metrics.get("semantic_evaluation", {})
    clin = metrics.get("clinical_semantic_evaluation", {})
    prot = metrics.get("protocol_adherence", {})
    lex = metrics.get("lexical_overlap", {})
    bert_backend = sem.get("bertscore_backend") or "unknown"
    if sem.get("reasoning_recall_backend") and "reasoning_recall_backend" not in meta:
        meta["reasoning_recall_backend"] = sem.get("reasoning_recall_backend")

    lines: List[str] = [
        f"# Clinical LLM Evaluation Report ({model_label})",
        "",
    ]
    lines.extend(_render_metadata_section(total, pos_count, neg_count, bert_backend, meta))
    lines.extend(_render_retrieval_section(metrics.get("retrieval_metrics")))

    lines.extend([
        "## Track 1: Label-Aware Diagnostic Adjudication",
        "",
        "| Metric | Score |",
        "| :--- | ---: |",
        f"| POSITIVE Sensitivity / Recall | {_fmt_pct(lad.get('positive_metrics', {}).get('sensitivity_recall'))} |",
        f"| NEGATIVE Specificity / Rule-Out Accuracy | {_fmt_pct(lad.get('negative_metrics', {}).get('specificity_rule_out_accuracy'))} |",
        f"| Balanced Accuracy (POS + NEG) | {_fmt_pct(lad.get('balanced_accuracy'))} |",
        f"| Binary Macro-F1 (POS + NEG) | {_fmt_pct(lad.get('macro_f1'))} |",
        f"| POSITIVE F1-Score | {_fmt_pct(lad.get('positive_metrics', {}).get('f1'))} |",
        f"| NEGATIVE F1-Score | {_fmt_pct(lad.get('negative_metrics', {}).get('f1'))} |",
        f"| Clinical Adjudication Success Rate | {_fmt_pct(clin.get('fair_clinical_success_rate'))} |",
        "",
        "### Confusion Matrix (POSITIVE vs. NEGATIVE)",
        "",
        "| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        _confusion_row(model_label, lad),
        "",
        "## Track 2: Semantic Similarity & Open-Diagnosis Metrics",
        "",
        "| Metric | Score |",
        "| :--- | ---: |",
        f"| BERTScore Recall | {_fmt_float(sem.get('bertscore_recall'))} |",
        f"| BERTScore F1 | {_fmt_float(sem.get('bertscore_f1'))} |",
        f"| BERTScore Precision | {_fmt_float(sem.get('bertscore_precision'))} |",
        f"| Semantic Presentation Grounding | {_fmt_float(sem.get('presentation_grounding_score'))} |",
        f"| Reasoning Recall (Clinical Steps) | {_fmt_float(sem.get('reasoning_recall'))} |",
        f"| Strict Reasoning Recall | {_fmt_float(sem.get('strict_reasoning_recall'))} |",
        f"| Open Diagnosis F1 | {_fmt_pct(clin.get('open_diagnosis_f1'))} |",
        f"| Open Diagnosis Exact Match Rate | {_fmt_pct(clin.get('open_diagnosis_exact_match_rate'))} |",
        f"| Avg Hallucinations per Case | {_fmt_float(clin.get('avg_hallucinations_per_case'), 2)} |",
        "",
    ])
    lines.extend(_render_reasoning_recall_facets_section(sem.get("reasoning_recall_details")))
    lines.extend([
        "## Track 3: Protocol Adherence & Lexical Overlap",
        "",
        "| Metric | Score |",
        "| :--- | ---: |",
        f"| 3-Part Output Structure Compliance | {_fmt_pct(prot.get('three_part_format_rate'))} |",
        f"| Target Disease Header Match | {_fmt_pct(prot.get('disease_in_header_rate'))} |",
        f"| Etiologic Subtype Mention | {_fmt_pct(prot.get('subtype_identification_rate'))} |",
        f"| Joint 3-Part Format + Label Success | {_fmt_pct(prot.get('format_and_label_success_rate'))} |",
        f"| ROUGE-L Recall (Length-Fair) | {_fmt_float(lex.get('mean_rougeL_recall'))} |",
        f"| ROUGE-L F1 | {_fmt_float(lex.get('mean_rougeL'))} |",
        f"| ROUGE-1 F1 | {_fmt_float(lex.get('mean_rouge1'))} |",
        f"| ROUGE-2 F1 | {_fmt_float(lex.get('mean_rouge2'))} |",
        "",
        "## Per-Disease Breakdown",
        "",
        "| Disease | N (P/N) | Label Acc | Sensitivity | Specificity | BERTScore Recall | BERTScore F1 | ROUGE-L Recall |",
        "| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for dis, s in sorted(metrics.get("per_disease_breakdown", {}).items()):
        n_str = f"{s.get('total_samples', 0)} ({s.get('positive_samples', 0)}/{s.get('negative_samples', 0)})"
        lines.append(
            f"| {dis} | {n_str} | {_fmt_pct(s.get('label_accuracy'))} "
            f"| {_fmt_pct(s.get('positive_sensitivity'))} | {_fmt_pct(s.get('negative_specificity'))} "
            f"| {_fmt_float(s.get('bertscore_recall'))} | {_fmt_float(s.get('bertscore_f1'))} "
            f"| {_fmt_float(s.get('mean_rougeL_recall'))} |"
        )
    lines.append("")
    return "\n".join(lines)


def generate_eval_report(
    summary_path: str,
    report_path: str,
    regressions_path: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Loads an evaluation summary JSON (comparison or single-model) and writes a
    formatted Markdown report to `report_path`. Returns the written report path.
    """
    data = _load_json(summary_path)

    if "comparison" in data and "base_metrics" in data and "finetuned_metrics" in data:
        if regressions_path is None:
            candidate_reg = os.path.join(os.path.dirname(os.path.abspath(summary_path)), "clinical_regressions.jsonl")
            if os.path.isfile(candidate_reg):
                regressions_path = candidate_reg
        regressions = _load_jsonl(regressions_path)
        markdown_text = render_comparison_markdown(data, regressions=regressions, metadata=metadata)
    else:
        markdown_text = render_single_model_markdown(data, metadata=metadata)

    out_dir = os.path.dirname(os.path.abspath(report_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(markdown_text)

    return report_path


def _resolve_summary_path(eval_dir: str, summary_path: Optional[str]) -> str:
    if summary_path:
        if not os.path.isfile(summary_path):
            raise FileNotFoundError(f"Summary file not found: {summary_path}")
        return summary_path
    for fname in ("comparison_summary.json", "eval_summary_finetuned.json", "eval_summary_base.json"):
        candidate = os.path.join(eval_dir, fname)
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError(
        f"No evaluation summary JSON found in '{eval_dir}' "
        f"(checked comparison_summary.json, eval_summary_finetuned.json, eval_summary_base.json)."
    )


def main():
    parser = argparse.ArgumentParser(description="Generate Markdown report from clinical evaluation JSON results.")
    parser.add_argument("--eval_dir", type=str, default="./eval_results", help="Directory containing evaluation JSON/JSONL files")
    parser.add_argument("--summary_path", type=str, default=None, help="Explicit path to evaluation summary JSON")
    parser.add_argument("--regressions_path", type=str, default=None, help="Optional path to clinical_regressions.jsonl")
    parser.add_argument("--report_path", type=str, default="./output/finetune_eval_report.md", help="Output Markdown report path")
    parser.add_argument("--eval_mode", type=str, default=None, help="Override eval_mode metadata (compare/finetuned/base)")
    parser.add_argument("--base_model", type=str, default=None, help="Base model identifier for report metadata")
    parser.add_argument("--adapter_path", type=str, default=None, help="LoRA adapter path for report metadata")
    parser.add_argument("--dataset_path", type=str, default=None, help="Benchmark dataset path for report metadata")
    args = parser.parse_args()

    resolved_summary = _resolve_summary_path(args.eval_dir, args.summary_path)
    meta_overrides: Dict[str, Any] = {}
    if args.eval_mode:
        meta_overrides["eval_mode"] = args.eval_mode
    elif resolved_summary.endswith("eval_summary_finetuned.json"):
        meta_overrides["eval_mode"] = "finetuned"
    elif resolved_summary.endswith("eval_summary_base.json"):
        meta_overrides["eval_mode"] = "base"

    if args.base_model:
        meta_overrides["base_model"] = args.base_model
    if args.adapter_path:
        meta_overrides["adapter_path"] = args.adapter_path
    if args.dataset_path:
        meta_overrides["dataset_path"] = args.dataset_path

    out_path = generate_eval_report(
        summary_path=resolved_summary,
        report_path=args.report_path,
        regressions_path=args.regressions_path,
        metadata=meta_overrides or None,
    )
    print(f"[SUCCESS] Markdown evaluation report written to: {out_path}")


if __name__ == "__main__":
    main()
