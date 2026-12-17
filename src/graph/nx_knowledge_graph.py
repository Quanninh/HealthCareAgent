"""Persistent local NetworkX + SentenceTransformer clinical knowledge graph."""

import json
import math
import zlib
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import networkx as nx
import numpy as np
import torch

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    SentenceTransformer = None


ENTITY_TYPE_BUCKETS: List[Tuple[str, str]] = [
    ("symptoms", "symptom"),
    ("lab_findings", "lab_finding"),
    ("risk_factors", "risk_factor"),
    ("differential_mimics", "mimic"),
]


class ClinicalKnowledgeGraph:
    """Heterogeneous NetworkX clinical knowledge graph with dense semantic embeddings."""

    def __init__(
        self,
        embedding_model_name: str = "sentence-transformers/all-MiniLM-L6-v2",
        mock_embeddings: bool = False,
        device: Optional[str] = None,
    ):
        self.embedding_model_name = embedding_model_name
        self.mock_embeddings = mock_embeddings
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self._embed_model = None

        self.graph: nx.DiGraph = nx.DiGraph()
        self.entity_ids: List[str] = []
        self.entity_embeddings: np.ndarray = np.zeros((0, 384), dtype=np.float32)
        self.case_ids: List[str] = []
        self.case_embeddings: np.ndarray = np.zeros((0, 384), dtype=np.float32)

    def _get_embed_model(self):
        if self.mock_embeddings:
            return None
        if self._embed_model is None:
            if SentenceTransformer is None:
                raise ImportError("sentence-transformers is required for ClinicalKnowledgeGraph.")
            print(f"[ClinicalKG] Loading embedding model: {self.embedding_model_name} on {self.device}...", flush=True)
            self._embed_model = SentenceTransformer(self.embedding_model_name, device=self.device)
        return self._embed_model

    @staticmethod
    def _mock_encode(texts: List[str], dim: int = 384) -> np.ndarray:
        """Deterministic hashed char n-gram embeddings for offline tests."""
        if not texts:
            return np.zeros((0, dim), dtype=np.float32)
        mat = np.zeros((len(texts), dim), dtype=np.float32)
        for row_idx, text in enumerate(texts):
            norm_text = f" {(text or '').lower().strip()} "
            if len(norm_text) < 3:
                continue
            for n in (3, 4):
                for i in range(max(0, len(norm_text) - n + 1)):
                    gram = norm_text[i : i + n].encode("utf-8")
                    bucket = zlib.crc32(gram) % dim
                    mat[row_idx, bucket] += 1.0
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return (mat / norms).astype(np.float32)

    def embed_texts(self, texts: List[str], batch_size: int = 64) -> np.ndarray:
        """Computes L2-normalized float32 embeddings for a list of strings."""
        if not texts:
            return np.zeros((0, 384), dtype=np.float32)
        if self.mock_embeddings:
            return self._mock_encode(texts)
        model = self._get_embed_model()
        embs = model.encode(
            texts,
            batch_size=batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        arr = np.asarray(embs, dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return arr / norms

    @staticmethod
    def disease_node_id(canonical_disease: str) -> str:
        return f"disease::{canonical_disease}"

    @staticmethod
    def case_node_id(pair_id: str) -> str:
        return f"case::{pair_id}"

    @staticmethod
    def entity_node_id(entity_type: str, canonical_name: str) -> str:
        return f"entity::{entity_type}::{canonical_name}"

    def _canonicalize_entities(
        self,
        extracted_records: List[Dict[str, Any]],
        merge_threshold: float = 0.86,
    ) -> Dict[str, Dict[str, str]]:
        """Greedily merges near-duplicate phrases per entity_type using embedding cosine similarity."""
        phrase_counts: Dict[str, Counter] = {etype: Counter() for _, etype in ENTITY_TYPE_BUCKETS}
        for rec in extracted_records:
            ents = rec.get("extracted_entities", {})
            for field, etype in ENTITY_TYPE_BUCKETS:
                for p in ents.get(field, []):
                    p_clean = (p or "").strip().lower()
                    if p_clean:
                        phrase_counts[etype][p_clean] += 1

        mapping: Dict[str, Dict[str, str]] = {}
        for _, etype in ENTITY_TYPE_BUCKETS:
            counts = phrase_counts[etype]
            if not counts:
                mapping[etype] = {}
                continue
            ordered = [p for p, _ in counts.most_common()]
            embs = self.embed_texts(ordered)
            rep_indices: List[int] = []
            local_map: Dict[str, str] = {}

            for idx, phrase in enumerate(ordered):
                if not rep_indices:
                    rep_indices.append(idx)
                    local_map[phrase] = phrase
                    continue
                rep_embs = embs[rep_indices]
                sims = rep_embs @ embs[idx]
                best_pos = int(np.argmax(sims))
                if float(sims[best_pos]) >= merge_threshold:
                    local_map[phrase] = ordered[rep_indices[best_pos]]
                else:
                    rep_indices.append(idx)
                    local_map[phrase] = phrase
            mapping[etype] = local_map
        return mapping

    def build_from_extracted_records(
        self,
        extracted_records: List[Dict[str, Any]],
        entity_merge_threshold: float = 0.86,
    ) -> None:
        """Builds the heterogeneous NetworkX graph and computes entity/case embeddings."""
        self.graph = nx.DiGraph()
        phrase_map = self._canonicalize_entities(extracted_records, merge_threshold=entity_merge_threshold)
        aliases_by_entity: Dict[Tuple[str, str], set] = defaultdict(set)

        for etype, pmap in phrase_map.items():
            for raw_p, canon_p in pmap.items():
                aliases_by_entity[(etype, canon_p)].add(raw_p)

        # Track per-disease counts
        disease_pos_counts: Counter = Counter()
        disease_neg_counts: Counter = Counter()

        for rec in extracted_records:
            canon_disease = rec["canonical_disease"]
            label = str(rec.get("clinical_label", "POSITIVE")).upper().strip()
            if label == "POSITIVE":
                disease_pos_counts[canon_disease] += 1
            else:
                disease_neg_counts[canon_disease] += 1

        all_diseases = sorted(set(disease_pos_counts.keys()) | set(disease_neg_counts.keys()))
        for dis in all_diseases:
            d_id = self.disease_node_id(dis)
            self.graph.add_node(
                d_id,
                node_type="Disease",
                name=dis,
                pos_case_count=int(disease_pos_counts[dis]),
                neg_case_count=int(disease_neg_counts[dis]),
            )

        # Add Case nodes, Entity nodes, and Case->Disease / Case->Entity edges
        for rec in extracted_records:
            pair_id = rec["pair_id"]
            c_id = self.case_node_id(pair_id)
            canon_disease = rec["canonical_disease"]
            d_id = self.disease_node_id(canon_disease)
            label = str(rec.get("clinical_label", "POSITIVE")).upper().strip()
            ctx = rec.get("retrieval_context", "")
            gold_dx = rec.get("gold_diagnosis", "")
            embed_text = f"Disease: {canon_disease} ({label})\n{ctx}\n{gold_dx}".strip()

            self.graph.add_node(
                c_id,
                node_type="Case",
                pair_id=pair_id,
                document_id=rec.get("document_id", ""),
                target_disease=canon_disease,
                clinical_label=label,
                quality_ranking_score=rec.get("quality_ranking_score"),
                retrieval_context=ctx,
                gold_diagnosis=gold_dx,
                embed_text=embed_text,
            )

            case_rel = "CONFIRMS" if label == "POSITIVE" else "RULES_OUT"
            self.graph.add_edge(c_id, d_id, relation=case_rel, clinical_label=label)

            ents = rec.get("extracted_entities", {})
            seen_ent_ids = set()
            for field, etype in ENTITY_TYPE_BUCKETS:
                for raw_p in ents.get(field, []):
                    p_clean = (raw_p or "").strip().lower()
                    if not p_clean:
                        continue
                    canon_p = phrase_map.get(etype, {}).get(p_clean, p_clean)
                    e_id = self.entity_node_id(etype, canon_p)
                    if e_id not in self.graph:
                        self.graph.add_node(
                            e_id,
                            node_type="Entity",
                            entity_type=etype,
                            name=canon_p,
                            aliases=sorted(aliases_by_entity.get((etype, canon_p), {canon_p})),
                            doc_freq=0,
                            idf=1.0,
                        )
                    if e_id not in seen_ent_ids:
                        self.graph.add_edge(c_id, e_id, relation="HAS_ENTITY", entity_type=etype, clinical_label=label)
                        seen_ent_ids.add(e_id)

        self.finalize_graph()
        self.rebuild_embeddings()

    def finalize_graph(self) -> None:
        """Computes IDF on Entity nodes and smoothed PMI/specificity weights on Disease->Entity edges."""
        case_nodes = [n for n, d in self.graph.nodes(data=True) if d.get("node_type") == "Case"]
        n_cases = max(1, len(case_nodes))

        # Remove stale aggregated Disease->Entity edges before recomputing
        stale_edges = [
            (u, v) for u, v, ed in self.graph.edges(data=True)
            if ed.get("relation") == "ASSOCIATED_ENTITY"
        ]
        self.graph.remove_edges_from(stale_edges)

        # Compute doc_freq per Entity and per-Disease positive/negative entity frequencies
        entity_cases: Dict[str, set] = defaultdict(set)
        dis_ent_pos: Dict[Tuple[str, str], int] = defaultdict(int)
        dis_ent_neg: Dict[Tuple[str, str], int] = defaultdict(int)

        for c_id in case_nodes:
            c_data = self.graph.nodes[c_id]
            dis_name = c_data["target_disease"]
            d_id = self.disease_node_id(dis_name)
            label = c_data.get("clinical_label", "POSITIVE")
            for _, target, ed in self.graph.out_edges(c_id, data=True):
                if ed.get("relation") == "HAS_ENTITY":
                    entity_cases[target].add(c_id)
                    if label == "POSITIVE":
                        dis_ent_pos[(d_id, target)] += 1
                    else:
                        dis_ent_neg[(d_id, target)] += 1

        for e_id, data in self.graph.nodes(data=True):
            if data.get("node_type") != "Entity":
                continue
            df = len(entity_cases.get(e_id, set()))
            idf = math.log((1.0 + n_cases) / (1.0 + df)) + 1.0
            data["doc_freq"] = df
            data["idf"] = float(idf)

        all_pairs = set(dis_ent_pos.keys()) | set(dis_ent_neg.keys())
        for d_id, e_id in all_pairs:
            d_data = self.graph.nodes[d_id]
            e_data = self.graph.nodes[e_id]
            pos_count = max(1, int(d_data.get("pos_case_count", 0)))
            neg_count = max(1, int(d_data.get("neg_case_count", 0)))
            pos_freq = dis_ent_pos.get((d_id, e_id), 0)
            neg_freq = dis_ent_neg.get((d_id, e_id), 0)
            df = max(1, int(e_data.get("doc_freq", 1)))
            idf = float(e_data.get("idf", 1.0))

            p_e_given_d = pos_freq / pos_count
            p_e = df / n_cases
            pmi_pos = max(0.0, math.log((p_e_given_d + 1e-4) / (p_e + 1e-4)))
            support_weight = p_e_given_d * idf * (1.0 + pmi_pos)
            exclusion_weight = (neg_freq / neg_count) * idf

            self.graph.add_edge(
                d_id,
                e_id,
                relation="ASSOCIATED_ENTITY",
                entity_type=e_data.get("entity_type", "symptom"),
                pos_freq=int(pos_freq),
                neg_freq=int(neg_freq),
                support_weight=float(support_weight),
                exclusion_weight=float(exclusion_weight),
            )

    def rebuild_embeddings(self) -> None:
        """Computes dense embeddings for all Entity and Case nodes."""
        self.entity_ids = sorted(
            n for n, d in self.graph.nodes(data=True) if d.get("node_type") == "Entity"
        )
        entity_texts = [self.graph.nodes[eid]["name"] for eid in self.entity_ids]
        self.entity_embeddings = self.embed_texts(entity_texts)

        self.case_ids = sorted(
            n for n, d in self.graph.nodes(data=True) if d.get("node_type") == "Case"
        )
        case_texts = [self.graph.nodes[cid].get("embed_text", "") for cid in self.case_ids]
        self.case_embeddings = self.embed_texts(case_texts)

    def save(self, working_dir: str | Path) -> None:
        """Persists graph JSON and NumPy embeddings to working_dir."""
        out_dir = Path(working_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        graph_payload = {
            "embedding_model_name": self.embedding_model_name,
            "stats": self.get_stats(),
            "graph": nx.node_link_data(self.graph, edges="edges"),
        }
        with (out_dir / "knowledge_graph.json").open("w", encoding="utf-8") as f:
            json.dump(graph_payload, f, ensure_ascii=False, indent=2)

        np.savez_compressed(
            out_dir / "embeddings.npz",
            entity_ids=np.array(self.entity_ids, dtype=object),
            entity_embeddings=self.entity_embeddings,
            case_ids=np.array(self.case_ids, dtype=object),
            case_embeddings=self.case_embeddings,
        )
        print(f"[ClinicalKG] Saved Knowledge Graph to {out_dir}: {self.get_stats()}", flush=True)

    @classmethod
    def load(
        cls,
        working_dir: str | Path,
        embedding_model_name: Optional[str] = None,
        mock_embeddings: bool = False,
    ) -> "ClinicalKnowledgeGraph":
        """Loads a persisted Knowledge Graph and embeddings from working_dir."""
        in_dir = Path(working_dir)
        graph_file = in_dir / "knowledge_graph.json"
        emb_file = in_dir / "embeddings.npz"
        if not graph_file.exists() or not emb_file.exists():
            raise FileNotFoundError(
                f"Knowledge Graph index not found in '{in_dir}'. "
                "Run indexing first (--mode index or --mode all)."
            )

        with graph_file.open("r", encoding="utf-8") as f:
            payload = json.load(f)

        model_name = embedding_model_name or payload.get("embedding_model_name", "sentence-transformers/all-MiniLM-L6-v2")
        instance = cls(embedding_model_name=model_name, mock_embeddings=mock_embeddings)
        instance.graph = nx.node_link_graph(payload["graph"], edges="edges")

        npz = np.load(emb_file, allow_pickle=True)
        instance.entity_ids = [str(x) for x in npz["entity_ids"].tolist()]
        instance.entity_embeddings = np.asarray(npz["entity_embeddings"], dtype=np.float32)
        instance.case_ids = [str(x) for x in npz["case_ids"].tolist()]
        instance.case_embeddings = np.asarray(npz["case_embeddings"], dtype=np.float32)
        return instance

    def get_stats(self) -> Dict[str, int]:
        """Returns node and edge counts by type."""
        node_counts = Counter(d.get("node_type", "Unknown") for _, d in self.graph.nodes(data=True))
        edge_counts = Counter(ed.get("relation", "Unknown") for _, _, ed in self.graph.edges(data=True))
        return {
            "diseases": int(node_counts.get("Disease", 0)),
            "cases": int(node_counts.get("Case", 0)),
            "entities": int(node_counts.get("Entity", 0)),
            "confirms_edges": int(edge_counts.get("CONFIRMS", 0)),
            "rules_out_edges": int(edge_counts.get("RULES_OUT", 0)),
            "has_entity_edges": int(edge_counts.get("HAS_ENTITY", 0)),
            "associated_entity_edges": int(edge_counts.get("ASSOCIATED_ENTITY", 0)),
        }
