"""Dependency-Inversion retrieval interface (ContextRetriever) with Null and LightRAG adapters."""

from typing import Any, Dict, List, Optional, Protocol, Tuple


class ContextRetriever(Protocol):
    """Abstract retriever interface injected into evaluators and RAFT dataset builders."""

    def retrieve(
        self,
        cases: List[Dict[str, Any]],
        model: Any = None,
        tokenizer: Any = None,
        dry_run: bool = False,
    ) -> Tuple[Optional[Dict[str, str]], Optional[Dict[str, Any]]]:
        """Returns `(pair_id -> retrieved_context, retrieval_summary_metrics)`."""
        ...


class NullRetriever:
    """No-op retriever for No-RAG runs."""

    def retrieve(
        self,
        cases: List[Dict[str, Any]],
        model: Any = None,
        tokenizer: Any = None,
        dry_run: bool = False,
    ) -> Tuple[Optional[Dict[str, str]], Optional[Dict[str, Any]]]:
        return None, None


class LightRAGRetrieverAdapter:
    """
    Thin adapter around `hybrid_eval.lightrag_retriever` so `core.evaluation`
    depends only on `ContextRetriever` without coupling to LightRAG internals.
    """

    def __init__(
        self,
        working_dir: str,
        mode: str = "mix",
        top_k: int = 10,
        chunk_top_k: int = 5,
        max_entity_tokens: int = 600,
        max_relation_tokens: int = 600,
        max_total_tokens: int = 1500,
        embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2",
        cache_path: Optional[str] = None,
    ):
        self.working_dir = working_dir
        self.mode = mode
        self.top_k = top_k
        self.chunk_top_k = chunk_top_k
        self.max_entity_tokens = max_entity_tokens
        self.max_relation_tokens = max_relation_tokens
        self.max_total_tokens = max_total_tokens
        self.embedding_model = embedding_model
        self.cache_path = cache_path

    def retrieve(
        self,
        cases: List[Dict[str, Any]],
        model: Any = None,
        tokenizer: Any = None,
        dry_run: bool = False,
    ) -> Tuple[Optional[Dict[str, str]], Optional[Dict[str, Any]]]:
        from hybrid_eval.lightrag_retriever import (
            build_simulated_rag_contexts,
            retrieve_contexts_for_cases,
        )

        common = dict(
            test_cases=cases,
            working_dir=self.working_dir,
            mode=self.mode,
            top_k=self.top_k,
            chunk_top_k=self.chunk_top_k,
            max_entity_tokens=self.max_entity_tokens,
            max_relation_tokens=self.max_relation_tokens,
            max_total_tokens=self.max_total_tokens,
            embedding_model=self.embedding_model,
            cache_path=self.cache_path,
        )
        if dry_run:
            return build_simulated_rag_contexts(**common)
        return retrieve_contexts_for_cases(model=model, tokenizer=tokenizer, **common)
