"""Loop Controller orchestrating SLM-G <-> Dual-Stream SLM-E revision iterations.

Implements the bounded generation-verification-revision loop from `agentDiagram.xml`:
- Stop on PASS
- Confidence gate before spending a revision call
- Max iterations cap (2-3 recommended for SLMs)
- No-progress stop keeping the best-scoring candidate seen so far
- Evidence-based critique feedback to avoid false-negative undermining
- Explicit human-review fallback when convergence fails
"""

from dataclasses import asdict, dataclass, field
import json
from typing import Any, Dict, List, Optional, Tuple

from config import check_prediction_correct
from interfaces import Evaluator, Generator
from schemas import CaseInput, EvaluatorOutput, GenerationResult, GeneratorOutput, RetrievedChunk


VERDICT_RANK = {
    "FAIL": 0,
    "LOW_CONFIDENCE": 1,
    "PASS": 2,
}


@dataclass
class LoopStep:
    """Audit record for one generator -> evaluator iteration."""

    iteration: int
    generator_output: GeneratorOutput
    evaluator_output: EvaluatorOutput
    action: str  # "PASS" | "PASS_WITH_CAUTION" | "REVISE" | "STOP_NO_PROGRESS" | "STOP_MAX_ITER"
    feedback_sent: str = ""


@dataclass
class LoopResult:
    """Final output of the bounded SLM-G <-> SLM-E loop for a single case."""

    case: CaseInput
    retrieved_chunks: List[RetrievedChunk]
    final_generator_output: GeneratorOutput
    final_evaluator_output: EvaluatorOutput
    status: str  # "PASS" | "PASS_WITH_CAUTION" | "FALLBACK_NO_PROGRESS" | "FALLBACK_MAX_ITER"
    needs_human_review: bool
    iterations_used: int
    is_label_correct: Optional[bool] = None
    is_disease_correct: Optional[bool] = None
    history: List[LoopStep] = field(default_factory=list)


def format_feedback(eval_out: EvaluatorOutput) -> str:
    """Convert EvaluatorOutput into a localized, evidence-grounded critique for SLM-G."""
    lines: List[str] = [
        f"Evaluator Verdict: {eval_out.verdict} (confidence={eval_out.confidence:.2f}, "
        f"safety_flag={eval_out.safety_flag}, differential={eval_out.differential_quality})"
    ]

    if eval_out.localized_errors:
        lines.append("Localized Issues:")
        for err in eval_out.localized_errors:
            claim_id = err.get("claim_id", "UNKNOWN")
            stream = err.get("stream", "evaluator")
            severity = err.get("severity", "medium")
            err_type = err.get("error_type", "issue")
            reason = err.get("reason", "").strip()
            lines.append(f"- [{claim_id} | {stream} | {severity} | {err_type}] {reason}")

    if eval_out.required_evidence:
        lines.append("Missing / Required Evidence: " + "; ".join(eval_out.required_evidence))

    lines.append(
        "Instructions: Address each localized issue using ONLY facts explicitly present in the "
        "Patient Clinical Presentation (S+O). Do NOT copy test results from reference cases. "
        "If an evaluator flag is incorrect, defend your original diagnosis by citing exact S+O evidence."
    )
    return "\n".join(lines)


def _quality_score(eval_out: EvaluatorOutput) -> Tuple[int, int, int, float]:
    """Higher tuple = better evaluation outcome."""
    rank = VERDICT_RANK.get(eval_out.verdict, 0)
    high_errors = sum(1 for e in eval_out.localized_errors if e.get("severity") == "high")
    total_errors = len(eval_out.localized_errors)
    return (rank, -high_errors, -total_errors, float(eval_out.confidence))


def _is_better(
    new_eval: EvaluatorOutput,
    prev_eval: EvaluatorOutput,
    min_score_delta: float = 0.05,
) -> bool:
    """Return True if new_eval meaningfully improves over prev_eval."""
    new_rank, new_nh, new_nt, new_conf = _quality_score(new_eval)
    old_rank, old_nh, old_nt, old_conf = _quality_score(prev_eval)

    if (new_rank, new_nh, new_nt) > (old_rank, old_nh, old_nt):
        return True
    if (new_rank, new_nh, new_nt) < (old_rank, old_nh, old_nt):
        return False
    return (new_conf - old_conf) >= min_score_delta


def _compute_correctness(
    case: CaseInput, gen_output: GeneratorOutput
) -> Tuple[Optional[bool], Optional[bool]]:
    is_label_ok = None
    if case.ground_truth_label:
        is_label_ok = gen_output.clinical_label == case.ground_truth_label

    is_disease_ok = None
    if case.ground_truth_disease:
        disease_matched = check_prediction_correct(
            gen_output.candidate, case.ground_truth_disease
        )
        is_disease_ok = (
            disease_matched if is_label_ok is None else (is_label_ok and disease_matched)
        )
    return is_label_ok, is_disease_ok


class LoopController:
    """Controls bounded SLM-G <-> SLM-E revision loops with explicit stop rules."""

    def __init__(
        self,
        generator: Generator,
        evaluator: Evaluator,
        max_iterations: int = 3,
        confidence_threshold: float = 0.70,
        min_score_delta: float = 0.05,
    ) -> None:
        self.generator = generator
        self.evaluator = evaluator
        self.max_iterations = max(1, int(max_iterations))
        self.confidence_threshold = float(confidence_threshold)
        self.min_score_delta = float(min_score_delta)

    def _should_revise(self, eval_out: EvaluatorOutput) -> Tuple[bool, str]:
        """Decide whether to stop immediately or enter the revision step."""
        if eval_out.verdict == "PASS":
            return False, "PASS"

        # Confidence gate: skip wasteful revision when no concrete errors and score >= threshold.
        if (
            eval_out.verdict == "LOW_CONFIDENCE"
            and eval_out.confidence >= self.confidence_threshold
            and not eval_out.localized_errors
            and not eval_out.safety_flag
        ):
            return False, "PASS_WITH_CAUTION"

        return True, "REVISE"

    def run_case(
        self,
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
    ) -> LoopResult:
        """Run the full loop from iteration 1 (generate -> evaluate -> optional revisions)."""
        initial_gen = self.generator.generate(case=case, retrieved_chunks=retrieved_chunks)
        initial_eval = self.evaluator.evaluate(case, retrieved_chunks, initial_gen)
        return self.run_from_initial(case, retrieved_chunks, initial_gen, initial_eval)

    def run_from_initial(
        self,
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
        initial_gen_output: GeneratorOutput,
        initial_eval_output: EvaluatorOutput,
    ) -> LoopResult:
        """Continue the loop from precomputed iteration-1 SLM-G and SLM-E outputs."""
        history: List[LoopStep] = []
        current_gen = initial_gen_output
        current_eval = initial_eval_output
        best_gen = current_gen
        best_eval = current_eval

        for iteration in range(1, self.max_iterations + 1):
            should_revise, action = self._should_revise(current_eval)

            if not should_revise:
                history.append(
                    LoopStep(
                        iteration=iteration,
                        generator_output=current_gen,
                        evaluator_output=current_eval,
                        action=action,
                    )
                )
                return self._finalize(case, retrieved_chunks, current_gen, current_eval, action, False, history)

            if iteration >= self.max_iterations:
                history.append(
                    LoopStep(
                        iteration=iteration,
                        generator_output=current_gen,
                        evaluator_output=current_eval,
                        action="STOP_MAX_ITER",
                    )
                )
                return self._finalize(
                    case, retrieved_chunks, best_gen, best_eval, "FALLBACK_MAX_ITER", True, history
                )

            feedback = format_feedback(current_eval)
            history.append(
                LoopStep(
                    iteration=iteration,
                    generator_output=current_gen,
                    evaluator_output=current_eval,
                    action="REVISE",
                    feedback_sent=feedback,
                )
            )

            next_gen = self.generator.generate(
                case=case,
                retrieved_chunks=retrieved_chunks,
                feedback=feedback,
            )
            next_eval = self.evaluator.evaluate(case, retrieved_chunks, next_gen)

            if _is_better(next_eval, best_eval, min_score_delta=self.min_score_delta):
                best_gen = next_gen
                best_eval = next_eval
                current_gen = next_gen
                current_eval = next_eval
            else:
                # No meaningful progress — stop early to prevent oscillation/drift.
                stop_should_revise, stop_action = self._should_revise(next_eval)
                history.append(
                    LoopStep(
                        iteration=iteration + 1,
                        generator_output=next_gen,
                        evaluator_output=next_eval,
                        action=stop_action if not stop_should_revise else "STOP_NO_PROGRESS",
                    )
                )
                return self._finalize(
                    case,
                    retrieved_chunks,
                    best_gen,
                    best_eval,
                    "FALLBACK_NO_PROGRESS",
                    True,
                    history,
                )

        # Defensive fallback (unreachable with max_iterations >= 1).
        return self._finalize(
            case, retrieved_chunks, best_gen, best_eval, "FALLBACK_MAX_ITER", True, history
        )

    def run_from_results(
        self,
        results: List[GenerationResult],
        eval_outputs: List[EvaluatorOutput],
        log_every: int = 1,
    ) -> List[LoopResult]:
        """Run the revision controller over paired SLM-G and SLM-E batch outputs."""
        loop_results: List[LoopResult] = []
        total = len(results)
        for idx, (res, eo) in enumerate(zip(results, eval_outputs), start=1):
            if idx == 1 or idx % log_every == 0 or idx == total:
                print(f"[{idx:03d}/{total}] LoopController on {res.case.pair_id} (init={eo.verdict})...")
            loop_results.append(
                self.run_from_initial(
                    case=res.case,
                    retrieved_chunks=res.retrieved_chunks,
                    initial_gen_output=res.generator_output,
                    initial_eval_output=eo,
                )
            )
        return loop_results

    @staticmethod
    def _finalize(
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
        final_gen: GeneratorOutput,
        final_eval: EvaluatorOutput,
        status: str,
        needs_human_review: bool,
        history: List[LoopStep],
    ) -> LoopResult:
        is_label_ok, is_disease_ok = _compute_correctness(case, final_gen)
        return LoopResult(
            case=case,
            retrieved_chunks=retrieved_chunks,
            final_generator_output=final_gen,
            final_evaluator_output=final_eval,
            status=status,
            needs_human_review=needs_human_review,
            iterations_used=len(history),
            is_label_correct=is_label_ok,
            is_disease_correct=is_disease_ok,
            history=history,
        )


def save_loop_results_json(loop_results: List[LoopResult], output_path: str) -> None:
    """Persist final LoopResult records and iteration histories to JSON."""
    payload: List[Dict[str, Any]] = []
    for lr in loop_results:
        payload.append(
            {
                "pair_id": lr.case.pair_id,
                "case_id": lr.case.case_id,
                "ground_truth_label": lr.case.ground_truth_label,
                "ground_truth_disease": lr.case.ground_truth_disease,
                "final_label": lr.final_generator_output.clinical_label,
                "final_diagnosis": lr.final_generator_output.candidate,
                "final_differential": lr.final_generator_output.differential,
                "final_verdict": lr.final_evaluator_output.verdict,
                "final_confidence": lr.final_evaluator_output.confidence,
                "safety_flag": lr.final_evaluator_output.safety_flag,
                "status": lr.status,
                "needs_human_review": lr.needs_human_review,
                "iterations_used": lr.iterations_used,
                "is_label_correct": lr.is_label_correct,
                "is_disease_correct": lr.is_disease_correct,
                "history": [asdict(step) for step in lr.history],
            }
        )
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
