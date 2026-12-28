"""Zero-Shot No-RAG v3 Clinical Decision Support Baseline.

Standalone Python script corresponding to NoRAG_v3.ipynb:
1. Loads data/v3/test_benchmark.jsonl (full 315 records or --only-positive 198 records).
2. Runs zero-shot clinical diagnosis with Llama 3.2 3B (Ollama) without retrieval.
3. Evaluates Answer Relevancy & Answer Correctness using Qwen 2.5 14B (Ragas).
"""

import argparse
import json
import os
import re
import subprocess
import sys
import types
import warnings

import pandas as pd
import torch
from langchain_community.embeddings import HuggingFaceEmbeddings
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama
from ragas import EvaluationDataset, SingleTurnSample, evaluate
from ragas.embeddings import LangchainEmbeddingsWrapper
from ragas.llms import LangchainLLMWrapper
from ragas.metrics import answer_correctness, answer_relevancy
from ragas.run_config import RunConfig

warnings.filterwarnings("ignore")

if "langchain_community.chat_models.vertexai" not in sys.modules:
    dummy_module = types.ModuleType("langchain_community.chat_models.vertexai")
    dummy_module.ChatVertexAI = type("ChatVertexAI", (), {})
    sys.modules["langchain_community.chat_models.vertexai"] = dummy_module


DISEASE_POOL = [
    "Aspergillosis", "Brucellosis", "Cholera", "COVID-19", "Cryptococcosis",
    "Cytomegalovirus", "Dengue", "Ebola Filovirus", "Echinococcosis",
    "Histoplasmosis", "HIV AIDS", "Leishmaniasis", "Leprosy", "Malaria",
    "Neurocysticercosis", "Nocardiosis", "Pneumocystis", "Rabies",
    "Syphilis", "Tuberculosis", "Yellow Fever",
]


def norm_disease(s: str) -> str:
    """Normalize disease names consistently (strip punctuation, '_', '-', leading 'Confirmed ')."""
    if not s:
        return ""
    cleaned = re.sub(r"[`*_.,;:]", " ", str(s)).replace("-", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    cleaned = re.sub(r"^confirmed\s+", "", cleaned)
    if "out of scope" in cleaned or cleaned == "oos":
        return "out of scope"
    return cleaned


POOL_NORM_MAP = {norm_disease(d): d for d in DISEASE_POOL}
POOL_NORM_MAP["out of scope"] = "OUT_OF_SCOPE"


def canonical_disease(s: str) -> str:
    n = norm_disease(s)
    return POOL_NORM_MAP.get(n, str(s).strip())


def normalize_predicted_to_pool(predicted_disease: str) -> str:
    """Map detailed predicted variants to a canonical pool disease when unambiguous."""
    pred_norm = norm_disease(predicted_disease)
    if pred_norm in POOL_NORM_MAP:
        return pred_norm
    matches = [
        pool_key for pool_key in POOL_NORM_MAP
        if pool_key != "out of scope" and re.search(r"\b" + re.escape(pool_key) + r"\b", pred_norm)
    ]
    if len(matches) == 1:
        return matches[0]
    return pred_norm


def check_prediction_correct(predicted_disease: str, true_target) -> bool:
    pred_norm = normalize_predicted_to_pool(predicted_disease)
    if isinstance(true_target, (list, tuple, set)):
        true_norms = {norm_disease(d) for d in true_target}
        return pred_norm in true_norms
    return pred_norm == norm_disease(true_target)


def format_soap_section(section_dict, header: str) -> str:
    if not section_dict:
        return ""
    lines = []
    for key, value in section_dict.items():
        if value:
            field_name = key.replace("_", " ").title()
            lines.append(f"{field_name}: {value}")
    if not lines:
        return ""
    return f"[{header}]\n" + "\n".join(lines)


def extract_so_text(soap_note) -> str:
    if not soap_note:
        return ""
    subjective_text = format_soap_section(soap_note.get("subjective"), "SUBJECTIVE")
    objective_text = format_soap_section(soap_note.get("objective"), "OBJECTIVE")
    sections = [sec for sec in (subjective_text, objective_text) if sec]
    return "\n\n".join(sections).strip()


def find_existing_file(candidate_paths, description: str) -> str:
    for path in candidate_paths:
        if path and os.path.exists(path) and os.path.isfile(path):
            return path
    raise FileNotFoundError(f"Could not find '{description}'.")


SYSTEM_PROMPT_TEXT = """You are an expert Infectious Disease Specialist and Clinical Diagnostic AI.
Your objective is to analyze a patient's clinical presentation structured in SOAP format, and determine the single most likely definitive diagnosis.

### CONSTRAINED CANDIDATE POOL:
You MUST classify the patient's illness STRICTLY into one of the following 21 target diseases:
{disease_pool}
Or output OUT_OF_SCOPE if none of the 21 diseases apply.

### CLINICAL INSTRUCTIONS:
1. Rely primarily on objective laboratory evidence, clinical signs, and epidemiological history provided in the presentation.
2. If multiple diseases share overlapping constitutional symptoms (e.g., acute fever, headache, thrombocytopenia), differentiate based on pathognomonic signs, geographical exposure, or specific diagnostic test patterns.

### MANDATORY RESPONSE FORMAT:
You MUST respond strictly in the following two-line structure without any additional preamble, markdown headers, or greetings:
DIAGNOSIS: <Exact Disease Name chosen strictly from the 21 candidate diseases, or OUT_OF_SCOPE>
REASONING: <1-2 clear clinical sentences explaining why this diagnosis fits the patient's specific presentation and labs>"""

NO_RAG_USER_TEXT = """=== CURRENT PATIENT PRESENTATION (SOAP: SUBJECTIVE & OBJECTIVE) ===
{question}

Based on the patient's presentation above, determine the definitive diagnosis from the 21 target diseases, or output OUT_OF_SCOPE if none of the 21 diseases apply."""


def load_test_set(test_path: str, only_positive: bool = False, max_cases=None) -> pd.DataFrame:
    eval_records = []
    skipped_non_positive = 0
    skipped_no_soap = 0

    with open(test_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            data = json.loads(line_str)

            clinical_label = (data.get("clinical_label") or "").strip().upper()
            if only_positive and clinical_label != "POSITIVE":
                skipped_non_positive += 1
                continue

            soap_note = data.get("soap_note") or {}
            so_text = extract_so_text(soap_note)
            if not so_text:
                skipped_no_soap += 1
                continue

            case_id = (data.get("case_id") or data.get("document_id") or "").strip()
            pair_id = (data.get("pair_id") or case_id).strip()
            target_disease = canonical_disease(data.get("target_disease", ""))
            raw_diags = data.get("diagnoses") or []

            if raw_diags:
                diagnoses = [canonical_disease(d) for d in raw_diags if str(d).strip()]
            elif clinical_label == "POSITIVE" and target_disease:
                diagnoses = [target_disease]
            else:
                diagnoses = ["OUT_OF_SCOPE"]

            plan = soap_note.get("assessment_and_plan") or {}
            reasoning = (plan.get("assessment_and_confirmation") or "").strip() if isinstance(plan, dict) else ""
            gt_display = ", ".join(diagnoses)
            reference = f"DIAGNOSIS: {gt_display}\nREASONING: {reasoning}" if reasoning else f"DIAGNOSIS: {gt_display}"

            eval_records.append({
                "sample_id": pair_id,
                "pair_id": pair_id,
                "case_id": case_id,
                "clinical_label": clinical_label or ("POSITIVE" if gt_display != "OUT_OF_SCOPE" else "NEGATIVE"),
                "target_disease": target_disease or gt_display,
                "diagnoses": diagnoses,
                "ground_truth": gt_display,
                "ground_truth_reasoning": reasoning,
                "query": so_text,
                "input_text": so_text,
                "reference": reference,
            })

    df_eval = pd.DataFrame(eval_records)
    print(f"[FILTER] Skipped {skipped_non_positive} non-POSITIVE and {skipped_no_soap} missing SOAP S+O.")
    if len(df_eval) == 0:
        raise ValueError("No valid evaluation records found.")
    if max_cases is not None and max_cases < len(df_eval):
        df_eval = df_eval.sample(n=max_cases, random_state=42).reset_index(drop=True)
        print(f"[PILOT] Subsampled {len(df_eval)} records.")
    return df_eval


def main():
    parser = argparse.ArgumentParser(description="Zero-Shot No-RAG v3 Clinical Baseline")
    parser.add_argument("--test-file", default=None, help="Path to test_benchmark.jsonl")
    parser.add_argument("--output-dir", default=".", help="Directory to save CSV/JSON outputs")
    parser.add_argument("--only-positive", action="store_true", help="Filter clinical_label == POSITIVE only")
    parser.add_argument("--max-cases", type=int, default=None, help="Optional pilot limit")
    parser.add_argument("--max-workers", type=int, default=4, help="Ragas parallel workers")
    parser.add_argument("--skip-ragas", action="store_true", help="Skip Ragas LLM-as-a-Judge step")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[*] Device: {device.upper()}")

    test_file = find_existing_file([
        args.test_file,
        "/home/aminh/Projects/LocalAIProject/HealthCareAgent_SOAP/data/v3/test_benchmark.jsonl",
        "../../HealthCareAgent_SOAP/data/v3/test_benchmark.jsonl",
        "test_benchmark.jsonl",
    ], "test_benchmark.jsonl")

    eval_subset = load_test_set(test_file, only_positive=args.only_positive, max_cases=args.max_cases)
    print(f"[OK] Loaded Test: {len(eval_subset)} records ({eval_subset['case_id'].nunique()} patients).")

    no_rag_llm = ChatOllama(model="llama3.2:3b", temperature=0, num_predict=150)
    prompt_template = ChatPromptTemplate.from_messages([
        ("system", SYSTEM_PROMPT_TEXT),
        ("human", NO_RAG_USER_TEXT),
    ])

    saved_no_rag_results = []
    for idx, row in enumerate(eval_subset.itertuples(), start=1):
        if idx == 1 or idx % 25 == 0 or idx == len(eval_subset):
            print(f"[{idx:03d}/{len(eval_subset)}] Predicting NO-RAG {row.pair_id} ({row.ground_truth})...")
        messages = prompt_template.format_messages(
            disease_pool=", ".join(DISEASE_POOL),
            question=row.input_text,
        )
        raw_answer = no_rag_llm.invoke(messages).content.strip()
        diag_match = re.search(r"DIAGNOSIS:\s*([^\n\r]+)", raw_answer, re.IGNORECASE)
        predicted_disease = diag_match.group(1).strip() if diag_match else raw_answer.split("\n")[0].strip()

        saved_no_rag_results.append({
            "pair_id": row.pair_id,
            "case_id": row.case_id,
            "clinical_label": row.clinical_label,
            "user_input": row.input_text,
            "response": raw_answer,
            "predicted_disease": predicted_disease,
            "ground_truth": row.ground_truth,
            "ground_truth_list": row.diagnoses,
            "ground_truth_reasoning": row.ground_truth_reasoning,
            "reference": row.reference,
            "is_correct": check_prediction_correct(predicted_disease, row.diagnoses),
        })

    suffix = "v3_positive" if args.only_positive else "v3"
    out_json = os.path.join(args.output_dir, f"saved_no_rag_results_{suffix}_llama32_3b.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(saved_no_rag_results, f, ensure_ascii=False, indent=2)
    correct = sum(r["is_correct"] for r in saved_no_rag_results)
    print(f"[DONE] NO-RAG Diagnostic Accuracy: {correct}/{len(saved_no_rag_results)} ({correct/len(saved_no_rag_results)*100:.1f}%)")
    print(f"[SAVED] {out_json}")

    if not args.skip_ragas:
        subprocess.run(["ollama", "stop", "llama3.2:3b"], check=False)
        judge_model = ChatOllama(model="qwen2.5:14b", temperature=0, num_ctx=8192)
        judge_embed = HuggingFaceEmbeddings(
            model_name="sentence-transformers/all-MiniLM-L6-v2",
            model_kwargs={"device": device},
        )
        eval_llm = LangchainLLMWrapper(judge_model)
        eval_embeddings = LangchainEmbeddingsWrapper(judge_embed)
        answer_relevancy.llm = eval_llm
        answer_relevancy.embeddings = eval_embeddings
        answer_correctness.llm = eval_llm
        answer_correctness.embeddings = eval_embeddings

        samples = [
            SingleTurnSample(
                user_input=r["user_input"],
                response=r["response"],
                reference=r["reference"],
            )
            for r in saved_no_rag_results
        ]
        res = evaluate(
            dataset=EvaluationDataset(samples),
            metrics=[answer_relevancy, answer_correctness],
            llm=eval_llm,
            embeddings=eval_embeddings,
            run_config=RunConfig(max_workers=args.max_workers, timeout=300, max_retries=3),
            raise_exceptions=False,
        )
        df = res.to_pandas()
        out_csv = os.path.join(args.output_dir, f"ragas_no_rag_generation_metrics_{suffix}_llama32_3b.csv")
        df.to_csv(out_csv, index=False)
        print(f"[SAVED] {out_csv}")


if __name__ == "__main__":
    main()
