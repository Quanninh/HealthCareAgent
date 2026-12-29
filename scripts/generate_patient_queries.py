#!/usr/bin/env python3
"""
Generate realistic, first-person patient queries from clinical subjective notes
using Llama-3.1-8B-Instruct. Selects 30 balanced cases (2 per disease across 15 diseases)
from dataset/core_positive_1500 and writes to dataset/patient_queries_pilot_30.jsonl.
"""

import json
import os
import sys
from pathlib import Path
from typing import Dict, Any, List

import torch
from transformers import AutoTokenizer, AutoModelForCausalLM, BitsAndBytesConfig

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# Setup cache paths
os.environ.setdefault("HF_HOME", "/data/koikk/huggingface")
os.environ.setdefault("HF_HUB_CACHE", "/data/koikk/huggingface/hub")

DATA_DIR = PROJECT_ROOT / "dataset" / "core_positive_1500"
OUTPUT_FILE = PROJECT_ROOT / "dataset" / "patient_queries_pilot_30.jsonl"
MODEL_PATH = "/data/koikk/huggingface/hub/models--meta-llama--Llama-3.1-8B-Instruct/snapshots/0e9e39f249a16976918f6564b8830bc894c89659"
MODEL_NAME = MODEL_PATH if Path(MODEL_PATH).exists() else "meta-llama/Llama-3.1-8B-Instruct"

PATIENT_PERSONA_PROMPT = """You are an AI that converts clinical medical case notes into realistic, first-person patient inquiries for an online telehealth portal.

Given the clinical subjective notes below (written by a doctor), rewrite this into what the patient (or their parent/guardian if the patient is a child or incapacitated) would write when asking a doctor for help online.

Guidelines:
1. Voice & Perspective: Write in the first person ("I have been suffering from...", "My 11-year-old daughter has...", "Doctor, I'm very concerned because...").
2. Colloquial Language: Use conversational, everyday layman words. Do NOT use specialized clinical jargon (e.g. use "belly pain / stomach ache" instead of "epigastric tenderness", "yellow eyes/skin" instead of "jaundice", "trouble swallowing" instead of "dysphagia", "tiredness" instead of "malaise/lethargy").
3. Information Scope: Include ONLY what the patient or family knows: their symptoms, how long they have lasted, severity, personal history, travel, animal contact, and home remedies tried.
4. ABSOLUTE PROHIBITION: Do NOT include laboratory results, CT/MRI findings, or medical diagnoses.
5. Closing: End with a realistic patient question (e.g., "What could be causing this and what should I do?").
6. Output Format: Output ONLY the patient's message directly. No introductory remarks, no quotes, no explanations.
"""


def select_balanced_pilot_cases(data_dir: Path, cases_per_disease: int = 2) -> List[Path]:
    """Picks balanced cases across all available disease subdirectories."""
    manifest_file = data_dir / "manifest.json"
    if manifest_file.exists():
        with open(manifest_file, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        diseases = sorted(manifest.get("disease_breakdown", {}).keys())
    else:
        diseases = sorted([d.name for d in data_dir.iterdir() if d.is_dir()])

    selected_files = []
    for d in diseases:
        disease_dir = data_dir / d
        if not disease_dir.is_dir():
            continue
        case_files = sorted(list(disease_dir.glob("*.json")))
        picked = case_files[:cases_per_disease]
        selected_files.extend(picked)
        print(f"  [Selection] Disease '{d}': picked {len(picked)} cases")

    return selected_files


def format_subjective_context(soap: Dict[str, Any]) -> str:
    """Formats subjective clinical notes into a prompt input."""
    subj = soap.get("subjective", {})
    cc = subj.get("chief_complaint", "Not specified")
    hpi = subj.get("history_of_present_illness", "Not specified")
    pmh = subj.get("past_medical_history", "None documented")
    ros = subj.get("review_of_systems", "None documented")

    return (
        f"Chief Complaint:\n{cc}\n\n"
        f"History of Present Illness:\n{hpi}\n\n"
        f"Past Medical / Social / Travel History:\n{pmh}\n\n"
        f"Review of Systems / Accompanying Symptoms:\n{ros}"
    )


def main():
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    selected_files = select_balanced_pilot_cases(DATA_DIR, cases_per_disease=2)
    print(f"\nTotal selected pilot cases: {len(selected_files)}")

    print(f"Loading {MODEL_NAME} in 4-bit precision...")
    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True
    )

    tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME, local_files_only=True)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token_id = tokenizer.eos_token_id

    # Detect device
    device_map = "auto" if torch.cuda.is_available() else "cpu"
    model = AutoModelForCausalLM.from_pretrained(
        MODEL_NAME,
        quantization_config=bnb_config if torch.cuda.is_available() else None,
        device_map=device_map,
        torch_dtype=torch.bfloat16 if torch.cuda.is_available() else torch.float32,
        local_files_only=True
    )
    print("Model loaded successfully.\n")

    generated_records = []
    for i, file_path in enumerate(selected_files):
        with open(file_path, "r", encoding="utf-8") as f:
            case_data = json.load(f)

        case_id = case_data.get("case_id", file_path.stem)
        pair_id = case_data.get("pair_id", "")
        target_disease = case_data.get("target_disease", "Unknown")
        soap = case_data.get("soap_note", {})
        ap = soap.get("assessment_and_plan", {}).get("assessment_and_confirmation", "")

        print(f"[{i+1}/{len(selected_files)}] Generating query for Case: {case_id} ({target_disease})...")
        subj_text = format_subjective_context(soap)

        messages = [
            {"role": "system", "content": PATIENT_PERSONA_PROMPT},
            {"role": "user", "content": f"Clinical Subjective Case Notes:\n\n{subj_text}"}
        ]

        formatted = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = tokenizer(formatted, return_tensors="pt").to(model.device)

        with torch.no_grad():
            outputs = model.generate(
                **inputs,
                max_new_tokens=512,
                temperature=0.7,
                top_p=0.9,
                do_sample=True,
                repetition_penalty=1.1,
                pad_token_id=tokenizer.eos_token_id
            )

        gen_text = tokenizer.decode(outputs[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()

        record = {
            "case_id": case_id,
            "pair_id": pair_id,
            "target_disease": target_disease,
            "source_file": file_path.name,
            "patient_query": gen_text,
            "gold_assessment_and_plan": ap,
            "raw_subjective": soap.get("subjective", {})
        }
        generated_records.append(record)

    # Save to JSONL
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        for r in generated_records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(f"\n[Success] Generated {len(generated_records)} patient queries saved to: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
