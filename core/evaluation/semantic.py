"""Semantic similarity metrics: BERTScore (with character n-gram fallback) and presentation grounding."""

import math
import re
from collections import Counter
from typing import Any, Dict, List, Tuple

from core.config import DEFAULT_BERTSCORE_MODEL
from core.evaluation.lexical import normalize_text_for_eval

# ================= 3. Semantic Similarity: BERTScore & Embeddings =================
def _contextual_char_ngram_scores(preds: List[str], refs: List[str]) -> Tuple[List[float], List[float], List[float]]:
    """Deterministic offline fallback when transformer checkpoints cannot be downloaded."""
    p_list, r_list, f1_list = [], [], []

    def char_ngrams(w: str, n: int = 3):
        if len(w) <= n:
            return {w}
        return {w[i:i + n] for i in range(len(w) - n + 1)}

    for p_str, r_str in zip(preds, refs):
        p_toks = normalize_text_for_eval(p_str).split()
        r_toks = normalize_text_for_eval(r_str).split()
        if not p_toks or not r_toks:
            eq = 1.0 if p_toks == r_toks else 0.0
            p_list.append(eq)
            r_list.append(eq)
            f1_list.append(eq)
            continue

        p_ng_cache = [char_ngrams(t) for t in p_toks]
        r_ng_cache = [char_ngrams(t) for t in r_toks]

        rec_matches = []
        for r_idx, r_t in enumerate(r_toks):
            r_ng = r_ng_cache[r_idx]
            best_sim = 0.0
            for p_idx, p_t in enumerate(p_toks):
                if r_t == p_t:
                    best_sim = 1.0
                    break
                p_ng = p_ng_cache[p_idx]
                jacc = len(r_ng & p_ng) / max(1, len(r_ng | p_ng))
                if jacc > best_sim:
                    best_sim = jacc
            rec_matches.append(best_sim)

        prec_matches = []
        for p_idx, p_t in enumerate(p_toks):
            p_ng = p_ng_cache[p_idx]
            best_sim = 0.0
            for r_idx, r_t in enumerate(r_toks):
                if p_t == r_t:
                    best_sim = 1.0
                    break
                r_ng = r_ng_cache[r_idx]
                jacc = len(p_ng & r_ng) / max(1, len(p_ng | r_ng))
                if jacc > best_sim:
                    best_sim = jacc
            prec_matches.append(best_sim)

        p_val = sum(prec_matches) / max(1, len(prec_matches))
        r_val = sum(rec_matches) / max(1, len(rec_matches))
        f_val = (2.0 * p_val * r_val) / (p_val + r_val) if (p_val + r_val) > 0 else 0.0
        p_list.append(p_val)
        r_list.append(r_val)
        f1_list.append(f_val)

    return p_list, r_list, f1_list


def compute_bert_score_detailed(
    preds: List[str],
    refs: List[str],
    model_type: str = DEFAULT_BERTSCORE_MODEL,
    allow_download: bool = True,
) -> Dict[str, Any]:
    """
    Computes corpus-level and per-sample BERTScore (Precision, Recall, F1).
    Attempts `model_type` (default BiomedBERT) via `bert_score`, falling back to
    `roberta-large` and then offline contextual subword similarity when offline.
    """
    if not preds or not refs:
        return {
            "bertscore_precision": 0.0,
            "bertscore_recall": 0.0,
            "bertscore_f1": 0.0,
            "per_sample_precision": [],
            "per_sample_recall": [],
            "per_sample_f1": [],
            "backend": "empty",
        }

    safe_preds = [p if p and p.strip() else "none" for p in preds]
    safe_refs = [r if r and r.strip() else "none" for r in refs]

    if allow_download:
        try:
            from bert_score import score as b_score

            candidates_to_try = []
            if model_type:
                candidates_to_try.append(model_type)
            if "roberta-large" not in candidates_to_try:
                candidates_to_try.append("roberta-large")

            for m_name in candidates_to_try:
                try:
                    kwargs: Dict[str, Any] = {"model_type": m_name, "verbose": False}
                    if "biomedbert" in m_name.lower() or "pubmedbert" in m_name.lower() or "biobert" in m_name.lower():
                        kwargs["num_layers"] = 9
                    P, R, F1 = b_score(safe_preds, safe_refs, **kwargs)
                    p_list = [round(float(x), 4) for x in P.tolist()]
                    r_list = [round(float(x), 4) for x in R.tolist()]
                    f_list = [round(float(x), 4) for x in F1.tolist()]
                    return {
                        "bertscore_precision": round(float(P.mean()), 4),
                        "bertscore_recall": round(float(R.mean()), 4),
                        "bertscore_f1": round(float(F1.mean()), 4),
                        "per_sample_precision": p_list,
                        "per_sample_recall": r_list,
                        "per_sample_f1": f_list,
                        "backend": m_name,
                    }
                except Exception:
                    continue
        except Exception:
            pass

    p_list, r_list, f_list = _contextual_char_ngram_scores(safe_preds, safe_refs)
    return {
        "bertscore_precision": round(sum(p_list) / max(1, len(p_list)), 4),
        "bertscore_recall": round(sum(r_list) / max(1, len(r_list)), 4),
        "bertscore_f1": round(sum(f_list) / max(1, len(f_list)), 4),
        "per_sample_precision": [round(x, 4) for x in p_list],
        "per_sample_recall": [round(x, 4) for x in r_list],
        "per_sample_f1": [round(x, 4) for x in f_list],
        "backend": "contextual_char_ngram_fallback",
    }


def compute_presentation_grounding(
    predicted_assessment: str,
    clinical_presentation: str,
) -> float:
    """
    Semantic presentation grounding score (replaces brittle 4-word substring matching).
    Measures contextual recall of patient presentation findings reflected in the
    predicted clinical assessment or vice-versa without penalizing clinical paraphrasing.
    """
    if not predicted_assessment or not clinical_presentation:
        return 0.0
    p_list, r_list, _ = _contextual_char_ngram_scores([predicted_assessment], [clinical_presentation])
    # Precision wrt presentation measures how grounded the assessment's clinical terms are in the case;
    # Recall wrt presentation measures how much of the presentation is synthesized. Harmonic blend:
    prec = p_list[0]
    rec = r_list[0]
    if (prec + rec) == 0:
        return 0.0
    return round((2.0 * prec * rec) / (prec + rec), 4)


