"""Inference script for QLoRA Fine-Tuned Clinical Model (4-field JSON schema)."""

import argparse
import glob
import json
import os
import sys
from typing import Optional

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.modeling import (
    build_4bit_bnb_config,
    configure_pad_token,
    get_eos_token_ids,
    resolve_base_model_name,
)
from finetune.dataset_loader import (
    DEFAULT_SOAP_DIR,
    DEFAULT_SYSTEM_PROMPT,
    DEFAULT_TEST_FILE,
    build_clinical_messages,
    format_clinical_prompt,
    load_hf_token,
    load_soap_record,
)

try:
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from peft import PeftModel
    HF_PACKAGES_AVAILABLE = True
except ImportError as e:
    HF_PACKAGES_AVAILABLE = False
    _IMPORT_ERROR_MSG = str(e)


def build_chat_prompt(
    tokenizer,
    findings: str,
    retrieved_context: Optional[str] = None,
    system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    candidate_disease: Optional[str] = None,
    question_text: Optional[str] = None,
    include_candidate_hint: bool = False,
) -> str:
    """Builds the model prompt formatted according to the model's native chat template."""
    _ = (candidate_disease, question_text, include_candidate_hint)
    messages = build_clinical_messages(
        clinical_findings=findings,
        retrieved_context=retrieved_context,
        system_prompt=system_prompt,
    )
    return tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)


def run_inference(
    model,
    tokenizer,
    findings: str,
    retrieved_context: Optional[str] = None,
    max_new_tokens: int = 2048,
    temperature: float = 0.1,
    top_p: float = 0.9,
    candidate_disease: Optional[str] = None,
    question_text: Optional[str] = None,
    include_candidate_hint: bool = False,
) -> str:
    """Runs generation for a clinical case presentation."""
    prompt_text = build_chat_prompt(
        tokenizer=tokenizer,
        findings=findings,
        retrieved_context=retrieved_context,
        candidate_disease=candidate_disease,
        question_text=question_text,
        include_candidate_hint=include_candidate_hint,
    )
    inputs = tokenizer(prompt_text, return_tensors="pt").to(model.device)

    if hasattr(model, "config"):
        model.config.use_cache = True
    if hasattr(model, "generation_config") and model.generation_config is not None:
        model.generation_config.max_length = None

    eos_ids = get_eos_token_ids(tokenizer)
    gen_kwargs = dict(
        max_new_tokens=max_new_tokens,
        do_sample=(temperature > 0.0),
        pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id,
        use_cache=True,
    )
    if eos_ids:
        gen_kwargs["eos_token_id"] = eos_ids if len(eos_ids) > 1 else eos_ids[0]
    if temperature > 0.0:
        gen_kwargs["temperature"] = temperature
        gen_kwargs["top_p"] = top_p

    with torch.no_grad():
        outputs = model.generate(**inputs, **gen_kwargs)

    generated_tokens = outputs[0][inputs["input_ids"].shape[1]:]
    response = tokenizer.decode(generated_tokens, skip_special_tokens=True).strip()
    return response


def main():
    default_adapter = (
        "./qlora_sft_output/final_adapter"
        if os.path.exists("./qlora_sft_output/final_adapter")
        else "./qlora_sft_output/final_adapter"
    )
    default_dataset = DEFAULT_TEST_FILE if os.path.exists(DEFAULT_TEST_FILE) else DEFAULT_SOAP_DIR

    parser = argparse.ArgumentParser(
        description="Inference evaluation for QLoRA Fine-Tuned Clinical Model (4-field JSON)"
    )
    parser.add_argument(
        "--adapter_path",
        type=str,
        default=default_adapter,
        help="Path to the saved LoRA adapter directory",
    )
    parser.add_argument(
        "--base_model",
        type=str,
        default=None,
        help="Base model Hugging Face ID or local path (auto-detected from adapter_config.json if omitted)",
    )
    parser.add_argument(
        "--findings",
        type=str,
        default=None,
        help="Custom clinical presentation prose",
    )
    parser.add_argument(
        "--retrieved_context",
        type=str,
        default=None,
        help="Optional retrieved reference context block",
    )
    parser.add_argument(
        "--case_file",
        type=str,
        default=None,
        help="Path to a single JSON case file",
    )
    parser.add_argument(
        "--sample_index",
        type=int,
        default=None,
        help="Load sample by index from dataset (e.g. dataset/test.jsonl)",
    )
    parser.add_argument(
        "--dataset_path",
        type=str,
        default=default_dataset,
        help="Path to JSONL benchmark dataset (defaults to dataset/test.jsonl)",
    )
    parser.add_argument(
        "--max_new_tokens",
        type=int,
        default=2048,
        help="Maximum generation length (2048 covers 5-section JSON outputs)",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.1,
        help="Sampling temperature (lower = more deterministic reasoning)",
    )
    parser.add_argument(
        "--dry_run",
        action="store_true",
        help="Print the formatted prompt and findings without loading the model",
    )

    args = parser.parse_args()
    load_hf_token(login_hub=not args.dry_run)

    findings = args.findings
    retrieved_context = args.retrieved_context
    expected_gt = None
    case_id = None
    working_diagnoses = None
    split_name = None

    if args.case_file and os.path.exists(args.case_file):
        print(f"Loading clinical case from: {args.case_file}")
        with open(args.case_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        parsed = load_soap_record(data)
        if parsed:
            case_id = parsed.get("case_id")
            split_name = parsed.get("split")
            working_diagnoses = parsed.get("working_diagnoses")
            findings = parsed["clinical_presentation"]
            retrieved_context = retrieved_context or parsed.get("retrieved_context")
            expected_gt = parsed["target_output"]

    elif args.sample_index is not None and os.path.exists(args.dataset_path):
        if os.path.isdir(args.dataset_path):
            case_files = sorted(glob.glob(os.path.join(args.dataset_path, "**", "*.json"), recursive=True))
            case_files = [
                f for f in case_files
                if not os.path.basename(f).startswith(("manifest", "split_summary"))
            ]
            if args.sample_index < len(case_files):
                target_f = case_files[args.sample_index]
                with open(target_f, "r", encoding="utf-8") as f:
                    data = json.load(f)
                parsed = load_soap_record(data)
                if parsed:
                    case_id = parsed.get("case_id")
                    split_name = parsed.get("split")
                    working_diagnoses = parsed.get("working_diagnoses")
                    findings = parsed["clinical_presentation"]
                    retrieved_context = retrieved_context or parsed.get("retrieved_context")
                    expected_gt = parsed["target_output"]
        elif args.dataset_path.endswith(".jsonl"):
            with open(args.dataset_path, "r", encoding="utf-8") as f:
                for idx, line in enumerate(f):
                    if idx == args.sample_index:
                        rec = json.loads(line)
                        parsed = load_soap_record(rec)
                        if parsed:
                            case_id = parsed.get("case_id")
                            split_name = parsed.get("split")
                            working_diagnoses = parsed.get("working_diagnoses")
                            findings = parsed["clinical_presentation"]
                            retrieved_context = retrieved_context or parsed.get("retrieved_context")
                            expected_gt = parsed["target_output"]
                        break

    if findings is None:
        findings = (
            "A 42-year-old male farmer presented with a 3-week history of undulant fever and joint pain. "
            "He developed evening fevers, profuse night sweats, and severe bilateral hip and knee arthralgias. "
            "He consumed unpasteurized goat milk and assisted in livestock calving one month prior to symptom onset. "
            "Temperature 38.8 C, pulse 94 bpm, blood pressure 120/75 mmHg. Palpable splenomegaly and lumbar spine tenderness. "
            "WBC 4.2 x 10^9/L, hemoglobin 10.4 g/dL, platelets 135 x 10^9/L, ESR 48 mm/h, CRP 62 mg/L, AST 78 U/L, ALT 85 U/L."
        )

    if args.dry_run:
        prompt_text = format_clinical_prompt(
            clinical_findings=findings,
            retrieved_context=retrieved_context,
        )
        print("=" * 70)
        print(" INFERENCE DRY-RUN PROMPT PREVIEW (4-FIELD JSON)")
        print("=" * 70)
        if case_id:
            print(f"Case ID:            {case_id}")
        if split_name:
            print(f"Split:              {split_name}")
        if working_diagnoses:
            print(f"Working Diagnoses:  {working_diagnoses}")
        print(f"Max New Tokens:     {args.max_new_tokens}\n")
        print(f"--- Formatted User Prompt ---\n{prompt_text}")
        if expected_gt:
            print(f"\n--- Ground Truth (5-Section JSON) ---\n{expected_gt[:600]}...")
        print("\n[SUCCESS] Inference prompt validated.")
        return

    if not HF_PACKAGES_AVAILABLE:
        print(f"[ERROR] Required packages not found: {_IMPORT_ERROR_MSG}")
        print("Please install requirements: pip install -r requirements.txt")
        sys.exit(1)

    base_model_name = resolve_base_model_name(args.adapter_path, args.base_model)
    print("=" * 70)
    print(" Clinical Model Inference (4-Field JSON)")
    if case_id:
        print(f" Case ID:           {case_id}")
    print(f" Base Model:        {base_model_name}")
    print(f" Adapter Path:      {args.adapter_path}")
    print(f" Max New Tokens:    {args.max_new_tokens}")
    print("=" * 70)

    print("\n[1/3] Loading Tokenizer...")
    tokenizer = AutoTokenizer.from_pretrained(args.adapter_path)
    configure_pad_token(tokenizer, padding_side="left")

    print("\n[2/3] Loading Base Model in 4-bit NF4...")
    bnb_config = build_4bit_bnb_config()
    base_model = AutoModelForCausalLM.from_pretrained(
        base_model_name,
        quantization_config=bnb_config,
        device_map="auto",
    )

    print("\n[3/3] Attaching QLoRA Adapter...")
    model = PeftModel.from_pretrained(base_model, args.adapter_path)
    model.eval()

    result = run_inference(
        model=model,
        tokenizer=tokenizer,
        findings=findings,
        retrieved_context=retrieved_context,
        max_new_tokens=args.max_new_tokens,
        temperature=args.temperature,
    )

    print("\n" + "=" * 70)
    print(" MODEL RESPONSE:")
    print("=" * 70)
    print(result)

    if expected_gt:
        print("\n" + "=" * 70)
        print(" GROUND TRUTH REFERENCE:")
        print("=" * 70)
        print(expected_gt)


if __name__ == "__main__":
    main()
