"""QLoRA RAFT (Retrieval-Augmented Fine-Tuning) trainer on `dataset/raft_dataset/train_raft.jsonl`.

Migrated to the 4-field clinical JSON schema:
- Trains from base model with completion-only loss masking.
- Uses `max_seq_length=4096` (configurable to 6144) and logs token-length percentiles
  (via `core.diagnostics`) plus assistant truncation checks before training starts.
- Validates `[PATIENT_RECORD]` / `[RETRIEVED_REFERENCE_CONTEXT]` prompt order and
  5-section JSON schema validity in `--dry_run`.
"""

import argparse
import inspect
import os
import sys
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import load_hf_token
from core.dataset import load_dataset_from_path
from core.diagnostics import compute_percentiles
from core.evaluation.json_validator import validate_clinical_json
from core.modeling import build_4bit_bnb_config, configure_pad_token

try:
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer, TrainingArguments
    from peft import LoraConfig, prepare_model_for_kbit_training
    from trl import SFTTrainer
    try:
        from trl import DataCollatorForCompletionOnlyLM
    except ImportError:
        try:
            from trl.trainer import DataCollatorForCompletionOnlyLM
        except ImportError:
            from core.modeling import (
                FallbackCompletionOnlyCollator as DataCollatorForCompletionOnlyLM,
            )
    HF_PACKAGES_AVAILABLE = True
except ImportError as e:
    HF_PACKAGES_AVAILABLE = False
    _IMPORT_ERROR_MSG = str(e)


DEFAULT_MODEL_NAME = "meta-llama/Llama-3.1-8B-Instruct"
DEFAULT_DATASET_PATH = "dataset/raft_dataset/train_raft.jsonl"
DEFAULT_OUTPUT_DIR = "checkpoints/raft_qlora_runs"
DEFAULT_FINAL_ADAPTER_DIR = "checkpoints/raft_adapter"
DEFAULT_RESPONSE_TEMPLATE = "<|start_header_id|>assistant<|end_header_id|>\n\n"


def log_token_length_diagnostics(
    formatted_texts: Sequence[str],
    tokenizer: Any,
    response_template: str,
    max_seq_length: int,
) -> Dict[str, Any]:
    """Computes and logs token-length percentiles and assistant truncation risk."""
    total_lens: List[int] = []
    prompt_lens: List[int] = []
    truncated_total = 0
    truncated_assistant = 0

    for txt in formatted_texts:
        ids = tokenizer.encode(txt, add_special_tokens=False)
        tlen = len(ids)
        total_lens.append(tlen)
        if tlen > max_seq_length:
            truncated_total += 1
        idx = txt.rfind(response_template)
        if idx != -1:
            p_txt = txt[: idx + len(response_template)]
            plen = len(tokenizer.encode(p_txt, add_special_tokens=False))
            prompt_lens.append(plen)
            if tlen > max_seq_length:
                truncated_assistant += 1

    stats = {
        "total_tokens": compute_percentiles(total_lens),
        "prompt_tokens": compute_percentiles(prompt_lens),
        "max_seq_length": max_seq_length,
        "num_exceeding_max_seq_length": truncated_total,
        "num_assistant_truncated": truncated_assistant,
    }

    print("\n--- Pre-Training Token Length Diagnostics ---")
    print(f"  Total tokens:  {stats['total_tokens']}")
    if prompt_lens:
        print(f"  Prompt tokens: {stats['prompt_tokens']}")
    print(
        f"  max_seq_length={max_seq_length} | exceeding={truncated_total}/{len(formatted_texts)} "
        f"| assistant_truncated={truncated_assistant}"
    )
    if truncated_assistant > 0:
        print(
            f"[WARNING] {truncated_assistant} example(s) exceed max_seq_length={max_seq_length} "
            f"and will truncate the assistant JSON response! Consider increasing --max_seq_length to 6144."
        )
    return stats


def parse_arguments(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="QLoRA RAFT Training on `dataset/raft_dataset/train_raft.jsonl` (4-field JSON)"
    )
    parser.add_argument("--model_name_or_path", type=str, default=DEFAULT_MODEL_NAME)
    parser.add_argument("--dataset_path", type=str, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--output_dir", type=str, default=DEFAULT_OUTPUT_DIR, help="Directory for intermediate epoch checkpoints")
    parser.add_argument("--final_adapter_dir", type=str, default=DEFAULT_FINAL_ADAPTER_DIR, help="Directory to save the final LoRA adapter")
    parser.add_argument("--max_seq_length", type=int, default=4096)
    parser.add_argument("--batch_size", type=int, default=2)
    parser.add_argument("--gradient_accumulation_steps", type=int, default=8)
    parser.add_argument("--learning_rate", type=float, default=1e-4)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--warmup_ratio", type=float, default=0.05)
    parser.add_argument("--lr_scheduler_type", type=str, default="cosine")
    parser.add_argument("--lora_r", type=int, default=16)
    parser.add_argument("--lora_alpha", type=int, default=32)
    parser.add_argument("--lora_dropout", type=float, default=0.05)
    parser.add_argument(
        "--target_modules",
        nargs="+",
        default=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    parser.add_argument("--response_template", type=str, default=DEFAULT_RESPONSE_TEMPLATE)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max_samples", type=int, default=None)
    parser.add_argument("--dry_run", action="store_true", help="Validate RAFT dataset formatting and lengths without GPU")
    parser.add_argument("--report_to", type=str, default="none", help="Experiment tracking backend ('none' or 'wandb')")
    parser.add_argument("--wandb_entity", type=str, default="HealthCareAgent", help="W&B entity/team name")
    parser.add_argument("--wandb_project", type=str, default="health_care_agent", help="W&B project name")
    parser.add_argument("--wandb_run_name", type=str, default=None, help="Optional W&B run name")
    parser.add_argument("--wandb_tags", type=str, default=None, help="Optional comma-separated W&B tags")
    return parser.parse_args(argv)


def _validate_dry_run(raw_dataset: Any, args: argparse.Namespace) -> None:
    bucket_counts = Counter(r.get("raft_bucket", "unknown") for r in raw_dataset)
    source_counts = Counter(r.get("raft_context_source", "unknown") for r in raw_dataset)
    split_counts = Counter(r.get("split", "unknown") for r in raw_dataset)
    suff_counts = Counter(r.get("data_sufficiency", "unknown") for r in raw_dataset)

    char_lens: List[int] = []
    prompt_order_ok = 0
    context_rows = 0
    json_ok = 0

    for r in raw_dataset:
        cid = r.get("case_id") or r.get("pair_id")
        msgs = r.get("messages", [])
        if len(msgs) != 3:
            raise AssertionError(f"Expected 3 ChatML messages for {cid}, got {len(msgs)}")
        user_txt = msgs[1]["content"]
        asst_txt = msgs[2]["content"]
        char_lens.append(sum(len(m["content"]) for m in msgs))

        pres_idx = user_txt.find("[PATIENT_RECORD]")
        ctx_idx = user_txt.find("[RETRIEVED_REFERENCE_CONTEXT]")
        if pres_idx == -1:
            raise AssertionError(f"Missing '[PATIENT_RECORD]' in {cid}")
        if ctx_idx != -1:
            context_rows += 1
            if ctx_idx > pres_idx:
                prompt_order_ok += 1
            else:
                raise AssertionError(f"[RETRIEVED_REFERENCE_CONTEXT] appeared before [PATIENT_RECORD] in {cid}")

        val = validate_clinical_json(asst_txt)
        if val["valid"]:
            json_ok += 1
        else:
            raise AssertionError(f"Assistant output failed 5-section JSON validation in {cid}: {val['errors'][:3]}")

    est_tokens = [c / 4.0 for c in char_lens]
    print("\n--- Dry Run Validation (RAFT QLoRA — 4-Field JSON) ---")
    print(f"Loaded {len(raw_dataset)} record(s).")
    print(f"Splits:           {dict(sorted(split_counts.items()))}")
    print(f"Data Sufficiency: {dict(sorted(suff_counts.items()))}")
    print(f"5-section JSON check: {json_ok}/{len(raw_dataset)} OK")
    print(f"Prompt placement check (context after [PATIENT_RECORD]): {prompt_order_ok}/{context_rows} context rows OK")
    print(f"Buckets: {dict(sorted(bucket_counts.items()))}")
    print(f"Sources: {dict(sorted(source_counts.items()))}")
    print(f"Char lengths: {compute_percentiles(char_lens)}")
    print(f"Est. tokens (chars/4): {compute_percentiles(est_tokens)}")
    print(f"Est. > max_seq_length ({args.max_seq_length}): {sum(1 for t in est_tokens if t > args.max_seq_length)}")
    print(f"Effective batch size: {args.batch_size * args.gradient_accumulation_steps}")
    print("\n[SUCCESS] RAFT dataset formatting and QLoRA configuration validated. Exiting dry run.")


def main() -> None:
    args = parse_arguments()
    load_hf_token(login_hub=not args.dry_run)
    tracking_info = (
        f"report_to={args.report_to} ({args.wandb_entity}/{args.wandb_project})"
        if args.report_to == "wandb"
        else f"report_to={args.report_to}"
    )

    print("=" * 80)
    print(" Clinical LLM RAFT Fine-Tuning (QLoRA — 4-Field JSON)")
    print(f" Base Model:         {args.model_name_or_path}")
    print(f" Dataset Path:       {args.dataset_path}")
    print(f" Checkpoint Dir:     {args.output_dir}")
    print(f" Final Adapter Dir:  {args.final_adapter_dir}")
    print(f" Max Seq Length:     {args.max_seq_length}")
    print(f" LoRA Config:        r={args.lora_r}, alpha={args.lora_alpha}, dropout={args.lora_dropout}")
    print(
        f" Training Config:    epochs={args.epochs}, lr={args.learning_rate}, "
        f"warmup={args.warmup_ratio}, scheduler={args.lr_scheduler_type}, "
        f"batch={args.batch_size}, grad_accum={args.gradient_accumulation_steps}"
    )
    print(f" Tracking:           {tracking_info}")
    print(f" Seed:               {args.seed}")
    print("=" * 80)

    print("\n[1/4] Loading RAFT training dataset...")
    raw_dataset = load_dataset_from_path(
        data_path=args.dataset_path,
        format_type="chatml",
        max_samples=args.max_samples,
    )
    if len(raw_dataset) == 0:
        print("[ERROR] Loaded 0 records from RAFT dataset.")
        sys.exit(1)

    bucket_counts = Counter(r.get("raft_bucket", "unknown") for r in raw_dataset)
    split_counts = Counter(r.get("split", "unknown") for r in raw_dataset)
    print(f"RAFT Records: {len(raw_dataset)} | Splits: {dict(sorted(split_counts.items()))}")
    print(f"Bucket distribution: {dict(sorted(bucket_counts.items()))}")

    if args.dry_run:
        _validate_dry_run(raw_dataset, args)
        return

    if not HF_PACKAGES_AVAILABLE:
        print(f"\n[ERROR] Required packages not found: {_IMPORT_ERROR_MSG}")
        print("Please install required dependencies via: pip install -r requirements.txt")
        sys.exit(1)

    print(f"\n[2/4] Initializing tokenizer from {args.model_name_or_path}...")
    tokenizer = AutoTokenizer.from_pretrained(args.model_name_or_path)
    configure_pad_token(tokenizer, padding_side="right")
    print(
        f"  Tokenizer pad_token={tokenizer.pad_token!r} (id={tokenizer.pad_token_id}) | "
        f"eos_token={tokenizer.eos_token!r} (id={tokenizer.eos_token_id})"
    )

    formatted_dataset = raw_dataset.map(
        lambda batch: {
            "text": [
                tokenizer.apply_chat_template(m, tokenize=False)
                for m in batch["messages"]
            ]
        },
        batched=True,
    )

    log_token_length_diagnostics(
        formatted_texts=list(formatted_dataset["text"]),
        tokenizer=tokenizer,
        response_template=args.response_template,
        max_seq_length=args.max_seq_length,
    )

    collator = DataCollatorForCompletionOnlyLM(
        response_template=args.response_template,
        tokenizer=tokenizer,
    )

    is_cuda = torch.cuda.is_available()
    use_bf16 = is_cuda and torch.cuda.is_bf16_supported()
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16

    print(f"\n[3/4] Loading base model ({args.model_name_or_path}) in 4-bit NF4 (compute_dtype={compute_dtype})...")
    bnb_config = build_4bit_bnb_config()
    model = AutoModelForCausalLM.from_pretrained(
        args.model_name_or_path,
        quantization_config=bnb_config,
        torch_dtype=compute_dtype,
        device_map="auto",
    )
    model.config.use_cache = False
    model.config.pad_token_id = tokenizer.pad_token_id
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)

    peft_config = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        target_modules=args.target_modules,
        lora_dropout=args.lora_dropout,
        bias="none",
        task_type="CAUSAL_LM",
    )

    print("\n[4/4] Configuring TRL SFTTrainer...")
    os.makedirs(args.output_dir, exist_ok=True)
    os.makedirs(args.final_adapter_dir, exist_ok=True)

    train_args_sig = inspect.signature(TrainingArguments.__init__).parameters
    kwargs: Dict[str, Any] = {
        "output_dir": args.output_dir,
        "per_device_train_batch_size": args.batch_size,
        "gradient_accumulation_steps": args.gradient_accumulation_steps,
        "learning_rate": args.learning_rate,
        "num_train_epochs": args.epochs,
        "lr_scheduler_type": args.lr_scheduler_type,
        "optim": "paged_adamw_8bit",
        "bf16": use_bf16,
        "fp16": (not use_bf16 and is_cuda),
        "gradient_checkpointing": True,
        "logging_steps": 10,
        "save_strategy": "epoch",
        "save_total_limit": 2,
        "seed": args.seed,
    }

    if args.report_to == "wandb":
        os.environ["WANDB_ENTITY"] = args.wandb_entity
        os.environ["WANDB_PROJECT"] = args.wandb_project
        if args.wandb_tags:
            os.environ["WANDB_TAGS"] = args.wandb_tags
        kwargs["report_to"] = "wandb"
        if args.wandb_run_name and "run_name" in train_args_sig:
            kwargs["run_name"] = args.wandb_run_name
    else:
        kwargs["report_to"] = args.report_to

    if "warmup_ratio" in train_args_sig:
        kwargs["warmup_ratio"] = args.warmup_ratio
    else:
        kwargs["warmup_steps"] = max(
            1,
            int(args.warmup_ratio * len(raw_dataset) * args.epochs / (args.batch_size * args.gradient_accumulation_steps)),
        )

    if "eval_strategy" in train_args_sig:
        kwargs["eval_strategy"] = "no"
    elif "evaluation_strategy" in train_args_sig:
        kwargs["evaluation_strategy"] = "no"

    try:
        from trl import SFTConfig

        sft_sig = inspect.signature(SFTConfig.__init__).parameters
        kwargs["dataset_text_field"] = "text"
        if "max_length" in sft_sig:
            kwargs["max_length"] = args.max_seq_length
        else:
            kwargs["max_seq_length"] = args.max_seq_length
        training_args = SFTConfig(**kwargs)

        trainer_kwargs: Dict[str, Any] = {
            "model": model,
            "train_dataset": formatted_dataset,
            "peft_config": peft_config,
            "data_collator": collator,
            "args": training_args,
        }
        if "processing_class" in inspect.signature(SFTTrainer.__init__).parameters:
            trainer_kwargs["processing_class"] = tokenizer
        else:
            trainer_kwargs["tokenizer"] = tokenizer
        trainer = SFTTrainer(**trainer_kwargs)
    except ImportError:
        training_args = TrainingArguments(**kwargs)
        trainer = SFTTrainer(
            model=model,
            train_dataset=formatted_dataset,
            dataset_text_field="text",
            max_seq_length=args.max_seq_length,
            peft_config=peft_config,
            data_collator=collator,
            tokenizer=tokenizer,
            args=training_args,
        )

    print("Trainable Parameters:")
    trainer.model.print_trainable_parameters()

    print("\n>>> Starting RAFT QLoRA Training...")
    trainer.train()

    print(f"\nTraining complete! Saving final RAFT LoRA adapter to: {args.final_adapter_dir}")
    trainer.model.save_pretrained(args.final_adapter_dir)
    tokenizer.save_pretrained(args.final_adapter_dir)
    print(f"[SUCCESS] RAFT adapter saved to: {args.final_adapter_dir}")


if __name__ == "__main__":
    main()
