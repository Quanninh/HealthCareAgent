"""
inference_qlora.py

Inference script for the fine-tuned Clinical LLM (Base Model + QLoRA Adapter).
Evaluates patient cases with the concatenated clinical presentation (Subjective + Objective
without field labels) and generates the 3-part clinical adjudication:
    Clinical Label: <POSITIVE or NEGATIVE>
    Target Disease: <target_disease>
    Assessment & Confirmation: <assessment_and_confirmation>
"""

import os
import sys
import json
import glob
import argparse
from typing import Optional

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from finetune.dataset_loader import (
    format_positive_diseases_prompt,
    format_soap_presentation,
    load_soap_record,
    DEFAULT_SOAP_DIR,
    DEFAULT_TEST_FILE,
    DEFAULT_SYSTEM_PROMPT,
)

try:
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from peft import PeftModel
    HF_PACKAGES_AVAILABLE = True
except ImportError as e:
    HF_PACKAGES_AVAILABLE = False
    _IMPORT_ERROR_MSG = str(e)


def build_chat_prompt(
    tokenizer,
    findings: str,
    candidate_disease: Optional[str] = None,
    question_text: Optional[str] = None,
    system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    include_candidate_hint: bool = True,
) -> str:
    """
    Builds the model prompt formatted according to the model's native chat template.
    Defaults to include_candidate_hint=True for binary POSITIVE/NEGATIVE candidate verification.
    """
    user_prompt = format_positive_diseases_prompt(
        clinical_findings=findings,
        question_text=question_text,
        target_disease=candidate_disease,
        include_candidate_hint=include_candidate_hint,
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    return tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)


def run_inference(
    model,
    tokenizer,
    findings: str,
    candidate_disease: Optional[str] = None,
    question_text: Optional[str] = None,
    max_new_tokens: int = 512,
    temperature: float = 0.2,
    top_p: float = 0.9,
    include_candidate_hint: bool = True,
) -> str:
    """Runs generation for a clinical case presentation."""
    prompt_text = build_chat_prompt(
        tokenizer=tokenizer,
        findings=findings,
        candidate_disease=candidate_disease,
        question_text=question_text,
        include_candidate_hint=include_candidate_hint,
    )
    inputs = tokenizer(prompt_text, return_tensors="pt").to(model.device)

    if hasattr(model, "config"):
        model.config.use_cache = True
    if hasattr(model, "generation_config") and model.generation_config is not None:
        model.generation_config.max_length = None

    with torch.no_grad():
        outputs = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            temperature=temperature,
            top_p=top_p,
            do_sample=(temperature > 0.0),
            pad_token_id=tokenizer.eos_token_id,
            use_cache=True,
        )

    generated_tokens = outputs[0][inputs["input_ids"].shape[1]:]
    response = tokenizer.decode(generated_tokens, skip_special_tokens=True).strip()
    return response


def main():
    default_adapter = (
        "./qlora_sft_output/final_adapter"
        if os.path.exists("./qlora_sft_output/final_adapter")
        else (
            "./qlora_distilled_output/final_adapter"
            if os.path.exists("./qlora_distilled_output/final_adapter")
            else "./qlora_sft_output/final_adapter"
        )
    )
    default_dataset = DEFAULT_TEST_FILE if os.path.exists(DEFAULT_TEST_FILE) else DEFAULT_SOAP_DIR

    parser = argparse.ArgumentParser(
        description="Inference evaluation for QLoRA Supervised Fine-Tuned Clinical Model"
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
        default="meta-llama/Meta-Llama-3-8B-Instruct",
        help="Base model Hugging Face ID or local path",
    )
    parser.add_argument(
        "--question_text",
        type=str,
        default=None,
        help="Optional custom question text override",
    )
    parser.add_argument(
        "--no_candidate_hint",
        action="store_true",
        help="Omit Candidate Target Disease from user prompt (open-ended diagnosis mode)",
    )
    parser.add_argument(
        "--disease",
        type=str,
        default="Brucellosis",
        help="Candidate target disease to evaluate",
    )
    parser.add_argument(
        "--findings",
        type=str,
        default=None,
        help="Custom clinical presentation prose",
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
        help="Load sample by index from dataset (e.g. finetune/dataset/test_benchmark.jsonl)",
    )
    parser.add_argument(
        "--dataset_path",
        type=str,
        default=default_dataset,
        help="Path to JSONL benchmark dataset or SOAP directory (defaults to finetune/dataset/test_benchmark.jsonl)",
    )
    parser.add_argument(
        "--max_new_tokens",
        type=int,
        default=512,
        help="Maximum generation length",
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
    include_candidate_hint = not args.no_candidate_hint

    candidate_disease = args.disease
    clinical_label = "POSITIVE"
    findings = args.findings
    expected_gt = None
    pair_id = None

    # Load from specific case file if provided
    if args.case_file and os.path.exists(args.case_file):
        print(f"Loading clinical case from: {args.case_file}")
        with open(args.case_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        parsed = load_soap_record(data)
        if parsed:
            pair_id = parsed.get("pair_id")
            candidate_disease = parsed["target_disease"]
            clinical_label = parsed.get("clinical_label", "POSITIVE")
            findings = parsed["clinical_presentation"]
            expected_gt = parsed["target_output"]

    # Load from sample index in dataset
    elif args.sample_index is not None and os.path.exists(args.dataset_path):
        if os.path.isdir(args.dataset_path):
            case_files = sorted(glob.glob(os.path.join(args.dataset_path, "**", "*.json"), recursive=True))
            case_files = [
                f for f in case_files
                if not os.path.basename(f).startswith(("manifest", "split_summary"))
            ]
            if args.sample_index < len(case_files):
                target_f = case_files[args.sample_index]
                print(f"Loading sample #{args.sample_index} from: {target_f}")
                with open(target_f, "r", encoding="utf-8") as f:
                    data = json.load(f)
                parsed = load_soap_record(data)
                if parsed:
                    pair_id = parsed.get("pair_id")
                    candidate_disease = parsed["target_disease"]
                    clinical_label = parsed.get("clinical_label", "POSITIVE")
                    findings = parsed["clinical_presentation"]
                    expected_gt = parsed["target_output"]
        elif args.dataset_path.endswith(".jsonl"):
            with open(args.dataset_path, "r", encoding="utf-8") as f:
                for idx, line in enumerate(f):
                    if idx == args.sample_index:
                        rec = json.loads(line)
                        parsed = load_soap_record(rec)
                        if parsed:
                            pair_id = parsed.get("pair_id")
                            candidate_disease = parsed["target_disease"]
                            clinical_label = parsed.get("clinical_label", "POSITIVE")
                            findings = parsed["clinical_presentation"]
                            expected_gt = parsed["target_output"]
                        break

    # Default representative clinical test case in concatenated prose (no SOAP field labels)
    if findings is None:
        candidate_disease = args.disease or "Brucellosis"
        clinical_label = "POSITIVE"
        findings = (
            "A 42-year-old male farmer presented with a 3-week history of undulant fever and joint pain.\n\n"
            "The patient developed evening fevers, profuse night sweats, and severe bilateral hip and knee arthralgias.\n\n"
            "He consumed unpasteurized goat milk and assisted in livestock calving one month prior to symptom onset.\n\n"
            "Positive for anorexia, 4 kg weight loss, and lower backache.\n\n"
            "Temperature 38.8 C, pulse 94 bpm, blood pressure 120/75 mmHg. Palpable splenomegaly and tenderness over the lumbar spine.\n\n"
            "WBC 4.2 x 10^9/L, hemoglobin 10.4 g/dL, platelets 135 x 10^9/L, ESR 48 mm/h, CRP 62 mg/L, AST 78 U/L, and ALT 85 U/L."
        )

    if args.dry_run:
        prompt_text = format_positive_diseases_prompt(
            clinical_findings=findings,
            question_text=args.question_text,
            target_disease=candidate_disease,
            include_candidate_hint=include_candidate_hint,
        )
        print("=" * 70)
        print(" INFERENCE DRY-RUN PROMPT PREVIEW")
        print("=" * 70)
        if pair_id:
            print(f"Pair ID:            {pair_id}")
        print(f"Target Disease:     {candidate_disease}")
        print(f"Clinical Label:     {clinical_label}")
        print(f"Candidate Hint:     {include_candidate_hint}\n")
        print(f"--- Formatted Input Prompt to Model ---\n{prompt_text}")
        if expected_gt:
            print(f"\n--- Ground Truth (3-Part Output) ---\n{expected_gt}")
        print("\n[SUCCESS] Inference prompt validated.")
        return

    if not HF_PACKAGES_AVAILABLE:
        print(f"[ERROR] Required packages not found: {_IMPORT_ERROR_MSG}")
        print("Please install requirements: pip install -r requirements.txt")
        sys.exit(1)

    print("=" * 70)
    print(" Clinical Model Inference: Diagnostic Adjudication")
    if pair_id:
        print(f" Pair ID:           {pair_id}")
    print(f" Target Disease:    {candidate_disease}")
    print(f" Ground Truth Label:{clinical_label}")
    print(f" Candidate Hint:    {include_candidate_hint}")
    print(f" Adapter Path:      {args.adapter_path}")
    print("=" * 70)

    print("\n[1/3] Loading Tokenizer...")
    tokenizer = AutoTokenizer.from_pretrained(args.adapter_path)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    print("\n[2/3] Loading Base Model in 4-bit NF4...")
    is_cuda = torch.cuda.is_available()
    use_bf16 = is_cuda and torch.cuda.is_bf16_supported()
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16
    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=compute_dtype,
    )
    base_model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        quantization_config=bnb_config,
        device_map="auto",
    )

    print("\n[3/3] Attaching QLoRA Adapter...")
    model = PeftModel.from_pretrained(base_model, args.adapter_path)
    model.eval()

    print("\nEvaluating Patient Case Presentation...")
    print(f"\n[CLINICAL PRESENTATION]:\n{findings}")

    result = run_inference(
        model=model,
        tokenizer=tokenizer,
        candidate_disease=candidate_disease,
        findings=findings,
        question_text=args.question_text,
        max_new_tokens=args.max_new_tokens,
        temperature=args.temperature,
        include_candidate_hint=include_candidate_hint,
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
