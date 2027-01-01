"""Metrics aggregation, head-to-head model comparison, and CLI summary printer."""

from collections import defaultdict
from typing import Any, Dict, List, Optional

from core.config import (
    DEFAULT_BERTSCORE_MODEL,
    DEFAULT_JUDGE_MAX_USD,
    DEFAULT_LLM_JUDGE_MODEL,
    OPENROUTER_BASE_URL,
)
from core.diseases import normalize_disease_name
from core.evaluation.clinical_parser import (
    FOUR_CRITERIA_KEYS,
    LLMJudgeManager,
    parse_structured_3part_output,
    score_four_clinical_criteria,
)
from core.evaluation.lexical import (
    compute_bleu_scores,
    compute_exact_match,
    compute_rouge_scores,
    compute_token_f1,
)
from core.evaluation.reasoning_recall import (
    ReasoningRecallScorer,
    summarize_reasoning_recall,
)
from core.evaluation.semantic import compute_bert_score_detailed, compute_presentation_grounding

# ================= 8. Metrics Aggregation =================
def aggregate_clinical_evaluation_metrics(
    records: List[Dict[str, Any]],
    bertscore_model: str = DEFAULT_BERTSCORE_MODEL,
    allow_bertscore_download: bool = True,
    use_llm_judge: bool = False,
    judge_model: str = DEFAULT_LLM_JUDGE_MODEL,
    embedding_model: Optional[str] = None,
    judge_manager: Optional[LLMJudgeManager] = None,
    judge_cache_path: Optional[str] = None,
    judge_max_usd: Optional[float] = DEFAULT_JUDGE_MAX_USD,
    judge_base_url: str = OPENROUTER_BASE_URL,
    reasoning_recall_scorer: Optional[ReasoningRecallScorer] = None,
    compute_reasoning_recall: bool = True,
) -> Dict[str, Any]:
    """
    Aggregates label-aware (`POSITIVE` & `NEGATIVE`), semantic (BERTScore + Presentation Grounding
    + optional 4-Criteria Judge/Embeddings), lexical (ROUGE-L Recall + F1), and 3-part format metrics.
    """
    total = len(records)
    if total == 0:
        return {}

    # 1. Binary Confusion Matrix (POSITIVE vs NEGATIVE)
    pos_records = [r for r in records if r.get("clinical_label", "POSITIVE") == "POSITIVE"]
    neg_records = [r for r in records if r.get("clinical_label", "POSITIVE") == "NEGATIVE"]

    tp = sum(1 for r in pos_records if r["parsed"]["label_correct"])
    fn = len(pos_records) - tp
    tn = sum(1 for r in neg_records if r["parsed"]["label_correct"])
    fp = len(neg_records) - tn

    sensitivity = tp / max(1, len(pos_records)) if pos_records else 0.0
    specificity = tn / max(1, len(neg_records)) if neg_records else 0.0
    balanced_acc = (
        0.5 * (sensitivity + specificity)
        if (pos_records and neg_records)
        else (sensitivity if pos_records else specificity)
    )

    pos_ppv = tp / max(1, tp + fp) if (tp + fp) > 0 else 0.0
    pos_f1 = (2.0 * pos_ppv * sensitivity / (pos_ppv + sensitivity)) if (pos_ppv + sensitivity) > 0 else 0.0

    neg_npv = tn / max(1, tn + fn) if (tn + fn) > 0 else 0.0
    neg_f1 = (2.0 * neg_npv * specificity / (neg_npv + specificity)) if (neg_npv + specificity) > 0 else 0.0

    macro_f1 = (
        0.5 * (pos_f1 + neg_f1)
        if (pos_records and neg_records)
        else (pos_f1 if pos_records else neg_f1)
    )
    overall_label_acc = (tp + tn) / total
    explicit_rule_out_rate = (
        sum(1 for r in neg_records if r["parsed"].get("explicit_rule_out")) / len(neg_records)
        if neg_records else 0.0
    )

    # 2. Primary Semantic Similarity: BERTScore on Assessment & Confirmation prose
    pred_assessments = [r["parsed"]["assessment_text"] for r in records]
    ref_assessments = [r.get("assessment_and_confirmation") or parse_structured_3part_output(r.get("target_output", ""))["assessment_text"] for r in records]

    bs_detailed = compute_bert_score_detailed(
        pred_assessments,
        ref_assessments,
        model_type=bertscore_model,
        allow_download=allow_bertscore_download,
    )
    for idx, r in enumerate(records):
        r["bertscore"] = {
            "precision": bs_detailed["per_sample_precision"][idx],
            "recall": bs_detailed["per_sample_recall"][idx],
            "f1": bs_detailed["per_sample_f1"][idx],
        }

    # 3. Optional 4-Criteria Semantic Scoring (LLM Judge or Embedding Similarity)
    criteria_totals = defaultdict(float)
    run_4criteria = bool(use_llm_judge or embedding_model)
    active_judge_manager = judge_manager
    if use_llm_judge and active_judge_manager is None:
        active_judge_manager = LLMJudgeManager(
            judge_model=judge_model,
            max_usd=judge_max_usd,
            cache_path=judge_cache_path,
            base_url=judge_base_url,
        )
    for idx, r in enumerate(records):
        if run_4criteria:
            c_scores = score_four_clinical_criteria(
                pred_assessment=pred_assessments[idx],
                ref_assessment=ref_assessments[idx],
                target_disease=r.get("target_disease", ""),
                clinical_label=r.get("clinical_label", "POSITIVE"),
                label_correct=r["parsed"]["label_correct"],
                use_llm_judge=use_llm_judge,
                judge_model=judge_model,
                embedding_model=embedding_model,
                judge_manager=active_judge_manager,
                judge_cache_path=judge_cache_path,
                judge_max_usd=judge_max_usd,
                judge_base_url=judge_base_url,
            )
            r["semantic_4criteria"] = c_scores
            for k, v in c_scores.items():
                criteria_totals[k] += v

    semantic_4criteria_summary = (
        {k: round(criteria_totals[k] / total, 4) for k in list(FOUR_CRITERIA_KEYS) + ["overall_4criteria_score"]}
        if run_4criteria else None
    )
    llm_judge_stats = active_judge_manager.summary() if (use_llm_judge and active_judge_manager is not None) else None

    # 3b. Hybrid MedCaseReasoning-style Reasoning Recall (deterministic local default or Qwen judge)
    rr_summary: Optional[Dict[str, Any]] = None
    if compute_reasoning_recall:
        if all(isinstance(r.get("reasoning_recall"), dict) for r in records):
            rr_items = [r["reasoning_recall"] for r in records]
            rr_summary = summarize_reasoning_recall(rr_items)
        else:
            active_rr_scorer = reasoning_recall_scorer
            if active_rr_scorer is None:
                active_rr_scorer = ReasoningRecallScorer(
                    mode="local",
                    allow_embeddings=allow_bertscore_download,
                )
            rr_items, rr_summary = active_rr_scorer.score_batch(
                pred_assessments=pred_assessments,
                ref_assessments=ref_assessments,
                target_diseases=[r.get("target_disease", "") for r in records],
                clinical_labels=[r.get("clinical_label", "POSITIVE") for r in records],
            )
            for idx, r in enumerate(records):
                r["reasoning_recall"] = rr_items[idx]

    # 4. Differential & Grounding Aggregates
    disease_correct_cnt = sum(1 for r in records if r["parsed"]["disease_name_correct"])
    mean_prec = sum(r["parsed"]["disease_precision"] for r in records) / total
    mean_rec = sum(r["parsed"]["disease_recall"] for r in records) / total
    mean_f1 = sum(r["parsed"]["disease_f1"] for r in records) / total
    em_cnt = sum(1 for r in records if r["parsed"]["open_exact_match"] > 0)
    avg_hallucinations = sum(r["parsed"]["num_hallucinations"] for r in records) / total

    grounded_cnt = sum(1 for r in records if r["parsed"]["evidence_grounded_reasoning"])
    avg_pres_grounding = sum(r["parsed"]["presentation_grounding_score"] for r in records) / total
    fair_clinical_cnt = sum(1 for r in records if r["parsed"]["fair_clinical_success"])

    # 5. 3-Part Structure Adherence
    has_3part_cnt = sum(1 for r in records if r["parsed"]["has_3part_format"])
    disease_header_cnt = sum(1 for r in records if r["parsed"]["disease_in_header"])
    subtype_cnt = sum(1 for r in records if r["parsed"]["has_subtype"])
    format_and_label_cnt = sum(1 for r in records if r["parsed"]["strict_protocol_success"])

    # 6. Lexical Overlap (ROUGE-L Recall + ROUGE-L F1)
    r1_list = [r["rouge"]["rouge1"] for r in records]
    r2_list = [r["rouge"]["rouge2"] for r in records]
    rL_list = [r["rouge"]["rougeL"] for r in records]
    rL_rec_list = [r["rouge"].get("rougeL_recall", r["rouge"]["rougeL"]) for r in records]

    # 7. Per-Disease Breakdown (across all 17 diseases)
    disease_groups = defaultdict(list)
    for r in records:
        disease_groups[r["target_disease"]].append(r)

    per_disease = {}
    for dis, items in sorted(disease_groups.items()):
        n = len(items)
        d_pos = [it for it in items if it.get("clinical_label", "POSITIVE") == "POSITIVE"]
        d_neg = [it for it in items if it.get("clinical_label", "POSITIVE") == "NEGATIVE"]
        d_sens = sum(1 for it in d_pos if it["parsed"]["label_correct"]) / len(d_pos) if d_pos else None
        d_spec = sum(1 for it in d_neg if it["parsed"]["label_correct"]) / len(d_neg) if d_neg else None
        d_lbl_acc = sum(1 for it in items if it["parsed"]["label_correct"]) / n
        d_bs_rec = sum(it["bertscore"]["recall"] for it in items) / n
        d_bs_f1 = sum(it["bertscore"]["f1"] for it in items) / n
        d_rL_rec = sum(it["rouge"].get("rougeL_recall", it["rouge"]["rougeL"]) for it in items) / n
        d_rL = sum(it["rouge"]["rougeL"] for it in items) / n
        d_fair = sum(1 for it in items if it["parsed"]["fair_clinical_success"]) / n
        d_rr_vals = [it["reasoning_recall"]["reasoning_recall"] for it in items if isinstance(it.get("reasoning_recall"), dict)]
        d_rr_strict_vals = [it["reasoning_recall"]["strict_reasoning_recall"] for it in items if isinstance(it.get("reasoning_recall"), dict)]

        per_disease[dis] = {
            "total_samples": n,
            "positive_samples": len(d_pos),
            "negative_samples": len(d_neg),
            "label_accuracy": round(d_lbl_acc, 4),
            "positive_sensitivity": round(d_sens, 4) if d_sens is not None else None,
            "negative_specificity": round(d_spec, 4) if d_spec is not None else None,
            "bertscore_recall": round(d_bs_rec, 4),
            "bertscore_f1": round(d_bs_f1, 4),
            "reasoning_recall": round(sum(d_rr_vals) / len(d_rr_vals), 4) if d_rr_vals else None,
            "strict_reasoning_recall": round(sum(d_rr_strict_vals) / len(d_rr_strict_vals), 4) if d_rr_strict_vals else None,
            "mean_rougeL_recall": round(d_rL_rec, 4),
            "mean_rougeL": round(d_rL, 4),
            "fair_clinical_success_rate": round(d_fair, 4),
            # Backward-compatible keys
            "disease_name_accuracy": round(d_lbl_acc, 4),
            "open_diagnosis_precision": round(sum(it["parsed"]["disease_precision"] for it in items) / n, 4),
            "open_diagnosis_recall": round(sum(it["parsed"]["disease_recall"] for it in items) / n, 4),
            "open_diagnosis_f1": round(sum(it["parsed"]["disease_f1"] for it in items) / n, 4),
            "exact_match_rate": round(sum(1 for it in items if it["parsed"]["open_exact_match"] > 0) / n, 4),
            "strict_protocol_success_rate": round(sum(1 for it in items if it["parsed"]["strict_protocol_success"]) / n, 4),
        }

    result = {
        "total_evaluated": total,
        "label_distribution": {
            "positive_cases": len(pos_records),
            "negative_cases": len(neg_records),
        },
        "label_aware_diagnostics": {
            "overall_label_accuracy": round(overall_label_acc, 4),
            "balanced_accuracy": round(balanced_acc, 4),
            "macro_f1": round(macro_f1, 4),
            "positive_metrics": {
                "support": len(pos_records),
                "true_positives": tp,
                "false_negatives": fn,
                "sensitivity_recall": round(sensitivity, 4),
                "precision_ppv": round(pos_ppv, 4),
                "f1": round(pos_f1, 4),
            },
            "negative_metrics": {
                "support": len(neg_records),
                "true_negatives": tn,
                "false_positives": fp,
                "specificity_rule_out_accuracy": round(specificity, 4),
                "explicit_rule_out_rate": round(explicit_rule_out_rate, 4),
                "precision_npv": round(neg_npv, 4),
                "f1": round(neg_f1, 4),
            },
        },
        "semantic_evaluation": {
            "bertscore_backend": bs_detailed["backend"],
            "bertscore_precision": bs_detailed["bertscore_precision"],
            "bertscore_recall": bs_detailed["bertscore_recall"],
            "bertscore_f1": bs_detailed["bertscore_f1"],
            "presentation_grounding_score": round(avg_pres_grounding, 4),
            "evidence_grounded_reasoning_rate": round(grounded_cnt / total, 4),
            "reasoning_recall": rr_summary["mean_reasoning_recall"] if rr_summary is not None else None,
            "strict_reasoning_recall": rr_summary["mean_strict_reasoning_recall"] if rr_summary is not None else None,
            "reasoning_recall_backend": rr_summary["backend"] if rr_summary is not None else None,
            "reasoning_recall_details": rr_summary,
            "four_criteria_scores": semantic_4criteria_summary,
            "llm_judge_stats": llm_judge_stats,
        },
        "clinical_semantic_evaluation": {
            "overall_label_accuracy": round(overall_label_acc, 4),
            "balanced_accuracy": round(balanced_acc, 4),
            "macro_f1": round(macro_f1, 4),
            "positive_sensitivity": round(sensitivity, 4),
            "negative_specificity": round(specificity, 4),
            "disease_name_accuracy": round(disease_correct_cnt / total, 4),
            "open_diagnosis_recall": round(mean_rec, 4),
            "open_diagnosis_precision": round(mean_prec, 4),
            "open_diagnosis_f1": round(mean_f1, 4),
            "open_diagnosis_exact_match_rate": round(em_cnt / total, 4),
            "avg_hallucinations_per_case": round(avg_hallucinations, 2),
            "evidence_grounded_reasoning_rate": round(grounded_cnt / total, 4),
            "presentation_grounding_score": round(avg_pres_grounding, 4),
            "fair_clinical_success_rate": round(fair_clinical_cnt / total, 4),
            "fair_clinical_success_count": fair_clinical_cnt,
            # Legacy compatibility keys
            "positive_determination_accuracy": round(overall_label_acc, 4),
            "avg_clinical_claim_coverage": round(avg_pres_grounding, 4),
        },
        "protocol_adherence": {
            "three_part_format_rate": round(has_3part_cnt / total, 4),
            "disease_in_header_rate": round(disease_header_cnt / total, 4),
            "subtype_identification_rate": round(subtype_cnt / total, 4),
            "format_and_label_success_rate": round(format_and_label_cnt / total, 4),
            "format_and_label_success_count": format_and_label_cnt,
            # Legacy compatibility keys
            "strict_structured_reasoning_rate": round(has_3part_cnt / total, 4),
            "strict_determination_rate": round(overall_label_acc, 4),
            "strict_protocol_success_rate": round(format_and_label_cnt / total, 4),
            "strict_protocol_success_count": format_and_label_cnt,
        },
        "lexical_overlap": {
            "mean_rougeL_recall": round(sum(rL_rec_list) / total, 4),
            "mean_rougeL": round(sum(rL_list) / total, 4),
            "mean_rouge1": round(sum(r1_list) / total, 4),
            "mean_rouge2": round(sum(r2_list) / total, 4),
        },
        "per_disease_breakdown": per_disease,
    }
    return result


# ================= 9. Head-to-Head Comparative Analytics =================
def compute_model_comparison(
    base_metrics: Dict[str, Any],
    ft_metrics: Dict[str, Any],
    base_records: List[Dict[str, Any]],
    ft_records: List[Dict[str, Any]],
) -> Dict[str, Any]:
    total = len(base_records)

    def get_delta_entry(b_val: float, ft_val: float) -> Dict[str, Any]:
        diff = ft_val - b_val
        rel_change = (diff / b_val * 100.0) if b_val > 0 else 0.0
        return {
            "base": b_val,
            "fine_tuned": ft_val,
            "delta": round(diff, 4),
            "relative_change_pct": round(rel_change, 2),
        }

    b_lad = base_metrics["label_aware_diagnostics"]
    f_lad = ft_metrics["label_aware_diagnostics"]
    b_sem = base_metrics["semantic_evaluation"]
    f_sem = ft_metrics["semantic_evaluation"]
    b_clin = base_metrics["clinical_semantic_evaluation"]
    f_clin = ft_metrics["clinical_semantic_evaluation"]

    # Track 1: Label-Aware Diagnostic Adjudication (POSITIVE & NEGATIVE)
    clinical_metrics = {
        "POSITIVE Sensitivity / Recall": get_delta_entry(
            b_lad["positive_metrics"]["sensitivity_recall"],
            f_lad["positive_metrics"]["sensitivity_recall"],
        ),
        "NEGATIVE Specificity / Rule-Out Accuracy": get_delta_entry(
            b_lad["negative_metrics"]["specificity_rule_out_accuracy"],
            f_lad["negative_metrics"]["specificity_rule_out_accuracy"],
        ),
        "Balanced Accuracy (POS + NEG)": get_delta_entry(
            b_lad["balanced_accuracy"],
            f_lad["balanced_accuracy"],
        ),
        "Binary Macro-F1 (POS + NEG)": get_delta_entry(
            b_lad["macro_f1"],
            f_lad["macro_f1"],
        ),
        "POSITIVE F1-Score": get_delta_entry(
            b_lad["positive_metrics"]["f1"],
            f_lad["positive_metrics"]["f1"],
        ),
        "NEGATIVE F1-Score": get_delta_entry(
            b_lad["negative_metrics"]["f1"],
            f_lad["negative_metrics"]["f1"],
        ),
        "Clinical Adjudication Success Rate": get_delta_entry(
            b_clin["fair_clinical_success_rate"],
            f_clin["fair_clinical_success_rate"],
        ),
    }

    # Track 2: Semantic Evaluation (BERTScore & Presentation Grounding)
    semantic_metrics = {
        "BERTScore Recall (Length-Fair Primary)": get_delta_entry(
            b_sem["bertscore_recall"],
            f_sem["bertscore_recall"],
        ),
        "BERTScore F1": get_delta_entry(
            b_sem["bertscore_f1"],
            f_sem["bertscore_f1"],
        ),
        "BERTScore Precision": get_delta_entry(
            b_sem["bertscore_precision"],
            f_sem["bertscore_precision"],
        ),
        "Semantic Presentation Grounding": get_delta_entry(
            b_sem["presentation_grounding_score"],
            f_sem["presentation_grounding_score"],
        ),
    }
    if b_sem.get("reasoning_recall") is not None and f_sem.get("reasoning_recall") is not None:
        semantic_metrics["Reasoning Recall (Clinical Steps)"] = get_delta_entry(
            b_sem["reasoning_recall"],
            f_sem["reasoning_recall"],
        )
    if b_sem.get("strict_reasoning_recall") is not None and f_sem.get("strict_reasoning_recall") is not None:
        semantic_metrics["Strict Reasoning Recall"] = get_delta_entry(
            b_sem["strict_reasoning_recall"],
            f_sem["strict_reasoning_recall"],
        )
    if b_sem.get("four_criteria_scores") and f_sem.get("four_criteria_scores"):
        for ck in FOUR_CRITERIA_KEYS:
            label_title = f"4-Criteria: {ck.replace('_', ' ').title()}"
            semantic_metrics[label_title] = get_delta_entry(
                b_sem["four_criteria_scores"][ck],
                f_sem["four_criteria_scores"][ck],
            )

    # Track 3: 3-Part Format & Lexical Overlap (ROUGE-L Recall + F1)
    protocol_metrics = {
        "3-Part Output Structure Compliance": get_delta_entry(
            base_metrics["protocol_adherence"]["three_part_format_rate"],
            ft_metrics["protocol_adherence"]["three_part_format_rate"],
        ),
        "Target Disease Header Match": get_delta_entry(
            base_metrics["protocol_adherence"]["disease_in_header_rate"],
            ft_metrics["protocol_adherence"]["disease_in_header_rate"],
        ),
        "Etiologic Subtype Mention": get_delta_entry(
            base_metrics["protocol_adherence"]["subtype_identification_rate"],
            ft_metrics["protocol_adherence"]["subtype_identification_rate"],
        ),
        "Joint 3-Part Format + Label Success": get_delta_entry(
            base_metrics["protocol_adherence"]["format_and_label_success_rate"],
            ft_metrics["protocol_adherence"]["format_and_label_success_rate"],
        ),
    }

    lexical_metrics = {
        "ROUGE-L Recall (Length-Fair)": get_delta_entry(
            base_metrics["lexical_overlap"]["mean_rougeL_recall"],
            ft_metrics["lexical_overlap"]["mean_rougeL_recall"],
        ),
        "ROUGE-L F1": get_delta_entry(
            base_metrics["lexical_overlap"]["mean_rougeL"],
            ft_metrics["lexical_overlap"]["mean_rougeL"],
        ),
        "ROUGE-1 F1": get_delta_entry(
            base_metrics["lexical_overlap"]["mean_rouge1"],
            ft_metrics["lexical_overlap"]["mean_rouge1"],
        ),
        "ROUGE-2 F1": get_delta_entry(
            base_metrics["lexical_overlap"]["mean_rouge2"],
            ft_metrics["lexical_overlap"]["mean_rouge2"],
        ),
    }

    clin_improved, clin_retained, clin_regressed, clin_both_err = [], [], [], []
    prot_improved, prot_retained, prot_regressed, prot_both_err = [], [], [], []
    merged_cases = []

    for b_rec, ft_rec in zip(base_records, ft_records):
        b_ok = b_rec["parsed"]["fair_clinical_success"]
        ft_ok = ft_rec["parsed"]["fair_clinical_success"]

        b_prot = b_rec["parsed"]["strict_protocol_success"]
        ft_prot = ft_rec["parsed"]["strict_protocol_success"]

        if not b_ok and ft_ok:
            clin_trans = "CLINICAL_IMPROVED"
            clin_improved.append(ft_rec["pair_id"])
        elif b_ok and ft_ok:
            clin_trans = "CLINICAL_RETAINED"
            clin_retained.append(ft_rec["pair_id"])
        elif b_ok and not ft_ok:
            clin_trans = "CLINICAL_REGRESSED"
            clin_regressed.append(ft_rec["pair_id"])
        else:
            clin_trans = "CLINICAL_BOTH_INCORRECT"
            clin_both_err.append(ft_rec["pair_id"])

        if not b_prot and ft_prot:
            prot_trans = "FT_IMPROVED"
            prot_improved.append(ft_rec["pair_id"])
        elif b_prot and ft_prot:
            prot_trans = "BOTH_CORRECT"
            prot_retained.append(ft_rec["pair_id"])
        elif b_prot and not ft_prot:
            prot_trans = "FT_REGRESSED"
            prot_regressed.append(ft_rec["pair_id"])
        else:
            prot_trans = "BOTH_INCORRECT"
            prot_both_err.append(ft_rec["pair_id"])

        merged_cases.append({
            "pair_id": ft_rec["pair_id"],
            "case_id": ft_rec.get("case_id", ""),
            "target_disease": ft_rec["target_disease"],
            "clinical_label": ft_rec.get("clinical_label", "POSITIVE"),
            "clinical_transition": clin_trans,
            "transition": prot_trans,
            "base_predicted_label": b_rec["parsed"]["predicted_label"],
            "ft_predicted_label": ft_rec["parsed"]["predicted_label"],
            "base_label_correct": b_rec["parsed"]["label_correct"],
            "ft_label_correct": ft_rec["parsed"]["label_correct"],
            "base_bertscore": b_rec.get("bertscore", {}),
            "ft_bertscore": ft_rec.get("bertscore", {}),
            "base_reasoning_recall": b_rec.get("reasoning_recall", {}),
            "ft_reasoning_recall": ft_rec.get("reasoning_recall", {}),
            "base_presentation_grounding": b_rec["parsed"]["presentation_grounding_score"],
            "ft_presentation_grounding": ft_rec["parsed"]["presentation_grounding_score"],
            "base_rouge": b_rec["rouge"],
            "ft_rouge": ft_rec["rouge"],
            "prompt": ft_rec.get("prompt", ""),
            "base_generated_text": b_rec.get("generated_text", ""),
            "ft_generated_text": ft_rec.get("generated_text", ""),
            "target_output": ft_rec.get("target_output", ""),
        })

    net_clinical_gain = len(clin_improved) - len(clin_regressed)
    net_diagnostic_gain = len(prot_improved) - len(prot_regressed)

    all_diseases = sorted(set(
        list(base_metrics.get("per_disease_breakdown", {}).keys())
        + list(ft_metrics.get("per_disease_breakdown", {}).keys())
    ))
    per_disease_comp = {}
    for dis in all_diseases:
        b_d = base_metrics.get("per_disease_breakdown", {}).get(dis, {})
        ft_d = ft_metrics.get("per_disease_breakdown", {}).get(dis, {})
        per_disease_comp[dis] = {
            "samples": ft_d.get("total_samples", b_d.get("total_samples", 0)),
            "positive_samples": ft_d.get("positive_samples", 0),
            "negative_samples": ft_d.get("negative_samples", 0),
            "base_label_acc": b_d.get("label_accuracy", 0.0),
            "ft_label_acc": ft_d.get("label_accuracy", 0.0),
            "base_bertscore_recall": b_d.get("bertscore_recall", 0.0),
            "ft_bertscore_recall": ft_d.get("bertscore_recall", 0.0),
            "base_bertscore_f1": b_d.get("bertscore_f1", 0.0),
            "ft_bertscore_f1": ft_d.get("bertscore_f1", 0.0),
            "base_reasoning_recall": b_d.get("reasoning_recall"),
            "ft_reasoning_recall": ft_d.get("reasoning_recall"),
            "ft_rougeL_recall": ft_d.get("mean_rougeL_recall", 0.0),
            "ft_rougeL": ft_d.get("mean_rougeL", 0.0),
        }

    return {
        "total_evaluated": total,
        "clinical_metrics": clinical_metrics,
        "semantic_metrics": semantic_metrics,
        "protocol_metrics": protocol_metrics,
        "reasoning_text_deltas": lexical_metrics,
        "case_transitions": {
            "clinical_improved_count": len(clin_improved),
            "clinical_retained_count": len(clin_retained),
            "clinical_regressed_count": len(clin_regressed),
            "clinical_both_incorrect_count": len(clin_both_err),
            "net_clinical_gain": net_clinical_gain,
            "net_clinical_gain_pct": round((net_clinical_gain / max(1, total)) * 100.0, 2),
            "ft_improved_count": len(prot_improved),
            "both_correct_count": len(prot_retained),
            "ft_regressed_count": len(prot_regressed),
            "both_incorrect_count": len(prot_both_err),
            "net_diagnostic_gain": net_diagnostic_gain,
            "net_diagnostic_gain_pct": round((net_diagnostic_gain / max(1, total)) * 100.0, 2),
        },
        "per_disease_comparison": per_disease_comp,
        "merged_cases": merged_cases,
    }


# ================= 10. Formatted Report Presentation =================
def print_comparison_report(comparison: Dict[str, Any]):
    print("\n" + "=" * 98)
    print(" CLINICAL LLM EVALUATION REPORT: BASE MODEL vs FINE-TUNED (QLoRA)")
    print(" Label-Aware Adjudication (POSITIVE / NEGATIVE) & Semantic Assessment across 17 Diseases")
    print("=" * 98)

    print("\n[TRACK 1] LABEL-AWARE DIAGNOSTIC ADJUDICATION (POSITIVE Sensitivity & NEGATIVE Specificity)")
    print(f"{'Evaluation Dimension':<48} | {'Base Model':<11} | {'Fine-Tuned':<11} | {'Delta':<10} | {'Rel. Gain'}")
    print("-" * 98)
    for dim, v in comparison["clinical_metrics"].items():
        sign = "+" if v["delta"] >= 0 else ""
        print(
            f"{dim:<48} | {v['base'] * 100:>9.2f}% | {v['fine_tuned'] * 100:>9.2f}% | "
            f"{sign}{v['delta'] * 100:>8.2f}% | {sign}{v['relative_change_pct']:>8.2f}%"
        )

    print("\n" + "-" * 98)
    print("[TRACK 2] PRIMARY SEMANTIC SIMILARITY (BERTScore & Clinical Grounding)")
    print(f"{'Semantic Metric':<48} | {'Base Model':<11} | {'Fine-Tuned':<11} | {'Delta':<10} | {'Rel. Gain'}")
    print("-" * 98)
    for dim, v in comparison["semantic_metrics"].items():
        sign = "+" if v["delta"] >= 0 else ""
        print(
            f"{dim:<48} | {v['base']:>11.4f} | {v['fine_tuned']:>11.4f} | "
            f"{sign}{v['delta']:>9.4f} | {sign}{v['relative_change_pct']:>8.2f}%"
        )

    print("\n" + "-" * 98)
    print("[TRACK 3] 3-PART OUTPUT FORMAT & LEXICAL OVERLAP (ROUGE-L Recall & F1)")
    print(f"{'Metric':<48} | {'Base Model':<11} | {'Fine-Tuned':<11} | {'Delta':<10} | {'Rel. Gain'}")
    print("-" * 98)
    for dim, v in comparison["protocol_metrics"].items():
        sign = "+" if v["delta"] >= 0 else ""
        print(
            f"{dim:<48} | {v['base'] * 100:>9.2f}% | {v['fine_tuned'] * 100:>9.2f}% | "
            f"{sign}{v['delta'] * 100:>8.2f}% | {sign}{v['relative_change_pct']:>8.2f}%"
        )
    for r_k, r_v in comparison["reasoning_text_deltas"].items():
        sign = "+" if r_v["delta"] >= 0 else ""
        print(
            f"{r_k:<48} | {r_v['base']:>11.4f} | {r_v['fine_tuned']:>11.4f} | "
            f"{sign}{r_v['delta']:>9.4f} | {sign}{r_v['relative_change_pct']:>8.2f}%"
        )

    trans = comparison["case_transitions"]
    tot = max(1, comparison["total_evaluated"])
    print("\n" + "-" * 98)
    print(" CASE-LEVEL CLINICAL ADJUDICATION TRANSITIONS")
    print("-" * 98)
    print(f"  - Fine-Tuned Corrected Base (Wins)    : {trans['clinical_improved_count']:>4} ({trans['clinical_improved_count'] / tot * 100:.1f}%)")
    print(f"  - Both Models Clinically Succeeded    : {trans['clinical_retained_count']:>4} ({trans['clinical_retained_count'] / tot * 100:.1f}%)")
    print(f"  - Base Succeeded, Fine-Tuned Erred    : {trans['clinical_regressed_count']:>4} ({trans['clinical_regressed_count'] / tot * 100:.1f}%)")
    print(f"  - Both Models Erred                   : {trans['clinical_both_incorrect_count']:>4} ({trans['clinical_both_incorrect_count'] / tot * 100:.1f}%)")
    print(f"  >>> Net Clinical Diagnostic Gain      : {trans['net_clinical_gain']:+d} cases ({trans['net_clinical_gain_pct']:+.2f}%)")

    print("\n" + "-" * 98)
    print(
        f"{'Target Disease':<20} | {'N (P/N)':<11} | {'Base Acc':<9} | {'FT Acc':<9} | "
        f"{'Base BS-R':<9} | {'FT BS-R':<9} | {'FT BS-F1':<9} | {'FT RG-LR'}"
    )
    print("-" * 98)
    for dis, s in comparison["per_disease_comparison"].items():
        n_str = f"{s['samples']} ({s['positive_samples']}/{s['negative_samples']})"
        print(
            f"{dis[:20]:<20} | {n_str:<11} | "
            f"{s['base_label_acc'] * 100:>8.1f}% | {s['ft_label_acc'] * 100:>8.1f}% | "
            f"{s['base_bertscore_recall']:>9.4f} | {s['ft_bertscore_recall']:>9.4f} | "
            f"{s['ft_bertscore_f1']:>9.4f} | {s['ft_rougeL_recall']:>8.4f}"
        )
    print("=" * 98 + "\n")


