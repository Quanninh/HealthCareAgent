import os
import sys
import json
import shutil
import inspect
import argparse
from pathlib import Path
from typing import Dict, Any, Optional, List, Set

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from finetune.dataset_loader import (
    DEFAULT_SYSTEM_PROMPT,
    format_positive_diseases_prompt,
    load_hf_token,
)

# Hugging Face / PyTorch / TRL imports with friendly fallbacks for local CPU dry-runs & tests
try:
    import torch
    from datasets import load_dataset
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from peft import PeftModel
    from trl import DPOConfig, DPOTrainer
    HF_DPO_AVAILABLE = True
    _IMPORT_ERROR_MSG = ""
except ImportError as e:
    HF_DPO_AVAILABLE = False
    _IMPORT_ERROR_MSG = str(e)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Post-SFT QLoRA DPO Training (Dual-Adapter Reference)")
    parser.add_argument("--base_model", default="meta-llama/Llama-3.1-8B-Instruct")
    parser.add_argument(
        "--sft_adapter_path",
        default="checkpoints/final_adapter",
        help="Path to trained SFT LoRA adapter (used for both trainable policy and frozen SFT reference)",
    )
    parser.add_argument("--train_file", default="dataset/train_dpo.jsonl")
    parser.add_argument("--val_file", default="dataset/val_dpo.jsonl")
    parser.add_argument("--output_dir", default="outputs/dpo_qlora")
    parser.add_argument("--beta", type=float, default=0.1)
    parser.add_argument("--rpo_alpha", type=float, default=0.5, help="NLL anchor on chosen (0.0 to disable)")
    parser.add_argument("--learning_rate", type=float, default=2e-5)
    parser.add_argument("--num_train_epochs", type=float, default=1.0)
    parser.add_argument("--max_steps", type=int, default=-1, help="Optional max optimizer steps (>0 overrides epochs)")
    parser.add_argument("--per_device_train_batch_size", type=int, default=2)
    parser.add_argument("--gradient_accumulation_steps", type=int, default=8)
    parser.add_argument("--max_prompt_length", type=int, default=1536)
    parser.add_argument("--max_length", type=int, default=2048)
    parser.add_argument("--logging_steps", type=int, default=10)
    parser.add_argument("--eval_steps", type=int, default=25)
    parser.add_argument("--save_steps", type=int, default=25)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--report_to", type=str, default="none", help="Experiment tracking backend ('none' or 'wandb')")
    parser.add_argument("--wandb_entity", type=str, default="HealthCareAgent", help="W&B entity/team name")
    parser.add_argument("--wandb_project", type=str, default="health_care_agent", help="W&B project name")
    parser.add_argument("--wandb_run_name", type=str, default=None, help="Optional W&B run name")
    parser.add_argument("--wandb_tags", type=str, default=None, help="Optional comma-separated W&B tags")
    parser.add_argument(
        "--include_candidate_hint",
        action="store_true",
        help="Include Candidate Target Disease in dynamically formatted prompts (default: False to match SFT)",
    )
    parser.add_argument(
        "--no_candidate_hint",
        action="store_true",
        help="Omit Candidate Target Disease in dynamically formatted prompts (default behavior)",
    )
    parser.add_argument(
        "--dry_run",
        action="store_true",
        help="Validate DPO dataset files, schema, adapter path, and patient leakage without loading the LLM",
    )
    return parser.parse_args(argv)


def _read_jsonl_records(path: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def format_dpo_example(
    record: Dict[str, Any],
    include_candidate_hint: bool = False,
) -> Dict[str, Any]:
    """
    Converts a template-free DPO record (`input`, `chosen`, `rejected`) into
    TRL DPOTrainer's conversational format (`prompt`, `chosen`, `rejected`)
    using the exact SFT system prompt and `format_positive_diseases_prompt`.
    If the record already has a conversational `prompt`, preserves it.
    """
    if isinstance(record.get("prompt"), list) and record["prompt"]:
        prompt_msgs = record["prompt"]
    else:
        clinical_findings = str(record.get("input") or "").strip()
        target_disease = record.get("target_disease")
        user_prompt = format_positive_diseases_prompt(
            clinical_findings=clinical_findings,
            target_disease=target_disease,
            include_candidate_hint=include_candidate_hint,
        )
        prompt_msgs = [
            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

    chosen_val = record["chosen"]
    rejected_val = record["rejected"]
    chosen_msgs = (
        chosen_val
        if isinstance(chosen_val, list)
        else [{"role": "assistant", "content": str(chosen_val).strip()}]
    )
    rejected_msgs = (
        rejected_val
        if isinstance(rejected_val, list)
        else [{"role": "assistant", "content": str(rejected_val).strip()}]
    )
    return {
        "prompt": prompt_msgs,
        "chosen": chosen_msgs,
        "rejected": rejected_msgs,
    }


def _validate_record_keys(rec: Dict[str, Any], split_name: str, idx: int) -> None:
    if "chosen" not in rec or "rejected" not in rec:
        raise ValueError(f"{split_name} record {idx} missing 'chosen' or 'rejected'")
    if "input" not in rec and "prompt" not in rec:
        raise ValueError(f"{split_name} record {idx} missing both 'input' and 'prompt'")


def validate_dpo_inputs_dry_run(
    train_file: str,
    val_file: Optional[str],
    sft_adapter_path: str,
) -> Dict[str, Any]:
    """Validates DPO JSONL files, required keys, class balance, and zero train/val patient leakage."""
    if not os.path.exists(train_file):
        raise FileNotFoundError(f"Training DPO file not found: {train_file}")

    train_records = _read_jsonl_records(train_file)
    if not train_records:
        raise ValueError(f"Training DPO file is empty: {train_file}")

    for idx, rec in enumerate(train_records):
        _validate_record_keys(rec, "Train", idx)

    val_records: List[Dict[str, Any]] = []
    if val_file and os.path.exists(val_file):
        val_records = _read_jsonl_records(val_file)
        for idx, rec in enumerate(val_records):
            _validate_record_keys(rec, "Val", idx)

    train_case_ids: Set[str] = {str(r["case_id"]) for r in train_records if r.get("case_id")}
    val_case_ids: Set[str] = {str(r["case_id"]) for r in val_records if r.get("case_id")}
    overlap = train_case_ids & val_case_ids
    if overlap:
        raise ValueError(f"Patient leakage detected between train_dpo and val_dpo: {len(overlap)} shared case_ids")

    adapter_exists = os.path.isdir(sft_adapter_path) and os.path.isfile(
        os.path.join(sft_adapter_path, "adapter_config.json")
    )

    return {
        "train_count": len(train_records),
        "train_positive": sum(1 for r in train_records if str(r.get("clinical_label", "")).upper() == "POSITIVE"),
        "train_negative": sum(1 for r in train_records if str(r.get("clinical_label", "")).upper() == "NEGATIVE"),
        "val_count": len(val_records),
        "val_positive": sum(1 for r in val_records if str(r.get("clinical_label", "")).upper() == "POSITIVE"),
        "val_negative": sum(1 for r in val_records if str(r.get("clinical_label", "")).upper() == "NEGATIVE"),
        "train_val_case_id_overlap": len(overlap),
        "sft_adapter_ready": adapter_exists,
    }


def flatten_saved_adapter_dir(final_dir: str, adapter_name: str = "dpo") -> str:
    """
    When PEFT saves a non-'default' adapter via `save_pretrained(final_dir, selected_adapters=['dpo'])`,
    it writes files into `final_dir/dpo/`. This promotes those files into `final_dir/` so downstream
    tools (like `finetune/evaluate_model.py --adapter_path <final_dir>`) can load it directly.
    """
    final_path = Path(final_dir)
    nested_dir = final_path / adapter_name
    if nested_dir.is_dir() and (nested_dir / "adapter_config.json").is_file():
        for item in nested_dir.iterdir():
            dest = final_path / item.name
            if dest.exists():
                if dest.is_dir():
                    shutil.rmtree(dest)
                else:
                    dest.unlink()
            shutil.move(str(item), str(dest))
        nested_dir.rmdir()
    return str(final_path)


def freeze_reference_adapter(model: Any, ref_adapter_name: str = "sft_ref") -> None:
    """Ensures all parameters belonging to the frozen reference adapter have requires_grad=False."""
    for name, param in model.named_parameters():
        if f".{ref_adapter_name}." in name or name.endswith(f".{ref_adapter_name}"):
            param.requires_grad = False


def main(argv=None):
    args = parse_args(argv)
    load_hf_token(login_hub=not args.dry_run)
    include_candidate_hint = args.include_candidate_hint and not args.no_candidate_hint
    tracking_info = (
        f"report_to={args.report_to} ({args.wandb_entity}/{args.wandb_project})"
        if args.report_to == "wandb"
        else f"report_to={args.report_to}"
    )

    print("=" * 75)
    print(" Post-SFT QLoRA DPO Training (Dual-Adapter Reference)")
    print(f" Base Model:       {args.base_model}")
    print(f" SFT Adapter:      {args.sft_adapter_path}")
    print(f" Train File:       {args.train_file}")
    print(f" Val File:         {args.val_file}")
    print(f" Output Directory: {args.output_dir}")
    print(f" Candidate Hint:   {include_candidate_hint}")
    print(
        f" DPO Config:       beta={args.beta}, rpo_alpha={args.rpo_alpha}, "
        f"lr={args.learning_rate}, epochs={args.num_train_epochs}"
        + (f", max_steps={args.max_steps}" if args.max_steps and args.max_steps > 0 else "")
    )
    print(
        f" Batch / Lengths:  bs={args.per_device_train_batch_size}, "
        f"grad_accum={args.gradient_accumulation_steps}, "
        f"max_prompt={args.max_prompt_length}, max_len={args.max_length}"
    )
    print(f" Tracking:         {tracking_info}")
    print("=" * 75)

    if args.dry_run:
        stats = validate_dpo_inputs_dry_run(
            train_file=args.train_file,
            val_file=args.val_file,
            sft_adapter_path=args.sft_adapter_path,
        )
        print("\n--- Dry Run Validation ---")
        print(json.dumps(stats, indent=2))
        if not stats["sft_adapter_ready"]:
            print(f"[WARNING] SFT adapter not found at '{args.sft_adapter_path}'. Pass --sft_adapter_path before training.")
        print("[SUCCESS] DPO dataset schema and split integrity validated. Exiting dry run.")
        return

    if not HF_DPO_AVAILABLE:
        print(f"\n[ERROR] Required packages not found: {_IMPORT_ERROR_MSG}")
        print("Please install required dependencies via:")
        print("    pip install -r requirements.txt")
        sys.exit(1)

    if not os.path.isdir(args.sft_adapter_path):
        raise FileNotFoundError(
            f"SFT adapter directory not found at '{args.sft_adapter_path}'. "
            "Pass --sft_adapter_path pointing to your trained SFT final_adapter."
        )
    if not os.path.exists(args.train_file):
        raise FileNotFoundError(
            f"DPO train file not found at '{args.train_file}'. "
            "Run RLHF/generate_dpo_rejected.py and RLHF/prepare_dpo_dataset.py first."
        )

    is_cuda = torch.cuda.is_available()
    use_bf16 = is_cuda and torch.cuda.is_bf16_supported()
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=compute_dtype,
        bnb_4bit_use_double_quant=True,
    )

    print(f"\n[1/4] Loading tokenizer from {args.base_model}...")
    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "left"  # recommended for DPO batching

    print(f"\n[2/4] Loading 4-bit base model and attaching dual SFT adapters (compute_dtype={compute_dtype})...")
    base_model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        quantization_config=bnb_config,
        torch_dtype=compute_dtype,
        device_map="auto",
    )
    base_model.config.use_cache = False

    # Inspect TRL DPOConfig API before loading PEFT adapters so we handle both legacy and TRL >= 1.x cleanly
    dpo_config_sig = inspect.signature(DPOConfig.__init__).parameters
    use_explicit_ref_adapter = (
        "model_adapter_name" in dpo_config_sig and "ref_adapter_name" in dpo_config_sig
    )

    if use_explicit_ref_adapter:
        # Legacy TRL (<1.0): trainable ("dpo") + frozen reference ("sft_ref") on 1 shared 4-bit base
        model = PeftModel.from_pretrained(
            base_model,
            args.sft_adapter_path,
            is_trainable=True,
            adapter_name="dpo",
        )
        load_adapter_sig = inspect.signature(model.load_adapter).parameters
        if "is_trainable" in load_adapter_sig:
            model.load_adapter(args.sft_adapter_path, adapter_name="sft_ref", is_trainable=False)
        else:
            model.load_adapter(args.sft_adapter_path, adapter_name="sft_ref")
        freeze_reference_adapter(model, ref_adapter_name="sft_ref")
        model.set_adapter("dpo")
        active_adapter = "dpo"
    else:
        # TRL >= 1.x (e.g., 1.19.0): load as "default"; DPOTrainer clones it into a frozen "ref" adapter
        model = PeftModel.from_pretrained(
            base_model,
            args.sft_adapter_path,
            is_trainable=True,
        )
        active_adapter = "default"
        print("[INFO] TRL will automatically clone the 'default' SFT adapter into a frozen 'ref' reference adapter.")

    print("\n[3/4] Loading & formatting DPO preference datasets...")
    raw_train = load_dataset("json", data_files=args.train_file, split="train")
    train_dataset = raw_train.map(
        lambda rec: format_dpo_example(rec, include_candidate_hint=include_candidate_hint),
        remove_columns=raw_train.column_names,
    )
    eval_dataset = None
    if args.val_file and os.path.exists(args.val_file):
        raw_eval = load_dataset("json", data_files=args.val_file, split="train")
        eval_dataset = raw_eval.map(
            lambda rec: format_dpo_example(rec, include_candidate_hint=include_candidate_hint),
            remove_columns=raw_eval.column_names,
        )
    print(
        f"Loaded train_dpo: {len(train_dataset)} pairs"
        + (f" | val_dpo: {len(eval_dataset)} pairs" if eval_dataset is not None else " | no val split")
    )

    print("\n[4/4] Configuring TRL DPOTrainer...")
    dpo_kwargs: Dict[str, Any] = {
        "output_dir": args.output_dir,
        "beta": args.beta,
        "learning_rate": args.learning_rate,
        "lr_scheduler_type": "cosine",
        "num_train_epochs": args.num_train_epochs,
        "per_device_train_batch_size": args.per_device_train_batch_size,
        "per_device_eval_batch_size": args.per_device_train_batch_size,
        "gradient_accumulation_steps": args.gradient_accumulation_steps,
        "max_length": args.max_length,
        "bf16": use_bf16,
        "fp16": (not use_bf16 and is_cuda),
        "gradient_checkpointing": True,
        "logging_steps": args.logging_steps,
        "save_strategy": "steps",
        "save_steps": args.save_steps,
        "save_total_limit": 3,
        "load_best_model_at_end": eval_dataset is not None,
        "seed": args.seed,
    }

    if use_explicit_ref_adapter:
        dpo_kwargs["model_adapter_name"] = "dpo"
        dpo_kwargs["ref_adapter_name"] = "sft_ref"

    if "max_prompt_length" in dpo_config_sig:
        dpo_kwargs["max_prompt_length"] = args.max_prompt_length

    if args.rpo_alpha > 0:
        if "rpo_alpha" in dpo_config_sig:
            dpo_kwargs["loss_type"] = "sigmoid"
            dpo_kwargs["rpo_alpha"] = args.rpo_alpha
        elif "loss_weights" in dpo_config_sig:
            dpo_kwargs["loss_type"] = ["sigmoid", "sft"]
            dpo_kwargs["loss_weights"] = [1.0, args.rpo_alpha]
            print(f"[INFO] Using TRL 1.x NLL-anchored DPO loss: loss_type=['sigmoid', 'sft'], loss_weights=[1.0, {args.rpo_alpha}].")
        else:
            dpo_kwargs["loss_type"] = "sigmoid"
            print("[WARNING] Installed TRL version does not support `rpo_alpha` or `loss_weights`; proceeding with standard sigmoid DPO loss.")
    else:
        dpo_kwargs["loss_type"] = "sigmoid"

    if args.max_steps and args.max_steps > 0:
        dpo_kwargs["max_steps"] = args.max_steps

    if args.report_to == "wandb":
        os.environ["WANDB_ENTITY"] = args.wandb_entity
        os.environ["WANDB_PROJECT"] = args.wandb_project
        if args.wandb_tags:
            os.environ["WANDB_TAGS"] = args.wandb_tags
        dpo_kwargs["report_to"] = "wandb"
        if args.wandb_run_name and "run_name" in dpo_config_sig:
            dpo_kwargs["run_name"] = args.wandb_run_name
    else:
        dpo_kwargs["report_to"] = args.report_to

    if "warmup_ratio" in dpo_config_sig:
        dpo_kwargs["warmup_ratio"] = 0.1
    elif "warmup_steps" in dpo_config_sig:
        dpo_kwargs["warmup_steps"] = 10

    eval_strat = "steps" if eval_dataset is not None else "no"
    if "eval_strategy" in dpo_config_sig:
        dpo_kwargs["eval_strategy"] = eval_strat
    elif "evaluation_strategy" in dpo_config_sig:
        dpo_kwargs["evaluation_strategy"] = eval_strat

    if eval_dataset is not None:
        dpo_kwargs["eval_steps"] = args.eval_steps

    dpo_args = DPOConfig(**dpo_kwargs)

    trainer_sig = inspect.signature(DPOTrainer.__init__).parameters
    trainer_kwargs: Dict[str, Any] = {
        "model": model,
        "ref_model": None,
        "args": dpo_args,
        "train_dataset": train_dataset,
        "eval_dataset": eval_dataset,
    }
    if "processing_class" in trainer_sig:
        trainer_kwargs["processing_class"] = tokenizer
    else:
        trainer_kwargs["tokenizer"] = tokenizer

    trainer = DPOTrainer(**trainer_kwargs)

    print("Trainable Parameters:")
    trainer.model.print_trainable_parameters()

    print("\n>>> Commencing Post-SFT QLoRA DPO Training Loop...")
    trainer.train()

    final_dir = os.path.join(args.output_dir, "final_dpo_adapter")
    os.makedirs(final_dir, exist_ok=True)
    model.set_adapter(active_adapter)
    model.save_pretrained(final_dir, selected_adapters=[active_adapter])
    flatten_saved_adapter_dir(final_dir, adapter_name=active_adapter)
    tokenizer.save_pretrained(final_dir)
    print(f"Saved DPO adapter to {final_dir}")


if __name__ == "__main__":
    main()
