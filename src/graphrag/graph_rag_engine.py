"""End-to-end Text GraphRAG diagnostic engine using NetworkX KG and Llama-3.1-8B-Instruct."""

import re
from typing import Any, Dict, List

from configs.prompts import (
    CLINICAL_DIAGNOSIS_SYSTEM_PROMPT,
    CLINICAL_DIAGNOSIS_USER_PROMPT,
    TARGET_DISEASES_21,
)
from src.data_pipeline.dataset_loader import canonicalize_disease
from src.graphrag.graph_retriever import GraphRetriever
from src.models.llama_loader import LlamaEngine


class GraphRAGEngine:
    """Executes hybrid KG retrieval + LLM clinical diagnostic reasoning."""

    def __init__(
        self,
        retriever: GraphRetriever,
        model_engine: LlamaEngine,
        top_k_cases: int = 5,
        top_k_diseases: int = 5,
        max_new_tokens: int = 512,
        temperature: float = 0.0,
    ):
        self.retriever = retriever
        self.model_engine = model_engine
        self.top_k_cases = top_k_cases
        self.top_k_diseases = top_k_diseases
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature

    @staticmethod
    def _strip_thinking_trace(raw_text: str) -> str:
        """Removes stray model thinking markers if present."""
        cleaned = re.sub(r"<unused94>thought.*?(?=DIAGNOSIS:|$)", "", raw_text, flags=re.DOTALL | re.IGNORECASE)
        cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
        return cleaned.strip()

    def _parse_response(self, raw_output: str) -> Dict[str, Any]:
        """Parses DIAGNOSIS / DIFFERENTIALS / REASONING lines cleanly without truncation loss."""
        text = self._strip_thinking_trace(raw_output or "")

        # 1. Primary diagnosis
        diag_match = re.search(r"(?:^|\n)\s*\*?\*?DIAGNOSIS\*?\*?\s*:\s*([^\n]+)", text, re.IGNORECASE)
        if diag_match:
            raw_diag = diag_match.group(1).strip().strip("*`<> .")
        else:
            raw_diag = text.splitlines()[0].strip()[:120] if text else "Unknown"

        is_oos = bool(re.search(r"\bout[_\s-]*of[_\s-]*scope\b", raw_diag, re.IGNORECASE))
        if is_oos:
            primary_diagnosis = "OUT_OF_SCOPE"
        else:
            primary_diagnosis = canonicalize_disease(raw_diag)

        # 2. Ranked differentials (ordered list, primary at rank 1 if in-scope, deduplicated)
        diff_match = re.search(r"(?:^|\n)\s*\*?\*?DIFFERENTIALS\*?\*?\s*:\s*([^\n]+)", text, re.IGNORECASE)
        parsed_diffs: List[str] = []
        if diff_match:
            raw_list = diff_match.group(1).strip()
            for item in re.split(r"[,;|]", raw_list):
                tok = item.strip().strip("*`<> .")
                if not tok or re.search(r"\bout[_\s-]*of[_\s-]*scope\b", tok, re.IGNORECASE):
                    continue
                canon = canonicalize_disease(tok)
                if canon in TARGET_DISEASES_21 and canon not in parsed_diffs:
                    parsed_diffs.append(canon)

        ranked_differentials: List[str] = []
        if not is_oos and primary_diagnosis in TARGET_DISEASES_21:
            ranked_differentials.append(primary_diagnosis)
        for cand in parsed_diffs:
            if cand not in ranked_differentials:
                ranked_differentials.append(cand)
        ranked_differentials = ranked_differentials[:5]

        # 3. Reasoning
        reason_match = re.search(r"(?:^|\n)\s*\*?\*?REASONING\*?\*?\s*:\s*(.*)", text, re.IGNORECASE | re.DOTALL)
        reasoning = reason_match.group(1).strip() if reason_match else text

        return {
            "primary_diagnosis": primary_diagnosis,
            "is_out_of_scope": is_oos,
            "differential_diagnoses": ranked_differentials,
            "reasoning": reasoning,
        }

    def diagnose(self, case: Dict[str, Any]) -> Dict[str, Any]:
        """Runs GraphRAG retrieval + diagnostic generation on a single benchmark record."""
        case_text = case.get("benchmark_prompt", "")
        retrieval = self.retriever.retrieve(
            case_text=case_text,
            top_k_cases=self.top_k_cases,
            top_k_diseases=self.top_k_diseases,
        )

        user_prompt = CLINICAL_DIAGNOSIS_USER_PROMPT.format(
            graph_evidence=retrieval["linearized_context"],
            patient_presentation=case_text,
        )
        raw_generation = self.model_engine.generate(
            prompt=user_prompt,
            system_prompt=CLINICAL_DIAGNOSIS_SYSTEM_PROMPT,
            max_new_tokens=self.max_new_tokens,
            temperature=self.temperature,
        )
        parsed = self._parse_response(raw_generation)

        return {
            "case_id": case.get("case_id", ""),
            "pair_id": case.get("pair_id", ""),
            "target_disease": case.get("target_disease", ""),
            "canonical_disease": case.get("canonical_disease", ""),
            "clinical_label": case.get("clinical_label", "POSITIVE"),
            "split": case.get("split", "positive"),
            "primary_diagnosis": parsed["primary_diagnosis"],
            "is_out_of_scope": parsed["is_out_of_scope"],
            "differential_diagnoses": parsed["differential_diagnoses"],
            "reasoning": parsed["reasoning"],
            "raw_generation": raw_generation,
            "retrieved_cases": retrieval["retrieved_cases"],
            "retrieved_diseases": retrieval["retrieved_diseases"],
            "matched_query_entities": retrieval["matched_query_entities"],
            "linearized_context": retrieval["linearized_context"],
        }
