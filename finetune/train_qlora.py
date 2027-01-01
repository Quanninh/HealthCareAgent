import os
import sys
import argparse
from typing import Optional

from collections import Counter

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.diagnostics import compute_length_diagnostics
from core.evaluation.json_validator import validate_clinical_json
from core.modeling import build_4bit_bnb_config, configure_pad_token
from finetune.dataset_loader import (
    load_dataset_from_path,
    load_hf_token,
    DEFAULT_SOAP_DIR,
    DEFAULT_TRAIN_FILE,
)

# Hugging Face and PyTorch imports with friendly fallbacks
try:
    import torch
    from datasets import Dataset
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        TrainingArguments,
    )
    from peft import (
        prepare_model_for_kbit_training,
        LoraConfig,
    )
    from trl import SFTTrainer
    try:
        from trl import DataCollatorForCompletionOnlyLM
    except ImportError:
        try:
            from trl.trainer import DataCollatorForCompletionOnlyLM
        except ImportError:
            from core.modeling import FallbackCompletionOnlyCollator as DataCollatorForCompletionOnlyLM
    HF_PACKAGES_AVAILABLE = True
except ImportError as e:
    HF_PACKAGES_AVAILABLE = False
    _IMPORT_ERROR_MSG = str(e)

    class SFTTrainer:
        pass

    class TrainingArguments:
        pass


# ================= Command-Line Argument Parser =================
def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Supervised Fine-Tuning (SFT) using QLoRA on Pre-Split Clinical Dataset"
    )

    # Model & Tokenizer settings
    parser.add_argument(
        "--model_name_or_path",
        type=str,
        default="meta-llama/Meta-Llama-3-8B-Instruct",
        help="Hugging Face ID or local path for the target base model (e.g. Meta-Llama-3-8B-Instruct)",
    )

    # Dataset & Instruction settings
    parser.add_argument(
        "--dataset_path",
        type=str,
        default=DEFAULT_TRAIN_FILE if os.path.exists(DEFAULT_TRAIN_FILE) else DEFAULT_SOAP_DIR,
        help="Path to clinical JSONL dataset (defaults to dataset/finetune.jsonl)",
    )
    parser.add_argument(
        "--format_type",
        type=str,
        default="chatml",
        choices=["chatml", "alpaca"],
        help="Dataset format: chatml (conversational) or alpaca (instruction-input-output)",
    )
    parser.add_argument(
        "--split_filter",
        type=str,
        default="all",
        help="Optional split filter ('all', 'train_rag', 'multi_mismatch')",
    )
    parser.add_argument(
        "--sufficiency_filter",
        type=str,
        default="all",
        choices=["all", "sufficient", "insufficient_data"],
        help="Optional data_sufficiency filter ('all', 'sufficient', 'insufficient_data')",
    )
    parser.add_argument(
        "--max_samples",
        type=int,
        default=None,
        help="Limit number of training samples (useful for quick validation/debugging)",
    )

    # Training & Optimization Hyperparameters
    parser.add_argument(
        "--output_dir",
        type=str,
        default="./qlora_sft_output",
        help="Directory to save checkpoints and final adapter",
    )
    parser.add_argument(
        "--max_seq_length",
        type=int,
        default=4096,
        help="Maximum token sequence length (4096 covers p99 of 4-field finetune.jsonl without RAG)",
    )
    parser.add_argument(
        "--batch_size",
        type=int,
        default=2,
        help="Per-device train batch size",
    )
    parser.add_argument(
        "--gradient_accumulation_steps",
        type=int,
        default=8,
        help="Number of update steps to accumulate before performing a backward/update pass",
    )
    parser.add_argument(
        "--learning_rate",
        type=float,
        default=2e-4,
        help="Learning rate for LoRA parameters",
    )
    parser.add_argument(
        "--epochs",
        type=int,
        default=2,
        help="Number of training epochs",
    )
    parser.add_argument(
        "--warmup_ratio",
        type=float,
        default=0.03,
        help="Ratio of total training steps used for linear warmup",
    )
    parser.add_argument(
        "--lr_scheduler_type",
        type=str,
        default="cosine",
        help="Learning rate scheduler type (e.g. cosine, linear, constant)",
    )

    # QLoRA (LoRA) Hyperparameters
    parser.add_argument(
        "--lora_r",
        type=int,
        default=16,
        help="LoRA rank dimension",
    )
    parser.add_argument(
        "--lora_alpha",
        type=int,
        default=32,
        help="LoRA scaling factor alpha",
    )
    parser.add_argument(
        "--lora_dropout",
        type=float,
        default=0.05,
        help="LoRA dropout rate",
    )
    parser.add_argument(
        "--target_modules",
        nargs="+",
        default=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        help="Names of module linear layers to apply LoRA to",
    )
    parser.add_argument(
        "--response_template",
        type=str,
        default="<|start_header_id|>assistant<|end_header_id|>\n\n",
        help="Token delimiter prefixing assistant response for completion-only loss masking",
    )
    parser.add_argument(
        "--dry_run",
        action="store_true",
        help="Validate dataset formatting and tokenization without downloading/running large models",
    )

    return parser.parse_args()


# ================= Main Training Routine =================
def main():
    args = parse_arguments()
    load_hf_token(login_hub=not args.dry_run)

    model_name = args.model_name_or_path
    dataset_path = args.dataset_path

    print("=" * 75)
    print(" Clinical LLM Supervised Fine-Tuning (SFT) via QLoRA (4-Field JSON)")
    print(f" Dataset Path:     {dataset_path}")
    print(f" Split Filter:     {args.split_filter}")
    print(f" Sufficiency Flt:  {args.sufficiency_filter}")
    print(f" Format Type:      {args.format_type}")
    print(f" Base Model:       {model_name}")
    print(f" Max Seq Length:   {args.max_seq_length}")
    print(f" Output Directory: {args.output_dir}")
    print(f" LoRA Config:      r={args.lora_r}, alpha={args.lora_alpha}, dropout={args.lora_dropout}")
    print(f" Training Config:  epochs={args.epochs}, lr={args.learning_rate}, batch_size={args.batch_size}, grad_accum={args.gradient_accumulation_steps}")
    print("=" * 75)

    # 1. Load Dataset
    print("\n[1/4] Loading pre-split clinical dataset...")
    raw_dataset = load_dataset_from_path(
        data_path=dataset_path,
        format_type=args.format_type,
        split_filter=args.split_filter,
        sufficiency_filter=args.sufficiency_filter,
        max_samples=args.max_samples,
    )

    if len(raw_dataset) == 0:
        print("[ERROR] Loaded 0 records. Check --dataset_path and filter flags.")
        sys.exit(1)

    # Dry-run validation check (can run even without GPU/torch dependencies)
    if args.dry_run:
        split_counts = Counter(r.get("split") or "unknown" for r in raw_dataset)
        suff_counts = Counter(r.get("data_sufficiency") or "unknown" for r in raw_dataset)
        unc_counts = Counter(r.get("uncertainty") or "unknown" for r in raw_dataset)
        diag = compute_length_diagnostics(list(raw_dataset), thresholds=(args.max_seq_length, 6144))

        print("\n--- Dry Run Validation ---")
        print(f"Successfully loaded {len(raw_dataset)} sample record(s).")
        print(f"Splits:           {dict(split_counts)}")
        print(f"Data Sufficiency: {dict(suff_counts)}")
        print(f"Uncertainty:      {dict(unc_counts)}")
        print(f"Approx Tokens:    total={diag['total_tokens']} | exceed={diag['exceed_thresholds']}")

        sample = raw_dataset[0]
        print(
            f"Sample 1 Metadata: case_id={sample.get('case_id')} | split={sample.get('split')} "
            f"| data_sufficiency={sample.get('data_sufficiency')} | working_diagnoses={sample.get('working_diagnoses')}"
        )
        if args.format_type == "chatml":
            assistant_text = sample["messages"][2]["content"]
            val = validate_clinical_json(assistant_text)
            print(f"\n[System Prompt (truncated)]:\n{sample['messages'][0]['content'][:300]}...")
            print(f"\n[User Prompt (truncated)]:\n{sample['messages'][1]['content'][:400]}...")
            print(f"\n[Target Output JSON valid={val['valid']} (truncated)]:\n{assistant_text[:400]}...")
            if not val["valid"]:
                print(f"[ERROR] Sample 1 JSON validation failed: {val['errors']}")
                sys.exit(1)
        else:
            val = validate_clinical_json(sample["output"])
            print(f"\n[Instruction (truncated)]:\n{sample['instruction'][:300]}...")
            print(f"\n[Input (truncated)]:\n{sample['input'][:400]}...")
            print(f"\n[Output JSON valid={val['valid']} (truncated)]:\n{sample['output'][:400]}...")
            if not val["valid"]:
                print(f"[ERROR] Sample 1 JSON validation failed: {val['errors']}")
                sys.exit(1)
        print("\n[SUCCESS] 4-field dataset formatting and 5-section JSON ground truth validated. Exiting dry run.")
        return

    if not HF_PACKAGES_AVAILABLE:
        print(f"\n[ERROR] Required packages not found: {_IMPORT_ERROR_MSG}")
        print("Please install required dependencies via:")
        print("    pip install -r requirements.txt")
        sys.exit(1)

    # 2. Setup Tokenizer & Tokenize Dataset
    print(f"\n[2/4] Initializing Tokenizer from {model_name}...")
    tokenizer = AutoTokenizer.from_pretrained(model_name)
    configure_pad_token(tokenizer, padding_side="right")

    print("Formatting text sequences...")
    if args.format_type == "chatml":
        formatted_dataset = raw_dataset.map(
            lambda batch: {
                "text": [
                    tokenizer.apply_chat_template(m, tokenize=False)
                    for m in batch["messages"]
                ]
            },
            batched=True,
        )
    else:
        prompt_tmpl = "### Instruction:\n{instruction}\n\n### Input:\n{input}\n\n### Response:\n{output}"
        formatted_dataset = raw_dataset.map(
            lambda item: {
                "text": prompt_tmpl.format(
                    instruction=item["instruction"],
                    input=item["input"],
                    output=item["output"],
                )
            }
        )

    # Mask prompt tokens so Cross-Entropy loss is calculated strictly on the assistant completion
    collator = DataCollatorForCompletionOnlyLM(
        response_template=args.response_template,
        tokenizer=tokenizer,
    )

    # 3. Load Model in 4-bit NF4
    is_cuda = torch.cuda.is_available()
    use_bf16 = is_cuda and torch.cuda.is_bf16_supported()
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16

    print(f"\n[3/4] Loading Base Model ({model_name}) in 4-bit NormalFloat (NF4)... (compute_dtype={compute_dtype})")
    bnb_config = build_4bit_bnb_config()

    model = AutoModelForCausalLM.from_pretrained(
        model_name,
        quantization_config=bnb_config,
        torch_dtype=compute_dtype,
        device_map="auto",
    )
    model = prepare_model_for_kbit_training(model)

    print("Configuring LoRA Adapter...")
    peft_config = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        target_modules=args.target_modules,
        lora_dropout=args.lora_dropout,
        bias="none",
        task_type="CAUSAL_LM",
    )

    # 4. TRL SFTTrainer & Training Loop
    print("\n[4/4] Configuring TRL SFTTrainer...")
    import inspect
    train_args_sig = inspect.signature(TrainingArguments.__init__).parameters

    kwargs = {
        "output_dir": args.output_dir,
        "per_device_train_batch_size": args.batch_size,
        "gradient_accumulation_steps": args.gradient_accumulation_steps,
        "learning_rate": args.learning_rate,
        "num_train_epochs": args.epochs,
        "lr_scheduler_type": args.lr_scheduler_type,
        "optim": "paged_adamw_8bit",
        "bf16": use_bf16,
        "fp16": (not use_bf16 and is_cuda),
        "logging_steps": 10,
        "save_strategy": "epoch",
        "save_total_limit": 2,
        "report_to": "none",
    }

    if "warmup_ratio" in train_args_sig:
        kwargs["warmup_ratio"] = args.warmup_ratio
    else:
        kwargs["warmup_steps"] = 10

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

        trainer_kwargs = {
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

    print("\n>>> Commencing Supervised Fine-Tuning (QLoRA) Training Loop...")
    trainer.train()

    final_adapter_dir = os.path.join(args.output_dir, "final_adapter")
    print(f"\nTraining complete! Saving final LoRA adapter to: {final_adapter_dir}")
    trainer.model.save_pretrained(final_adapter_dir)
    tokenizer.save_pretrained(final_adapter_dir)
    print(f"Adapter successfully saved to: {final_adapter_dir}")


if __name__ == "__main__":
    main()
