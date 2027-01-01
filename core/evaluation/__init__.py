"""Unified clinical evaluation subpackage (lexical, semantic, clinical parser, aggregator, reporter, runner)."""

from core.evaluation.aggregator import (
    aggregate_clinical_evaluation_metrics,
    compute_model_comparison,
    print_comparison_report,
)
from core.evaluation.clinical_parser import (
    FOUR_CRITERIA_KEYS,
    LLMJudgeManager,
    adjudicate_target_label,
    estimate_llm_judge_cost_usd,
    evaluate_open_differential_diagnosis,
    extract_predicted_positive_diseases,
    is_target_disease_negated,
    parse_clinical_response,
    parse_structured_3part_output,
    score_four_clinical_criteria,
)
from core.evaluation.json_validator import (
    check_epistemic_grounding,
    compute_diagnosis_overlap,
    context_mentions_any_diagnosis,
    extract_working_diagnoses,
    normalize_diagnosis_text,
    normalize_for_quote_match,
    validate_clinical_json,
)
from core.evaluation.lexical import (
    compute_bleu_scores,
    compute_exact_match,
    compute_lcs,
    compute_rouge_l_stats,
    compute_rouge_n_stats,
    compute_rouge_scores,
    compute_token_f1,
    normalize_text_for_eval,
)
from core.evaluation.reasoning_recall import (
    DEFAULT_REASONING_RECALL_EMBEDDING_MODEL,
    DEFAULT_REASONING_RECALL_JUDGE_MODEL,
    REASONING_FACETS,
    ReasoningRecallScorer,
    extract_local_reasoning_steps,
    summarize_reasoning_recall,
)
from core.evaluation.reporter import (
    generate_eval_report,
    render_comparison_markdown,
    render_single_model_markdown,
)
from core.evaluation.runner import (
    build_eval_arg_parser,
    evaluate_model_on_cases,
    run_evaluation_cli,
)
from core.evaluation.semantic import (
    compute_bert_score_detailed,
    compute_presentation_grounding,
)

__all__ = [
    "aggregate_clinical_evaluation_metrics",
    "compute_model_comparison",
    "print_comparison_report",
    "FOUR_CRITERIA_KEYS",
    "LLMJudgeManager",
    "adjudicate_target_label",
    "estimate_llm_judge_cost_usd",
    "evaluate_open_differential_diagnosis",
    "extract_predicted_positive_diseases",
    "is_target_disease_negated",
    "parse_clinical_response",
    "parse_structured_3part_output",
    "score_four_clinical_criteria",
    "compute_bleu_scores",
    "compute_exact_match",
    "compute_lcs",
    "compute_rouge_l_stats",
    "compute_rouge_n_stats",
    "compute_rouge_scores",
    "compute_token_f1",
    "normalize_text_for_eval",
    "DEFAULT_REASONING_RECALL_EMBEDDING_MODEL",
    "DEFAULT_REASONING_RECALL_JUDGE_MODEL",
    "REASONING_FACETS",
    "ReasoningRecallScorer",
    "extract_local_reasoning_steps",
    "summarize_reasoning_recall",
    "generate_eval_report",
    "render_comparison_markdown",
    "render_single_model_markdown",
    "build_eval_arg_parser",
    "evaluate_model_on_cases",
    "run_evaluation_cli",
    "compute_bert_score_detailed",
    "compute_presentation_grounding",
]
