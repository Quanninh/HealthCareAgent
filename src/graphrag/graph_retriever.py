"""Hybrid NetworkX + semantic embedding retriever for Clinical GraphRAG."""

import math
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from src.graph.nx_knowledge_graph import ClinicalKnowledgeGraph
from src.models.llama_loader import LlamaEngine


def _minmax_normalize(scores: np.ndarray) -> np.ndarray:
    """Safely min-max normalizes a 1D score array into [0, 1]."""
    if scores.size == 0:
        return scores
    max_v = float(np.max(scores))
    min_v = float(np.min(scores))
    if max_v <= 0.0:
        return np.zeros_like(scores, dtype=np.float32)
    if math.isclose(max_v, min_v):
        return np.ones_like(scores, dtype=np.float32)
    return ((scores - min_v) / (max_v - min_v)).astype(np.float32)


def _fallback_extract_query_entities(case_text: str) -> Dict[str, List[str]]:
    """Lightweight keyword extractor used when LLM query extraction is disabled."""
    low = (case_text or "").lower()
    candidates = [
        "fever", "cough", "dyspnea", "shortness of breath", "headache", "rash",
        "pruritus", "nausea", "vomiting", "diarrhea", "abdominal pain", "weight loss",
        "night sweats", "hemoptysis", "lymphadenopathy", "hepatosplenomegaly",
        "jaundice", "seizure", "neck stiffness", "chest x-ray", "chest ct", "mri",
        "pcr", "afb smear", "galactomannan", "beta-d-glucan", "blood culture",
        "biopsy", "thrombocytopenia", "leukocytosis", "hypereosinophilia", "anemia",
        "cavitation", "ground-glass", "immunocompromised", "transplant", "hiv",
    ]
    syms, labs, risks = [], [], []
    for kw in candidates:
        if re.search(r"\b" + re.escape(kw) + r"\b", low):
            if kw in {"chest x-ray", "chest ct", "mri", "pcr", "afb smear", "galactomannan", "beta-d-glucan", "blood culture", "biopsy", "thrombocytopenia", "leukocytosis", "hypereosinophilia", "anemia", "cavitation", "ground-glass"}:
                labs.append(kw)
            elif kw in {"immunocompromised", "transplant", "hiv"}:
                risks.append(kw)
            else:
                syms.append(kw)
    return {"symptoms": syms, "lab_findings": labs, "risk_factors": risks}


class GraphRetriever:
    """Retrieves ranked KB reference cases and disease subgraphs from ClinicalKnowledgeGraph."""

    def __init__(
        self,
        kg: ClinicalKnowledgeGraph,
        entity_extractor: Optional[LlamaEngine] = None,
        query_entity_threshold: float = 0.55,
        query_entity_top_m: int = 5,
        graph_propagation_weight: float = 0.55,
        case_semantic_weight: float = 0.45,
    ):
        self.kg = kg
        self.entity_extractor = entity_extractor
        self.query_entity_threshold = query_entity_threshold
        self.query_entity_top_m = query_entity_top_m
        self.graph_propagation_weight = graph_propagation_weight
        self.case_semantic_weight = case_semantic_weight

    def _match_query_entities(
        self,
        query_entities: Dict[str, List[str]],
    ) -> Dict[str, float]:
        """Maps extracted query phrases onto KG Entity nodes using dense cosine similarity."""
        phrases: List[str] = []
        for field in ("symptoms", "lab_findings", "risk_factors"):
            for p in query_entities.get(field, []):
                p_clean = (p or "").strip().lower()
                if p_clean and p_clean not in phrases:
                    phrases.append(p_clean)

        if not phrases or len(self.kg.entity_ids) == 0 or self.kg.entity_embeddings.size == 0:
            return {}

        q_embs = self.kg.embed_texts(phrases)
        sim_mat = q_embs @ self.kg.entity_embeddings.T  # (Q, N_ent)
        matched_scores: Dict[str, float] = {}

        for row in range(sim_mat.shape[0]):
            sims = sim_mat[row]
            top_indices = np.argsort(-sims)[: self.query_entity_top_m]
            for idx in top_indices:
                score = float(sims[idx])
                if score >= self.query_entity_threshold:
                    eid = self.kg.entity_ids[int(idx)]
                    if score > matched_scores.get(eid, 0.0):
                        matched_scores[eid] = score
        return matched_scores

    def retrieve(
        self,
        case_text: str,
        top_k_cases: int = 5,
        top_k_diseases: int = 5,
        query_entities: Optional[Dict[str, List[str]]] = None,
    ) -> Dict[str, Any]:
        """Runs hybrid graph-propagation + case-semantic retrieval."""
        if query_entities is None:
            if self.entity_extractor is not None:
                query_entities = self.entity_extractor.extract_entities(case_text, include_mimics=False)
            else:
                query_entities = _fallback_extract_query_entities(case_text)

        matched_entity_sims = self._match_query_entities(query_entities)
        graph = self.kg.graph

        # 1. Propagate Query -> Entity -> Case and Query -> Entity -> Disease
        case_idx_map = {cid: i for i, cid in enumerate(self.kg.case_ids)}
        graph_case_scores = np.zeros(len(self.kg.case_ids), dtype=np.float32)
        case_matched_entities: Dict[str, List[str]] = defaultdict(list)

        disease_pos_scores: Dict[str, float] = defaultdict(float)
        disease_neg_scores: Dict[str, float] = defaultdict(float)
        disease_matched_syms: Dict[str, List[str]] = defaultdict(list)
        disease_matched_labs: Dict[str, List[str]] = defaultdict(list)
        disease_matched_mimics: Dict[str, List[str]] = defaultdict(list)

        for eid, sim in matched_entity_sims.items():
            e_data = graph.nodes[eid]
            idf = float(e_data.get("idf", 1.0))
            etype = e_data.get("entity_type", "symptom")
            ename = e_data.get("name", eid)

            # In-edges from Case and Disease
            for src, _, ed in graph.in_edges(eid, data=True):
                rel = ed.get("relation")
                if rel == "HAS_ENTITY" and src in case_idx_map:
                    graph_case_scores[case_idx_map[src]] += sim * idf
                    if ename not in case_matched_entities[src]:
                        case_matched_entities[src].append(ename)
                elif rel == "ASSOCIATED_ENTITY":
                    d_name = graph.nodes[src].get("name", src)
                    sup_w = float(ed.get("support_weight", 0.0))
                    exc_w = float(ed.get("exclusion_weight", 0.0))
                    if sup_w > 0.0:
                        disease_pos_scores[d_name] += sim * sup_w
                        if etype in {"symptom", "risk_factor"} and ename not in disease_matched_syms[d_name]:
                            disease_matched_syms[d_name].append(ename)
                        elif etype == "lab_finding" and ename not in disease_matched_labs[d_name]:
                            disease_matched_labs[d_name].append(ename)
                    if exc_w > 0.0:
                        disease_neg_scores[d_name] += sim * exc_w
                        if (etype == "mimic" or int(ed.get("neg_freq", 0)) > int(ed.get("pos_freq", 0))) and ename not in disease_matched_mimics[d_name]:
                            disease_matched_mimics[d_name].append(ename)

        # Normalize graph case scores by sqrt(case entity count) to avoid long-case bias
        for cid, i in case_idx_map.items():
            if graph_case_scores[i] > 0.0:
                deg = sum(1 for _, _, ed in graph.out_edges(cid, data=True) if ed.get("relation") == "HAS_ENTITY")
                graph_case_scores[i] /= math.sqrt(max(1, deg))

        # 2. Case-level semantic similarity
        if len(self.kg.case_ids) > 0 and self.kg.case_embeddings.size > 0:
            q_case_emb = self.kg.embed_texts([case_text[:3000]])[0]
            sem_case_scores = np.clip(self.kg.case_embeddings @ q_case_emb, 0.0, 1.0).astype(np.float32)
        else:
            sem_case_scores = np.zeros(len(self.kg.case_ids), dtype=np.float32)

        graph_norm = _minmax_normalize(graph_case_scores)
        sem_norm = _minmax_normalize(sem_case_scores)
        hybrid_case_scores = (
            self.graph_propagation_weight * graph_norm + self.case_semantic_weight * sem_norm
        )

        # Rank top-k cases
        ranked_case_indices = np.argsort(-hybrid_case_scores)[:top_k_cases]
        retrieved_cases: List[Dict[str, Any]] = []
        case_pos_disease_boost: Dict[str, float] = defaultdict(float)

        for idx in ranked_case_indices:
            cid = self.kg.case_ids[int(idx)]
            cdata = graph.nodes[cid]
            score = float(hybrid_case_scores[int(idx)])
            target_dis = cdata.get("target_disease", "Unknown")
            label = cdata.get("clinical_label", "POSITIVE")
            label_desc = (
                "POSITIVE (Confirmed)"
                if label == "POSITIVE"
                else "NEGATIVE (Ruled Out)"
            )
            ctx_excerpt = cdata.get("retrieval_context", "")[:600].strip()
            gold_dx = cdata.get("gold_diagnosis", "")[:400].strip()
            matched_ents = case_matched_entities.get(cid, [])[:8]

            if label == "POSITIVE":
                case_pos_disease_boost[target_dis] += max(0.05, score)
            else:
                disease_neg_scores[target_dis] += max(0.05, score) * 0.5

            formatted_content = (
                f"Pair ID: {cdata.get('pair_id', '')} | Document ID: {cdata.get('document_id', '')} | "
                f"Target Disease: {target_dis} | Clinical Label: {label_desc}\n"
                f"Matched Entities: {', '.join(matched_ents) if matched_ents else 'Semantic match'}\n"
                f"Presentation: {ctx_excerpt}\n"
                f"Definitive Outcome: {gold_dx}"
            )
            retrieved_cases.append({
                "case_node_id": cid,
                "pair_id": cdata.get("pair_id", ""),
                "document_id": cdata.get("document_id", ""),
                "target_disease": target_dis,
                "clinical_label": label,
                "score": round(score, 4),
                "matched_entities": matched_ents,
                "retrieval_context": ctx_excerpt,
                "gold_diagnosis": gold_dx,
                "content": formatted_content,
            })

        # 3. Rank top-k candidate diseases combining entity-to-disease support & top positive case votes
        all_cand_diseases = sorted(
            set(disease_pos_scores.keys()) | set(case_pos_disease_boost.keys())
        )
        if all_cand_diseases:
            ent_arr = np.array([disease_pos_scores.get(d, 0.0) for d in all_cand_diseases], dtype=np.float32)
            case_arr = np.array([case_pos_disease_boost.get(d, 0.0) for d in all_cand_diseases], dtype=np.float32)
            combined_dis = 0.65 * _minmax_normalize(ent_arr) + 0.35 * _minmax_normalize(case_arr)
            dis_order = np.argsort(-combined_dis)[:top_k_diseases]
        else:
            combined_dis = np.zeros(0, dtype=np.float32)
            dis_order = []

        retrieved_diseases: List[Dict[str, Any]] = []
        for idx in dis_order:
            d_name = all_cand_diseases[int(idx)]
            retrieved_diseases.append({
                "disease": d_name,
                "score": round(float(combined_dis[int(idx)]), 4),
                "matched_symptoms_and_risks": disease_matched_syms.get(d_name, [])[:6],
                "matched_labs": disease_matched_labs.get(d_name, [])[:6],
                "exclusion_score": round(float(disease_neg_scores.get(d_name, 0.0)), 4),
                "mimic_signals": disease_matched_mimics.get(d_name, [])[:5],
            })

        linearized = self._format_linearized_context(retrieved_diseases, retrieved_cases)
        matched_query_names = [graph.nodes[eid]["name"] for eid in matched_entity_sims]

        return {
            "query_entities": query_entities,
            "matched_query_entities": matched_query_names,
            "retrieved_cases": retrieved_cases,
            "retrieved_diseases": retrieved_diseases,
            "linearized_context": linearized,
        }

    @staticmethod
    def _format_linearized_context(
        retrieved_diseases: List[Dict[str, Any]],
        retrieved_cases: List[Dict[str, Any]],
    ) -> str:
        """Formats candidate disease subgraph and reference cases into compact structured prompt context."""
        lines: List[str] = ["### Knowledge Graph Candidate Disease Subgraph"]
        if retrieved_diseases:
            lines.append("| Candidate Disease | Matched Symptoms & Risks | Matched Labs & Imaging | Support Score | Ruled-Out / Mimic Signals |")
            lines.append("|---|---|---|---|---|")
            for rec in retrieved_diseases:
                syms = ", ".join(rec["matched_symptoms_and_risks"]) or "None"
                labs = ", ".join(rec["matched_labs"]) or "None"
                mimics = ", ".join(rec["mimic_signals"]) or "None"
                lines.append(
                    f"| **{rec['disease']}** | {syms} | {labs} | {rec['score']:.3f} | "
                    f"excl={rec['exclusion_score']:.2f}; {mimics} |"
                )
        else:
            lines.append("No matching candidate diseases found in knowledge graph.")

        lines.append("\n### Top Retrieved Reference Cases")
        if retrieved_cases:
            for i, c in enumerate(retrieved_cases, start=1):
                lines.append(f"[Case {i} | score={c['score']:.3f}]\n{c['content']}\n")
        else:
            lines.append("No reference cases retrieved.")
        return "\n".join(lines).strip()
