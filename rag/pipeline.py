"""Unified Ollama + Ragas evaluation pipeline shared by NoRAG and NaiveRAG baselines."""

import json
import os
import re
import subprocess
import sys
import types
import warnings
from typing import Any, Dict, List, Optional

import pandas as pd

from rag.data import DISEASE_POOL, check_prediction_correct

warnings.filterwarnings("ignore")

if "langchain_community.chat_models.vertexai" not in sys.modules:
    _dummy = types.ModuleType("langchain_community.chat_models.vertexai")
    _dummy.ChatVertexAI = type("ChatVertexAI", (), {})
    sys.modules["langchain_community.chat_models.vertexai"] = _dummy

NO_RAG_SYSTEM_PROMPT = """You are an expert Infectious Disease Specialist and Clinical Diagnostic AI.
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

NO_RAG_USER_PROMPT = """=== CURRENT PATIENT PRESENTATION (SOAP: SUBJECTIVE & OBJECTIVE) ===
{question}

Based on the patient's presentation above, determine the definitive diagnosis from the 21 target diseases, or output OUT_OF_SCOPE if none of the 21 diseases apply."""

NAIVE_RAG_SYSTEM_PROMPT = """You are an expert Infectious Disease Specialist and Clinical Diagnostic AI.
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

NAIVE_RAG_USER_PROMPT = """=== CLINICAL KNOWLEDGE BASE (RETRIEVED REFERENCE CASES) ===
{context}

=== CURRENT PATIENT PRESENTATION (SOAP: SUBJECTIVE & OBJECTIVE) ===
{question}

Based on the patient's presentation and reference cases above, determine the definitive diagnosis from the 21 target diseases, or output OUT_OF_SCOPE if none of the 21 diseases apply."""


def run_diagnosis_benchmark(
    eval_df: pd.DataFrame,
    output_dir: str,
    run_name: str,
    device: str = "cpu",
    retriever: Optional[Any] = None,
    top_k: int = 5,
    generator_model: str = "llama3.2:3b",
    judge_model_name: str = "qwen2.5:14b",
    max_workers: int = 4,
    skip_ragas: bool = False,
) -> List[Dict[str, Any]]:
    """
    Runs either No-RAG (`retriever=None`) or Naive-RAG (`retriever=ChromaNaiveRetriever`)
    clinical diagnosis evaluation using Ollama and optional Ragas judging.
    """
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_ollama import ChatOllama

    os.makedirs(output_dir, exist_ok=True)
    use_rag = retriever is not None

    eval_llm = None
    eval_embeddings = None
    if not skip_ragas:
        from langchain_community.embeddings import HuggingFaceEmbeddings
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

        judge_model = ChatOllama(model=judge_model_name, temperature=0, num_ctx=8192)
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

        if use_rag:
            context_precision.llm = eval_llm
            context_recall.llm = eval_llm
            faithfulness.llm = eval_llm

            retrieval_samples = [
                SingleTurnSample(
                    user_input=str(row.input_text).strip(),
                    retrieved_contexts=retriever.retrieve(row.input_text, top_k=top_k),
                    reference=row.reference,
                )
                for row in eval_df.itertuples()
            ]
            ret_res = evaluate(
                dataset=EvaluationDataset(retrieval_samples),
                metrics=[context_precision, context_recall],
                llm=eval_llm,
                run_config=RunConfig(max_workers=max_workers, timeout=300, max_retries=3),
                raise_exceptions=False,
            )
            ret_csv = os.path.join(output_dir, f"ragas_retrieval_metrics_{run_name}.csv")
            ret_res.to_pandas().to_csv(ret_csv, index=False)
            print(f"[SAVED] {ret_csv}")
            subprocess.run(["ollama", "stop", judge_model_name], check=False)

    llm_kwargs: Dict[str, Any] = {"model": generator_model, "temperature": 0}
    if not use_rag:
        llm_kwargs["num_predict"] = 150
    generator_llm = ChatOllama(**llm_kwargs)

    prompt_template = ChatPromptTemplate.from_messages([
        ("system", NAIVE_RAG_SYSTEM_PROMPT if use_rag else NO_RAG_SYSTEM_PROMPT),
        ("human", NAIVE_RAG_USER_PROMPT if use_rag else NO_RAG_USER_PROMPT),
    ])

    results: List[Dict[str, Any]] = []
    disease_pool_str = ", ".join(DISEASE_POOL)
    tag = "RAG" if use_rag else "NO-RAG"

    for idx, row in enumerate(eval_df.itertuples(), start=1):
        if idx == 1 or idx % 25 == 0 or idx == len(eval_df):
            print(f"[{idx:03d}/{len(eval_df)}] Predicting {tag} {row.pair_id} ({row.ground_truth})...")

        fmt_kwargs: Dict[str, str] = {"disease_pool": disease_pool_str, "question": row.input_text}
        contexts: Optional[List[str]] = None
        if use_rag:
            contexts = retriever.retrieve(row.input_text, top_k=top_k)
            fmt_kwargs["context"] = "\n\n".join(contexts)

        messages = prompt_template.format_messages(**fmt_kwargs)
        raw_answer = generator_llm.invoke(messages).content.strip()
        diag_match = re.search(r"DIAGNOSIS:\s*([^\n\r]+)", raw_answer, re.IGNORECASE)
        predicted_disease = diag_match.group(1).strip() if diag_match else raw_answer.split("\n")[0].strip()

        record: Dict[str, Any] = {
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
        }
        if contexts is not None:
            record["retrieved_contexts"] = contexts
        results.append(record)

    out_json = os.path.join(output_dir, f"saved_{'rag' if use_rag else 'no_rag'}_results_{run_name}.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    correct = sum(r["is_correct"] for r in results)
    print(f"[DONE] {tag} Diagnostic Accuracy: {correct}/{len(results)} ({correct / len(results) * 100:.1f}%)")
    print(f"[SAVED] {out_json}")

    if not skip_ragas:
        subprocess.run(["ollama", "stop", generator_model], check=False)
        gen_metrics = [faithfulness, answer_relevancy, answer_correctness] if use_rag else [answer_relevancy, answer_correctness]
        gen_samples = [
            SingleTurnSample(
                user_input=r["user_input"],
                retrieved_contexts=r["retrieved_contexts"] if use_rag else None,
                response=r["response"],
                reference=r["reference"],
            )
            for r in results
        ]
        gen_res = evaluate(
            dataset=EvaluationDataset(gen_samples),
            metrics=gen_metrics,
            llm=eval_llm,
            embeddings=eval_embeddings,
            run_config=RunConfig(max_workers=max_workers, timeout=300, max_retries=3),
            raise_exceptions=False,
        )
        gen_csv = os.path.join(
            output_dir,
            f"ragas_{'' if use_rag else 'no_rag_'}generation_metrics_{run_name}.csv",
        )
        gen_res.to_pandas().to_csv(gen_csv, index=False)
        print(f"[SAVED] {gen_csv}")

    return results
