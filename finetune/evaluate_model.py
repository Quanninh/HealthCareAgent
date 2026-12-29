"""CLI entrypoint and public evaluation exports (No-RAG default)."""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import DEFAULT_BERTSCORE_MODEL
from core.diseases import (
    DISEASE_ALIASES,
    LEGACY_DISEASE_ALIASES,
    check_disease_match,
    get_disease_aliases,
    normalize_disease_name,
)
from core.evaluation.aggregator import (
    aggregate_clinical_evaluation_metrics,
    compute_model_comparison,
    print_comparison_report,
)
from core.evaluation.clinical_parser import (
    adjudicate_target_label,
    evaluate_open_differential_diagnosis,
    extract_predicted_positive_diseases,
    is_target_disease_negated,
    parse_clinical_response,
    parse_structured_3part_output,
    score_four_clinical_criteria,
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
from core.evaluation.reporter import generate_eval_report
from core.evaluation.runner import evaluate_model_on_cases, run_evaluation_cli
from core.evaluation.semantic import (
    compute_bert_score_detailed,
    compute_presentation_grounding,
)
from core.prompts import format_prompt


def main() -> None:
    run_evaluation_cli(
        description="Label-Aware & Semantic Clinical Evaluation on 17 Infectious Diseases (Base vs. Fine-Tuned)",
        default_output_dir="./eval_results",
        default_report_dir="./output",
        default_include_candidate_hint=False,
    )


if __name__ == "__main__":
    main()
