"""Lexical & word-overlap evaluation metrics: ROUGE (F1 + Recall), BLEU, Exact Match, Token F1."""

import math
import re
import string
from collections import Counter, defaultdict
from typing import Dict, List, Tuple

# ================= 1. Lexical & Word Overlap: ROUGE (F1 + Recall) & BLEU =================
def _get_ngrams(tokens: List[str], n: int) -> Dict[Tuple[str, ...], int]:
    ngrams: Dict[Tuple[str, ...], int] = defaultdict(int)
    for i in range(len(tokens) - n + 1):
        ngrams[tuple(tokens[i:i + n])] += 1
    return ngrams


def compute_rouge_n_stats(hyp: List[str], ref: List[str], n: int) -> Tuple[float, float, float]:
    hyp_ngrams = _get_ngrams(hyp, n)
    ref_ngrams = _get_ngrams(ref, n)
    if not hyp_ngrams or not ref_ngrams:
        return 0.0, 0.0, 0.0
    overlap = sum(min(count, ref_ngrams[ng]) for ng, count in hyp_ngrams.items() if ng in ref_ngrams)
    prec = overlap / max(1, sum(hyp_ngrams.values()))
    rec = overlap / max(1, sum(ref_ngrams.values()))
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return prec, rec, f1


def compute_lcs(x: List[str], y: List[str]) -> int:
    m, n = len(x), len(y)
    dp = [0] * (n + 1)
    for i in range(1, m + 1):
        prev = 0
        for j in range(1, n + 1):
            temp = dp[j]
            if x[i - 1] == y[j - 1]:
                dp[j] = prev + 1
            else:
                dp[j] = max(dp[j], dp[j - 1])
            prev = temp
    return dp[n]


def compute_rouge_l_stats(hyp: List[str], ref: List[str]) -> Tuple[float, float, float]:
    if not hyp or not ref:
        return 0.0, 0.0, 0.0
    lcs_len = compute_lcs(hyp, ref)
    prec = lcs_len / len(hyp)
    rec = lcs_len / len(ref)
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return prec, rec, f1


def compute_rouge_scores(generated: str, reference: str) -> Dict[str, float]:
    """
    Computes ROUGE-1, ROUGE-2, and ROUGE-L (both F1 and Recall).
    Reporting ROUGE-L Recall alongside ROUGE-L F1 ensures verbose, clinically
    accurate assessments are not unfairly penalized for length.
    """
    hyp_toks = generated.lower().split()
    ref_toks = reference.lower().split()
    _, r1_rec, r1_f1 = compute_rouge_n_stats(hyp_toks, ref_toks, 1)
    _, r2_rec, r2_f1 = compute_rouge_n_stats(hyp_toks, ref_toks, 2)
    _, rL_rec, rL_f1 = compute_rouge_l_stats(hyp_toks, ref_toks)
    return {
        "rouge1": round(r1_f1, 4),
        "rouge1_recall": round(r1_rec, 4),
        "rouge2": round(r2_f1, 4),
        "rouge2_recall": round(r2_rec, 4),
        "rougeL": round(rL_f1, 4),
        "rougeL_recall": round(rL_rec, 4),
    }


def compute_bleu_scores(generated: str, reference: str) -> Dict[str, float]:
    hyp_toks = generated.lower().split()
    ref_toks = reference.lower().split()
    c = len(hyp_toks)
    r = len(ref_toks)
    if c == 0:
        return {"bleu1": 0.0, "bleu2": 0.0, "bleu4": 0.0}

    bp = 1.0 if c > r else math.exp(1.0 - (r / max(1, c)))

    def get_pn(n: int) -> float:
        hyp_ng = _get_ngrams(hyp_toks, n)
        ref_ng = _get_ngrams(ref_toks, n)
        tot = sum(hyp_ng.values())
        if tot == 0:
            return 0.0
        overlap = sum(min(count, ref_ng[ng]) for ng, count in hyp_ng.items() if ng in ref_ng)
        return overlap / tot

    p1, p2, p3, p4 = get_pn(1), get_pn(2), get_pn(3), get_pn(4)

    def safe_log(p: float, tot: int) -> float:
        if p > 0:
            return math.log(p)
        return math.log(1.0 / (tot + 1)) if tot > 0 else 0.0

    b1 = bp * p1
    b2 = bp * math.exp(0.5 * (safe_log(p1, len(hyp_toks)) + safe_log(p2, max(1, len(hyp_toks) - 1)))) if p1 > 0 else 0.0
    b4 = bp * math.exp(0.25 * sum(safe_log(p, max(1, len(hyp_toks) - i)) for i, p in enumerate([p1, p2, p3, p4]))) if p1 > 0 else 0.0

    return {
        "bleu1": round(b1, 4),
        "bleu2": round(b2, 4),
        "bleu4": round(b4, 4),
    }


# ================= 2. Exact Match (EM) & Token-Level F1 Score =================
def normalize_text_for_eval(s: str) -> str:
    """Standard QA normalization: lowercase, remove punctuation and articles."""
    s = s.lower()
    s = re.sub(r"\b(a|an|the)\b", " ", s)
    s = re.sub(r"[{}]".format(re.escape(string.punctuation)), " ", s)
    return " ".join(s.split())


def compute_exact_match(pred: str, ref: str) -> float:
    return 1.0 if normalize_text_for_eval(pred) == normalize_text_for_eval(ref) else 0.0


def compute_token_f1(pred: str, ref: str) -> float:
    pred_toks = normalize_text_for_eval(pred).split()
    ref_toks = normalize_text_for_eval(ref).split()
    if not pred_toks and not ref_toks:
        return 1.0
    if not pred_toks or not ref_toks:
        return 0.0

    pred_counts: Dict[str, int] = defaultdict(int)
    for t in pred_toks:
        pred_counts[t] += 1
    ref_counts: Dict[str, int] = defaultdict(int)
    for t in ref_toks:
        ref_counts[t] += 1

    overlap = sum(min(count, ref_counts[t]) for t, count in pred_counts.items() if t in ref_counts)
    if overlap == 0:
        return 0.0
    prec = overlap / len(pred_toks)
    rec = overlap / len(ref_toks)
    return round((2.0 * prec * rec) / (prec + rec), 4)


