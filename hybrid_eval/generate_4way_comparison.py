"""Generate a 4-way Markdown comparison: Base vs SFT vs Base+LightRAG vs SFT+LightRAG."""

import argparse
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


def _fmt_pct(val: Optional[float]) -> str:
    return "—" if val is None else f"{val * 100:.2f}%"


def _fmt_signed_pct(val: Optional[float]) -> str:
    if val is None:
        return "—"
    sign = "+" if val >= 0 else ""
    return f"{sign}{val * 100:.2f}%"


def _fmt_float(val: Optional[float], digits: int = 4) -> str:
    return "—" if val is None else f"{val:.{digits}f}"


def _delta(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None:
        return None
    return a - b


def _load_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _extract_metrics_pair(summary: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if "base_metrics" in summary and "finetuned_metrics" in summary:
        return summary["base_metrics"], summary["finetuned_metrics"]
    raise ValueError(
        "Summary JSON must contain both 'base_metrics' and 'finetuned_metrics' "
        "(produced by --eval_mode compare)."
    )


def _get_nested(d: Dict[str, Any], *keys: str) -> Optional[float]:
    cur: Any = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return float(cur) if isinstance(cur, (int, float)) else None


def render_4way_markdown(no_rag_data: Dict[str, Any], rag_data: Dict[str, Any]) -> str:
    b_no, s_no = _extract_metrics_pair(no_rag_data)
    b_rag, s_rag = _extract_metrics_pair(rag_data)

    models = [
        ("Base (No RAG)", b_no),
        ("SFT (No RAG)", s_no),
        ("Base + LightRAG", b_rag),
        ("SFT + LightRAG", s_rag),
    ]

    no_rag_meta = no_rag_data.get("metadata") or {}
    rag_meta = rag_data.get("metadata") or {}
    retrieval = rag_data.get("retrieval_metrics") or {}
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    lines: List[str] = [
        "# 4-Way Clinical Evaluation Comparison: Base vs. SFT vs. LightRAG",
        "",
        f"*Generated: {timestamp}*",
        "",
        "## Run Metadata",
        "",
        "| Field | No-RAG Baseline | LightRAG Hybrid |",
        "| :--- | :--- | :--- |",
        f"| **Base Model** | `{no_rag_meta.get('base_model', '—')}` | `{rag_meta.get('base_model', '—')}` |",
        f"| **Adapter Path** | `{no_rag_meta.get('adapter_path', '—')}` | `{rag_meta.get('adapter_path', '—')}` |",
        f"| **Dataset** | `{no_rag_meta.get('dataset_path', '—')}` | `{rag_meta.get('dataset_path', '—')}` |",
        f"| **Cases Evaluated** | {no_rag_data.get('comparison', {}).get('total_evaluated', b_no.get('total_evaluated', '—'))} | {rag_data.get('comparison', {}).get('total_evaluated', b_rag.get('total_evaluated', '—'))} |",
        f"| **LightRAG Mode / Budget** | — | `{rag_meta.get('lightrag_mode', retrieval.get('mode', '—'))}` / `max_total_tokens={rag_meta.get('lightrag_max_total_tokens', retrieval.get('max_total_tokens', '—'))}` |",
        f"| **LightRAG Working Dir** | — | `{rag_meta.get('lightrag_working_dir', retrieval.get('working_dir', '—'))}` |",
        "",
    ]

    # Executive Summary
    def _best_entry(getter) -> Tuple[str, Optional[float]]:
        vals = [(name, getter(m)) for name, m in models]
        vals = [(n, v) for n, v in vals if v is not None]
        if not vals:
            return "—", None
        return max(vals, key=lambda x: x[1])

    best_f1_n, best_f1_v = _best_entry(lambda m: _get_nested(m, "label_aware_diagnostics", "macro_f1"))
    best_bal_n, best_bal_v = _best_entry(lambda m: _get_nested(m, "label_aware_diagnostics", "balanced_accuracy"))
    best_sens_n, best_sens_v = _best_entry(lambda m: _get_nested(m, "label_aware_diagnostics", "positive_metrics", "sensitivity_recall"))
    best_spec_n, best_spec_v = _best_entry(lambda m: _get_nested(m, "label_aware_diagnostics", "negative_metrics", "specificity_rule_out_accuracy"))
    best_bs_n, best_bs_v = _best_entry(lambda m: _get_nested(m, "semantic_evaluation", "bertscore_f1"))

    d_base_f1 = _delta(
        _get_nested(b_rag, "label_aware_diagnostics", "macro_f1"),
        _get_nested(b_no, "label_aware_diagnostics", "macro_f1"),
    )
    d_sft_f1 = _delta(
        _get_nested(s_rag, "label_aware_diagnostics", "macro_f1"),
        _get_nested(s_no, "label_aware_diagnostics", "macro_f1"),
    )
    d_sft_rag_vs_base_no = _delta(
        _get_nested(s_rag, "label_aware_diagnostics", "macro_f1"),
        _get_nested(b_no, "label_aware_diagnostics", "macro_f1"),
    )

    lines.extend([
        "## Executive Summary",
        "",
        f"- **Best Binary Macro-F1:** **{best_f1_n}** ({_fmt_pct(best_f1_v)})",
        f"- **Best Balanced Accuracy:** **{best_bal_n}** ({_fmt_pct(best_bal_v)})",
        f"- **Best POSITIVE Sensitivity:** **{best_sens_n}** ({_fmt_pct(best_sens_v)})",
        f"- **Best NEGATIVE Specificity:** **{best_spec_n}** ({_fmt_pct(best_spec_v)})",
        f"- **Best BERTScore F1:** **{best_bs_n}** ({_fmt_float(best_bs_v)})",
        f"- **LightRAG Impact on Base (Macro-F1):** {_fmt_signed_pct(d_base_f1)}",
        f"- **LightRAG Impact on SFT (Macro-F1):** {_fmt_signed_pct(d_sft_f1)}",
        f"- **SFT + LightRAG vs. Base (No RAG) (Macro-F1):** {_fmt_signed_pct(d_sft_rag_vs_base_no)}",
        "",
    ])

    # Track 1: Clinical Metrics
    clinical_rows = [
        ("POSITIVE Sensitivity / Recall", ("label_aware_diagnostics", "positive_metrics", "sensitivity_recall")),
        ("NEGATIVE Specificity / Rule-Out", ("label_aware_diagnostics", "negative_metrics", "specificity_rule_out_accuracy")),
        ("Balanced Accuracy (POS + NEG)", ("label_aware_diagnostics", "balanced_accuracy")),
        ("Binary Macro-F1 (POS + NEG)", ("label_aware_diagnostics", "macro_f1")),
        ("POSITIVE F1-Score", ("label_aware_diagnostics", "positive_metrics", "f1")),
        ("NEGATIVE F1-Score", ("label_aware_diagnostics", "negative_metrics", "f1")),
        ("Clinical Adjudication Success Rate", ("clinical_semantic_evaluation", "fair_clinical_success_rate")),
    ]
    lines.extend([
        "## 1. Clinical Diagnostic Adjudication (Track 1)",
        "",
        "| Metric | Base (No RAG) | SFT (No RAG) | Base + LightRAG | SFT + LightRAG | Δ(Base+RAG − Base) | Δ(SFT+RAG − SFT) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for label, path in clinical_rows:
        vals = [_get_nested(m, *path) for _, m in models]
        lines.append(
            f"| {label} | {_fmt_pct(vals[0])} | {_fmt_pct(vals[1])} | {_fmt_pct(vals[2])} | {_fmt_pct(vals[3])} "
            f"| {_fmt_signed_pct(_delta(vals[2], vals[0]))} | {_fmt_signed_pct(_delta(vals[3], vals[1]))} |"
        )
    lines.append("")

    # Track 2 & 3: Semantic, Lexical, Protocol
    other_rows = [
        ("BERTScore Recall (Length-Fair)", ("semantic_evaluation", "bertscore_recall"), False),
        ("BERTScore F1", ("semantic_evaluation", "bertscore_f1"), False),
        ("BERTScore Precision", ("semantic_evaluation", "bertscore_precision"), False),
        ("Semantic Presentation Grounding", ("semantic_evaluation", "presentation_grounding_score"), False),
        ("ROUGE-L Recall (Length-Fair)", ("lexical_overlap", "mean_rougeL_recall"), False),
        ("ROUGE-L F1", ("lexical_overlap", "mean_rougeL"), False),
        ("3-Part Format Compliance", ("protocol_adherence", "three_part_format_rate"), True),
        ("Target Disease Header Match", ("protocol_adherence", "disease_in_header_rate"), True),
        ("Joint 3-Part Format + Label", ("protocol_adherence", "format_and_label_success_rate"), True),
    ]
    lines.extend([
        "## 2. Semantic, Lexical & Protocol Metrics (Tracks 2 & 3)",
        "",
        "| Metric | Base (No RAG) | SFT (No RAG) | Base + LightRAG | SFT + LightRAG | Δ(SFT+RAG − SFT) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for label, path, is_pct in other_rows:
        vals = [_get_nested(m, *path) for _, m in models]
        fmt = _fmt_pct if is_pct else _fmt_float
        d_str = _fmt_signed_pct(_delta(vals[3], vals[1])) if is_pct else (
            "—" if _delta(vals[3], vals[1]) is None else f"{_delta(vals[3], vals[1]):+.4f}"
        )
        lines.append(f"| {label} | {fmt(vals[0])} | {fmt(vals[1])} | {fmt(vals[2])} | {fmt(vals[3])} | {d_str} |")
    lines.append("")

    # Retrieval Metrics
    if retrieval:
        lines.extend([
            "## 3. LightRAG Retrieval Summary",
            "",
            "| Recall@1 | Recall@3 | Recall@5 | MRR@1 | MRR@3 | MRR@5 | Avg Context Chars | Non-Empty Rate |",
            "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            f"| {_fmt_float(retrieval.get('recall@1'))} | {_fmt_float(retrieval.get('recall@3'))} | {_fmt_float(retrieval.get('recall@5'))} "
            f"| {_fmt_float(retrieval.get('mrr@1'))} | {_fmt_float(retrieval.get('mrr@3'))} | {_fmt_float(retrieval.get('mrr@5'))} "
            f"| {_fmt_float(retrieval.get('avg_context_chars'), 1)} | {_fmt_pct(retrieval.get('non_empty_context_rate'))} |",
            "",
        ])

    # Per-Disease Comparison
    p_bno = b_no.get("per_disease_breakdown") or {}
    p_sno = s_no.get("per_disease_breakdown") or {}
    p_brag = b_rag.get("per_disease_breakdown") or {}
    p_srag = s_rag.get("per_disease_breakdown") or {}
    all_diseases = sorted(set(p_bno) | set(p_sno) | set(p_brag) | set(p_srag))
    if all_diseases:
        lines.extend([
            "## 4. Per-Disease Label Accuracy Breakdown",
            "",
            "| Disease | N (P/N) | Base (No RAG) | SFT (No RAG) | Base + LightRAG | SFT + LightRAG | Best |",
            "| :--- | :---: | ---: | ---: | ---: | ---: | :--- |",
        ])
        for dis in all_diseases:
            ref_d = p_srag.get(dis) or p_sno.get(dis) or p_bno.get(dis) or p_brag.get(dis) or {}
            n_str = f"{ref_d.get('total_samples', 0)} ({ref_d.get('positive_samples', 0)}/{ref_d.get('negative_samples', 0)})"
            accs = [
                ("Base", _get_nested(p_bno, dis, "label_accuracy")),
                ("SFT", _get_nested(p_sno, dis, "label_accuracy")),
                ("Base+RAG", _get_nested(p_brag, dis, "label_accuracy")),
                ("SFT+RAG", _get_nested(p_srag, dis, "label_accuracy")),
            ]
            valid = [(n, v) for n, v in accs if v is not None]
            if valid:
                max_v = max(v for _, v in valid)
                best_names = " / ".join(n for n, v in valid if abs(v - max_v) < 1e-9)
            else:
                best_names = "—"
            lines.append(
                f"| {dis} | {n_str} | {_fmt_pct(accs[0][1])} | {_fmt_pct(accs[1][1])} "
                f"| {_fmt_pct(accs[2][1])} | {_fmt_pct(accs[3][1])} | **{best_names}** |"
            )
        lines.append("")

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a 4-way Markdown comparison (Base, SFT, Base+LightRAG, SFT+LightRAG)."
    )
    parser.add_argument(
        "--no_rag_summary",
        type=str,
        default="/home/koikk/HealthCareAgent/eval_results/comparison_summary.json",
        help="Path to the no-RAG Base vs SFT comparison_summary.json",
    )
    parser.add_argument(
        "--rag_summary",
        type=str,
        default="eval_results/lightrag_hybrid/comparison_summary.json",
        help="Path to the LightRAG hybrid comparison_summary.json",
    )
    parser.add_argument(
        "--output_path",
        type=str,
        default="output/lightrag_hybrid/comparison_4way_rag_sft.md",
        help="Output path for the 4-way Markdown comparison report",
    )
    args = parser.parse_args()

    no_rag_data = _load_json(args.no_rag_summary)
    rag_data = _load_json(args.rag_summary)
    md = render_4way_markdown(no_rag_data, rag_data)

    out_dir = os.path.dirname(os.path.abspath(args.output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.output_path, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"[SUCCESS] 4-way comparison report written to: {args.output_path}")


if __name__ == "__main__":
    main()
