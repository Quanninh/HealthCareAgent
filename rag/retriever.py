"""ChromaDB + BAAI/bge-m3 Naive RAG retriever and IR evaluator."""

from typing import Dict, List

import chromadb
import pandas as pd
from langchain_text_splitters import RecursiveCharacterTextSplitter
from sentence_transformers import SentenceTransformer

from rag.data import canonical_disease, norm_disease


class ChromaNaiveRetriever:
    """In-memory ChromaDB dense chunk retriever for Naive RAG baselines."""

    def __init__(
        self,
        df_cases: pd.DataFrame,
        device: str = "cpu",
        embedding_model_name: str = "BAAI/bge-m3",
        chunk_size: int = 1200,
        chunk_overlap: int = 200,
        collection_name: str = "multicare_rag_chunks_v3",
    ):
        self.embed_model = SentenceTransformer(embedding_model_name, device=device)
        self.collection = self._build_collection(
            df_cases=df_cases,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            collection_name=collection_name,
        )

    def _build_collection(
        self,
        df_cases: pd.DataFrame,
        chunk_size: int,
        chunk_overlap: int,
        collection_name: str,
    ):
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", ". ", " "],
        )
        all_chunks: List[str] = []
        all_metadatas: List[dict] = []
        all_ids: List[str] = []

        for row in df_cases.itertuples():
            for idx, chunk_text in enumerate(splitter.split_text(row.text_to_chunk)):
                all_chunks.append(chunk_text)
                all_ids.append(f"{row.pair_id}_chunk_{idx}")
                all_metadatas.append({
                    "disease": row.disease,
                    "clinical_label": row.clinical_label,
                    "case_id": row.case_id,
                    "pair_id": row.pair_id,
                    "gold_diagnosis": row.gold_diagnosis,
                    "chunk_idx": idx,
                })

        print(f"[*] Encoding {len(all_chunks):,} chunks...")
        chunk_embeddings = self.embed_model.encode(
            all_chunks, batch_size=64, show_progress_bar=True, normalize_embeddings=True
        )

        client = chromadb.Client()
        try:
            client.delete_collection(collection_name)
        except Exception:
            pass
        collection = client.create_collection(name=collection_name, metadata={"hnsw:space": "cosine"})

        batch_size = 2000
        for i in range(0, len(all_ids), batch_size):
            end_idx = min(i + batch_size, len(all_ids))
            collection.add(
                ids=all_ids[i:end_idx],
                embeddings=chunk_embeddings[i:end_idx].tolist(),
                documents=all_chunks[i:end_idx],
                metadatas=all_metadatas[i:end_idx],
            )
        print(f"[OK] ChromaDB ready with {collection.count():,} vectors.")
        return collection

    @staticmethod
    def format_contexts(raw_docs: List[str], raw_metas: List[dict]) -> List[str]:
        formatted: List[str] = []
        for idx, (doc, meta) in enumerate(zip(raw_docs, raw_metas), start=1):
            d_name = canonical_disease(meta.get("disease", ""))
            if meta.get("clinical_label") == "POSITIVE":
                label_str = f"Confirmed {d_name}"
            else:
                label_str = f"OUT_OF_SCOPE (Ruled out {d_name})"
            gold_dx = (meta.get("gold_diagnosis") or "").strip()
            outcome_line = f"\n[Clinical Outcome]: {gold_dx}" if gold_dx else ""
            formatted.append(f"[Reference Case {idx} | Label: {label_str}]\n{doc}{outcome_line}")
        return formatted

    def retrieve(self, query_text: str, top_k: int = 5) -> List[str]:
        q_vec = self.embed_model.encode(str(query_text).strip(), normalize_embeddings=True).tolist()
        res = self.collection.query(query_embeddings=[q_vec], n_results=top_k)
        return self.format_contexts(res["documents"][0], res["metadatas"][0])

    def evaluate_ir(self, eval_df: pd.DataFrame, k: int = 5) -> Dict[str, float]:
        hits = 0
        top1_hits = 0
        reciprocal_ranks: List[float] = []
        n = len(eval_df)

        for row in eval_df.itertuples():
            q_vec = self.embed_model.encode(str(row.input_text).strip(), normalize_embeddings=True).tolist()
            results = self.collection.query(query_embeddings=[q_vec], n_results=k)
            metas = results["metadatas"][0]
            true_norms = {norm_disease(d) for d in row.diagnoses}

            retrieved_labels = [
                norm_disease(m["disease"]) if m.get("clinical_label") == "POSITIVE" else "out of scope"
                for m in metas
            ]
            first_hit_rank = next(
                (rank_idx for rank_idx, lbl in enumerate(retrieved_labels, start=1) if lbl in true_norms),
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
            "k": k,
            "n": n,
            "recall@k": round(hits / n, 4),
            "top1_accuracy": round(top1_hits / n, 4),
            "mrr@k": round(sum(reciprocal_ranks) / n, 4),
        }
