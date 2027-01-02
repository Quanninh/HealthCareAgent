"""Persistent ChromaDB + BAAI/bge-m3 retriever and IR evaluator for NaiveRAG."""

import json
import os
from typing import Dict, List, Optional, Set

from config import canonical_disease, norm_disease
from interfaces import RetrievedChunk, Retriever, TestCase


class ChromaNaiveRetriever(Retriever):
    """Dense chunk retriever backed by persistent ChromaDB (reuses pre-built index)."""

    def __init__(
        self,
        embed_model_name: str = "BAAI/bge-m3",
        chunk_size: int = 1200,
        chunk_overlap: int = 200,
        collection_name: str = "multicare_multiagent_v1_kb",
        device: str = "cpu",
        persist_dir: Optional[str] = "chroma_db",
    ):
        import chromadb
        from langchain_text_splitters import RecursiveCharacterTextSplitter
        from sentence_transformers import SentenceTransformer

        self.embed_model = SentenceTransformer(embed_model_name, device=device)
        self.splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", ". ", " "],
        )
        self.persist_dir = persist_dir
        self.collection_name = collection_name

        if persist_dir:
            os.makedirs(persist_dir, exist_ok=True)
            self.client = chromadb.PersistentClient(path=persist_dir)
            self.collection = self.client.get_or_create_collection(
                name=collection_name,
                metadata={"hnsw:space": "cosine"},
            )
        else:
            self.client = chromadb.Client()
            try:
                self.client.delete_collection(collection_name)
            except Exception:
                pass
            self.collection = self.client.create_collection(
                name=collection_name,
                metadata={"hnsw:space": "cosine"},
            )

        self.kb_case_ids: Set[str] = set()
        if self.collection.count() > 0:
            self._load_case_ids()

    def _load_case_ids(self) -> None:
        stored = self.collection.get(include=["metadatas"])
        self.kb_case_ids = {
            str(meta.get("case_id", "")).strip()
            for meta in (stored.get("metadatas") or [])
            if isinstance(meta, dict) and meta.get("case_id")
        }

    def ensure_indexed(
        self,
        kb_path: str,
        batch_size: int = 2000,
        force_rebuild: bool = False,
    ) -> int:
        """Reuse persisted embeddings when available; otherwise build and persist once."""
        existing = self.collection.count()
        if existing > 0 and not force_rebuild:
            if not self.kb_case_ids:
                self._load_case_ids()
            return existing

        if existing > 0 and force_rebuild:
            self.client.delete_collection(self.collection_name)
            self.collection = self.client.create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"},
            )
            self.kb_case_ids.clear()

        return self.index_jsonl(kb_path=kb_path, batch_size=batch_size)

    def index_jsonl(self, kb_path: str, batch_size: int = 2000) -> int:
        """Chunk and index all records from rag_knowledge_base.jsonl into ChromaDB."""
        all_chunks: List[str] = []
        all_metadatas: List[dict] = []
        all_ids: List[str] = []
        self.kb_case_ids.clear()

        with open(kb_path, "r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if not line_str:
                    continue
                data = json.loads(line_str)
                text_to_chunk = (data.get("retrieval_context") or "").strip()
                if not text_to_chunk:
                    continue

                doc_id = (data.get("document_id") or data.get("case_id") or "").strip()
                disease = canonical_disease(data.get("target_disease", ""))
                pair_id = data.get("pair_id") or f"{doc_id}::{disease}"
                clinical_label = (data.get("clinical_label") or "").strip().upper()
                gold_diagnosis = (data.get("gold_diagnosis") or "").strip()
                self.kb_case_ids.add(doc_id)

                for idx, chunk_text in enumerate(self.splitter.split_text(text_to_chunk)):
                    all_chunks.append(chunk_text)
                    all_ids.append(f"{pair_id}_chunk_{idx}")
                    all_metadatas.append({
                        "disease": disease,
                        "clinical_label": clinical_label,
                        "case_id": doc_id,
                        "pair_id": pair_id,
                        "gold_diagnosis": gold_diagnosis,
                    })

        embeddings = self.embed_model.encode(
            all_chunks,
            batch_size=64,
            show_progress_bar=True,
            normalize_embeddings=True,
        )

        total = len(all_ids)
        for start in range(0, total, batch_size):
            end = min(start + batch_size, total)
            self.collection.add(
                ids=all_ids[start:end],
                embeddings=embeddings[start:end].tolist(),
                documents=all_chunks[start:end],
                metadatas=all_metadatas[start:end],
            )
        return self.collection.count()

    def retrieve(self, query: str, top_k: int = 5) -> List[RetrievedChunk]:
        q_vec = self.embed_model.encode(str(query).strip(), normalize_embeddings=True).tolist()
        results = self.collection.query(query_embeddings=[q_vec], n_results=top_k)

        ids = results.get("ids", [[]])[0]
        docs = results.get("documents", [[]])[0]
        metas = results.get("metadatas", [[]])[0]
        distances = results.get("distances", [[]])[0]

        chunks: List[RetrievedChunk] = []
        for idx, (cid, doc, meta) in enumerate(zip(ids, docs, metas)):
            dist = float(distances[idx]) if idx < len(distances) else None
            chunks.append(
                RetrievedChunk(
                    chunk_id=cid,
                    text=doc,
                    disease=meta.get("disease", ""),
                    clinical_label=meta.get("clinical_label", ""),
                    case_id=meta.get("case_id", ""),
                    gold_diagnosis=meta.get("gold_diagnosis", ""),
                    distance=dist,
                )
            )
        return chunks

    def evaluate_ir(self, cases: List[TestCase], top_k: int = 5) -> Dict[str, float]:
        """Compute Recall@k, Top-1 Accuracy, and MRR@k over a list of TestCases."""
        hits = 0
        top1_hits = 0
        reciprocal_ranks: List[float] = []
        n = len(cases)
        if n == 0:
            return {"k": top_k, "n": 0, "recall@k": 0.0, "top1_accuracy": 0.0, "mrr@k": 0.0}

        for case in cases:
            chunks = self.retrieve(case.clinical_presentation, top_k=top_k)
            target_norm = norm_disease(case.target_disease) if case.clinical_label == "POSITIVE" else "out of scope"
            retrieved_labels = [
                norm_disease(c.disease) if c.clinical_label == "POSITIVE" else "out of scope"
                for c in chunks
            ]
            first_hit_rank = next(
                (rank for rank, lbl in enumerate(retrieved_labels, start=1) if lbl == target_norm),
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
            "k": top_k,
            "n": n,
            "recall@k": round(hits / n, 4),
            "top1_accuracy": round(top1_hits / n, 4),
            "mrr@k": round(sum(reciprocal_ranks) / n, 4),
        }
