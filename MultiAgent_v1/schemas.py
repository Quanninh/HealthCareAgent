"""Typed data contracts shared across pipeline components."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class CaseInput:
    """Structured representation of one clinical case after pre-processing."""

    pair_id: str
    case_id: str
    clinical_presentation: str
    ground_truth_label: str
    ground_truth_disease: str
    ground_truth_assessment: str = ""
    quality_ranking_score: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RetrievedChunk:
    """A single knowledge-base chunk returned by a Retriever."""

    chunk_id: str
    text: str
    disease: str
    clinical_label: str
    case_id: str
    gold_diagnosis: str = ""
    distance: Optional[float] = None

    def format_for_prompt(self, rank: int) -> str:
        if self.clinical_label == "POSITIVE":
            label_str = f"Confirmed {self.disease}"
        else:
            label_str = f"OUT_OF_SCOPE (Ruled out {self.disease})"
        outcome_line = f"\n[Clinical Outcome]: {self.gold_diagnosis}" if self.gold_diagnosis else ""
        return f"[Reference Case {rank} | Label: {label_str}]\n{self.text}{outcome_line}"


@dataclass
class Claim:
    """An atomic reasoning statement extracted from SLM-G's assessment trace."""

    claim_id: str
    text: str
    evidence_refs: List[str] = field(default_factory=list)
    confidence: Optional[float] = None


@dataclass
class GeneratorOutput:
    """Normalized output of SLM-G parsed from Khoi's 3-part format."""

    clinical_label: str
    candidate: str
    raw_assessment: str
    raw_output: str
    trace: List[Claim] = field(default_factory=list)
    differential: List[str] = field(default_factory=list)
    parse_warnings: List[str] = field(default_factory=list)


@dataclass
class EvaluatorOutput:
    """Structured contract for the Dual-Stream SLM-E evaluator output."""

    verdict: str  # "PASS", "FAIL", or "LOW_CONFIDENCE"
    localized_errors: List[Dict[str, Any]] = field(default_factory=list)
    confidence: float = 0.0
    safety_flag: bool = False
    differential_quality: str = ""  # "COMPLETE", "PARTIAL", or "MISSING"
    required_evidence: List[str] = field(default_factory=list)
    raw_output: str = ""
    stream1_details: Dict[str, Any] = field(default_factory=dict)
    stream2_details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class GenerationResult:
    """Complete output record produced for a single case before evaluation."""

    case: CaseInput
    retrieved_chunks: List[RetrievedChunk]
    generator_output: GeneratorOutput
    is_label_correct: Optional[bool] = None
    is_disease_correct: Optional[bool] = None
