import os
import sys
import json
import argparse
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from finetune.dataset_loader import (
    DEFAULT_SYSTEM_PROMPT,
    format_positive_diseases_prompt,
    load_hf_token,
    load_soap_record,
)
from finetune.evaluate_model import check_disease_match, parse_structured_3part_output
from RLHF.generate_dpo_rejected import normalize_multiline_text
from RLHF.prepare_dpo_dataset import load_test_case_ids

DEFAULT_BASE_MODEL = "meta-llama/Llama-3.1-8B-Instruct"

try:
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    HF_AVAILABLE = True
    _IMPORT_ERROR_MSG = ""
except ImportError as e:
    HF_AVAILABLE = False
    _IMPORT_ERROR_MSG = str(e)


def resolve_base_model_name(
    adapter_path: str,
    explicit_base_model: Optional[str] = None,
) -> str:
    """
    Resolves the base model name:
    1. Returns `explicit_base_model` if provided.
    2. Reads `base_model_name_or_path` from `<adapter_path>/adapter_config.json`.
    3. Falls back to `DEFAULT_BASE_MODEL` (`meta-llama/Llama-3.1-8B-Instruct`).
    """
    if explicit_base_model and str(explicit_base_model).strip():
        return str(explicit_base_model).strip()

    cfg_path = Path(adapter_path) / "adapter_config.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            base_name = cfg.get("base_model_name_or_path")
            if base_name and str(base_name).strip():
                return str(base_name).strip()
        except (OSError, json.JSONDecodeError):
            pass

    return DEFAULT_BASE_MODEL


def load_done_pair_ids(out_path: Path) -> Set[str]:
    """Loads already-generated `pair_id` values from an existing candidates JSONL."""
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
                pid = obj.get("pair_id")
                if pid:
                    done.add(str(pid))
            except json.JSONDecodeError:
                continue
    return done


def iter_valid_soap_records(input_path: Path) -> Iterator[Dict[str, Any]]:
    """
    Yields parsed SOAP records from a JSONL file, safely skipping blank lines,
    commented lines (e.g., `// {...}` on line 1 of `dataset/train_sft.jsonl`),
    malformed JSON, and unpopulated records.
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
            parsed = load_soap_record(raw)
            if parsed is not None:
                yield parsed


def build_sft_messages(
    parsed: Dict[str, Any],
    include_candidate_hint: bool = False,
) -> List[Dict[str, str]]:
    """Builds ChatML messages matching SFT training & evaluation prompt format (no candidate hint by default)."""
    user_prompt = format_positive_diseases_prompt(
        clinical_findings=parsed["clinical_presentation"],
        target_disease=parsed["target_disease"],
        include_candidate_hint=include_candidate_hint,
    )
    return [
        {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


def _get_eos_token_ids(tokenizer: Any) -> Any:
    """Returns EOS token ID(s), including Llama-3/3.1 `<|eot_id|>` when present."""
    eos_ids: List[int] = []
    if getattr(tokenizer, "eos_token_id", None) is not None:
        if isinstance(tokenizer.eos_token_id, list):
            eos_ids.extend(int(i) for i in tokenizer.eos_token_id)
        else:
            eos_ids.append(int(tokenizer.eos_token_id))

    try:
        eot_id = tokenizer.convert_tokens_to_ids("<|eot_id|>")
        unk_id = getattr(tokenizer, "unk_token_id", None)
        if isinstance(eot_id, int) and eot_id >= 0 and eot_id != unk_id and eot_id not in eos_ids:
            eos_ids.append(eot_id)
    except Exception:
        pass

    if not eos_ids:
        return None
    return eos_ids if len(eos_ids) > 1 else eos_ids[0]


def generate_k_candidates(
    model: Any,
    tokenizer: Any,
    messages: List[Dict[str, str]],
    num_samples: int = 4,
    temperature: float = 0.8,
    top_p: float = 0.9,
    max_new_tokens: int = 384,
) -> List[str]:
    """
    Generates `num_samples` candidate completions for one case.
    Uses `num_return_sequences` for batched sampling when `temperature > 0.0`,
    with a clean sequential fallback on OOM or runtime error.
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
    eos_token_id = _get_eos_token_ids(tokenizer)
    pad_token_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id

    gen_kwargs: Dict[str, Any] = {
        "max_new_tokens": max_new_tokens,
        "do_sample": do_sample,
        "pad_token_id": pad_token_id,
        "use_cache": True,
    }
    if eos_token_id is not None:
        gen_kwargs["eos_token_id"] = eos_token_id
    if do_sample:
        gen_kwargs["temperature"] = temperature
        gen_kwargs["top_p"] = top_p

    effective_k = num_samples if do_sample else 1

    def _decode_outputs(outputs: Any) -> List[str]:
        decoded: List[str] = []
        for seq in outputs:
            gen_tokens = seq[prompt_len:]
            text = tokenizer.decode(gen_tokens, skip_special_tokens=True)
            decoded.append(normalize_multiline_text(text))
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
    """Builds a JSONL-serializable on-policy candidate record."""
    return {
        "pair_id": parsed["pair_id"],
        "case_id": parsed["case_id"],
        "target_disease": parsed["target_disease"],
        "clinical_label": parsed["clinical_label"],
        "input": normalize_multiline_text(parsed["clinical_presentation"]),
        "chosen": normalize_multiline_text(parsed["target_output"]),
        "adapter_path": str(adapter_path),
        "base_model": str(base_model),
        "generation_config": dict(generation_config),
        "candidates": [normalize_multiline_text(c) for c in candidates],
    }


def _update_preview_stats(
    stats: Dict[str, int],
    gt_label: str,
    target_disease: str,
    gt_output: str,
    candidates: List[str],
) -> None:
    """Updates running pilot diagnostic counts for generated candidates."""
    stats["cases"] += 1
    has_label_flip = False
    has_format_or_disease_err = False
    has_non_identical = False

    gt_norm = normalize_multiline_text(gt_output)
    gt_lbl = str(gt_label or "").strip().upper()

    for cand in candidates:
        c_norm = normalize_multiline_text(cand)
        if not c_norm:
            has_format_or_disease_err = True
            continue
        if c_norm != gt_norm:
            has_non_identical = True
        parsed_c = parse_structured_3part_output(c_norm)
        c_lbl = parsed_c["clinical_label"]
        if c_lbl in ("POSITIVE", "NEGATIVE") and c_lbl != gt_lbl:
            has_label_flip = True
        elif not parsed_c["has_3part_format"] or not parsed_c["target_disease"] or not check_disease_match(
            parsed_c["target_disease"], target_disease
        ):
            has_format_or_disease_err = True

    if has_label_flip:
        stats["label_mismatch"] += 1
    elif has_format_or_disease_err:
        stats["format_or_disease_error"] += 1
    if has_non_identical:
        stats["non_identical"] += 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate K on-policy SFT candidate completions per case for DPO triage & judging"
    )
    parser.add_argument("--input_file", default="dataset/train_sft.jsonl")
    parser.add_argument("--output_file", default="dataset/raw_dpo_pairs.jsonl")
    parser.add_argument(
        "--adapter_path",
        default="checkpoints/final_adapter",
        help="Path to SFT LoRA adapter (e.g., checkpoints/final_adapter or checkpoints/checkpoint-110)",
    )
    parser.add_argument(
        "--base_model",
        default=None,
        help="Base model HF ID/path (defaults to adapter_config.json base_model_name_or_path)",
    )
    parser.add_argument("-k", "--num_samples", type=int, default=4, help="Number of candidates per case (K)")
    parser.add_argument("--temperature", type=float, default=0.8)
    parser.add_argument("--top_p", type=float, default=0.9)
    parser.add_argument("--max_new_tokens", type=int, default=384)
    parser.add_argument("--limit", type=int, default=0, help="0 = process all valid records")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--test_benchmark_file",
        default="dataset/test_benchmark.jsonl",
        help="Path to test_benchmark.jsonl used to enforce zero patient leakage",
    )
    parser.add_argument(
        "--include_candidate_hint",
        action="store_true",
        help="Include Candidate Target Disease in prompts (default: False / open-ended)",
    )
    parser.add_argument(
        "--no_candidate_hint",
        action="store_true",
        help="Omit Candidate Target Disease in prompts (default behavior)",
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

    # Strict leakage guardrail: never run on-policy generation on test_benchmark
    if "test_benchmark" in input_path.name.lower():
        raise ValueError(
            f"Refusing to generate on-policy DPO candidates from test benchmark file '{input_path}'. "
            "Use dataset/train_sft.jsonl to prevent test leakage."
        )

    test_case_ids = load_test_case_ids(args.test_benchmark_file)
    base_model = resolve_base_model_name(args.adapter_path, args.base_model)
    include_candidate_hint = args.include_candidate_hint and not args.no_candidate_hint
    adapter_exists = os.path.isdir(args.adapter_path) and os.path.isfile(
        os.path.join(args.adapter_path, "adapter_config.json")
    )

    if args.dry_run:
        preview_limit = args.limit if args.limit > 0 else 2
        total_valid = 0
        leaked_skipped = 0
        shown = 0
        for parsed in iter_valid_soap_records(input_path):
            cid = str(parsed.get("case_id") or "")
            if cid and cid in test_case_ids:
                leaked_skipped += 1
                continue
            total_valid += 1
            if shown < preview_limit:
                msgs = build_sft_messages(parsed, include_candidate_hint=include_candidate_hint)
                print("=" * 70)
                print(
                    f"[DRY RUN {shown + 1}] pair_id={parsed['pair_id']} | "
                    f"label={parsed['clinical_label']} | disease={parsed['target_disease']}"
                )
                print("=" * 70)
                user_text = msgs[1]["content"]
                print(user_text[:1000] + ("\n...[truncated]" if len(user_text) > 1000 else ""))
                shown += 1

        print("\n--- On-Policy Candidate Generation Dry Run Summary ---")
        print(f"Input File:          {input_path}")
        print(f"Valid Records:       {total_valid}")
        print(f"Leakage Skipped:     {leaked_skipped}")
        print(f"Adapter Path:        {args.adapter_path} (ready={adapter_exists})")
        print(f"Resolved Base Model: {base_model}")
        print(f"Candidate Hint:      {include_candidate_hint}")
        print(
            f"Sampling Config:     K={args.num_samples}, temp={args.temperature}, "
            f"top_p={args.top_p}, max_new_tokens={args.max_new_tokens}"
        )
        print(f"\n[SUCCESS] Dry run previewed {shown} record(s). No model loaded.")
        return

    if not HF_AVAILABLE:
        print(f"\n[ERROR] Required ML packages not found: {_IMPORT_ERROR_MSG}")
        print("Please install required dependencies via:")
        print("    pip install -r requirements.txt")
        sys.exit(1)

    if not adapter_exists:
        raise FileNotFoundError(
            f"SFT adapter directory or adapter_config.json not found at '{args.adapter_path}'."
        )

    load_hf_token(login_hub=True)

    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)

    is_cuda = torch.cuda.is_available()
    use_bf16 = is_cuda and torch.cuda.is_bf16_supported()
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16

    print("=" * 75)
    print(" On-Policy SFT Candidate Generation")
    print(f" Input File:     {input_path}")
    print(f" Output File:    {args.output_file}")
    print(f" Adapter Path:   {args.adapter_path}")
    print(f" Base Model:     {base_model}")
    print(f" Candidate Hint: {include_candidate_hint}")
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
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    print(f"\n[2/3] Loading 4-bit base model ({base_model}, compute_dtype={compute_dtype})...")
    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=compute_dtype,
        bnb_4bit_use_double_quant=True,
    )
    base_llm = AutoModelForCausalLM.from_pretrained(
        base_model,
        quantization_config=bnb_config,
        torch_dtype=compute_dtype,
        device_map="auto",
    )

    print(f"\n[3/3] Attaching SFT adapter from {args.adapter_path}...")
    model = PeftModel.from_pretrained(base_llm, args.adapter_path)
    model.eval()

    out_path = Path(args.output_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done_ids = load_done_pair_ids(out_path)
    if done_ids:
        print(f"Resuming from existing output: {len(done_ids)} pair_ids already completed.")

    gen_cfg = {
        "num_samples": args.num_samples,
        "temperature": args.temperature,
        "top_p": args.top_p,
        "max_new_tokens": args.max_new_tokens,
        "include_candidate_hint": include_candidate_hint,
        "seed": args.seed,
    }

    stats = {
        "cases": 0,
        "label_mismatch": 0,
        "format_or_disease_error": 0,
        "non_identical": 0,
    }
    processed = 0
    skipped_done = 0
    skipped_leak = 0

    with out_path.open("a", encoding="utf-8") as fout:
        for parsed in iter_valid_soap_records(input_path):
            cid = str(parsed.get("case_id") or "")
            if cid and cid in test_case_ids:
                skipped_leak += 1
                continue

            pair_id = str(parsed["pair_id"])
            if pair_id in done_ids:
                skipped_done += 1
                continue

            messages = build_sft_messages(parsed, include_candidate_hint=include_candidate_hint)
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
            done_ids.add(pair_id)

            _update_preview_stats(
                stats=stats,
                gt_label=parsed["clinical_label"],
                target_disease=parsed["target_disease"],
                gt_output=parsed["target_output"],
                candidates=candidates,
            )
            processed += 1

            if processed % 25 == 0:
                n = max(1, stats["cases"])
                print(
                    f"Generated {processed} cases (total saved: {len(done_ids)}) | "
                    f"label_mismatch={stats['label_mismatch']} ({100.0 * stats['label_mismatch'] / n:.1f}%) | "
                    f"fmt/dis_err={stats['format_or_disease_error']} ({100.0 * stats['format_or_disease_error'] / n:.1f}%) | "
                    f"non_identical={stats['non_identical']} ({100.0 * stats['non_identical'] / n:.1f}%)"
                )

            if args.limit and processed >= args.limit:
                break

    n = max(1, stats["cases"])
    print("\n--- On-Policy Candidate Generation Complete ---")
    print(f"Newly generated: {processed} | Skipped existing: {skipped_done} | Leakage blocked: {skipped_leak}")
    print(f"Total saved in {out_path}: {len(done_ids)}")
    if stats["cases"] > 0:
        print(
            f"Triage preview (this run): "
            f"label_mismatch={stats['label_mismatch']}/{stats['cases']} ({100.0 * stats['label_mismatch'] / n:.1f}%), "
            f"fmt/dis_err={stats['format_or_disease_error']}/{stats['cases']} ({100.0 * stats['format_or_disease_error'] / n:.1f}%), "
            f"non_identical={stats['non_identical']}/{stats['cases']} ({100.0 * stats['non_identical'] / n:.1f}%)"
        )


if __name__ == "__main__":
    main()
