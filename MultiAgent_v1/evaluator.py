"""Dual-Stream SLM-E Evaluator controller orchestrating Stream 1 & Stream 2.

Default backend: Qwen/Qwen2.5-14B-Instruct (independent model family from Llama SLM-G),
with fresh chat context per stream call and optional `llm_call` injection for local tests.
"""

from dataclasses import asdict
import json
from typing import Any, Callable, Dict, List, Optional

from interfaces import Evaluator
from schemas import CaseInput, EvaluatorOutput, GenerationResult, GeneratorOutput, RetrievedChunk
from stream1_factuality import FactualityStream, Stream1Result
from stream2_clinical_logic import ClinicalLogicStream, Stream2Result


class QwenEvaluatorBackend:
    """Loads Qwen/Qwen2.5-14B-Instruct once and serves fresh independent chat calls."""

    def __init__(
        self,
        model_name: str = "Qwen/Qwen2.5-14B-Instruct",
        max_new_tokens: int = 1024,
        temperature: float = 0.0,
        load_in_4bit: bool = False,
    ) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.model_name = model_name
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature

        self.tokenizer = AutoTokenizer.from_pretrained(model_name)
        if self.tokenizer.pad_token is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token

        model_kwargs: Dict[str, Any] = {
            "device_map": {"": 0} if (load_in_4bit and torch.cuda.is_available()) else "auto"
        }
        if load_in_4bit:
            from transformers import BitsAndBytesConfig

            model_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.bfloat16,
                bnb_4bit_quant_type="nf4",
            )
        else:
            model_kwargs["torch_dtype"] = (
                torch.bfloat16 if torch.cuda.is_available() else torch.float32
            )

        self.model = AutoModelForCausalLM.from_pretrained(model_name, **model_kwargs)
        self.model.eval()

    def __call__(self, system_prompt: str, user_prompt: str) -> str:
        """Run one isolated chat turn with no shared conversation history."""
        import torch

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        prompt_text = self.tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        inputs = self.tokenizer(prompt_text, return_tensors="pt").to(self.model.device)
        prompt_len = inputs["input_ids"].shape[1]

        gen_kwargs: Dict[str, Any] = {
            "max_new_tokens": self.max_new_tokens,
            "do_sample": self.temperature > 0.0,
            "pad_token_id": self.tokenizer.pad_token_id,
        }
        if self.temperature > 0.0:
            gen_kwargs["temperature"] = self.temperature

        with torch.no_grad():
            output_ids = self.model.generate(**inputs, **gen_kwargs)

        new_tokens = output_ids[0][prompt_len:]
        return self.tokenizer.decode(
            new_tokens,
            skip_special_tokens=True,
            clean_up_tokenization_spaces=False,
        ).strip()


def _dedupe_preserve_order(items: List[str]) -> List[str]:
    seen = set()
    result: List[str] = []
    for item in items:
        key = item.strip().lower()
        if key and key not in seen:
            seen.add(key)
            result.append(item.strip())
    return result


class DualStreamEvaluator(Evaluator):
    """Coordinates Stream 1 (Factuality) and Stream 2 (Clinical Logic) into EvaluatorOutput."""

    def __init__(
        self,
        model_name: str = "Qwen/Qwen2.5-14B-Instruct",
        max_new_tokens: int = 1024,
        temperature: float = 0.0,
        load_in_4bit: bool = False,
        confidence_threshold: float = 0.70,
        llm_call: Optional[Callable[[str, str], str]] = None,
        stream1: Optional[FactualityStream] = None,
        stream2: Optional[ClinicalLogicStream] = None,
    ) -> None:
        self.confidence_threshold = confidence_threshold

        if llm_call is None and (stream1 is None or stream2 is None):
            llm_call = QwenEvaluatorBackend(
                model_name=model_name,
                max_new_tokens=max_new_tokens,
                temperature=temperature,
                load_in_4bit=load_in_4bit,
            )

        self.llm_call = llm_call
        self.stream1 = stream1 or FactualityStream(llm_call=llm_call)
        self.stream2 = stream2 or ClinicalLogicStream(llm_call=llm_call)

    def evaluate(
        self,
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
        generator_output: GeneratorOutput,
    ) -> EvaluatorOutput:
        """Run both streams independently and aggregate into a unified EvaluatorOutput."""
        s1 = self.stream1.evaluate(case, retrieved_chunks, generator_output)
        s2 = self.stream2.evaluate(case, retrieved_chunks, generator_output)
        return self._aggregate(s1, s2)

    def evaluate_result(self, result: GenerationResult) -> EvaluatorOutput:
        """Convenience wrapper accepting a GenerationResult directly."""
        return self.evaluate(
            case=result.case,
            retrieved_chunks=result.retrieved_chunks,
            generator_output=result.generator_output,
        )

    def evaluate_batch(
        self,
        results: List[GenerationResult],
        log_every: int = 1,
    ) -> List[EvaluatorOutput]:
        """Evaluate a list of GenerationResult objects sequentially."""
        outputs: List[EvaluatorOutput] = []
        total = len(results)
        for idx, res in enumerate(results, start=1):
            if idx == 1 or idx % log_every == 0 or idx == total:
                print(f"[{idx:03d}/{total}] Evaluating {res.case.pair_id}...")
            outputs.append(self.evaluate_result(res))
        return outputs

    def _aggregate(self, s1: Stream1Result, s2: Stream2Result) -> EvaluatorOutput:
        localized_errors = list(s1.localized_errors) + list(s2.localized_errors)
        required_evidence = _dedupe_preserve_order(
            list(s1.required_evidence) + list(s2.required_evidence)
        )
        # Conservative combination: overall trustworthiness is bounded by the weaker stream.
        confidence = round(min(s1.confidence, s2.confidence), 4)

        has_high_error = any(err.get("severity") == "high" for err in localized_errors)
        has_medium_error = any(err.get("severity") == "medium" for err in localized_errors)

        hard_fail = (
            s1.has_contradiction
            or not s1.reasoning_output_consistent
            or not s2.inter_disease_valid
            or bool(s2.contraindications)
            or has_high_error
        )

        low_conf = (
            confidence < self.confidence_threshold
            or s2.safety_flag
            or has_medium_error
            or (s2.differential_quality == "MISSING" and bool(s2.missing_differentials))
        )

        if hard_fail:
            verdict = "FAIL"
        elif low_conf:
            verdict = "LOW_CONFIDENCE"
        else:
            verdict = "PASS"

        s1_dict = asdict(s1)
        s2_dict = asdict(s2)
        raw_combined = json.dumps(
            {"stream1_raw": s1.raw_output, "stream2_raw": s2.raw_output},
            ensure_ascii=False,
        )

        return EvaluatorOutput(
            verdict=verdict,
            localized_errors=localized_errors,
            confidence=confidence,
            safety_flag=s2.safety_flag,
            differential_quality=s2.differential_quality,
            required_evidence=required_evidence,
            raw_output=raw_combined,
            stream1_details=s1_dict,
            stream2_details=s2_dict,
        )


def save_evaluator_outputs_json(
    results: List[GenerationResult],
    eval_outputs: List[EvaluatorOutput],
    output_path: str,
    include_stream_details: bool = True,
) -> None:
    """Save SLM-E EvaluatorOutputs to JSON matching agentDiagram.xml contract for LoopController."""
    records: List[Dict[str, Any]] = []
    for res, eo in zip(results, eval_outputs):
        record: Dict[str, Any] = {
            "pair_id": res.case.pair_id,
            "case_id": res.case.case_id,
            "ground_truth_label": res.case.ground_truth_label,
            "ground_truth_disease": res.case.ground_truth_disease,
            "predicted_label": res.generator_output.clinical_label,
            "predicted_disease": res.generator_output.candidate,
            "verdict": eo.verdict,
            "localized_errors": eo.localized_errors,
            "confidence": eo.confidence,
            "safety_flag": eo.safety_flag,
            "differential_quality": eo.differential_quality,
            "required_evidence": eo.required_evidence,
        }
        if include_stream_details:
            record["stream1_details"] = eo.stream1_details
            record["stream2_details"] = eo.stream2_details
        records.append(record)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)
