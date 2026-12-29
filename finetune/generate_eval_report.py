"""Backwards-compatible CLI & module wrapper for `core.evaluation.reporter`."""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.evaluation.reporter import (
    generate_eval_report,
    main,
    render_comparison_markdown,
    render_single_model_markdown,
)

__all__ = [
    "generate_eval_report",
    "render_comparison_markdown",
    "render_single_model_markdown",
    "main",
]

if __name__ == "__main__":
    main()
