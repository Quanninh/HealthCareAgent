"""CLI entrypoint for Hybrid LightRAG + SFT evaluation."""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.evaluation.runner import run_evaluation_cli


def main() -> None:
    run_evaluation_cli(
        description="Hybrid LightRAG + SFT Label-Aware & Semantic Clinical Evaluation on 17 Infectious Diseases",
        default_output_dir="./eval_results/lightrag_hybrid",
        default_report_dir="./output/lightrag_hybrid",
        default_include_candidate_hint=True,
    )


if __name__ == "__main__":
    main()
