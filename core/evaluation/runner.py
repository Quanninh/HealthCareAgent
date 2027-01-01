"""Unified evaluation engine for Base, SFT, RAFT, DPO, and LightRAG hybrid runs."""

import argparse
import gc
import json
import os
import random
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from core.config import (
    DEFAULT_BERTSCORE_MODEL,
    DEFAULT_JUDGE_MAX_USD,
    DEFAULT_LLM_JUDGE_MODEL,
    DEFAULT_SOAP_DIR,
    DEFAULT_TEST_FILE,
    OPENROUTER_BASE_URL,
    load_hf_token,
    load_openrouter_api_key,
)
from core.dataset import load_cases_from_source
from core.evaluation.aggregator import (
    aggregate_clinical_evaluation_metrics,
    compute_model_comparison,
    print_comparison_report,
)
from core.evaluation.clinical_parser import (
    LLMJudgeManager,
    parse_clinical_response,
    parse_structured_3part_output,
)
from core.evaluation.lexical import compute_rouge_scores
from core.evaluation.reasoning_recall import (
    DEFAULT_REASONING_RECALL_JUDGE_MODEL,
    ReasoningRecallScorer,
    summarize_reasoning_recall,
)
from core.evaluation.reporter import generate_eval_report
from core.modeling import build_4bit_bnb_config
from core.prompts import DEFAULT_SYSTEM_PROMPT, format_prompt
from core.retriever import ContextRetriever, LightRAGRetrieverAdapter, NullRetriever

DEFAULT_LIGHTRAG_WORKING_DIR = "lightrag_rag_kb_wd"
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def evaluate_model_on_cases(
    model,
    tokenizer,
    test_cases: List[Dict[str, Any]],
    max_new_tokens: int = 512,
    temperature: float = 0.0,
    model_tag: str = "Model",
    include_candidate_hint: bool = False,
    bertscore_model: str = DEFAULT_BERTSCORE_MODEL,
    use_llm_judge: bool = False,
    judge_model: str = DEFAULT_LLM_JUDGE_MODEL,
    embedding_model: Optional[str] = None,
    retrieved_contexts: Optional[Dict[str, str]] = None,
    judge_manager: Optional[LLMJudgeManager] = None,
    judge_cache_path: Optional[str] = None,
    judge_max_usd: Optional[float] = DEFAULT_JUDGE_MAX_USD,
    judge_base_url: str = OPENROUTER_BASE_URL,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    import torch

    print(f"\n>>> Running Inference for [{model_tag}] on {len(test_cases)} cases...")
    eval_records = []

    for idx, item in enumerate(test_cases, 1):
        pair_id = str(item.get("pair_id", f"sample_{idx}"))
        target_disease = item.get("target_disease", "")
        clinical_label = item.get("clinical_label", "POSITIVE")
        target_output = item.get("target_output") or item.get("ground_truth_reasoning", "")
        ref_assessment = (
            item.get("assessment_and_confirmation")
            or parse_structured_3part_output(target_output)["assessment_text"]
        )
        clinical_presentation = item.get("clinical_presentation", "")
        claims = item.get("claims", [])
        retrieved_ctx = retrieved_contexts.get(pair_id) if retrieved_contexts is not None else None

        prompt_str = format_prompt(
            candidate_disease=target_disease,
            claims=claims,
            clinical_presentation=clinical_presentation,
            include_candidate_hint=include_candidate_hint,
            retrieved_context=retrieved_ctx,
        )
        messages = [
            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
            {"role": "user", "content": prompt_str},
        ]
        formatted_prompt = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )

        device = model.device if hasattr(model, "device") else "cpu"
        inputs = tokenizer(formatted_prompt, return_tensors="pt").to(device)
        gen_kwargs = {
            "max_new_tokens": max_new_tokens,
            "do_sample": temperature > 0.0,
            "pad_token_id": tokenizer.eos_token_id,
        }
        if temperature > 0.0:
            gen_kwargs["temperature"] = temperature
            gen_kwargs["top_p"] = 0.9

        with torch.no_grad():
            outputs = model.generate(**inputs, **gen_kwargs)

        generated_tokens = outputs[0][inputs["input_ids"].shape[1]:]
        generated_text = tokenizer.decode(generated_tokens, skip_special_tokens=True).strip()

        parsed = parse_clinical_response(
            generated_text,
            target_disease=target_disease,
            claims=claims,
            clinical_label=clinical_label,
            clinical_presentation=clinical_presentation,
        )
        rouge = compute_rouge_scores(parsed["assessment_text"], ref_assessment)

        eval_records.append({
            "pair_id": pair_id,
            "case_id": item.get("case_id", ""),
            "target_disease": target_disease,
            "clinical_label": clinical_label,
            "prompt": prompt_str,
            "generated_text": generated_text,
            "assessment_and_confirmation": ref_assessment,
            "target_output": target_output,
            "ground_truth_reasoning": target_output,
            "retrieved_context_chars": len(retrieved_ctx) if retrieved_ctx else 0,
            "parsed": parsed,
            "rouge": rouge,
        })

        if idx % 10 == 0 or idx == len(test_cases):
            print(f"    [{model_tag}] Processed {idx}/{len(test_cases)} cases...")

    metrics = aggregate_clinical_evaluation_metrics(
        eval_records,
        bertscore_model=bertscore_model,
        use_llm_judge=use_llm_judge,
        judge_model=judge_model,
        embedding_model=embedding_model,
        judge_manager=judge_manager,
        judge_cache_path=judge_cache_path,
        judge_max_usd=judge_max_usd,
        judge_base_url=judge_base_url,
    )
    return eval_records, metrics


def _log_eval_to_wandb(
    args: argparse.Namespace,
    run_metadata: Dict[str, Any],
    payload: Dict[str, Any],
    include_candidate_hint: bool,
) -> None:
    """Optionally log evaluation summary metrics and per-disease table to W&B."""
    if not getattr(args, "wandb_log", False):
        return
    try:
        import wandb

        tags = [t.strip() for t in args.wandb_tags.split(",") if t.strip()] if args.wandb_tags else None
        model_tag = (args.base_model or "model").split("/")[-1]
        hint_tag = "hint" if include_candidate_hint else "nohint"
        run_name = args.wandb_run_name or f"eval_{args.eval_mode}_{model_tag}_{hint_tag}"

        run = wandb.init(
            entity=args.wandb_entity,
            project=args.wandb_project,
            name=run_name,
            tags=tags,
            config={**run_metadata, "include_candidate_hint": include_candidate_hint},
            job_type="eval",
        )

        def _extract_model_scalars(prefix: str, m: Dict[str, Any]) -> Dict[str, float]:
            out: Dict[str, float] = {}

            def _put(key: str, val: Any) -> None:
                if val is not None:
                    try:
                        out[f"{prefix}/{key}"] = float(val)
                    except (TypeError, ValueError):
                        pass

            lad = m.get("label_aware_diagnostics", {}) or {}
            pos_m = lad.get("positive_metrics", {}) or {}
            neg_m = lad.get("negative_metrics", {}) or {}
            _put("balanced_accuracy", lad.get("balanced_accuracy"))
            _put("macro_f1", lad.get("macro_f1", lad.get("binary_macro_f1")))
            _put("overall_label_accuracy", lad.get("overall_label_accuracy"))
            _put("sensitivity_recall", pos_m.get("sensitivity_recall", lad.get("sensitivity_recall")))
            _put("specificity_rule_out", neg_m.get("specificity_rule_out_accuracy", lad.get("specificity_rule_out")))
            _put("positive_f1", pos_m.get("f1", lad.get("positive_f1")))
            _put("negative_f1", neg_m.get("f1", lad.get("negative_f1")))
            _put("ppv_precision", pos_m.get("precision_ppv", lad.get("ppv_precision")))
            _put("npv", neg_m.get("precision_npv", lad.get("npv")))

            sem = m.get("semantic_evaluation") or m.get("semantic_metrics") or {}
            _put("bertscore_recall", sem.get("bertscore_recall"))
            _put("bertscore_f1", sem.get("bertscore_f1"))
            _put("bertscore_precision", sem.get("bertscore_precision"))
            _put(
                "presentation_grounding_score",
                sem.get("presentation_grounding_score", sem.get("semantic_presentation_grounding")),
            )
            _put("reasoning_recall", sem.get("reasoning_recall"))
            _put("strict_reasoning_recall", sem.get("strict_reasoning_recall"))

            lex = m.get("lexical_overlap") or m.get("reasoning_text_metrics") or {}
            for k in ("mean_rougeL_recall", "mean_rougeL", "mean_rouge1", "mean_rouge2", "mean_bleu"):
                _put(k, lex.get(k))

            proto = m.get("protocol_adherence") or m.get("protocol_metrics") or {}
            _put("three_part_format_rate", proto.get("three_part_format_rate", proto.get("structured_3part_compliance_rate")))
            _put("disease_in_header_rate", proto.get("disease_in_header_rate", proto.get("target_disease_header_match_rate")))
            _put("subtype_identification_rate", proto.get("subtype_identification_rate", proto.get("etiologic_subtype_mention_rate")))
            _put("format_and_label_success_rate", proto.get("format_and_label_success_rate", proto.get("joint_3part_and_label_success_rate")))

            clin = m.get("clinical_semantic_evaluation") or m.get("clinical_metrics") or {}
            for k in (
                "fair_clinical_success_rate",
                "open_diagnosis_f1",
                "open_diagnosis_precision",
                "open_diagnosis_recall",
                "avg_hallucinations_per_case",
            ):
                _put(k, clin.get(k))
            return out

        scalars: Dict[str, Any] = {}
        if "comparison" in payload:
            scalars.update(_extract_model_scalars("base", payload.get("base_metrics", {})))
            scalars.update(_extract_model_scalars("finetuned", payload.get("finetuned_metrics", {})))
            trans = payload["comparison"].get("case_transitions", {})
            for k in (
                "finetuned_corrected_base",
                "base_correct_finetuned_wrong_regressions",
                "both_correct",
                "both_wrong",
                "net_clinical_gain",
            ):
                if k in trans:
                    scalars[f"comparison/{k}"] = trans[k]

            pd_comp = payload["comparison"].get("per_disease_comparison", {})
            if pd_comp:
                columns = [
                    "disease",
                    "total",
                    "positive",
                    "negative",
                    "base_acc",
                    "ft_acc",
                    "acc_delta",
                    "ft_sensitivity",
                    "ft_specificity",
                    "base_bertscore_f1",
                    "ft_bertscore_f1",
                    "ft_rougeL_recall",
                ]
                rows = [
                    [
                        d,
                        v.get("total", 0),
                        v.get("positive_total", 0),
                        v.get("negative_total", 0),
                        v.get("base_adjudication_acc", 0.0),
                        v.get("ft_adjudication_acc", 0.0),
                        v.get("adjudication_acc_delta", 0.0),
                        v.get("ft_sensitivity", 0.0),
                        v.get("ft_specificity", 0.0),
                        v.get("base_bertscore_f1", 0.0),
                        v.get("ft_bertscore_f1", 0.0),
                        v.get("ft_rougeL_recall", 0.0),
                    ]
                    for d, v in sorted(pd_comp.items())
                ]
                wandb.log({"per_disease_comparison": wandb.Table(columns=columns, data=rows)})
        else:
            scalars.update(_extract_model_scalars(args.eval_mode, payload))

        if scalars:
            wandb.log(scalars)
            for k, v in scalars.items():
                run.summary[k] = v
        run.finish()
        print(f"[SUCCESS] Logged evaluation metrics to W&B: {args.wandb_entity}/{args.wandb_project} ({run_name})")
    except ImportError:
        print("[WARNING] --wandb_log enabled but `wandb` package is not installed; skipping W&B logging.")
    except Exception as e:
        print(f"[WARNING] W&B logging failed ({e}); continuing without W&B.")


def build_eval_arg_parser(
    description: str = "Label-Aware & Semantic Clinical Evaluation on 17 Infectious Diseases",
    default_output_dir: str = "./eval_results",
    default_report_dir: str = "./output",
    default_include_candidate_hint: bool = False,
) -> argparse.ArgumentParser:
    default_adapter = "checkpoints/final_adapter"
    default_dataset = DEFAULT_TEST_FILE if os.path.exists(DEFAULT_TEST_FILE) else DEFAULT_SOAP_DIR

    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--eval_mode",
        type=str,
        default="compare",
        choices=["compare", "finetuned", "base"],
        help="Evaluation mode: 'compare' (side-by-side base vs fine-tuned), 'finetuned', or 'base'",
    )
    parser.add_argument("--compare_base", action="store_true", help="Trigger comparative evaluation")
    parser.add_argument("--adapter_path", type=str, default=default_adapter, help="Path to saved LoRA adapter checkpoint")
    parser.add_argument("--base_model", type=str, default="meta-llama/Llama-3.1-8B-Instruct", help="Base model ID or path")
    parser.add_argument(
        "--dataset_path",
        type=str,
        default=default_dataset,
        help="Path to test benchmark JSONL file (defaults to dataset/test_benchmark.jsonl)",
    )
    parser.add_argument("--gt_file", type=str, default=None, help="[Alias for --dataset_path]")
    parser.add_argument("--output_dir", type=str, default=default_output_dir, help="Output directory for evaluation artifacts")
    parser.add_argument("--report_dir", type=str, default=default_report_dir, help="Output directory for Markdown evaluation report")
    parser.add_argument(
        "--include_candidate_hint",
        action="store_true",
        default=default_include_candidate_hint,
        help=f"Include candidate disease hint in prompt (default: {default_include_candidate_hint})",
    )
    parser.add_argument("--no_candidate_hint", action="store_true", help="Evaluate without candidate disease hint in prompt")
    parser.add_argument("--use_lightrag", action="store_true", help="Enable inference-time LightRAG context retrieval")
    parser.add_argument("--lightrag_working_dir", type=str, default=DEFAULT_LIGHTRAG_WORKING_DIR, help="Path to indexed LightRAG working directory")
    parser.add_argument("--lightrag_mode", type=str, default="mix", choices=["mix", "hybrid", "local", "global", "naive"], help="LightRAG query mode")
    parser.add_argument("--lightrag_top_k", type=int, default=10, help="LightRAG graph top_k entities/relations")
    parser.add_argument("--lightrag_chunk_top_k", type=int, default=5, help="LightRAG vector chunk_top_k")
    parser.add_argument("--lightrag_max_entity_tokens", type=int, default=600, help="Max tokens for retrieved entities")
    parser.add_argument("--lightrag_max_relation_tokens", type=int, default=600, help="Max tokens for retrieved relations")
    parser.add_argument("--lightrag_max_total_tokens", type=int, default=1500, help="Max total retrieved context tokens")
    parser.add_argument("--lightrag_embedding_model", type=str, default=DEFAULT_EMBEDDING_MODEL, help="Embedding model matching the LightRAG index")
    parser.add_argument("--rag_cache_path", type=str, default=None, help="Optional JSONL path to cache/load retrieved LightRAG contexts")
    parser.add_argument(
        "--bertscore_model",
        type=str,
        default=DEFAULT_BERTSCORE_MODEL,
        help="Encoder checkpoint for BERTScore (default: BiomedBERT, fallback: roberta-large)",
    )
    parser.add_argument(
        "--use_llm_judge",
        action="store_true",
        help="Score clinical content on 4 semantic criteria via OpenRouter LLM-as-a-Judge (uses OPENROUTER_API_KEY, with cache & USD budget cap)",
    )
    parser.add_argument(
        "--judge_model",
        type=str,
        default=DEFAULT_LLM_JUDGE_MODEL,
        help=f"OpenRouter judge model slug when --use_llm_judge is enabled (default: {DEFAULT_LLM_JUDGE_MODEL})",
    )
    parser.add_argument(
        "--judge_max_usd",
        type=float,
        default=DEFAULT_JUDGE_MAX_USD,
        help=f"Maximum USD budget for LLM-as-a-Judge API calls across the run (default: {DEFAULT_JUDGE_MAX_USD})",
    )
    parser.add_argument(
        "--judge_cache_path",
        type=str,
        default=None,
        help="Optional JSONL path to cache/load LLM-as-a-Judge scores (default: <output_dir>/llm_judge_cache.jsonl when --use_llm_judge is enabled)",
    )
    parser.add_argument(
        "--judge_base_url",
        type=str,
        default=OPENROUTER_BASE_URL,
        help=f"OpenRouter/OpenAI-compatible base URL for LLM judge (default: {OPENROUTER_BASE_URL})",
    )
    parser.add_argument("--embedding_model", type=str, default=None, help="Optional SentenceTransformer checkpoint for 4-criteria semantic similarity")
    parser.add_argument(
        "--reasoning_recall_judge",
        action="store_true",
        help="Use local RAGAS judge LLM (Qwen/Qwen2.5-14B-Instruct) for MedCaseReasoning-style Reasoning Recall instead of deterministic local matcher",
    )
    parser.add_argument(
        "--reasoning_recall_judge_model",
        type=str,
        default=DEFAULT_REASONING_RECALL_JUDGE_MODEL,
        help=f"Local judge model for Reasoning Recall (default: {DEFAULT_REASONING_RECALL_JUDGE_MODEL})",
    )
    parser.add_argument(
        "--reasoning_recall_cache_path",
        type=str,
        default=None,
        help="Shared JSONL cache for gold reasoning steps and judge verdicts (default: eval_results/reasoning_recall_cache.jsonl)",
    )
    parser.add_argument(
        "--no_reasoning_recall_4bit",
        action="store_true",
        help="Load Reasoning Recall judge model in bf16 instead of 4-bit NF4",
    )
    parser.add_argument("--test_ratio", type=float, default=0.15, help="Fraction reserved if evaluating a raw directory")
    parser.add_argument("--split_seed", type=int, default=42, help="Random seed for directory splitting")
    parser.add_argument("--max_samples", type=int, default=None, help="Limit number of test samples evaluated")
    parser.add_argument("--max_new_tokens", type=int, default=512, help="Maximum generation length per sample")
    parser.add_argument("--temperature", type=float, default=0.0, help="Sampling temperature (0.0 = greedy decoding)")
    parser.add_argument("--device", type=str, default="auto", choices=["auto", "cuda", "mps", "cpu"])
    parser.add_argument("--no_4bit", action="store_true", help="Disable 4-bit NF4 quantization")
    parser.add_argument("--dry_run", action="store_true", help="Validate label-aware and semantic metrics without GPU")
    parser.add_argument("--wandb_log", action="store_true", help="Log evaluation metrics and per-disease table to W&B")
    parser.add_argument("--wandb_entity", type=str, default="HealthCareAgent", help="W&B entity/team name")
    parser.add_argument("--wandb_project", type=str, default="health_care_agent", help="W&B project name")
    parser.add_argument("--wandb_run_name", type=str, default=None, help="Optional W&B evaluation run name")
    parser.add_argument("--wandb_tags", type=str, default=None, help="Optional comma-separated W&B tags")
    return parser


def _select_test_cases(all_cases: List[Dict[str, Any]], data_path: str, args: argparse.Namespace) -> List[Dict[str, Any]]:
    if data_path.endswith(".jsonl") or (data_path.endswith(".json") and os.path.isfile(data_path)):
        test_cases = all_cases
        if args.max_samples is not None and args.max_samples < len(test_cases):
            pos_c = [c for c in test_cases if c["clinical_label"] == "POSITIVE"]
            neg_c = [c for c in test_cases if c["clinical_label"] == "NEGATIVE"]
            if pos_c and neg_c and args.max_samples >= 2:
                n_pos = max(1, round(args.max_samples * len(pos_c) / len(test_cases)))
                n_neg = max(1, args.max_samples - n_pos)
                test_cases = pos_c[:n_pos] + neg_c[:n_neg]
            else:
                test_cases = test_cases[:args.max_samples]
        return test_cases

    random.seed(args.split_seed)
    shuffled_indices = list(range(len(all_cases)))
    random.shuffle(shuffled_indices)
    num_test = int(len(all_cases) * args.test_ratio)
    test_indices = set(shuffled_indices[:num_test])
    test_cases = [all_cases[i] for i in sorted(test_indices)]
    if args.max_samples is not None and args.max_samples < len(test_cases):
        test_cases = test_cases[:args.max_samples]
    return test_cases


def _print_llm_judge_summary(judge_manager: Optional[LLMJudgeManager]) -> None:
    if judge_manager is None:
        return
    s = judge_manager.summary()
    max_str = f"${s['max_usd']:.2f}" if s["max_usd"] is not None else "unlimited"
    print(
        f"[LLM JUDGE] provider={s['provider']} model={s['judge_model']} "
        f"api_calls={s['api_calls']} cache_hits={s['cache_hits']} "
        f"budget_skipped={s['budget_skipped']} errors={s['error_calls']} "
        f"spent=${s['spent_usd']:.4f}/{max_str}"
    )


def _apply_judge_reasoning_recall_after_unload(
    named_evals: List[Tuple[str, List[Dict[str, Any]], Dict[str, Any]]],
    args: argparse.Namespace,
    run_metadata: Dict[str, Any],
) -> None:
    """Runs Qwen RAGAS-judge Reasoning Recall after generator VRAM has been freed."""
    if not getattr(args, "reasoning_recall_judge", False):
        return
    cache_path = args.reasoning_recall_cache_path or os.path.join("eval_results", "reasoning_recall_cache.jsonl")
    print(
        f"\n>>> Scoring Reasoning Recall with Judge ({args.reasoning_recall_judge_model}) | "
        f"cache={cache_path}..."
    )
    scorer = ReasoningRecallScorer(
        mode="judge",
        judge_model=args.reasoning_recall_judge_model,
        cache_path=cache_path,
        use_4bit=not args.no_reasoning_recall_4bit,
    )
    try:
        for tag, records, metrics in named_evals:
            pred_assessments = [r["parsed"]["assessment_text"] for r in records]
            ref_assessments = [
                r.get("assessment_and_confirmation")
                or parse_structured_3part_output(r.get("target_output", ""))["assessment_text"]
                for r in records
            ]
            rr_items, rr_summary = scorer.score_batch(
                pred_assessments=pred_assessments,
                ref_assessments=ref_assessments,
                target_diseases=[r.get("target_disease", "") for r in records],
                clinical_labels=[r.get("clinical_label", "POSITIVE") for r in records],
                progress_tag=tag,
            )
            for idx, r in enumerate(records):
                r["reasoning_recall"] = rr_items[idx]

            sem = metrics.setdefault("semantic_evaluation", {})
            sem["reasoning_recall"] = rr_summary["mean_reasoning_recall"]
            sem["strict_reasoning_recall"] = rr_summary["mean_strict_reasoning_recall"]
            sem["reasoning_recall_backend"] = rr_summary["backend"]
            sem["reasoning_recall_details"] = rr_summary

            # Refresh per-disease reasoning recall means
            by_dis: Dict[str, List[Dict[str, Any]]] = {}
            for r in records:
                by_dis.setdefault(r["target_disease"], []).append(r["reasoning_recall"])
            for dis, d_entry in metrics.get("per_disease_breakdown", {}).items():
                vals = by_dis.get(dis, [])
                if vals:
                    d_entry["reasoning_recall"] = round(
                        sum(v["reasoning_recall"] for v in vals) / len(vals), 4
                    )
                    d_entry["strict_reasoning_recall"] = round(
                        sum(v["strict_reasoning_recall"] for v in vals) / len(vals), 4
                    )
            run_metadata["reasoning_recall_backend"] = rr_summary["backend"]
    finally:
        scorer.unload()


def _run_dry_run(
    args: argparse.Namespace,
    test_cases: List[Dict[str, Any]],
    retriever: ContextRetriever,
    include_candidate_hint: bool,
    data_path: str,
    rag_cache_path: Optional[str],
    report_filename: str,
    judge_manager: Optional[LLMJudgeManager] = None,
    judge_cache_path: Optional[str] = None,
) -> None:
    print("\n--- Running Dry-Run Label-Aware & Semantic Comparative Validation ---")
    sim_contexts, sim_retrieval_summary = retriever.retrieve(cases=test_cases, dry_run=True)

    base_records = []
    ft_records = []
    prompt_str = ""

    for idx, item in enumerate(test_cases):
        pair_id = str(item.get("pair_id", f"sample_{idx}"))
        target_output = item["target_output"]
        ref_assessment = item["assessment_and_confirmation"]
        target_disease = item["target_disease"]
        clinical_label = item["clinical_label"]
        clinical_presentation = item["clinical_presentation"]
        claims = item.get("claims", [])
        retrieved_ctx = sim_contexts.get(pair_id) if sim_contexts is not None else None

        prompt_str = format_prompt(
            candidate_disease=target_disease,
            claims=claims,
            clinical_presentation=clinical_presentation,
            include_candidate_hint=include_candidate_hint,
            retrieved_context=retrieved_ctx,
        )

        ft_text = target_output
        ft_parsed = parse_clinical_response(
            ft_text,
            target_disease=target_disease,
            claims=claims,
            clinical_label=clinical_label,
            clinical_presentation=clinical_presentation,
        )
        ft_rouge = compute_rouge_scores(ft_parsed["assessment_text"], ref_assessment)

        ft_records.append({
            "pair_id": pair_id,
            "case_id": item["case_id"],
            "target_disease": target_disease,
            "clinical_label": clinical_label,
            "prompt": prompt_str,
            "generated_text": ft_text,
            "assessment_and_confirmation": ref_assessment,
            "target_output": target_output,
            "ground_truth_reasoning": target_output,
            "retrieved_context_chars": len(retrieved_ctx) if retrieved_ctx else 0,
            "parsed": ft_parsed,
            "rouge": ft_rouge,
        })

        if idx % 3 == 0:
            if clinical_label == "POSITIVE":
                base_text = (
                    f"Based on the clinical findings, active {target_disease} infection is confirmed. "
                    f"Targeted antimicrobial management and clinical monitoring are recommended."
                )
            else:
                base_text = (
                    f"Active {target_disease} is ruled out by negative microbiological workup; "
                    f"an alternative non-target etiology accounts for the presentation."
                )
        elif idx % 3 == 1:
            base_text = (
                f"Clinical Label: POSITIVE\n"
                f"Target Disease: {target_disease}\n"
                f"Assessment & Confirmation: Clinical presentation is consistent with {target_disease}; "
                f"empirical antimicrobial therapy initiated."
            )
        else:
            base_text = (
                f"The clinical presentation shows systemic inflammatory features without definitive "
                f"confirmation; {target_disease} is unlikely and supportive evaluation is advised."
            )

        base_parsed = parse_clinical_response(
            base_text,
            target_disease=target_disease,
            claims=claims,
            clinical_label=clinical_label,
            clinical_presentation=clinical_presentation,
        )
        base_rouge = compute_rouge_scores(base_parsed["assessment_text"], ref_assessment)

        base_records.append({
            "pair_id": pair_id,
            "case_id": item["case_id"],
            "target_disease": target_disease,
            "clinical_label": clinical_label,
            "prompt": prompt_str,
            "generated_text": base_text,
            "assessment_and_confirmation": ref_assessment,
            "target_output": target_output,
            "ground_truth_reasoning": target_output,
            "parsed": base_parsed,
            "rouge": base_rouge,
        })

    ft_metrics = aggregate_clinical_evaluation_metrics(
        ft_records,
        bertscore_model=args.bertscore_model,
        allow_bertscore_download=False,
        use_llm_judge=args.use_llm_judge,
        judge_model=args.judge_model,
        embedding_model=args.embedding_model,
        judge_manager=judge_manager,
        judge_cache_path=judge_cache_path,
        judge_max_usd=args.judge_max_usd,
        judge_base_url=args.judge_base_url,
    )
    base_metrics = aggregate_clinical_evaluation_metrics(
        base_records,
        bertscore_model=args.bertscore_model,
        allow_bertscore_download=False,
        use_llm_judge=args.use_llm_judge,
        judge_model=args.judge_model,
        embedding_model=args.embedding_model,
        judge_manager=judge_manager,
        judge_cache_path=judge_cache_path,
        judge_max_usd=args.judge_max_usd,
        judge_base_url=args.judge_base_url,
    )

    comparison = compute_model_comparison(base_metrics, ft_metrics, base_records, ft_records)
    print_comparison_report(comparison)

    dry_run_metadata = {
        "eval_mode": args.eval_mode,
        "base_model": args.base_model,
        "adapter_path": args.adapter_path if args.eval_mode in ["compare", "finetuned"] else None,
        "dataset_path": data_path,
        "bertscore_model_requested": args.bertscore_model,
        "use_lightrag": args.use_lightrag,
        "lightrag_working_dir": args.lightrag_working_dir if args.use_lightrag else None,
        "lightrag_mode": args.lightrag_mode if args.use_lightrag else None,
        "lightrag_top_k": args.lightrag_top_k if args.use_lightrag else None,
        "lightrag_chunk_top_k": args.lightrag_chunk_top_k if args.use_lightrag else None,
        "lightrag_max_total_tokens": args.lightrag_max_total_tokens if args.use_lightrag else None,
        "rag_cache_path": rag_cache_path,
        "use_llm_judge": args.use_llm_judge,
        "judge_model": args.judge_model if args.use_llm_judge else None,
        "judge_max_usd": args.judge_max_usd if args.use_llm_judge else None,
        "judge_cache_path": judge_cache_path if args.use_llm_judge else None,
        "dry_run": True,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }
    dry_run_payload: Dict[str, Any] = {
        "metadata": dry_run_metadata,
        "comparison": {
            "total_evaluated": comparison["total_evaluated"],
            "clinical_metrics": comparison["clinical_metrics"],
            "semantic_metrics": comparison["semantic_metrics"],
            "protocol_metrics": comparison["protocol_metrics"],
            "reasoning_text_deltas": comparison["reasoning_text_deltas"],
            "case_transitions": comparison["case_transitions"],
            "per_disease_comparison": comparison["per_disease_comparison"],
        },
        "base_metrics": base_metrics,
        "finetuned_metrics": ft_metrics,
    }
    if sim_retrieval_summary is not None:
        dry_run_payload["retrieval_metrics"] = sim_retrieval_summary
    if judge_manager is not None:
        dry_run_payload["llm_judge_summary"] = judge_manager.summary()

    dry_run_summary = os.path.join(args.output_dir, "dry_run_summary.json")
    with open(dry_run_summary, "w", encoding="utf-8") as f:
        json.dump(dry_run_payload, f, indent=2)

    report_file = os.path.join(args.report_dir, report_filename)
    generate_eval_report(summary_path=dry_run_summary, report_path=report_file, metadata=dry_run_metadata)
    _print_llm_judge_summary(judge_manager)
    print(f"[SUCCESS] Dry-run evaluation completed! Saved to {dry_run_summary}")
    print(f"[SUCCESS] Dry-run Markdown Report Saved: {report_file}")
    if args.use_lightrag and prompt_str:
        print(f"[INFO] Sample prompt contains Retrieved Reference Context: {'Retrieved Reference Context' in prompt_str}")


def run_evaluation_cli(
    description: str = "Label-Aware & Semantic Clinical Evaluation on 17 Infectious Diseases",
    default_output_dir: str = "./eval_results",
    default_report_dir: str = "./output",
    default_include_candidate_hint: bool = False,
    retriever: Optional[ContextRetriever] = None,
) -> None:
    parser = build_eval_arg_parser(
        description=description,
        default_output_dir=default_output_dir,
        default_report_dir=default_report_dir,
        default_include_candidate_hint=default_include_candidate_hint,
    )
    args = parser.parse_args()
    load_hf_token(login_hub=not args.dry_run)
    if args.compare_base:
        args.eval_mode = "compare"

    include_candidate_hint = bool(args.include_candidate_hint and not args.no_candidate_hint)
    os.makedirs(args.output_dir, exist_ok=True)
    os.makedirs(args.report_dir, exist_ok=True)
    data_path = args.gt_file if args.gt_file is not None else args.dataset_path
    rag_cache_path = (
        args.rag_cache_path
        if args.rag_cache_path is not None
        else (os.path.join(args.output_dir, "retrieved_contexts.jsonl") if args.use_lightrag else None)
    )
    judge_cache_path = (
        args.judge_cache_path
        if args.judge_cache_path is not None
        else (os.path.join(args.output_dir, "llm_judge_cache.jsonl") if args.use_llm_judge else None)
    )
    judge_manager: Optional[LLMJudgeManager] = None
    if args.use_llm_judge:
        load_openrouter_api_key()
        judge_manager = LLMJudgeManager(
            judge_model=args.judge_model,
            max_usd=args.judge_max_usd,
            cache_path=judge_cache_path,
            base_url=args.judge_base_url,
        )
    report_filename = "hybrid_eval_report.md" if args.use_lightrag else "finetune_eval_report.md"
    base_tag = "Base + LightRAG" if args.use_lightrag else "Base Model"
    ft_tag = "SFT + LightRAG" if args.use_lightrag else "Fine-Tuned"

    if retriever is None:
        if args.use_lightrag:
            retriever = LightRAGRetrieverAdapter(
                working_dir=args.lightrag_working_dir,
                mode=args.lightrag_mode,
                top_k=args.lightrag_top_k,
                chunk_top_k=args.lightrag_chunk_top_k,
                max_entity_tokens=args.lightrag_max_entity_tokens,
                max_relation_tokens=args.lightrag_max_relation_tokens,
                max_total_tokens=args.lightrag_max_total_tokens,
                embedding_model=args.lightrag_embedding_model,
                cache_path=rag_cache_path,
            )
        else:
            retriever = NullRetriever()

    print("=" * 84)
    print(" Clinical LLM Label-Aware & Semantic Evaluation Suite (17 Diseases)")
    print(f" Evaluation Mode: {args.eval_mode.upper()}")
    print(f" Dataset:         {data_path}")
    print(f" Candidate Hint:  {include_candidate_hint}")
    print(f" Use LightRAG:    {args.use_lightrag}")
    if args.use_lightrag:
        print(f" LightRAG Dir:    {args.lightrag_working_dir}")
        print(
            f" LightRAG Config: mode={args.lightrag_mode}, top_k={args.lightrag_top_k}, "
            f"chunk_top_k={args.lightrag_chunk_top_k}, max_total_tokens={args.lightrag_max_total_tokens}"
        )
        print(f" RAG Cache Path:  {rag_cache_path}")
    print(f" BERTScore Model: {args.bertscore_model}")
    print(f" Use LLM Judge:   {args.use_llm_judge}")
    if args.use_llm_judge and judge_manager is not None:
        key_status = "FOUND" if judge_manager.openrouter_api_key else "NOT FOUND"
        print(
            f" Judge Config:    provider={judge_manager.provider}, model={args.judge_model}, "
            f"max_usd=${args.judge_max_usd:.2f}, openrouter_key={key_status}"
        )
        print(f" Judge Cache:     {judge_cache_path}")
    print(f" Base Model:      {args.base_model}")
    if args.eval_mode in ["compare", "finetuned"]:
        print(f" LoRA Adapter:    {args.adapter_path}")
    print(f" Output Dir:      {args.output_dir}")
    print(f" Report Dir:      {args.report_dir}")
    print(f" Execution:       {'DRY RUN (Simulated)' if args.dry_run else 'MODEL INFERENCE'}")
    print("=" * 84)

    if not os.path.exists(data_path):
        print(f"[ERROR] Dataset path not found: {data_path}")
        sys.exit(1)

    all_cases = load_cases_from_source(data_path)
    test_cases = _select_test_cases(all_cases, data_path, args)
    pos_n = sum(1 for c in test_cases if c["clinical_label"] == "POSITIVE")
    neg_n = sum(1 for c in test_cases if c["clinical_label"] == "NEGATIVE")
    print(f"\nTotal Dataset Records: {len(all_cases)}")
    print(f"Selected Benchmark Test Records: {len(test_cases)} (POSITIVE={pos_n}, NEGATIVE={neg_n})")

    if args.dry_run:
        _run_dry_run(
            args=args,
            test_cases=test_cases,
            retriever=retriever,
            include_candidate_hint=include_candidate_hint,
            data_path=data_path,
            rag_cache_path=rag_cache_path,
            report_filename=report_filename,
            judge_manager=judge_manager,
            judge_cache_path=judge_cache_path,
        )
        return

    try:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        from peft import PeftModel
    except ImportError as e:
        print(f"[ERROR] Required packages not found: {e}")
        print("Please install requirements: pip install -r requirements.txt")
        sys.exit(1)

    if args.device == "auto":
        if torch.cuda.is_available():
            resolved_device = "cuda"
        elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            resolved_device = "mps"
        else:
            resolved_device = "cpu"
    else:
        resolved_device = args.device

    print(f"Target Hardware Device: {resolved_device.upper()}")
    print("\n[1/3] Loading Tokenizer from Base Model...")
    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    print(f"\n[2/3] Loading Base Model ({args.base_model})...")
    model_kwargs: Dict[str, Any] = {}
    if resolved_device == "cuda" and not args.no_4bit:
        model_kwargs["quantization_config"] = build_4bit_bnb_config()
        model_kwargs["device_map"] = "auto"
    elif resolved_device == "cuda":
        model_kwargs["torch_dtype"] = torch.bfloat16
        model_kwargs["device_map"] = "auto"
    elif resolved_device == "mps":
        model_kwargs["torch_dtype"] = torch.float16
    else:
        model_kwargs["torch_dtype"] = torch.float32

    base_model = AutoModelForCausalLM.from_pretrained(args.base_model, **model_kwargs)
    if resolved_device in ["mps", "cpu"] and "device_map" not in model_kwargs:
        base_model = base_model.to(resolved_device)
    base_model.eval()

    retrieved_contexts, retrieval_summary = retriever.retrieve(
        cases=test_cases,
        model=base_model,
        tokenizer=tokenizer,
        dry_run=False,
    )

    common_eval_kwargs = {
        "tokenizer": tokenizer,
        "test_cases": test_cases,
        "max_new_tokens": args.max_new_tokens,
        "temperature": args.temperature,
        "include_candidate_hint": include_candidate_hint,
        "bertscore_model": args.bertscore_model,
        "use_llm_judge": args.use_llm_judge,
        "judge_model": args.judge_model,
        "embedding_model": args.embedding_model,
        "retrieved_contexts": retrieved_contexts,
        "judge_manager": judge_manager,
        "judge_cache_path": judge_cache_path,
        "judge_max_usd": args.judge_max_usd,
        "judge_base_url": args.judge_base_url,
    }

    run_metadata = {
        "eval_mode": args.eval_mode,
        "base_model": args.base_model,
        "adapter_path": args.adapter_path if args.eval_mode in ["compare", "finetuned"] else None,
        "dataset_path": data_path,
        "bertscore_model_requested": args.bertscore_model,
        "use_lightrag": args.use_lightrag,
        "lightrag_working_dir": args.lightrag_working_dir if args.use_lightrag else None,
        "lightrag_mode": args.lightrag_mode if args.use_lightrag else None,
        "lightrag_top_k": args.lightrag_top_k if args.use_lightrag else None,
        "lightrag_chunk_top_k": args.lightrag_chunk_top_k if args.use_lightrag else None,
        "lightrag_max_total_tokens": args.lightrag_max_total_tokens if args.use_lightrag else None,
        "rag_cache_path": rag_cache_path,
        "use_llm_judge": args.use_llm_judge,
        "judge_model": args.judge_model if args.use_llm_judge else None,
        "judge_max_usd": args.judge_max_usd if args.use_llm_judge else None,
        "judge_cache_path": judge_cache_path if args.use_llm_judge else None,
        "reasoning_recall_judge": args.reasoning_recall_judge,
        "reasoning_recall_judge_model": args.reasoning_recall_judge_model if args.reasoning_recall_judge else None,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }

    if args.eval_mode == "compare":
        base_records, base_metrics = evaluate_model_on_cases(model=base_model, model_tag=base_tag, **common_eval_kwargs)
        print(f"\n[3/3] Attaching Fine-Tuned LoRA Adapter from {args.adapter_path}...")
        if not os.path.exists(args.adapter_path):
            print(f"[ERROR] Adapter path not found: {args.adapter_path}")
            sys.exit(1)
        ft_model = PeftModel.from_pretrained(base_model, args.adapter_path)
        ft_model.eval()
        ft_records, ft_metrics = evaluate_model_on_cases(model=ft_model, model_tag=ft_tag, **common_eval_kwargs)

        if args.reasoning_recall_judge:
            del ft_model
            del base_model
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            _apply_judge_reasoning_recall_after_unload(
                [(base_tag, base_records, base_metrics), (ft_tag, ft_records, ft_metrics)],
                args,
                run_metadata,
            )

        comparison = compute_model_comparison(base_metrics, ft_metrics, base_records, ft_records)
        print_comparison_report(comparison)

        comp_summary_file = os.path.join(args.output_dir, "comparison_summary.json")
        comp_payload: Dict[str, Any] = {
            "metadata": run_metadata,
            "comparison": {
                "total_evaluated": comparison["total_evaluated"],
                "clinical_metrics": comparison["clinical_metrics"],
                "semantic_metrics": comparison["semantic_metrics"],
                "protocol_metrics": comparison["protocol_metrics"],
                "reasoning_text_deltas": comparison["reasoning_text_deltas"],
                "case_transitions": comparison["case_transitions"],
                "per_disease_comparison": comparison["per_disease_comparison"],
            },
            "base_metrics": base_metrics,
            "finetuned_metrics": ft_metrics,
        }
        if retrieval_summary is not None:
            comp_payload["retrieval_metrics"] = retrieval_summary
        if judge_manager is not None:
            comp_payload["llm_judge_summary"] = judge_manager.summary()
        with open(comp_summary_file, "w", encoding="utf-8") as f:
            json.dump(comp_payload, f, indent=2)

        comp_cases_file = os.path.join(args.output_dir, "comparison_cases.jsonl")
        with open(comp_cases_file, "w", encoding="utf-8") as f:
            for c in comparison["case_level_comparisons"]:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")

        wins_file = os.path.join(args.output_dir, "clinical_wins.jsonl")
        with open(wins_file, "w", encoding="utf-8") as f:
            for w in comparison["clinical_wins"]:
                f.write(json.dumps(w, ensure_ascii=False) + "\n")

        reg_file = os.path.join(args.output_dir, "clinical_regressions.jsonl")
        with open(reg_file, "w", encoding="utf-8") as f:
            for r in comparison["clinical_regressions"]:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

        print(f"\n[SUCCESS] Comparative Summary Saved:  {comp_summary_file}")
        print(f"[SUCCESS] Side-by-Side Cases Saved:   {comp_cases_file}")
        print(f"[SUCCESS] Clinical Wins Saved:        {wins_file}")
        print(f"[SUCCESS] Regressions (if any) Saved: {reg_file}")

        report_file = os.path.join(args.report_dir, report_filename)
        generate_eval_report(summary_path=comp_summary_file, report_path=report_file, metadata=run_metadata)
        _print_llm_judge_summary(judge_manager)
        print(f"[SUCCESS] Markdown Report Saved:      {report_file}")
        _log_eval_to_wandb(args, run_metadata, comp_payload, include_candidate_hint)

    elif args.eval_mode == "finetuned":
        print(f"\n[3/3] Attaching Fine-Tuned LoRA Adapter from {args.adapter_path}...")
        if not os.path.exists(args.adapter_path):
            print(f"[ERROR] Adapter path not found: {args.adapter_path}")
            sys.exit(1)
        ft_model = PeftModel.from_pretrained(base_model, args.adapter_path)
        ft_model.eval()
        ft_records, ft_metrics = evaluate_model_on_cases(model=ft_model, model_tag=ft_tag, **common_eval_kwargs)
        if args.reasoning_recall_judge:
            del ft_model
            del base_model
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            _apply_judge_reasoning_recall_after_unload([(ft_tag, ft_records, ft_metrics)], args, run_metadata)
        if retrieval_summary is not None:
            ft_metrics["retrieval_metrics"] = retrieval_summary
        if judge_manager is not None:
            ft_metrics["llm_judge_summary"] = judge_manager.summary()
        ft_metrics["metadata"] = run_metadata
        summary_file = os.path.join(args.output_dir, "eval_summary_finetuned.json")
        records_file = os.path.join(args.output_dir, "eval_records_finetuned.jsonl")
        with open(summary_file, "w", encoding="utf-8") as f:
            json.dump(ft_metrics, f, indent=2)
        with open(records_file, "w", encoding="utf-8") as f:
            for r in ft_records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        _print_llm_judge_summary(judge_manager)
        print(f"\n[SUCCESS] Fine-Tuned evaluation completed! Saved to {summary_file}")

        report_file = os.path.join(args.report_dir, report_filename)
        generate_eval_report(summary_path=summary_file, report_path=report_file, metadata=run_metadata)
        print(f"[SUCCESS] Markdown Report Saved:      {report_file}")
        _log_eval_to_wandb(args, run_metadata, ft_metrics, include_candidate_hint)

    elif args.eval_mode == "base":
        base_records, base_metrics = evaluate_model_on_cases(model=base_model, model_tag=base_tag, **common_eval_kwargs)
        if args.reasoning_recall_judge:
            del base_model
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            _apply_judge_reasoning_recall_after_unload([(base_tag, base_records, base_metrics)], args, run_metadata)
        if retrieval_summary is not None:
            base_metrics["retrieval_metrics"] = retrieval_summary
        if judge_manager is not None:
            base_metrics["llm_judge_summary"] = judge_manager.summary()
        base_metrics["metadata"] = run_metadata
        summary_file = os.path.join(args.output_dir, "eval_summary_base.json")
        records_file = os.path.join(args.output_dir, "eval_records_base.jsonl")
        with open(summary_file, "w", encoding="utf-8") as f:
            json.dump(base_metrics, f, indent=2)
        with open(records_file, "w", encoding="utf-8") as f:
            for r in base_records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        _print_llm_judge_summary(judge_manager)
        print(f"\n[SUCCESS] Base model evaluation completed! Saved to {summary_file}")

        report_file = os.path.join(args.report_dir, report_filename)
        generate_eval_report(summary_path=summary_file, report_path=report_file, metadata=run_metadata)
        print(f"[SUCCESS] Markdown Report Saved:      {report_file}")
        _log_eval_to_wandb(args, run_metadata, base_metrics, include_candidate_hint)
