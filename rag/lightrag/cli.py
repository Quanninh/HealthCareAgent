"""Clean CLI entrypoint for LightRAG clinical indexing and benchmark evaluation."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from core.config import DEFAULT_KB_FILE, DEFAULT_TEST_FILE
from rag.lightrag.evaluator import evaluate_benchmark
from rag.lightrag.indexer import (
    DEFAULT_LIGHTRAG_WORKING_DIR,
    build_lightrag_index,
    load_existing_rag,
    load_rag_knowledge_base,
    load_test_benchmark,
)
from rag.lightrag.model_manager import (
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_JUDGE_MODEL,
    DEFAULT_LLM_MODEL,
    SequentialModelManager,
)


async def main() -> None:
    parser = argparse.ArgumentParser(description="LightRAG Clinical Indexing & Benchmark Evaluation")
    parser.add_argument("--mode", type=str, choices=["index", "evaluate", "all"], default="evaluate")
    parser.add_argument("--num_samples", type=int, default=-1)
    parser.add_argument("--working_dir", type=str, default=str(DEFAULT_LIGHTRAG_WORKING_DIR))
    parser.add_argument("--kb_file", type=str, default=str(DEFAULT_KB_FILE))
    parser.add_argument("--queries_file", type=str, default=str(DEFAULT_TEST_FILE))
    parser.add_argument("--output_dir", type=str, default="output")
    parser.add_argument("--query_mode", type=str, choices=["hybrid", "mix", "local", "global", "naive"], default="mix")
    parser.add_argument("--llm_model", type=str, default=DEFAULT_LLM_MODEL)
    parser.add_argument("--judge_model", type=str, default=DEFAULT_JUDGE_MODEL)
    parser.add_argument("--embedding_model", type=str, default=DEFAULT_EMBEDDING_MODEL)
    parser.add_argument("--use_4bit", action="store_true")
    parser.add_argument("--run_tag", type=str, default="")
    parser.add_argument("--positive_only", action="store_true")
    args, _ = parser.parse_known_args()

    kb_dir = Path(args.working_dir)
    manager = SequentialModelManager(
        llm_model=args.llm_model,
        judge_model=args.judge_model,
        embedding_model=args.embedding_model,
        use_4bit=args.use_4bit,
    )

    if args.mode in ("index", "all"):
        cases_for_index = load_rag_knowledge_base(Path(args.kb_file))
        await build_lightrag_index(cases_for_index, model_manager=manager, working_dir=kb_dir)
        if args.mode == "index":
            return

    if args.mode in ("evaluate", "all"):
        rag = await load_existing_rag(model_manager=manager, working_dir=kb_dir)
        try:
            benchmark_cases = load_test_benchmark(Path(args.queries_file), positive_only=args.positive_only)
            await evaluate_benchmark(
                stage="rag_benchmark",
                rag=rag,
                cases=benchmark_cases,
                model_manager=manager,
                num_samples=args.num_samples,
                output_dir=Path(args.output_dir),
                working_dir=kb_dir,
                query_mode=args.query_mode,
                run_tag=args.run_tag,
            )
        finally:
            if hasattr(rag, "finalize_storages"):
                await rag.finalize_storages()


if __name__ == "__main__":
    asyncio.run(main())
