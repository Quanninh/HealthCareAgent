"""Post-RAFT / Post-SFT QLoRA DPO Trainer (Dual-Adapter Reference, 4-field JSON)."""

import argparse
import inspect
import json
import os
import sys
from collections import Counter
from typing import Any, Dict, List, Optional, Set

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import load_hf_token
from core.dataset import read_jsonl
from core.diagnostics import compute_length_diagnostics
from core.modeling import (
    build_4bit_bnb_config,
    configure_pad_token,
    flatten_saved_adapter_dir,
)
from core.prompts import build_clinical_messages, serialize_clinical_output

try:
    import torch
    from datasets import load_dataset
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import DPOConfig, DPOTrainer
    HF_DPO_AVAILABLE = True
    _IMPORT_ERROR_MSG = ""
except ImportError as e:
    HF_DPO_AVAILABLE = False
    _IMPORT_ERROR_MSG = str(e)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Post-RAFT/SFT QLoRA DPO Training (Dual-Adapter Reference, 4-field JSON)"
    )
    parser.add_argument("--base_model", default="meta-llama/Llama-3.1-8B-Instruct")
    parser.add_argument(
        "--sft_adapter_path",
        default="checkpoints/raft_adapter",
        help="Path to trained RAFT or SFT LoRA adapter (used for trainable policy & frozen reference)",
    )
    parser.add_argument("--train_file", default="dataset/dpo_dataset/train_dpo_onpolicy.jsonl")
    parser.add_argument("--val_file", default="dataset/dpo_dataset/val_dpo_onpolicy.jsonl")
    parser.add_argument("--output_dir", default="outputs/dpo_qlora")
    parser.add_argument("--beta", type=float, default=0.2)
    parser.add_argument("--rpo_alpha", type=float, default=0.1, help="NLL anchor on chosen (0.0 to disable)")
    parser.add_argument("--learning_rate", type=float, default=5e-6)
    parser.add_argument("--num_train_epochs", type=float, default=1.0)
    parser.add_argument("--max_steps", type=int, default=-1, help="Optional max optimizer steps (>0 overrides epochs)")
    parser.add_argument("--per_device_train_batch_size", type=int, default=2)
    parser.add_argument("--gradient_accumulation_steps", type=int, default=8)
    parser.add_argument(
        "--max_prompt_length",
        type=int,
        default=3584,
        help="Max prompt tokens (3584 covers RAFT prompt + retrieved context; use 2560 for non-RAFT)",
    )
    parser.add_argument(
        "--max_length",
        type=int,
        default=5632,
        help="Max total tokens (5632 covers RAFT prompt + compact JSON completion; use 4608 for non-RAFT)",
    )
    parser.add_argument("--logging_steps", type=int, default=10)
    parser.add_argument("--eval_steps", type=int, default=25)
    parser.add_argument("--save_steps", type=int, default=25)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--report_to", type=str, default="none", help="Experiment tracking backend ('none' or 'wandb')")
    parser.add_argument("--wandb_entity", type=str, default="HealthCareAgent")
    parser.add_argument("--wandb_project", type=str, default="health_care_agent")
    parser.add_argument("--wandb_run_name", type=str, default=None)
    parser.add_argument("--wandb_tags", type=str, default=None)
    parser.add_argument(
        "--dry_run",
        action="store_true",
        help="Validate DPO dataset files, schema, adapter path, lengths, and leakage without loading the LLM",
    )
    return parser.parse_args(argv)


def format_dpo_example(record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Converts a 4-field DPO record (`input`, `retrieved_context`, `chosen`, `rejected`)
    into TRL DPOTrainer conversational format (`prompt`, `chosen`, `rejected`),
    preserving `retrieved_context` so RAFT-DPO prompts match RAFT training (omitted in Bucket C).
    """
    if isinstance(record.get("prompt"), list) and record["prompt"]:
        prompt_msgs = record["prompt"]
    else:
        clinical_findings = str(record.get("input") or "").strip()
        retrieved_context = record.get("retrieved_context")
        prompt_msgs = build_clinical_messages(
            clinical_findings=clinical_findings,
            retrieved_context=retrieved_context if retrieved_context else None,
        )

    chosen_val = record["chosen"]
    rejected_val = record["rejected"]
    chosen_msgs = (
        chosen_val
        if isinstance(chosen_val, list)
        else [{"role": "assistant", "content": serialize_clinical_output(chosen_val)}]
    )
    rejected_msgs = (
        rejected_val
        if isinstance(rejected_val, list)
        else [{"role": "assistant", "content": serialize_clinical_output(rejected_val)}]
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
    max_prompt_length: int = 3584,
    max_length: int = 5632,
) -> Dict[str, Any]:
    """Validates DPO JSONL files, required keys, distributions, lengths, and zero train/val patient leakage."""
    if not os.path.exists(train_file):
        raise FileNotFoundError(f"Training DPO file not found: {train_file}")

    train_records = read_jsonl(train_file)
    if not train_records:
        raise ValueError(f"Training DPO file is empty: {train_file}")

    for idx, rec in enumerate(train_records):
        _validate_record_keys(rec, "Train", idx)

    val_records: List[Dict[str, Any]] = []
    if val_file and os.path.exists(val_file):
        val_records = read_jsonl(val_file)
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

    train_len_diag = compute_length_diagnostics(
        train_records,
        thresholds=(max_prompt_length, max_length),
    )

    return {
        "train_count": len(train_records),
        "train_splits": dict(sorted(Counter(str(r.get("split") or "unknown") for r in train_records).items())),
        "train_raft_buckets": dict(sorted(Counter(str(r.get("raft_bucket") or "unknown") for r in train_records).items())),
        "train_error_modes": dict(sorted(Counter(str(r.get("error_mode") or "UNKNOWN") for r in train_records).items())),
        "val_count": len(val_records),
        "val_splits": dict(sorted(Counter(str(r.get("split") or "unknown") for r in val_records).items())),
        "val_raft_buckets": dict(sorted(Counter(str(r.get("raft_bucket") or "unknown") for r in val_records).items())),
        "val_error_modes": dict(sorted(Counter(str(r.get("error_mode") or "UNKNOWN") for r in val_records).items())),
        "train_val_case_id_overlap": len(overlap),
        "sft_adapter_ready": adapter_exists,
        "length_diagnostics": train_len_diag,
    }


def freeze_reference_adapter(model: Any, ref_adapter_name: str = "sft_ref") -> None:
    """Ensures all parameters belonging to the frozen reference adapter have requires_grad=False."""
    for name, param in model.named_parameters():
        if f".{ref_adapter_name}." in name or name.endswith(f".{ref_adapter_name}"):
            param.requires_grad = False


def main(argv=None):
    args = parse_args(argv)
    load_hf_token(login_hub=not args.dry_run)
    tracking_info = (
        f"report_to={args.report_to} ({args.wandb_entity}/{args.wandb_project})"
        if args.report_to == "wandb"
        else f"report_to={args.report_to}"
    )

    print("=" * 75)
    print(" Post-RAFT/SFT QLoRA DPO Training (4-Field JSON)")
    print(f" Base Model:       {args.base_model}")
    print(f" Adapter Path:     {args.sft_adapter_path}")
    print(f" Train File:       {args.train_file}")
    print(f" Val File:         {args.val_file}")
    print(f" Output Directory: {args.output_dir}")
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
            max_prompt_length=args.max_prompt_length,
            max_length=args.max_length,
        )
        print("\n--- Dry Run Validation ---")
        print(json.dumps(stats, indent=2))
        if not stats["sft_adapter_ready"]:
            print(f"[WARNING] Adapter not found at '{args.sft_adapter_path}'. Pass --sft_adapter_path before training.")
        print("[SUCCESS] DPO dataset schema and split integrity validated. Exiting dry run.")
        return

    if not HF_DPO_AVAILABLE:
        print(f"\n[ERROR] Required packages not found: {_IMPORT_ERROR_MSG}")
        print("Please install required dependencies via: pip install -r requirements.txt")
        sys.exit(1)

    if not os.path.isdir(args.sft_adapter_path):
        raise FileNotFoundError(
            f"Adapter directory not found at '{args.sft_adapter_path}'. "
            "Pass --sft_adapter_path pointing to your trained RAFT/SFT adapter."
        )
    if not os.path.exists(args.train_file):
        raise FileNotFoundError(f"DPO train file not found at '{args.train_file}'.")

    is_cuda = torch.cuda.is_available()
    use_bf16 = is_cuda and torch.cuda.is_bf16_supported()
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16
    bnb_config = build_4bit_bnb_config()

    print(f"\n[1/4] Loading tokenizer from {args.base_model}...")
    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    configure_pad_token(tokenizer, padding_side="left")

    print(f"\n[2/4] Loading 4-bit base model and attaching dual adapters (compute_dtype={compute_dtype})...")
    base_model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        quantization_config=bnb_config,
        torch_dtype=compute_dtype,
        device_map="auto",
    )
    base_model.config.use_cache = False

    dpo_config_sig = inspect.signature(DPOConfig.__init__).parameters
    use_explicit_ref_adapter = (
        "model_adapter_name" in dpo_config_sig and "ref_adapter_name" in dpo_config_sig
    )

    if use_explicit_ref_adapter:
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
        model = PeftModel.from_pretrained(
            base_model,
            args.sft_adapter_path,
            is_trainable=True,
        )
        active_adapter = "default"
        print("[INFO] TRL will automatically clone the 'default' adapter into a frozen 'ref' reference adapter.")

    print("\n[3/4] Loading & formatting DPO preference datasets...")
    raw_train = load_dataset("json", data_files=args.train_file, split="train")
    train_dataset = raw_train.map(format_dpo_example, remove_columns=raw_train.column_names)
    eval_dataset = None
    if args.val_file and os.path.exists(args.val_file):
        raw_eval = load_dataset("json", data_files=args.val_file, split="train")
        eval_dataset = raw_eval.map(format_dpo_example, remove_columns=raw_eval.column_names)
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
        else:
            dpo_kwargs["loss_type"] = "sigmoid"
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

    print("\n>>> Commencing Post-RAFT/SFT QLoRA DPO Training Loop...")
    trainer.train()

    final_dir = os.path.join(args.output_dir, "final_dpo_adapter")
    os.makedirs(final_dir, exist_ok=True)
    model.set_adapter(active_adapter)
    model.save_pretrained(final_dir, selected_adapters=[active_adapter])
    flatten_saved_adapter_dir(final_dir, preferred_names=(active_adapter, "default", "dpo"))
    tokenizer.save_pretrained(final_dir)
    print(f"Saved DPO adapter to {final_dir}")


if __name__ == "__main__":
    main()
