"""Builds and persists the Clinical Knowledge Graph from dataset/rag_knowledge_base.jsonl."""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from src.data_pipeline.dataset_loader import load_rag_knowledge_base
from src.graph.nx_knowledge_graph import ClinicalKnowledgeGraph
from src.models.llama_loader import LlamaEngine


def _load_extraction_cache(cache_file: Path) -> Dict[str, Dict[str, List[str]]]:
    """Loads previously extracted KB entity records keyed by pair_id."""
    cache: Dict[str, Dict[str, List[str]]] = {}
    if not cache_file.exists():
        return cache
    with cache_file.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            pid = rec.get("pair_id")
            if pid and "extracted_entities" in rec:
                cache[pid] = rec["extracted_entities"]
    return cache


def build_knowledge_graph(
    kb_path: str | Path = "dataset/rag_knowledge_base.jsonl",
    working_dir: str | Path = "graphrag_kb_wd",
    llama_engine: Optional[LlamaEngine] = None,
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2",
    entity_merge_threshold: float = 0.86,
    limit: Optional[int] = None,
    mock_mode: bool = False,
) -> ClinicalKnowledgeGraph:
    """Extracts clinical entities from KB cases, constructs NetworkX+embedding KG, and saves to disk."""
    kb_records = load_rag_knowledge_base(kb_path)
    if limit is not None and limit > 0:
        kb_records = kb_records[:limit]

    work_path = Path(working_dir)
    work_path.mkdir(parents=True, exist_ok=True)
    cache_file = work_path / "extracted_kb_entities.jsonl"
    cached_entities = _load_extraction_cache(cache_file)

    owns_engine = llama_engine is None
    if llama_engine is None:
        llama_engine = LlamaEngine(mock_mode=mock_mode)
        llama_engine.load_model()
    elif not llama_engine.mock_mode and llama_engine.model is None:
        llama_engine.load_model()

    print(
        f"[KGBuilder] Indexing {len(kb_records)} KB records from {kb_path} "
        f"(cached: {sum(1 for r in kb_records if r['pair_id'] in cached_entities)})...",
        flush=True,
    )

    extracted_records: List[Dict[str, Any]] = []
    new_cache_entries: List[Dict[str, Any]] = []

    def _flush_cache() -> None:
        if not new_cache_entries:
            return
        with cache_file.open("a", encoding="utf-8") as cf:
            for item in new_cache_entries:
                cf.write(json.dumps(item, ensure_ascii=False) + "\n")
        new_cache_entries.clear()

    for idx, rec in enumerate(kb_records, start=1):
        pair_id = rec["pair_id"]
        if pair_id in cached_entities:
            entities = cached_entities[pair_id]
        else:
            full_text = (
                f"Target Disease ({rec['clinical_label']}): {rec['canonical_disease']}\n"
                f"{rec['retrieval_context']}\n\n"
                f"Definitive Diagnosis & Plan:\n{rec['gold_diagnosis']}"
            )
            entities = llama_engine.extract_entities(full_text, include_mimics=True)
            cached_entities[pair_id] = entities
            new_cache_entries.append({"pair_id": pair_id, "extracted_entities": entities})
            if len(new_cache_entries) >= 10:
                _flush_cache()

        extracted_records.append({**rec, "extracted_entities": entities})
        if idx % 25 == 0 or idx == len(kb_records):
            print(f"  [KGBuilder] Processed entities for {idx}/{len(kb_records)} KB cases", flush=True)

    _flush_cache()

    kg = ClinicalKnowledgeGraph(
        embedding_model_name=embedding_model,
        mock_embeddings=mock_mode,
    )
    kg.build_from_extracted_records(
        extracted_records,
        entity_merge_threshold=entity_merge_threshold,
    )
    kg.save(work_path)

    if owns_engine and not mock_mode:
        llama_engine.unload_model()

    return kg


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build persistent Clinical Knowledge Graph from rag_knowledge_base.jsonl.")
    parser.add_argument("--kb_path", type=str, default="dataset/rag_knowledge_base.jsonl")
    parser.add_argument("--working_dir", type=str, default="graphrag_kb_wd")
    parser.add_argument("--llm_model", type=str, default="meta-llama/Llama-3.1-8B-Instruct")
    parser.add_argument("--embedding_model", type=str, default="sentence-transformers/all-MiniLM-L6-v2")
    parser.add_argument("--merge_threshold", type=float, default=0.86)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--use_4bit", action="store_true")
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()

    engine = LlamaEngine(model_id=args.llm_model, use_4bit=args.use_4bit, mock_mode=args.mock)
    engine.load_model()
    build_knowledge_graph(
        kb_path=args.kb_path,
        working_dir=args.working_dir,
        llama_engine=engine,
        embedding_model=args.embedding_model,
        entity_merge_threshold=args.merge_threshold,
        limit=args.limit,
        mock_mode=args.mock,
    )
    engine.unload_model()
