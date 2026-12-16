"""Naive RAG v3 Clinical Decision Support Evaluation Pipeline.

Standalone Python script corresponding to NaiveRAG_v3.ipynb:
1. Loads rag_knowledge_base.jsonl into an in-memory ChromaDB collection (BAAI/bge-m3).
2. Evaluates IR retrieval (Recall@k, Top-1 Accuracy, MRR@k) and Ragas retrieval metrics.
3. Runs clinical diagnosis with Llama 3.2 3B (Ollama) and evaluates generation with Qwen 2.5 14B (Ragas).
"""

import argparse
import json
import os
import re
import subprocess
import sys
import types
import warnings

import chromadb
import pandas as pd
import torch
from langchain_community.embeddings import HuggingFaceEmbeddings
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama
from langchain_text_splitters import RecursiveCharacterTextSplitter
from ragas import EvaluationDataset, SingleTurnSample, evaluate
from ragas.embeddings import LangchainEmbeddingsWrapper
from ragas.llms import LangchainLLMWrapper
from ragas.metrics import (
    answer_correctness,
    answer_relevancy,
    context_precision,
    context_recall,
    faithfulness,
)
from ragas.run_config import RunConfig
from sentence_transformers import SentenceTransformer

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
    """Normalize disease names consistently across KB, test set, and model predictions."""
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
    """Check whether the predicted disease matches the ground-truth target(s)."""
    pred_norm = normalize_predicted_to_pool(predicted_disease)
    if isinstance(true_target, (list, tuple, set)):
        true_norms = {norm_disease(d) for d in true_target}
        return pred_norm in true_norms
    return pred_norm == norm_disease(true_target)


def format_retrieved_contexts(raw_docs, raw_metas):
    """Format retrieved ChromaDB chunks with clinical labels and outcomes."""
    formatted = []
    for idx, (doc, meta) in enumerate(zip(raw_docs, raw_metas), start=1):
        d_name = canonical_disease(meta.get("disease", ""))
        if meta.get("clinical_label") == "POSITIVE":
            label_str = f"Confirmed {d_name}"
        else:
            label_str = f"OUT_OF_SCOPE (Ruled out {d_name})"
        gold_dx = (meta.get("gold_diagnosis") or "").strip()
        outcome_line = f"\n[Clinical Outcome]: {gold_dx}" if gold_dx else ""
        formatted.append(
            f"[Reference Case {idx} | Label: {label_str}]\n{doc}{outcome_line}"
        )
    return formatted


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
    """Extract only Subjective and Objective sections as model input."""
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
Your objective is to analyze a patient's clinical presentation structured in SOAP format alongside retrieved reference case reports, and determine the single most likely definitive diagnosis.

### CONSTRAINED CANDIDATE POOL:
You MUST classify the patient's illness STRICTLY into one of the following 21 target diseases:
{disease_pool}
Or output OUT_OF_SCOPE if none of the 21 diseases apply.

### CLINICAL INSTRUCTIONS:
1. Rely primarily on objective laboratory evidence, clinical signs, and epidemiological history provided in the presentation.
2. Cross-reference the patient's presentation with the provided REFERENCE CASES from the clinical knowledge base. Note that some reference cases are labeled OUT_OF_SCOPE (ruled out for a candidate disease) and serve as differential examples.
3. If multiple diseases share overlapping constitutional symptoms (e.g., acute fever, headache, thrombocytopenia), differentiate based on pathognomonic signs, geographical exposure, or specific diagnostic test patterns.

### MANDATORY RESPONSE FORMAT:
You MUST respond strictly in the following two-line structure without any additional preamble, markdown headers, or greetings:
DIAGNOSIS: <Exact Disease Name chosen strictly from the 21 candidate diseases, or OUT_OF_SCOPE>
REASONING: <1-2 clear clinical sentences explaining why this diagnosis fits the patient's specific presentation and labs compared to reference cases>"""

USER_QUERY_TEXT = """=== CLINICAL KNOWLEDGE BASE (RETRIEVED REFERENCE CASES) ===
{context}

=== CURRENT PATIENT PRESENTATION (SOAP: SUBJECTIVE & OBJECTIVE) ===
{question}

Based on the patient's presentation and reference cases above, determine the definitive diagnosis from the 21 target diseases, or output OUT_OF_SCOPE if none of the 21 diseases apply."""


def load_knowledge_base(kb_path: str) -> pd.DataFrame:
    cases = []
    with open(kb_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            data = json.loads(line_str)
            text_to_chunk = (data.get("retrieval_context") or "").strip()
            if not text_to_chunk:
                continue
            doc_id = (data.get("document_id") or "").strip()
            target_disease = canonical_disease(data.get("target_disease", ""))
            pair_id = data.get("pair_id") or f"{doc_id}::{target_disease}"
            cases.append({
                "case_id": doc_id,
                "sample_id": pair_id,
                "disease": target_disease,
                "clinical_label": (data.get("clinical_label") or "").strip().upper(),
                "text_to_chunk": text_to_chunk,
                "gold_diagnosis": (data.get("gold_diagnosis") or "").strip(),
            })
    return pd.DataFrame(cases)


def load_test_set(test_path: str, kb_case_ids: set, max_cases=None) -> pd.DataFrame:
    eval_records = []
    skipped_leakage = 0
    skipped_no_soap = 0

    with open(test_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            data = json.loads(line_str)
            case_id = (data.get("case_id") or data.get("document_id") or "").strip()
            if case_id in kb_case_ids:
                skipped_leakage += 1
                continue

            soap_note = data.get("soap_note") or {}
            so_text = extract_so_text(soap_note)
            if not so_text:
                skipped_no_soap += 1
                continue

            clinical_label = (data.get("clinical_label") or "").strip().upper()
            target_disease = canonical_disease(data.get("target_disease", ""))
            raw_diags = data.get("diagnoses") or []

            if raw_diags:
                diagnoses = [canonical_disease(d) for d in raw_diags if str(d).strip()]
            elif clinical_label == "POSITIVE" and target_disease:
                diagnoses = [target_disease]
            else:
                diagnoses = ["OUT_OF_SCOPE"]

            pair_id = (data.get("pair_id") or case_id).strip()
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
    print(f"[FILTER] Zero-Leakage Filter: skipped {skipped_leakage} KB-overlap, {skipped_no_soap} missing SOAP S+O.")
    if len(df_eval) == 0:
        raise ValueError("No valid evaluation records found.")
    if max_cases is not None and max_cases < len(df_eval):
        df_eval = df_eval.sample(n=max_cases, random_state=42).reset_index(drop=True)
        print(f"[PILOT] Subsampled {len(df_eval)} records.")
    return df_eval


def build_chroma_collection(df_cases: pd.DataFrame, embed_model: SentenceTransformer):
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1200,
        chunk_overlap=200,
        separators=["\n\n", "\n", ". ", " "],
    )
    all_chunks, all_metadatas, all_ids = [], [], []
    for row in df_cases.itertuples():
        for idx, chunk_text in enumerate(splitter.split_text(row.text_to_chunk)):
            all_chunks.append(chunk_text)
            all_ids.append(f"{row.sample_id}_chunk_{idx}")
            all_metadatas.append({
                "disease": row.disease,
                "clinical_label": row.clinical_label,
                "case_id": row.case_id,
                "pair_id": row.sample_id,
                "gold_diagnosis": row.gold_diagnosis,
                "chunk_idx": idx,
            })

    print(f"[*] Encoding {len(all_chunks):,} chunks with BAAI/bge-m3...")
    chunk_embeddings = embed_model.encode(
        all_chunks, batch_size=64, show_progress_bar=True, normalize_embeddings=True
    )

    client = chromadb.Client()
    collection_name = "multicare_rag_chunks_v3"
    try:
        client.delete_collection(collection_name)
    except Exception:
        pass
    collection = client.create_collection(name=collection_name, metadata={"hnsw:space": "cosine"})

    batch_size = 2000
    for i in range(0, len(all_ids), batch_size):
        end_idx = min(i + batch_size, len(all_ids))
        collection.add(
            ids=all_ids[i:end_idx],
            embeddings=chunk_embeddings[i:end_idx].tolist(),
            documents=all_chunks[i:end_idx],
            metadatas=all_metadatas[i:end_idx],
        )
    print(f"[OK] ChromaDB ready with {collection.count():,} vectors.")
    return collection


def evaluate_retrieval(eval_df: pd.DataFrame, collection, embed_model: SentenceTransformer, k: int = 5):
    hits = 0
    top1_hits = 0
    reciprocal_ranks = []
    n = len(eval_df)

    for row in eval_df.itertuples():
        q_vec = embed_model.encode(str(row.query).strip(), normalize_embeddings=True).tolist()
        results = collection.query(query_embeddings=[q_vec], n_results=k)
        metas = results["metadatas"][0]
        true_norms = {norm_disease(d) for d in row.diagnoses}

        retrieved_labels = [
            norm_disease(m["disease"]) if m.get("clinical_label") == "POSITIVE" else "out of scope"
            for m in metas
        ]

        first_hit_rank = next(
            (rank_idx for rank_idx, lbl in enumerate(retrieved_labels, start=1) if lbl in true_norms),
            None,
        )
        if first_hit_rank is not None:
            hits += 1
            if first_hit_rank == 1:
                top1_hits += 1
            reciprocal_ranks.append(1.0 / first_hit_rank)
        else:
            reciprocal_ranks.append(0.0)

    return {
        "k": k,
        "n": n,
        "recall@k": round(hits / n, 4),
        "top1_accuracy": round(top1_hits / n, 4),
        "mrr@k": round(sum(reciprocal_ranks) / n, 4),
    }


def stop_ollama_model(model_name: str):
    subprocess.run(["ollama", "stop", model_name], check=False)


def main():
    parser = argparse.ArgumentParser(description="Naive RAG v3 Clinical Evaluation")
    parser.add_argument("--kb-file", default=None, help="Path to rag_knowledge_base.jsonl")
    parser.add_argument("--test-file", default=None, help="Path to test_benchmark.jsonl")
    parser.add_argument("--output-dir", default=".", help="Directory to save CSV/JSON outputs")
    parser.add_argument("--top-k", type=int, default=5, help="Number of chunks to retrieve")
    parser.add_argument("--max-cases", type=int, default=None, help="Optional pilot limit")
    parser.add_argument("--max-workers", type=int, default=4, help="Ragas parallel workers")
    parser.add_argument("--skip-ragas", action="store_true", help="Skip Ragas LLM-as-a-Judge steps")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[*] Device: {device.upper()}")

    kb_file = find_existing_file([
        args.kb_file,
        "/home/aminh/Projects/LocalAIProject/HealthCareAgent_SOAP/data/v3/rag_knowledge_base.jsonl",
        "../../HealthCareAgent_SOAP/data/v3/rag_knowledge_base.jsonl",
        "rag_knowledge_base.jsonl",
    ], "rag_knowledge_base.jsonl")
    test_file = find_existing_file([
        args.test_file,
        "/home/aminh/Projects/LocalAIProject/HealthCareAgent_SOAP/data/v3/test_benchmark.jsonl",
        "../../HealthCareAgent_SOAP/data/v3/test_benchmark.jsonl",
        "test_benchmark.jsonl",
    ], "test_benchmark.jsonl")

    df_cases = load_knowledge_base(kb_file)
    kb_case_ids = set(df_cases["case_id"])
    print(f"[OK] Loaded KB: {len(df_cases)} records ({len(kb_case_ids)} patients).")

    eval_subset = load_test_set(test_file, kb_case_ids, max_cases=args.max_cases)
    print(f"[OK] Loaded Test: {len(eval_subset)} records ({eval_subset['case_id'].nunique()} patients).")

    embed_model = SentenceTransformer("BAAI/bge-m3", device=device)
    collection = build_chroma_collection(df_cases, embed_model)

    ir_metrics = evaluate_retrieval(eval_subset, collection, embed_model, k=args.top_k)
    print("[IR METRICS]", ir_metrics)

    generator_llm = ChatOllama(model="llama3.2:3b", temperature=0)
    prompt_template = ChatPromptTemplate.from_messages([
        ("system", SYSTEM_PROMPT_TEXT),
        ("human", USER_QUERY_TEXT),
    ])

    if not args.skip_ragas:
        judge_model = ChatOllama(model="qwen2.5:14b", temperature=0, num_ctx=8192)
        judge_embed = HuggingFaceEmbeddings(
            model_name="sentence-transformers/all-MiniLM-L6-v2",
            model_kwargs={"device": device},
        )
        eval_llm = LangchainLLMWrapper(judge_model)
        eval_embeddings = LangchainEmbeddingsWrapper(judge_embed)
        context_precision.llm = eval_llm
        context_recall.llm = eval_llm
        faithfulness.llm = eval_llm
        answer_relevancy.llm = eval_llm
        answer_relevancy.embeddings = eval_embeddings
        answer_correctness.llm = eval_llm
        answer_correctness.embeddings = eval_embeddings

        retrieval_samples = []
        for row in eval_subset.itertuples():
            q_vec = embed_model.encode(str(row.query).strip(), normalize_embeddings=True).tolist()
            res = collection.query(query_embeddings=[q_vec], n_results=args.top_k)
            formatted_contexts = format_retrieved_contexts(res["documents"][0], res["metadatas"][0])
            retrieval_samples.append(SingleTurnSample(
                user_input=str(row.query).strip(),
                retrieved_contexts=formatted_contexts,
                reference=row.reference,
            ))

        ret_res = evaluate(
            dataset=EvaluationDataset(retrieval_samples),
            metrics=[context_precision, context_recall],
            llm=eval_llm,
            run_config=RunConfig(max_workers=args.max_workers, timeout=300, max_retries=3),
            raise_exceptions=False,
        )
        ret_df = ret_res.to_pandas()
        ret_csv = os.path.join(args.output_dir, "ragas_retrieval_metrics_v3_llama32_3b.csv")
        ret_df.to_csv(ret_csv, index=False)
        print(f"[SAVED] {ret_csv}")

    stop_ollama_model("qwen2.5:14b")
    saved_rag_results = []
    for idx, row in enumerate(eval_subset.itertuples(), start=1):
        if idx == 1 or idx % 25 == 0 or idx == len(eval_subset):
            print(f"[{idx:03d}/{len(eval_subset)}] Predicting {row.pair_id} ({row.ground_truth})...")
        q_vec = embed_model.encode(row.input_text, normalize_embeddings=True).tolist()
        res = collection.query(query_embeddings=[q_vec], n_results=args.top_k)
        formatted_contexts = format_retrieved_contexts(res["documents"][0], res["metadatas"][0])
        messages = prompt_template.format_messages(
            disease_pool=", ".join(DISEASE_POOL),
            context="\n\n".join(formatted_contexts),
            question=row.input_text,
        )
        raw_answer = generator_llm.invoke(messages).content.strip()
        diag_match = re.search(r"DIAGNOSIS:\s*([^\n\r]+)", raw_answer, re.IGNORECASE)
        predicted_disease = diag_match.group(1).strip() if diag_match else raw_answer.split("\n")[0].strip()

        saved_rag_results.append({
            "pair_id": row.pair_id,
            "case_id": row.case_id,
            "clinical_label": row.clinical_label,
            "user_input": row.input_text,
            "retrieved_contexts": formatted_contexts,
            "response": raw_answer,
            "predicted_disease": predicted_disease,
            "ground_truth": row.ground_truth,
            "ground_truth_list": row.diagnoses,
            "ground_truth_reasoning": row.ground_truth_reasoning,
            "reference": row.reference,
            "is_correct": check_prediction_correct(predicted_disease, row.diagnoses),
        })

    rag_json = os.path.join(args.output_dir, "saved_rag_results_v3_llama32_3b.json")
    with open(rag_json, "w", encoding="utf-8") as f:
        json.dump(saved_rag_results, f, ensure_ascii=False, indent=2)
    correct = sum(r["is_correct"] for r in saved_rag_results)
    print(f"[DONE] Diagnostic Accuracy: {correct}/{len(saved_rag_results)} ({correct/len(saved_rag_results)*100:.1f}%)")
    print(f"[SAVED] {rag_json}")

    if not args.skip_ragas:
        stop_ollama_model("llama3.2:3b")
        gen_samples = [
            SingleTurnSample(
                user_input=r["user_input"],
                retrieved_contexts=r["retrieved_contexts"],
                response=r["response"],
                reference=r["reference"],
            )
            for r in saved_rag_results
        ]
        gen_res = evaluate(
            dataset=EvaluationDataset(gen_samples),
            metrics=[faithfulness, answer_relevancy, answer_correctness],
            llm=eval_llm,
            embeddings=eval_embeddings,
            run_config=RunConfig(max_workers=args.max_workers, timeout=300, max_retries=3),
            raise_exceptions=False,
        )
        gen_df = gen_res.to_pandas()
        gen_csv = os.path.join(args.output_dir, "ragas_generation_metrics_v3_llama32_3b.csv")
        gen_df.to_csv(gen_csv, index=False)
        print(f"[SAVED] {gen_csv}")


if __name__ == "__main__":
    main()
