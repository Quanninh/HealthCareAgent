"""Abstract interfaces enforcing SOLID Dependency Inversion across blocks."""

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

from schemas import CaseInput, EvaluatorOutput, GeneratorOutput, RetrievedChunk


class Preprocessor(ABC):
    """Converts a raw JSONL record into a clean CaseInput without answer leakage."""

    @abstractmethod
    def process(self, record: Dict[str, Any]) -> Optional[CaseInput]:
        raise NotImplementedError


class Retriever(ABC):
    """Fetches supporting reference chunks for a given clinical query."""

    @abstractmethod
    def retrieve(self, query: str, top_k: int = 5) -> List[RetrievedChunk]:
        raise NotImplementedError


class Generator(ABC):
    """Produces a structured GeneratorOutput from a CaseInput and optional chunks."""

    @abstractmethod
    def generate(
        self,
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
        feedback: Optional[str] = None,
    ) -> GeneratorOutput:
        raise NotImplementedError


class Evaluator(ABC):
    """Interface reserved for the independent SLM-E dual-stream evaluator."""

    @abstractmethod
    def evaluate(
        self,
        case: CaseInput,
        retrieved_chunks: List[RetrievedChunk],
        generator_output: GeneratorOutput,
    ) -> EvaluatorOutput:
        raise NotImplementedError
