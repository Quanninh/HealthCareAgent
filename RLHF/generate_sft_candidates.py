"""Generate K on-policy SFT/RAFT candidate completions per case for DPO triage & judging (4-field JSON)."""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import DEFAULT_TEST_FILE, load_hf_token
from core.dataset import (
    assert_not_test_file,
    load_4field_record,
    load_case_ids,
    load_soap_record,
)
from core.evaluation.json_validator import (
    check_epistemic_grounding,
    compute_diagnosis_overlap,
    extract_working_diagnoses,
    validate_clinical_json,
)
from core.modeling import (
    build_4bit_bnb_config,
    configure_pad_token,
    get_eos_token_ids,
    resolve_base_model_name,
)
from core.prompts import build_clinical_messages, serialize_clinical_output

DEFAULT_BASE_MODEL = "meta-llama/Llama-3.1-8B-Instruct"
DEFAULT_INPUT_FILE = "dataset/raft_dataset/train_raft.jsonl"
DEFAULT_OUTPUT_FILE = "dataset/dpo_dataset/sft_onpolicy_candidates.jsonl"

try:
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    HF_AVAILABLE = True
    _IMPORT_ERROR_MSG = ""
except ImportError as e:
    HF_AVAILABLE = False
    _IMPORT_ERROR_MSG = str(e)


def normalize_text(text: str) -> str:
    """Strips trailing whitespace on every line."""
    return "\n".join(line.rstrip() for line in str(text or "").splitlines()).strip()


def load_done_case_ids(out_path: Path) -> Set[str]:
    """Loads already-generated `case_id` values from an existing candidates JSONL."""
    done: Set[str] = set()
    if not out_path.exists():
        return done
    with out_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                cid = obj.get("case_id") or obj.get("pair_id")
                if cid:
                    done.add(str(cid))
            except json.JSONDecodeError:
                continue
    return done


def iter_valid_records(input_path: Path) -> Iterator[Dict[str, Any]]:
    """
    Yields parsed 4-field clinical records from either `train_raft.jsonl`
    (carrying `retrieved_context` & `raft_bucket`) or raw `dataset/finetune.jsonl`.
    """
    with input_path.open("r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped or stripped.startswith("//"):
                continue
            try:
                raw = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            parsed = load_4field_record(raw)
            if parsed is None:
                parsed = load_soap_record(raw)
            if parsed is not None:
                yield parsed


def build_sft_messages(parsed: Dict[str, Any]) -> List[Dict[str, str]]:
    """
    Builds ChatML messages matching RAFT/SFT prompt distribution.
    Passes `retrieved_context` when non-empty (omitted in Bucket C / non-RAFT).
    """
    return build_clinical_messages(
        clinical_findings=parsed["clinical_presentation"],
        retrieved_context=parsed.get("retrieved_context"),
    )


def generate_k_candidates(
    model: Any,
    tokenizer: Any,
    messages: List[Dict[str, str]],
    num_samples: int = 4,
    temperature: float = 0.8,
    top_p: float = 0.9,
    max_new_tokens: int = 2048,
) -> List[str]:
    """
    Generates `num_samples` candidate completions for one case.
    Uses `num_return_sequences` when `temperature > 0.0`, with sequential fallback on OOM.
    """
    prompt_text = tokenizer.apply_chat_template(
        messages,
        tokenize=False,
        add_generation_prompt=True,
    )
    inputs = tokenizer(prompt_text, return_tensors="pt").to(model.device)
    prompt_len = inputs["input_ids"].shape[1]

    if hasattr(model, "config"):
        model.config.use_cache = True
    if hasattr(model, "generation_config") and model.generation_config is not None:
        model.generation_config.max_length = None

    do_sample = temperature > 0.0
    eos_ids = get_eos_token_ids(tokenizer)
    pad_token_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id

    gen_kwargs: Dict[str, Any] = {
        "max_new_tokens": max_new_tokens,
        "do_sample": do_sample,
        "pad_token_id": pad_token_id,
        "use_cache": True,
    }
    if eos_ids:
        gen_kwargs["eos_token_id"] = eos_ids if len(eos_ids) > 1 else eos_ids[0]
    if do_sample:
        gen_kwargs["temperature"] = temperature
        gen_kwargs["top_p"] = top_p

    effective_k = num_samples if do_sample else 1

    def _decode_outputs(outputs: Any) -> List[str]:
        decoded: List[str] = []
        for seq in outputs:
            gen_tokens = seq[prompt_len:]
            text = tokenizer.decode(gen_tokens, skip_special_tokens=True)
            decoded.append(normalize_text(text))
        return decoded

    with torch.no_grad():
        if effective_k > 1:
            try:
                outputs = model.generate(
                    **inputs,
                    num_return_sequences=effective_k,
                    **gen_kwargs,
                )
                return _decode_outputs(outputs)
            except Exception as e:
                if "out of memory" in str(e).lower() and torch.cuda.is_available():
                    torch.cuda.empty_cache()
                print(
                    f"[WARNING] Batched generation (num_return_sequences={effective_k}) failed ({e}); "
                    "falling back to sequential generation."
                )
                candidates: List[str] = []
                for _ in range(effective_k):
                    outputs = model.generate(**inputs, **gen_kwargs)
                    candidates.extend(_decode_outputs(outputs))
                return candidates

        outputs = model.generate(**inputs, **gen_kwargs)
        return _decode_outputs(outputs)


def build_candidate_record(
    parsed: Dict[str, Any],
    candidates: List[str],
    adapter_path: str,
    base_model: str,
    generation_config: Dict[str, Any],
) -> Dict[str, Any]:
    """Builds a JSONL-serializable 4-field on-policy candidate record preserving RAFT context."""
    chosen_str = (
        serialize_clinical_output(parsed["output"])
        if isinstance(parsed.get("output"), dict)
        else normalize_text(parsed.get("target_output", ""))
    )
    return {
        "case_id": parsed["case_id"],
        "split": parsed.get("split") or "train_rag",
        "raft_bucket": parsed.get("raft_bucket") or "C_no_rag",
        "input": normalize_text(parsed["clinical_presentation"]),
        "retrieved_context": str(parsed.get("retrieved_context") or ""),
        "chosen": chosen_str,
        "adapter_path": str(adapter_path),
        "base_model": str(base_model),
        "generation_config": dict(generation_config),
        "candidates": [normalize_text(c) for c in candidates],
    }


def _update_preview_stats(
    stats: Dict[str, int],
    patient_record: str,
    gt_output: str,
    candidates: List[str],
) -> None:
    """Updates running diagnostic counts for JSON validity, epistemic grounding, and diagnosis match."""
    stats["cases"] += 1
    has_json_err = False
    has_epistemic_err = False
    has_diag_or_suff_err = False
    has_non_identical = False

    gt_norm = normalize_text(gt_output)
    gt_val = validate_clinical_json(gt_norm)
    gt_parsed = gt_val.get("parsed") or {}
    gt_dec = gt_parsed.get("decision") or {}
    gt_suff = str(gt_dec.get("data_sufficiency") or "").strip()
    gt_wds = extract_working_diagnoses(gt_parsed)

    for cand in candidates:
        c_norm = normalize_text(cand)
        if not c_norm:
            has_json_err = True
            continue
        if c_norm != gt_norm:
            has_non_identical = True

        c_val = validate_clinical_json(c_norm)
        if not c_val["valid"]:
            has_json_err = True
            continue

        ep = check_epistemic_grounding(c_val["parsed"], patient_record)
        if not ep["valid"]:
            has_epistemic_err = True
            continue

        c_dec = (c_val["parsed"] or {}).get("decision") or {}
        c_suff = str(c_dec.get("data_sufficiency") or "").strip()
        c_wds = extract_working_diagnoses(c_val["parsed"])
        if (gt_suff and c_suff != gt_suff) or (
            gt_wds and not compute_diagnosis_overlap(c_wds, gt_wds)["has_overlap"]
        ):
            has_diag_or_suff_err = True

    if has_json_err:
        stats["json_or_schema_error"] += 1
    elif has_epistemic_err:
        stats["epistemic_violation"] += 1
    elif has_diag_or_suff_err:
        stats["diagnosis_or_sufficiency_mismatch"] += 1
    if has_non_identical:
        stats["non_identical"] += 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate K on-policy RAFT/SFT candidate completions per case for DPO triage & judging (4-field JSON)"
    )
    parser.add_argument(
        "--input_file",
        default=DEFAULT_INPUT_FILE,
        help="Path to train_raft.jsonl (default) or dataset/finetune.jsonl for non-RAFT DPO",
    )
    parser.add_argument("--output_file", default=DEFAULT_OUTPUT_FILE)
    parser.add_argument(
        "--adapter_path",
        default="checkpoints/raft_adapter",
        help="Path to RAFT or SFT LoRA adapter",
    )
    parser.add_argument(
        "--base_model",
        default=None,
        help="Base model HF ID/path (auto-detected from adapter_config.json if omitted)",
    )
    parser.add_argument("-k", "--num_samples", type=int, default=4, help="Number of candidates per case (K)")
    parser.add_argument("--temperature", type=float, default=0.8)
    parser.add_argument("--top_p", type=float, default=0.9)
    parser.add_argument(
        "--max_new_tokens",
        type=int,
        default=2048,
        help="Maximum generation length (2048 covers 5-section JSON outputs without truncation)",
    )
    parser.add_argument("--limit", type=int, default=0, help="0 = process all valid records")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--test_benchmark_file",
        default=DEFAULT_TEST_FILE,
        help="Path to dataset/test.jsonl used to enforce zero patient leakage",
    )
    parser.add_argument(
        "--dry_run",
        action="store_true",
        help="Validate dataset, leakage rules, adapter config, and preview prompts without loading the LLM",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    if args.num_samples < 1:
        raise ValueError(f"--num_samples must be >= 1, got {args.num_samples}")

    input_path = Path(args.input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    assert_not_test_file(str(input_path), args.test_benchmark_file)
    test_case_ids = load_case_ids(args.test_benchmark_file)
    base_model = resolve_base_model_name(
        args.adapter_path,
        args.base_model,
        default_model=DEFAULT_BASE_MODEL,
    )
    adapter_exists = os.path.isdir(args.adapter_path) and os.path.isfile(
        os.path.join(args.adapter_path, "adapter_config.json")
    )

    if args.dry_run:
        preview_limit = args.limit if args.limit > 0 else 2
        total_valid = 0
        leaked_skipped = 0
        with_ctx = 0
        shown = 0
        for parsed in iter_valid_records(input_path):
            cid = str(parsed.get("case_id") or "")
            if cid and cid in test_case_ids:
                leaked_skipped += 1
                continue
            total_valid += 1
            if str(parsed.get("retrieved_context") or "").strip():
                with_ctx += 1
            if shown < preview_limit:
                msgs = build_sft_messages(parsed)
                print("=" * 70)
                print(
                    f"[DRY RUN {shown + 1}] case_id={parsed['case_id']} | "
                    f"split={parsed.get('split')} | raft_bucket={parsed.get('raft_bucket')}"
                )
                print("=" * 70)
                user_text = msgs[1]["content"]
                print(user_text[:1000] + ("\n...[truncated]" if len(user_text) > 1000 else ""))
                shown += 1

        print("\n--- On-Policy Candidate Generation Dry Run Summary (4-Field JSON) ---")
        print(f"Input File:          {input_path}")
        print(f"Valid Records:       {total_valid} (with retrieved_context={with_ctx})")
        print(f"Leakage Skipped:     {leaked_skipped}")
        print(f"Adapter Path:        {args.adapter_path} (ready={adapter_exists})")
        print(f"Resolved Base Model: {base_model}")
        print(
            f"Sampling Config:     K={args.num_samples}, temp={args.temperature}, "
            f"top_p={args.top_p}, max_new_tokens={args.max_new_tokens}"
        )
        print(f"\n[SUCCESS] Dry run previewed {shown} record(s). No model loaded.")
        return

    if not HF_AVAILABLE:
        print(f"\n[ERROR] Required ML packages not found: {_IMPORT_ERROR_MSG}")
        print("Please install required dependencies via: pip install -r requirements.txt")
        sys.exit(1)

    if not adapter_exists:
        raise FileNotFoundError(
            f"Adapter directory or adapter_config.json not found at '{args.adapter_path}'."
        )

    load_hf_token(login_hub=True)

    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)

    is_cuda = torch.cuda.is_available()
    use_bf16 = is_cuda and torch.cuda.is_bf16_supported()
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16

    print("=" * 75)
    print(" On-Policy RAFT/SFT Candidate Generation (4-Field JSON)")
    print(f" Input File:     {input_path}")
    print(f" Output File:    {args.output_file}")
    print(f" Adapter Path:   {args.adapter_path}")
    print(f" Base Model:     {base_model}")
    print(
        f" Sampling:       K={args.num_samples}, temp={args.temperature}, "
        f"top_p={args.top_p}, max_new_tokens={args.max_new_tokens}"
    )
    print("=" * 75)

    print(f"\n[1/3] Loading tokenizer from {args.adapter_path}...")
    try:
        tokenizer = AutoTokenizer.from_pretrained(args.adapter_path)
    except Exception:
        tokenizer = AutoTokenizer.from_pretrained(base_model)
    configure_pad_token(tokenizer, padding_side="left")

    print(f"\n[2/3] Loading 4-bit base model ({base_model}, compute_dtype={compute_dtype})...")
    bnb_config = build_4bit_bnb_config()
    base_llm = AutoModelForCausalLM.from_pretrained(
        base_model,
        quantization_config=bnb_config,
        torch_dtype=compute_dtype,
        device_map="auto",
    )

    print(f"\n[3/3] Attaching adapter from {args.adapter_path}...")
    model = PeftModel.from_pretrained(base_llm, args.adapter_path)
    model.eval()

    out_path = Path(args.output_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done_ids = load_done_case_ids(out_path)
    if done_ids:
        print(f"Resuming from existing output: {len(done_ids)} case_ids already completed.")

    gen_cfg = {
        "num_samples": args.num_samples,
        "temperature": args.temperature,
        "top_p": args.top_p,
        "max_new_tokens": args.max_new_tokens,
        "seed": args.seed,
    }

    stats = {
        "cases": 0,
        "json_or_schema_error": 0,
        "epistemic_violation": 0,
        "diagnosis_or_sufficiency_mismatch": 0,
        "non_identical": 0,
    }
    processed = 0
    skipped_done = 0
    skipped_leak = 0

    with out_path.open("a", encoding="utf-8") as fout:
        for parsed in iter_valid_records(input_path):
            cid = str(parsed["case_id"])
            if cid in test_case_ids:
                skipped_leak += 1
                continue
            if cid in done_ids:
                skipped_done += 1
                continue

            messages = build_sft_messages(parsed)
            candidates = generate_k_candidates(
                model=model,
                tokenizer=tokenizer,
                messages=messages,
                num_samples=args.num_samples,
                temperature=args.temperature,
                top_p=args.top_p,
                max_new_tokens=args.max_new_tokens,
            )

            rec = build_candidate_record(
                parsed=parsed,
                candidates=candidates,
                adapter_path=args.adapter_path,
                base_model=base_model,
                generation_config=gen_cfg,
            )
            fout.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fout.flush()
            done_ids.add(cid)

            _update_preview_stats(
                stats=stats,
                patient_record=parsed["clinical_presentation"],
                gt_output=rec["chosen"],
                candidates=candidates,
            )
            processed += 1

            if processed % 25 == 0:
                n = max(1, stats["cases"])
                print(
                    f"Generated {processed} cases (total saved: {len(done_ids)}) | "
                    f"json_err={stats['json_or_schema_error']} ({100.0 * stats['json_or_schema_error'] / n:.1f}%) | "
                    f"epistemic={stats['epistemic_violation']} ({100.0 * stats['epistemic_violation'] / n:.1f}%) | "
                    f"diag/suff={stats['diagnosis_or_sufficiency_mismatch']} ({100.0 * stats['diagnosis_or_sufficiency_mismatch'] / n:.1f}%)"
                )

            if args.limit and processed >= args.limit:
                break

    print("\n--- On-Policy Candidate Generation Complete ---")
    print(f"Newly generated: {processed} | Skipped existing: {skipped_done} | Leakage blocked: {skipped_leak}")
    print(f"Total saved in {out_path}: {len(done_ids)}")
    print(f"Preview stats: {stats}")


if __name__ == "__main__":
    main()
