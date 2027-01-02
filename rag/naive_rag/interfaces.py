"""Abstract interfaces (SOLID Dependency Inversion) for NaiveRAG components."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class TestCase:
    """Structured clinical case containing strictly S+O presentation (no leakage)."""

    pair_id: str
    case_id: str
    clinical_presentation: str
    clinical_label: str
    target_disease: str
    assessment_and_confirmation: str = ""
    target_output: str = ""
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


class Preprocessor(ABC):
    """Converts a raw JSONL record into a clean TestCase without answer leakage."""

    @abstractmethod
    def process(self, record: Dict[str, Any]) -> Optional[TestCase]:
        raise NotImplementedError


class Retriever(ABC):
    """Fetches supporting reference chunks for a given clinical presentation."""

    @abstractmethod
    def retrieve(self, query: str, top_k: int = 5) -> List[RetrievedChunk]:
        raise NotImplementedError


class Generator(ABC):
    """Generates a 3-part clinical diagnostic response from a case and retrieved chunks."""

    @abstractmethod
    def generate(
        self,
        case: TestCase,
        retrieved_chunks: List[RetrievedChunk],
    ) -> tuple[str, str]:
        """Return `(user_prompt, generated_text)`."""
        raise NotImplementedError
