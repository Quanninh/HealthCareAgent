import os
import sys
import json
import glob
import re
import math
import string
import argparse
import random
import urllib.request
from typing import Dict, List, Any, Tuple, Optional, Union
from collections import defaultdict
from datetime import datetime, timezone

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from hybrid_eval.dataset_loader import (
    DEFAULT_SOAP_DIR,
    DEFAULT_TEST_FILE,
    DEFAULT_SYSTEM_PROMPT,
    load_soap_record,
    format_positive_diseases_prompt,
    extract_claims_from_presentation,
    load_hf_token,
)
from hybrid_eval.generate_eval_report import generate_eval_report
from hybrid_eval.lightrag_retriever import (
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_LIGHTRAG_WORKING_DIR,
    build_simulated_rag_contexts,
    retrieve_contexts_for_cases,
)

DEFAULT_BERTSCORE_MODEL = "microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext"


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


def compute_rouge_n(hyp: List[str], ref: List[str], n: int) -> float:
    return compute_rouge_n_stats(hyp, ref, n)[2]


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


def compute_rouge_l(hyp: List[str], ref: List[str]) -> float:
    return compute_rouge_l_stats(hyp, ref)[2]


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


def compute_bert_score(
    preds: List[str],
    refs: List[str],
    model_type: str = DEFAULT_BERTSCORE_MODEL,
    allow_download: bool = True,
) -> Dict[str, float]:
    """Returns aggregate BERTScore Precision, Recall, and F1."""
    res = compute_bert_score_detailed(preds, refs, model_type=model_type, allow_download=allow_download)
    return {
        "bertscore_precision": res["bertscore_precision"],
        "bertscore_recall": res["bertscore_recall"],
        "bertscore_f1": res["bertscore_f1"],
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


# ================= 4. Disease Catalog: All 17 Train/Test Diseases =================
DISEASE_ALIASES: Dict[str, List[str]] = {
    "aspergillosis": [
        "aspergillosis", "aspergillus", "aspergilloma", "a. fumigatus",
        "aspergillus fumigatus", "invasive aspergillosis", "abpa",
    ],
    "brucellosis": [
        "brucellosis", "brucella", "malta fever", "mediterranean fever",
        "b. melitensis", "b. abortus", "brucellar",
    ],
    "covid-19": [
        "covid-19", "covid 19", "covid_19", "covid", "sars-cov-2", "sars cov 2",
        "coronavirus disease 2019", "coronavirus",
    ],
    "cryptococcosis": [
        "cryptococcosis", "cryptococcus", "cryptococcoma", "c. neoformans",
        "cryptococcus neoformans", "c. gattii", "cryptococcal",
    ],
    "cytomegalovirus": [
        "cytomegalovirus", "cmv",
    ],
    "dengue": [
        "dengue", "dengue fever", "denv", "dengue hemorrhagic",
    ],
    "echinococcosis": [
        "echinococcosis", "echinococcus", "hydatid", "hydatidosis",
        "hydatid disease", "hydatid cyst", "e. granulosus", "e. multilocularis",
    ],
    "histoplasmosis": [
        "histoplasmosis", "histoplasma", "h. capsulatum", "histoplasma capsulatum",
    ],
    "hiv_aids": [
        "hiv_aids", "hiv aids", "hiv-aids", "hiv", "aids",
        "human immunodeficiency virus", "hiv-1", "hiv-2",
    ],
    "leishmaniasis": [
        "leishmaniasis", "leishmania", "kala-azar", "kala azar",
        "l. donovani", "l. infantum",
    ],
    "leprosy": [
        "leprosy", "hansen's disease", "hansens disease",
        "mycobacterium leprae", "m. leprae", "lepromatous", "tuberculoid leprosy",
    ],
    "malaria": [
        "malaria", "plasmodium", "p. falciparum", "p. vivax",
        "p. ovale", "p. malariae", "p. knowlesi",
    ],
    "neurocysticercosis": [
        "neurocysticercosis", "cysticercosis", "taenia solium", "t. solium",
    ],
    "nocardiosis": [
        "nocardiosis", "nocardia", "n. asteroides", "n. brasiliensis",
    ],
    "pneumocystis": [
        "pneumocystis", "pneumocystis jirovecii", "p. jirovecii",
        "pneumocystis carinii", "pcp", "pjp",
    ],
    "syphilis": [
        "syphilis", "syphilitic", "treponema pallidum", "t. pallidum",
        "neurosyphilis", "chancre",
    ],
    "tuberculosis": [
        "tuberculosis", "tb", "mycobacterium tuberculosis", "m. tuberculosis", "mtb",
    ],
}

# Fallback aliases for legacy diseases removed from train/test splits
LEGACY_DISEASE_ALIASES: Dict[str, List[str]] = {
    "chikungunya": ["chikungunya", "chikv"],
    "cholera": ["cholera", "vibrio cholerae", "v. cholerae"],
    "ebola_filovirus": ["ebola", "ebolavirus", "filovirus", "ebov", "marburg"],
    "leptospirosis": ["leptospirosis", "leptospira", "weil's disease", "weils disease"],
    "rabies": ["rabies", "lyssavirus", "hydrophobia"],
    "typhoid_fever": ["typhoid", "typhoid fever", "enteric fever", "salmonella typhi", "s. typhi"],
    "yellow_fever": ["yellow fever", "yfv"],
    "zika": ["zika", "zikv", "zika virus"],
}


def normalize_disease_name(disease: str) -> str:
    """
    Canonical key normalization across all 17 train/test diseases (plus legacy keys),
    handling space/underscore/hyphen variants (`covid 19` <-> `covid-19`, `hiv aids` <-> `hiv_aids`)
    as well as pathogen/synonym aliases.
    """
    if not disease:
        return ""
    raw_low = disease.lower().strip()
    d = re.sub(r"[\s\-]+", "_", raw_low)

    if d in ("covid_19", "covid19", "sars_cov_2") or "covid" in d or "sars" in d:
        return "covid-19"
    if d in ("hiv_aids", "hivaids", "hiv", "aids") or "hiv" in d or "human_immunodeficiency" in d:
        return "hiv_aids"
    if "ebola" in d or "filovirus" in d:
        return "ebola_filovirus"
    if "typhoid" in d:
        return "typhoid_fever"
    if "yellow_fever" in d or raw_low == "yfv":
        return "yellow_fever"

    if d in DISEASE_ALIASES:
        return d

    for canon, aliases in DISEASE_ALIASES.items():
        for alias in aliases:
            if raw_low == alias or d == re.sub(r"[\s\-]+", "_", alias):
                return canon
            pat = r"(?:\b|_)" + re.escape(alias.replace("_", " ")) + r"(?:\b|_)"
            if re.search(pat, raw_low):
                return canon

    for canon, aliases in LEGACY_DISEASE_ALIASES.items():
        if d == canon or raw_low in aliases:
            return canon

    return d


def get_disease_aliases(target_disease: str) -> List[str]:
    norm_key = normalize_disease_name(target_disease)
    if norm_key in DISEASE_ALIASES:
        return DISEASE_ALIASES[norm_key]
    if norm_key in LEGACY_DISEASE_ALIASES:
        return LEGACY_DISEASE_ALIASES[norm_key]
    return [target_disease.lower().strip()]


def check_disease_match(text: str, target_disease: str) -> bool:
    """Checks whether `target_disease` or any medical alias appears in `text`."""
    if not text or not target_disease:
        return False
    aliases = get_disease_aliases(target_disease)
    text_lower = text.lower()
    for alias in aliases:
        clean_a = alias.replace("_", " ")
        pattern = r"(?:\b|_)" + re.escape(clean_a) + r"(?:\b|_)"
        if re.search(pattern, text_lower):
            return True
    return False


# ================= 5. 3-Part Response Parsing & Negation / Label Adjudication =================
def parse_structured_3part_output(response_text: str) -> Dict[str, Any]:
    """
    Extracts the 3-part output fields if present:
        Clinical Label: <POSITIVE or NEGATIVE>
        Target Disease: <disease>
        Assessment & Confirmation: <prose>
    Falls back cleanly when headers are partially or wholly absent.
    """
    text = (response_text or "").strip()

    lbl_match = re.search(
        r"(?:^|\n)\s*\*{0,2}Clinical\s+Label\*{0,2}\s*:\s*\*{0,2}(POSITIVE|NEGATIVE)\b",
        text,
        flags=re.IGNORECASE,
    )
    dis_match = re.search(
        r"(?:^|\n)\s*\*{0,2}Target\s+Disease\*{0,2}\s*:\s*\*{0,2}([^\n*]+)",
        text,
        flags=re.IGNORECASE,
    )
    assess_match = re.search(
        r"(?:^|\n)\s*\*{0,2}Assessment\s*(?:&|and)\s*Confirmation\*{0,2}\s*:\s*(.+)$",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )

    clinical_label = lbl_match.group(1).upper() if lbl_match else None
    target_disease = dis_match.group(1).strip() if dis_match else None
    has_assessment_header = bool(assess_match)

    if assess_match:
        assessment_text = assess_match.group(1).strip()
    else:
        # Strip leading Clinical Label / Target Disease lines if present
        cleaned_lines = []
        for line in text.splitlines():
            if re.match(r"^\s*\*{0,2}(?:Clinical\s+Label|Target\s+Disease)\*{0,2}\s*:", line, flags=re.IGNORECASE):
                continue
            cleaned_lines.append(line)
        assessment_text = "\n".join(cleaned_lines).strip() or text

    return {
        "clinical_label": clinical_label,
        "target_disease": target_disease,
        "assessment_text": assessment_text,
        "has_clinical_label_header": bool(lbl_match),
        "has_target_disease_header": bool(dis_match),
        "has_assessment_header": has_assessment_header,
        "has_3part_format": bool(lbl_match and dis_match and has_assessment_header),
    }


_CLAUSE_NEGATION_RE = re.compile(
    r"\b("
    r"ruled\s+out|rule\s+out|rules\s+out|excluded|excludes|excluding|"
    r"negative|not\s+detected|undetectable|non[\s-]reactive|seronegative|"
    r"unlikely|no\s+evidence\s+of|without\s+evidence\s+of|not\s+have|"
    r"incidental|colonization|colonizer|contaminant|contamination|"
    r"misinterpretation|misreported|false[\s-]positive|"
    r"resolved\s+prior|prior\s+resolved|past\s+exposure|historical\s+sensitization|"
    r"mimicking|vaccine|booster|prophylaxis"
    r")\b",
    flags=re.IGNORECASE,
)

_EXPLICIT_POSITIVE_DIAG_RE_TMPL = (
    r"\b(?:confirmed|proven|probable|definitive\s+diagnosis\s*:?\s*|diagnosed\s+with\s+|"
    r"active\s+|acute\s+|disseminated\s+)(?:[a-z0-9\-_,\s]{{0,35}}?){alias}\b"
)


def is_target_disease_negated(text: str, target_disease: str) -> bool:
    """
    Determines whether `target_disease` is negated/ruled out in `text`.
    Checks structured `Clinical Label: NEGATIVE` first, then clause-level
    clinical exclusion cues while avoiding false negation from ruled-out differentials.
    """
    if not text or not target_disease:
        return False

    structured = parse_structured_3part_output(text)
    if structured["clinical_label"] == "NEGATIVE":
        if not structured["target_disease"] or check_disease_match(structured["target_disease"], target_disease):
            return True
    if structured["clinical_label"] == "POSITIVE" and structured["target_disease"]:
        if check_disease_match(structured["target_disease"], target_disease):
            return False

    aliases = get_disease_aliases(target_disease)
    body = structured["assessment_text"]
    clauses = [c.strip() for c in re.split(r"[;\n]|(?<=[.!?])\s+", body) if c.strip()]

    mentioned_clauses = []
    affirmed_in_any_clause = False
    negated_in_any_clause = False

    for clause in clauses:
        c_low = clause.lower()
        matched_alias = None
        for alias in aliases:
            clean_a = alias.replace("_", " ")
            if re.search(r"(?:\b|_)" + re.escape(clean_a) + r"(?:\b|_)", c_low):
                matched_alias = clean_a
                break
        if matched_alias is None:
            continue

        mentioned_clauses.append(c_low)
        # Check if clause is a "Differentials ruled out:" line
        if re.match(r"^\s*(?:differentials?(?:\s+ruled\s+out)?|ruled\s+out|alternative\s+diagnos)", c_low):
            negated_in_any_clause = True
            continue

        has_neg = bool(_CLAUSE_NEGATION_RE.search(c_low))
        aff_pat = _EXPLICIT_POSITIVE_DIAG_RE_TMPL.format(alias=re.escape(matched_alias))
        has_explicit_aff = bool(re.search(aff_pat, c_low)) and not re.search(
            rf"\b{re.escape(matched_alias)}[^.;]{{0,40}}\b(?:ruled\s+out|excluded|negative|colonization|misinterpretation)\b",
            c_low,
        )

        if has_explicit_aff and not re.search(rf"\b(?:ruled\s+out|excluded|negative\s+for|no\s+evidence\s+of)\s+[^.;]{{0,30}}{re.escape(matched_alias)}\b", c_low):
            affirmed_in_any_clause = True
        elif has_neg:
            negated_in_any_clause = True
        else:
            affirmed_in_any_clause = True

    if negated_in_any_clause and not affirmed_in_any_clause:
        return True

    overall_neg = [
        r"\bpatient\s+is\s+negative\b",
        r"\bdiagnosis\s*:\s*negative\b",
        r"\bclinical\s+label\s*:\s*negative\b",
    ]
    if any(re.search(pat, text.lower()) for pat in overall_neg) and not affirmed_in_any_clause:
        return True

    return False


def extract_predicted_positive_diseases(text: str) -> List[str]:
    """
    Extracts canonical keys from the 17-disease catalog that the response
    positively diagnoses (excluding diseases labeled NEGATIVE or ruled out).
    """
    if not text:
        return []

    structured = parse_structured_3part_output(text)
    body = structured["assessment_text"]

    # Remove explicit "Differentials ruled out: ..." segments before scanning positive diagnoses
    diff_patterns = [
        r"(?:differentials?(?:\s+ruled\s+out)?|differential\s+diagnos(?:is|es)|alternative\s+diagnos(?:is|es))\s*:\s*(.*?)(?=(?:\n|\.|\;)\s*(?:plan|treatment|management|outcome|assessment|definitive)|$)",
        r"\bruled\s+out\s*:\s*(.*?)(?=(?:\n|\.|\;)\s*(?:plan|treatment|management|outcome|assessment|definitive)|$)",
    ]
    main_text = body.lower()
    for pat in diff_patterns:
        main_text = re.sub(pat, " ", main_text, flags=re.IGNORECASE | re.DOTALL)

    predicted = set()

    # If 3-part header explicitly declares POSITIVE for a catalog disease, include it
    if structured["clinical_label"] == "POSITIVE" and structured["target_disease"]:
        norm_hdr_dis = normalize_disease_name(structured["target_disease"])
        if norm_hdr_dis in DISEASE_ALIASES:
            predicted.add(norm_hdr_dis)

    for dis_key, aliases in DISEASE_ALIASES.items():
        # If 3-part header explicitly declares NEGATIVE for this target disease, do not add it
        if structured["clinical_label"] == "NEGATIVE" and structured["target_disease"]:
            if normalize_disease_name(structured["target_disease"]) == dis_key:
                continue

        matched_in_main = False
        for alias in aliases:
            clean_a = alias.replace("_", " ")
            pat = r"(?:\b|_)" + re.escape(clean_a) + r"(?:\b|_)"
            if re.search(pat, main_text):
                matched_in_main = True
                break

        if matched_in_main and not is_target_disease_negated(text, dis_key):
            predicted.add(dis_key)

    return sorted(predicted)


def adjudicate_target_label(
    response_text: str,
    target_disease: str,
    ground_truth_label: str = "POSITIVE",
) -> Dict[str, Any]:
    """
    Determines the model's binary verdict (`POSITIVE` vs `NEGATIVE`) with respect
    to `target_disease`, using the 3-part header first and semantic fallback second.
    """
    gt_label = (ground_truth_label or "POSITIVE").strip().upper()
    structured = parse_structured_3part_output(response_text)
    gt_norm = normalize_disease_name(target_disease)
    predicted_pos_diseases = extract_predicted_positive_diseases(response_text)

    hdr_label = structured["clinical_label"]
    hdr_disease = structured["target_disease"]
    hdr_matches_target = check_disease_match(hdr_disease, target_disease) if hdr_disease else False

    target_negated = is_target_disease_negated(response_text, target_disease)
    target_mentioned = check_disease_match(response_text, target_disease)
    target_in_positive_set = gt_norm in predicted_pos_diseases or (
        target_mentioned and not target_negated and hdr_label != "NEGATIVE"
    )

    # Determine predicted binary label wrt target_disease
    if hdr_label == "POSITIVE":
        if hdr_matches_target or (not hdr_disease and target_in_positive_set):
            predicted_label = "POSITIVE" if not is_target_disease_negated(structured["assessment_text"], target_disease) or hdr_matches_target else "NEGATIVE"
        elif hdr_disease and not hdr_matches_target:
            # Model named a different primary disease as POSITIVE (e.g. open-ended mode on a NEGATIVE case)
            predicted_label = "POSITIVE" if target_in_positive_set else "NEGATIVE"
        else:
            predicted_label = "POSITIVE" if target_in_positive_set else "NEGATIVE"
    elif hdr_label == "NEGATIVE":
        if hdr_matches_target or not hdr_disease or not target_in_positive_set:
            predicted_label = "NEGATIVE"
        else:
            predicted_label = "POSITIVE"
    else:
        # Semantic fallback when Clinical Label header is absent
        if target_in_positive_set and not target_negated:
            predicted_label = "POSITIVE"
        elif len((response_text or "").split()) >= 5:
            predicted_label = "NEGATIVE"
        else:
            predicted_label = "UNCERTAIN"

    label_correct = (predicted_label == gt_label)
    explicit_rule_out = bool(hdr_label == "NEGATIVE" or target_negated)

    return {
        "ground_truth_label": gt_label,
        "predicted_label": predicted_label,
        "label_correct": label_correct,
        "target_affirmed_positive": (predicted_label == "POSITIVE"),
        "target_ruled_out": (predicted_label == "NEGATIVE"),
        "explicit_rule_out": explicit_rule_out,
        "structured": structured,
        "predicted_positive_diseases": predicted_pos_diseases,
    }


def evaluate_open_differential_diagnosis(
    response_text: str,
    target_disease: str,
    clinical_label: str = "POSITIVE",
) -> Dict[str, Any]:
    """
    Label-aware evaluation of disease identification across all 17 catalog diseases:
      - For POSITIVE cases: `target_disease` is the ground-truth positive set `{gt_clean}`.
        Computes TP/FP/FN precision, recall, F1, exact match, and false-positive hallucinations.
      - For NEGATIVE cases: `target_disease` was ruled out (`gt_clean` must NOT be predicted positive).
        Rule-out accuracy is 1.0 when `gt_clean` is excluded from positive predictions, and 0.0
        (with `gt_clean` recorded as a false-positive hallucination) if falsely asserted positive.
    """
    gt_clean = normalize_disease_name(target_disease)
    gt_label = (clinical_label or "POSITIVE").strip().upper()
    adjudication = adjudicate_target_label(response_text, target_disease, gt_label)
    predicted = adjudication["predicted_positive_diseases"]
    pred_set = set(predicted)

    if gt_label == "NEGATIVE":
        falsely_positive = (adjudication["predicted_label"] == "POSITIVE") or (gt_clean in pred_set)
        rule_out_ok = not falsely_positive
        fp_list = [gt_clean] if falsely_positive else []
        score = 1.0 if rule_out_ok else 0.0
        return {
            "clinical_label": gt_label,
            "predicted_label": adjudication["predicted_label"],
            "label_correct": adjudication["label_correct"],
            "predicted_diseases": predicted,
            "ground_truth_disease": gt_clean,
            "target_detected": not rule_out_ok,
            "target_ruled_out": rule_out_ok,
            "disease_precision": score,
            "disease_recall": score,
            "disease_f1": score,
            "exact_match": score,
            "false_positive_hallucinations": fp_list,
            "num_hallucinations": len(fp_list),
        }

    # POSITIVE case
    # Also support non-catalog legacy diseases (e.g., unit tests passing "Cholera")
    if gt_clean not in DISEASE_ALIASES and adjudication["predicted_label"] == "POSITIVE":
        pred_set = set(pred_set) | {gt_clean}
        predicted = sorted(pred_set)

    gt_set = {gt_clean}
    tp = len(pred_set & gt_set)
    fp_set = pred_set - gt_set
    fp = len(fp_set)
    fn = len(gt_set - pred_set)

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    exact_match = 1.0 if (pred_set == gt_set) else 0.0

    return {
        "clinical_label": gt_label,
        "predicted_label": adjudication["predicted_label"],
        "label_correct": adjudication["label_correct"],
        "predicted_diseases": predicted,
        "ground_truth_disease": gt_clean,
        "target_detected": (gt_clean in pred_set),
        "target_ruled_out": (gt_clean not in pred_set),
        "disease_precision": round(precision, 4),
        "disease_recall": round(recall, 4),
        "disease_f1": round(f1, 4),
        "exact_match": exact_match,
        "false_positive_hallucinations": sorted(fp_set),
        "num_hallucinations": fp,
    }


# ================= 6. Optional 4-Criteria Semantic Scorer (Embedding / LLM-Judge) =================
FOUR_CRITERIA_KEYS = (
    "primary_diagnosis_or_ruleout",
    "confirmatory_evidence_alignment",
    "differential_diagnosis_accuracy",
    "management_plan_consistency",
)


def _split_clinical_facets(assessment_text: str) -> Dict[str, str]:
    """Heuristically partitions a clinical assessment into diagnostic, evidence, differential, and plan sentences."""
    sents = [s.strip() for s in re.split(r"(?<=[.!?;])\s+|\n+", assessment_text or "") if s.strip()]
    if not sents:
        return {k: "" for k in FOUR_CRITERIA_KEYS}

    diag_s, evid_s, diff_s, plan_s = [sents[0]], [], [], []
    for s in sents:
        low = s.lower()
        if any(w in low for w in ("culture", "pcr", "biopsy", "ct", "mri", "serolog", "titer", "antigen", "smear", "confirmed", "NGS", "mngs", "assay")):
            evid_s.append(s)
        if any(w in low for w in ("ruled out", "excluded", "negative", "differential", "colonization", "misinterpretation", "unlikely")):
            diff_s.append(s)
        if any(w in low for w in ("treated", "therapy", "mg", "daily", "oral", "intravenous", "iv ", "discharged", "resolved", "taper", "regimen", "recovery", "outcome", "follow-up")):
            plan_s.append(s)

    return {
        "primary_diagnosis_or_ruleout": " ".join(diag_s),
        "confirmatory_evidence_alignment": " ".join(evid_s) if evid_s else assessment_text,
        "differential_diagnosis_accuracy": " ".join(diff_s) if diff_s else assessment_text,
        "management_plan_consistency": " ".join(plan_s) if plan_s else assessment_text,
    }


def score_four_clinical_criteria(
    pred_assessment: str,
    ref_assessment: str,
    target_disease: str,
    clinical_label: str,
    label_correct: bool,
    use_llm_judge: bool = False,
    judge_model: str = "gemini-2.0-flash",
    embedding_model: Optional[str] = None,
) -> Dict[str, float]:
    """
    Scores clinical content across 4 semantic criteria on [0.0, 1.0]:
      (a) Primary diagnosis / rule-out correctness
      (b) Confirmatory evidence alignment
      (c) Differential diagnosis accuracy
      (d) Management plan consistency
    Uses LLM-as-a-Judge API when `use_llm_judge=True` and an API key is configured,
    or `sentence_transformers` embeddings when `embedding_model` is provided,
    with deterministic contextual semantic similarity fallback offline.
    """
    if use_llm_judge:
        api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if api_key:
            try:
                prompt = (
                    "You are an expert infectious disease board examiner. Score the Candidate Assessment "
                    "against the Reference Assessment on 4 criteria from 0.0 to 1.0 (JSON only with keys: "
                    "primary_diagnosis_or_ruleout, confirmatory_evidence_alignment, "
                    "differential_diagnosis_accuracy, management_plan_consistency).\n"
                    f"Target Disease: {target_disease} (Ground Truth Label: {clinical_label})\n"
                    f"Reference Assessment: {ref_assessment}\n"
                    f"Candidate Assessment: {pred_assessment}"
                )
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{judge_model}:generateContent?key={api_key}"
                payload = json.dumps({
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
                }).encode("utf-8")
                req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                txt = body["candidates"][0]["content"]["parts"][0]["text"]
                parsed_json = json.loads(txt)
                scores = {k: round(max(0.0, min(1.0, float(parsed_json.get(k, 0.0)))), 4) for k in FOUR_CRITERIA_KEYS}
                scores["overall_4criteria_score"] = round(sum(scores.values()) / 4.0, 4)
                return scores
            except Exception:
                pass

    pred_facets = _split_clinical_facets(pred_assessment)
    ref_facets = _split_clinical_facets(ref_assessment)

    if embedding_model:
        try:
            from sentence_transformers import SentenceTransformer, util
            if not hasattr(score_four_clinical_criteria, "_st_cache"):
                score_four_clinical_criteria._st_cache = {}
            if embedding_model not in score_four_clinical_criteria._st_cache:
                score_four_clinical_criteria._st_cache[embedding_model] = SentenceTransformer(embedding_model)
            st_model = score_four_clinical_criteria._st_cache[embedding_model]
            p_texts = [pred_facets[k] or pred_assessment or "none" for k in FOUR_CRITERIA_KEYS]
            r_texts = [ref_facets[k] or ref_assessment or "none" for k in FOUR_CRITERIA_KEYS]
            p_emb = st_model.encode(p_texts, convert_to_tensor=True, normalize_embeddings=True)
            r_emb = st_model.encode(r_texts, convert_to_tensor=True, normalize_embeddings=True)
            sims = [max(0.0, float(util.cos_sim(p_emb[i], r_emb[i]).item())) for i in range(4)]
            diag_score = 0.5 * (1.0 if label_correct else 0.0) + 0.5 * sims[0]
            scores = {
                "primary_diagnosis_or_ruleout": round(diag_score, 4),
                "confirmatory_evidence_alignment": round(sims[1], 4),
                "differential_diagnosis_accuracy": round(sims[2], 4),
                "management_plan_consistency": round(sims[3], 4),
            }
            scores["overall_4criteria_score"] = round(sum(scores.values()) / 4.0, 4)
            return scores
        except Exception:
            pass

    # Deterministic facet-level contextual recall (checks how thoroughly pred_assessment covers each reference clinical facet)
    full_preds = [pred_assessment or "" for _ in FOUR_CRITERIA_KEYS]
    r_texts = [ref_facets[k] or ref_assessment or "" for k in FOUR_CRITERIA_KEYS]
    _, r_sims, _ = _contextual_char_ngram_scores(full_preds, r_texts)
    diag_score = 0.6 * (1.0 if label_correct else 0.0) + 0.4 * r_sims[0]
    scores = {
        "primary_diagnosis_or_ruleout": round(diag_score, 4),
        "confirmatory_evidence_alignment": round(r_sims[1], 4),
        "differential_diagnosis_accuracy": round(r_sims[2], 4),
        "management_plan_consistency": round(r_sims[3], 4),
    }
    scores["overall_4criteria_score"] = round(sum(scores.values()) / 4.0, 4)
    return scores


# ================= 7. Clinical Response Parser =================
def parse_clinical_response(
    response_text: str,
    target_disease: str,
    claims: Optional[List[Dict[str, Any]]] = None,
    clinical_label: str = "POSITIVE",
    clinical_presentation: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Label-aware parser for the 3-part clinical adjudication output (`Clinical Label:`,
    `Target Disease:`, `Assessment & Confirmation:`) with semantic fallback for
    unstructured prose. Replaces brittle numbered-step and `-> POSITIVE` regexes.
    """
    text = (response_text or "").strip()
    text_lower = text.lower()
    gt_label = (clinical_label or "POSITIVE").strip().upper()

    structured = parse_structured_3part_output(text)
    assessment_text = structured["assessment_text"]

    open_diag = evaluate_open_differential_diagnosis(
        response_text=text,
        target_disease=target_disease,
        clinical_label=gt_label,
    )
    adjudication = adjudicate_target_label(text, target_disease, gt_label)

    label_correct = adjudication["label_correct"]
    predicted_label = adjudication["predicted_label"]
    disease_name_correct = open_diag["target_detected"] if gt_label == "POSITIVE" else open_diag["target_ruled_out"]

    header_ref = structured["target_disease"] or (text.splitlines()[0] if text else "")
    disease_in_header = check_disease_match(header_ref, target_disease)

    has_subtype = bool(re.search(r"\([^)]+\)", assessment_text)) or bool(
        re.search(
            r"\b(species|fumigatus|melitensis|abortus|falciparum|vivax|neoformans|gattii|"
            r"capsulatum|leprae|solium|asteroides|brasiliensis|jirovecii|pallidum|tuberculosis|"
            r"sars-cov-2|cmv|denv|granulosus|multilocularis|donovani)\b",
            assessment_text,
            re.IGNORECASE,
        )
    )

    word_count = len(assessment_text.split())
    clinical_keywords = (
        "confirmed", "ruled out", "negative", "positive", "culture", "pcr", "serology",
        "antigen", "biopsy", "ct", "mri", "treated", "therapy", "diagnosis", "mg",
        "infection", "titer", "resolved", "discharged", "stain", "histopathology",
    )
    evidence_grounded_reasoning = (word_count >= 10) and any(kw in text_lower for kw in clinical_keywords)

    # Semantic presentation grounding against concatenated presentation (replaces 4-word literal claim match)
    pres_text = clinical_presentation
    if not pres_text and claims:
        pres_text = " ".join(c.get("text", "") for c in claims if isinstance(c, dict))
    presentation_grounding = compute_presentation_grounding(assessment_text, pres_text) if pres_text else 0.0

    has_3part_format = structured["has_3part_format"]
    clinical_success = label_correct and evidence_grounded_reasoning
    format_and_label_success = label_correct and has_3part_format and evidence_grounded_reasoning

    return {
        "ground_truth_label": gt_label,
        "predicted_label": predicted_label,
        "label_correct": label_correct,
        "explicit_rule_out": adjudication["explicit_rule_out"],
        "assessment_text": assessment_text,
        "header_diagnosis": header_ref[:120],
        "has_clinical_label_header": structured["has_clinical_label_header"],
        "has_target_disease_header": structured["has_target_disease_header"],
        "has_assessment_header": structured["has_assessment_header"],
        "has_3part_format": has_3part_format,
        "disease_name_correct": disease_name_correct,
        "disease_in_header": disease_in_header,
        "disease_precision": open_diag["disease_precision"],
        "disease_recall": open_diag["disease_recall"],
        "disease_f1": open_diag["disease_f1"],
        "open_exact_match": open_diag["exact_match"],
        "predicted_diseases": open_diag["predicted_diseases"],
        "num_hallucinations": open_diag["num_hallucinations"],
        "false_positive_hallucinations": open_diag["false_positive_hallucinations"],
        "has_subtype": has_subtype,
        "evidence_grounded_reasoning": evidence_grounded_reasoning,
        "presentation_grounding_score": presentation_grounding,
        "fair_clinical_success": clinical_success,
        # Backward-compatible aliases (brittle numbered steps / `-> POSITIVE` deprecated)
        "claim_coverage_rate": presentation_grounding,
        "has_structured_reasoning": has_3part_format or evidence_grounded_reasoning,
        "num_reasoning_steps": 3 if has_3part_format else (1 if evidence_grounded_reasoning else 0),
        "determination_correct": label_correct,
        "positive_determination_semantic": label_correct,
        "strict_protocol_success": format_and_label_success,
        "joint_success": clinical_success,
        "word_count": word_count,
    }


# ================= 8. Metrics Aggregation =================
def aggregate_clinical_evaluation_metrics(
    records: List[Dict[str, Any]],
    bertscore_model: str = DEFAULT_BERTSCORE_MODEL,
    allow_bertscore_download: bool = True,
    use_llm_judge: bool = False,
    judge_model: str = "gemini-2.0-flash",
    embedding_model: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Aggregates label-aware (`POSITIVE` & `NEGATIVE`), semantic (BERTScore + Presentation Grounding
    + optional 4-Criteria Judge/Embeddings), lexical (ROUGE-L Recall + F1), and 3-part format metrics.
    """
    total = len(records)
    if total == 0:
        return {}

    # 1. Binary Confusion Matrix (POSITIVE vs NEGATIVE)
    pos_records = [r for r in records if r.get("clinical_label", "POSITIVE") == "POSITIVE"]
    neg_records = [r for r in records if r.get("clinical_label", "POSITIVE") == "NEGATIVE"]

    tp = sum(1 for r in pos_records if r["parsed"]["label_correct"])
    fn = len(pos_records) - tp
    tn = sum(1 for r in neg_records if r["parsed"]["label_correct"])
    fp = len(neg_records) - tn

    sensitivity = tp / max(1, len(pos_records)) if pos_records else 0.0
    specificity = tn / max(1, len(neg_records)) if neg_records else 0.0
    balanced_acc = (
        0.5 * (sensitivity + specificity)
        if (pos_records and neg_records)
        else (sensitivity if pos_records else specificity)
    )

    pos_ppv = tp / max(1, tp + fp) if (tp + fp) > 0 else 0.0
    pos_f1 = (2.0 * pos_ppv * sensitivity / (pos_ppv + sensitivity)) if (pos_ppv + sensitivity) > 0 else 0.0

    neg_npv = tn / max(1, tn + fn) if (tn + fn) > 0 else 0.0
    neg_f1 = (2.0 * neg_npv * specificity / (neg_npv + specificity)) if (neg_npv + specificity) > 0 else 0.0

    macro_f1 = (
        0.5 * (pos_f1 + neg_f1)
        if (pos_records and neg_records)
        else (pos_f1 if pos_records else neg_f1)
    )
    overall_label_acc = (tp + tn) / total
    explicit_rule_out_rate = (
        sum(1 for r in neg_records if r["parsed"].get("explicit_rule_out")) / len(neg_records)
        if neg_records else 0.0
    )

    # 2. Primary Semantic Similarity: BERTScore on Assessment & Confirmation prose
    pred_assessments = [r["parsed"]["assessment_text"] for r in records]
    ref_assessments = [r.get("assessment_and_confirmation") or parse_structured_3part_output(r.get("target_output", ""))["assessment_text"] for r in records]

    bs_detailed = compute_bert_score_detailed(
        pred_assessments,
        ref_assessments,
        model_type=bertscore_model,
        allow_download=allow_bertscore_download,
    )
    for idx, r in enumerate(records):
        r["bertscore"] = {
            "precision": bs_detailed["per_sample_precision"][idx],
            "recall": bs_detailed["per_sample_recall"][idx],
            "f1": bs_detailed["per_sample_f1"][idx],
        }

    # 3. Optional 4-Criteria Semantic Scoring (LLM Judge or Embedding Similarity)
    criteria_totals = defaultdict(float)
    run_4criteria = bool(use_llm_judge or embedding_model)
    for idx, r in enumerate(records):
        if run_4criteria:
            c_scores = score_four_clinical_criteria(
                pred_assessment=pred_assessments[idx],
                ref_assessment=ref_assessments[idx],
                target_disease=r.get("target_disease", ""),
                clinical_label=r.get("clinical_label", "POSITIVE"),
                label_correct=r["parsed"]["label_correct"],
                use_llm_judge=use_llm_judge,
                judge_model=judge_model,
                embedding_model=embedding_model,
            )
            r["semantic_4criteria"] = c_scores
            for k, v in c_scores.items():
                criteria_totals[k] += v

    semantic_4criteria_summary = (
        {k: round(criteria_totals[k] / total, 4) for k in list(FOUR_CRITERIA_KEYS) + ["overall_4criteria_score"]}
        if run_4criteria else None
    )

    # 4. Differential & Grounding Aggregates
    disease_correct_cnt = sum(1 for r in records if r["parsed"]["disease_name_correct"])
    mean_prec = sum(r["parsed"]["disease_precision"] for r in records) / total
    mean_rec = sum(r["parsed"]["disease_recall"] for r in records) / total
    mean_f1 = sum(r["parsed"]["disease_f1"] for r in records) / total
    em_cnt = sum(1 for r in records if r["parsed"]["open_exact_match"] > 0)
    avg_hallucinations = sum(r["parsed"]["num_hallucinations"] for r in records) / total

    grounded_cnt = sum(1 for r in records if r["parsed"]["evidence_grounded_reasoning"])
    avg_pres_grounding = sum(r["parsed"]["presentation_grounding_score"] for r in records) / total
    fair_clinical_cnt = sum(1 for r in records if r["parsed"]["fair_clinical_success"])

    # 5. 3-Part Structure Adherence
    has_3part_cnt = sum(1 for r in records if r["parsed"]["has_3part_format"])
    disease_header_cnt = sum(1 for r in records if r["parsed"]["disease_in_header"])
    subtype_cnt = sum(1 for r in records if r["parsed"]["has_subtype"])
    format_and_label_cnt = sum(1 for r in records if r["parsed"]["strict_protocol_success"])

    # 6. Lexical Overlap (ROUGE-L Recall + ROUGE-L F1)
    r1_list = [r["rouge"]["rouge1"] for r in records]
    r2_list = [r["rouge"]["rouge2"] for r in records]
    rL_list = [r["rouge"]["rougeL"] for r in records]
    rL_rec_list = [r["rouge"].get("rougeL_recall", r["rouge"]["rougeL"]) for r in records]

    # 7. Per-Disease Breakdown (across all 17 diseases)
    disease_groups = defaultdict(list)
    for r in records:
        disease_groups[r["target_disease"]].append(r)

    per_disease = {}
    for dis, items in sorted(disease_groups.items()):
        n = len(items)
        d_pos = [it for it in items if it.get("clinical_label", "POSITIVE") == "POSITIVE"]
        d_neg = [it for it in items if it.get("clinical_label", "POSITIVE") == "NEGATIVE"]
        d_sens = sum(1 for it in d_pos if it["parsed"]["label_correct"]) / len(d_pos) if d_pos else None
        d_spec = sum(1 for it in d_neg if it["parsed"]["label_correct"]) / len(d_neg) if d_neg else None
        d_lbl_acc = sum(1 for it in items if it["parsed"]["label_correct"]) / n
        d_bs_rec = sum(it["bertscore"]["recall"] for it in items) / n
        d_bs_f1 = sum(it["bertscore"]["f1"] for it in items) / n
        d_rL_rec = sum(it["rouge"].get("rougeL_recall", it["rouge"]["rougeL"]) for it in items) / n
        d_rL = sum(it["rouge"]["rougeL"] for it in items) / n
        d_fair = sum(1 for it in items if it["parsed"]["fair_clinical_success"]) / n

        per_disease[dis] = {
            "total_samples": n,
            "positive_samples": len(d_pos),
            "negative_samples": len(d_neg),
            "label_accuracy": round(d_lbl_acc, 4),
            "positive_sensitivity": round(d_sens, 4) if d_sens is not None else None,
            "negative_specificity": round(d_spec, 4) if d_spec is not None else None,
            "bertscore_recall": round(d_bs_rec, 4),
            "bertscore_f1": round(d_bs_f1, 4),
            "mean_rougeL_recall": round(d_rL_rec, 4),
            "mean_rougeL": round(d_rL, 4),
            "fair_clinical_success_rate": round(d_fair, 4),
            # Backward-compatible keys
            "disease_name_accuracy": round(d_lbl_acc, 4),
            "open_diagnosis_precision": round(sum(it["parsed"]["disease_precision"] for it in items) / n, 4),
            "open_diagnosis_recall": round(sum(it["parsed"]["disease_recall"] for it in items) / n, 4),
            "open_diagnosis_f1": round(sum(it["parsed"]["disease_f1"] for it in items) / n, 4),
            "exact_match_rate": round(sum(1 for it in items if it["parsed"]["open_exact_match"] > 0) / n, 4),
            "strict_protocol_success_rate": round(sum(1 for it in items if it["parsed"]["strict_protocol_success"]) / n, 4),
        }

    result = {
        "total_evaluated": total,
        "label_distribution": {
            "positive_cases": len(pos_records),
            "negative_cases": len(neg_records),
        },
        "label_aware_diagnostics": {
            "overall_label_accuracy": round(overall_label_acc, 4),
            "balanced_accuracy": round(balanced_acc, 4),
            "macro_f1": round(macro_f1, 4),
            "positive_metrics": {
                "support": len(pos_records),
                "true_positives": tp,
                "false_negatives": fn,
                "sensitivity_recall": round(sensitivity, 4),
                "precision_ppv": round(pos_ppv, 4),
                "f1": round(pos_f1, 4),
            },
            "negative_metrics": {
                "support": len(neg_records),
                "true_negatives": tn,
                "false_positives": fp,
                "specificity_rule_out_accuracy": round(specificity, 4),
                "explicit_rule_out_rate": round(explicit_rule_out_rate, 4),
                "precision_npv": round(neg_npv, 4),
                "f1": round(neg_f1, 4),
            },
        },
        "semantic_evaluation": {
            "bertscore_backend": bs_detailed["backend"],
            "bertscore_precision": bs_detailed["bertscore_precision"],
            "bertscore_recall": bs_detailed["bertscore_recall"],
            "bertscore_f1": bs_detailed["bertscore_f1"],
            "presentation_grounding_score": round(avg_pres_grounding, 4),
            "evidence_grounded_reasoning_rate": round(grounded_cnt / total, 4),
            "four_criteria_scores": semantic_4criteria_summary,
        },
        "clinical_semantic_evaluation": {
            "overall_label_accuracy": round(overall_label_acc, 4),
            "balanced_accuracy": round(balanced_acc, 4),
            "macro_f1": round(macro_f1, 4),
            "positive_sensitivity": round(sensitivity, 4),
            "negative_specificity": round(specificity, 4),
            "disease_name_accuracy": round(disease_correct_cnt / total, 4),
            "open_diagnosis_recall": round(mean_rec, 4),
            "open_diagnosis_precision": round(mean_prec, 4),
            "open_diagnosis_f1": round(mean_f1, 4),
            "open_diagnosis_exact_match_rate": round(em_cnt / total, 4),
            "avg_hallucinations_per_case": round(avg_hallucinations, 2),
            "evidence_grounded_reasoning_rate": round(grounded_cnt / total, 4),
            "presentation_grounding_score": round(avg_pres_grounding, 4),
            "fair_clinical_success_rate": round(fair_clinical_cnt / total, 4),
            "fair_clinical_success_count": fair_clinical_cnt,
            # Legacy compatibility keys
            "positive_determination_accuracy": round(overall_label_acc, 4),
            "avg_clinical_claim_coverage": round(avg_pres_grounding, 4),
        },
        "protocol_adherence": {
            "three_part_format_rate": round(has_3part_cnt / total, 4),
            "disease_in_header_rate": round(disease_header_cnt / total, 4),
            "subtype_identification_rate": round(subtype_cnt / total, 4),
            "format_and_label_success_rate": round(format_and_label_cnt / total, 4),
            "format_and_label_success_count": format_and_label_cnt,
            # Legacy compatibility keys
            "strict_structured_reasoning_rate": round(has_3part_cnt / total, 4),
            "strict_determination_rate": round(overall_label_acc, 4),
            "strict_protocol_success_rate": round(format_and_label_cnt / total, 4),
            "strict_protocol_success_count": format_and_label_cnt,
        },
        "lexical_overlap": {
            "mean_rougeL_recall": round(sum(rL_rec_list) / total, 4),
            "mean_rougeL": round(sum(rL_list) / total, 4),
            "mean_rouge1": round(sum(r1_list) / total, 4),
            "mean_rouge2": round(sum(r2_list) / total, 4),
        },
        "per_disease_breakdown": per_disease,
    }
    return result


# ================= 9. Head-to-Head Comparative Analytics =================
def compute_model_comparison(
    base_metrics: Dict[str, Any],
    ft_metrics: Dict[str, Any],
    base_records: List[Dict[str, Any]],
    ft_records: List[Dict[str, Any]],
) -> Dict[str, Any]:
    total = len(base_records)

    def get_delta_entry(b_val: float, ft_val: float) -> Dict[str, Any]:
        diff = ft_val - b_val
        rel_change = (diff / b_val * 100.0) if b_val > 0 else 0.0
        return {
            "base": b_val,
            "fine_tuned": ft_val,
            "delta": round(diff, 4),
            "relative_change_pct": round(rel_change, 2),
        }

    b_lad = base_metrics["label_aware_diagnostics"]
    f_lad = ft_metrics["label_aware_diagnostics"]
    b_sem = base_metrics["semantic_evaluation"]
    f_sem = ft_metrics["semantic_evaluation"]
    b_clin = base_metrics["clinical_semantic_evaluation"]
    f_clin = ft_metrics["clinical_semantic_evaluation"]

    # Track 1: Label-Aware Diagnostic Adjudication (POSITIVE & NEGATIVE)
    clinical_metrics = {
        "POSITIVE Sensitivity / Recall": get_delta_entry(
            b_lad["positive_metrics"]["sensitivity_recall"],
            f_lad["positive_metrics"]["sensitivity_recall"],
        ),
        "NEGATIVE Specificity / Rule-Out Accuracy": get_delta_entry(
            b_lad["negative_metrics"]["specificity_rule_out_accuracy"],
            f_lad["negative_metrics"]["specificity_rule_out_accuracy"],
        ),
        "Balanced Accuracy (POS + NEG)": get_delta_entry(
            b_lad["balanced_accuracy"],
            f_lad["balanced_accuracy"],
        ),
        "Binary Macro-F1 (POS + NEG)": get_delta_entry(
            b_lad["macro_f1"],
            f_lad["macro_f1"],
        ),
        "POSITIVE F1-Score": get_delta_entry(
            b_lad["positive_metrics"]["f1"],
            f_lad["positive_metrics"]["f1"],
        ),
        "NEGATIVE F1-Score": get_delta_entry(
            b_lad["negative_metrics"]["f1"],
            f_lad["negative_metrics"]["f1"],
        ),
        "Clinical Adjudication Success Rate": get_delta_entry(
            b_clin["fair_clinical_success_rate"],
            f_clin["fair_clinical_success_rate"],
        ),
    }

    # Track 2: Semantic Evaluation (BERTScore & Presentation Grounding)
    semantic_metrics = {
        "BERTScore Recall (Length-Fair Primary)": get_delta_entry(
            b_sem["bertscore_recall"],
            f_sem["bertscore_recall"],
        ),
        "BERTScore F1": get_delta_entry(
            b_sem["bertscore_f1"],
            f_sem["bertscore_f1"],
        ),
        "BERTScore Precision": get_delta_entry(
            b_sem["bertscore_precision"],
            f_sem["bertscore_precision"],
        ),
        "Semantic Presentation Grounding": get_delta_entry(
            b_sem["presentation_grounding_score"],
            f_sem["presentation_grounding_score"],
        ),
    }
    if b_sem.get("four_criteria_scores") and f_sem.get("four_criteria_scores"):
        for ck in FOUR_CRITERIA_KEYS:
            label_title = f"4-Criteria: {ck.replace('_', ' ').title()}"
            semantic_metrics[label_title] = get_delta_entry(
                b_sem["four_criteria_scores"][ck],
                f_sem["four_criteria_scores"][ck],
            )

    # Track 3: 3-Part Format & Lexical Overlap (ROUGE-L Recall + F1)
    protocol_metrics = {
        "3-Part Output Structure Compliance": get_delta_entry(
            base_metrics["protocol_adherence"]["three_part_format_rate"],
            ft_metrics["protocol_adherence"]["three_part_format_rate"],
        ),
        "Target Disease Header Match": get_delta_entry(
            base_metrics["protocol_adherence"]["disease_in_header_rate"],
            ft_metrics["protocol_adherence"]["disease_in_header_rate"],
        ),
        "Etiologic Subtype Mention": get_delta_entry(
            base_metrics["protocol_adherence"]["subtype_identification_rate"],
            ft_metrics["protocol_adherence"]["subtype_identification_rate"],
        ),
        "Joint 3-Part Format + Label Success": get_delta_entry(
            base_metrics["protocol_adherence"]["format_and_label_success_rate"],
            ft_metrics["protocol_adherence"]["format_and_label_success_rate"],
        ),
    }

    lexical_metrics = {
        "ROUGE-L Recall (Length-Fair)": get_delta_entry(
            base_metrics["lexical_overlap"]["mean_rougeL_recall"],
            ft_metrics["lexical_overlap"]["mean_rougeL_recall"],
        ),
        "ROUGE-L F1": get_delta_entry(
            base_metrics["lexical_overlap"]["mean_rougeL"],
            ft_metrics["lexical_overlap"]["mean_rougeL"],
        ),
        "ROUGE-1 F1": get_delta_entry(
            base_metrics["lexical_overlap"]["mean_rouge1"],
            ft_metrics["lexical_overlap"]["mean_rouge1"],
        ),
        "ROUGE-2 F1": get_delta_entry(
            base_metrics["lexical_overlap"]["mean_rouge2"],
            ft_metrics["lexical_overlap"]["mean_rouge2"],
        ),
    }

    clin_improved, clin_retained, clin_regressed, clin_both_err = [], [], [], []
    prot_improved, prot_retained, prot_regressed, prot_both_err = [], [], [], []
    merged_cases = []

    for b_rec, ft_rec in zip(base_records, ft_records):
        b_ok = b_rec["parsed"]["fair_clinical_success"]
        ft_ok = ft_rec["parsed"]["fair_clinical_success"]

        b_prot = b_rec["parsed"]["strict_protocol_success"]
        ft_prot = ft_rec["parsed"]["strict_protocol_success"]

        if not b_ok and ft_ok:
            clin_trans = "CLINICAL_IMPROVED"
            clin_improved.append(ft_rec["pair_id"])
        elif b_ok and ft_ok:
            clin_trans = "CLINICAL_RETAINED"
            clin_retained.append(ft_rec["pair_id"])
        elif b_ok and not ft_ok:
            clin_trans = "CLINICAL_REGRESSED"
            clin_regressed.append(ft_rec["pair_id"])
        else:
            clin_trans = "CLINICAL_BOTH_INCORRECT"
            clin_both_err.append(ft_rec["pair_id"])

        if not b_prot and ft_prot:
            prot_trans = "FT_IMPROVED"
            prot_improved.append(ft_rec["pair_id"])
        elif b_prot and ft_prot:
            prot_trans = "BOTH_CORRECT"
            prot_retained.append(ft_rec["pair_id"])
        elif b_prot and not ft_prot:
            prot_trans = "FT_REGRESSED"
            prot_regressed.append(ft_rec["pair_id"])
        else:
            prot_trans = "BOTH_INCORRECT"
            prot_both_err.append(ft_rec["pair_id"])

        merged_cases.append({
            "pair_id": ft_rec["pair_id"],
            "case_id": ft_rec.get("case_id", ""),
            "target_disease": ft_rec["target_disease"],
            "clinical_label": ft_rec.get("clinical_label", "POSITIVE"),
            "clinical_transition": clin_trans,
            "transition": prot_trans,
            "base_predicted_label": b_rec["parsed"]["predicted_label"],
            "ft_predicted_label": ft_rec["parsed"]["predicted_label"],
            "base_label_correct": b_rec["parsed"]["label_correct"],
            "ft_label_correct": ft_rec["parsed"]["label_correct"],
            "base_bertscore": b_rec.get("bertscore", {}),
            "ft_bertscore": ft_rec.get("bertscore", {}),
            "base_presentation_grounding": b_rec["parsed"]["presentation_grounding_score"],
            "ft_presentation_grounding": ft_rec["parsed"]["presentation_grounding_score"],
            "base_rouge": b_rec["rouge"],
            "ft_rouge": ft_rec["rouge"],
            "prompt": ft_rec.get("prompt", ""),
            "base_generated_text": b_rec.get("generated_text", ""),
            "ft_generated_text": ft_rec.get("generated_text", ""),
            "target_output": ft_rec.get("target_output", ""),
        })

    net_clinical_gain = len(clin_improved) - len(clin_regressed)
    net_diagnostic_gain = len(prot_improved) - len(prot_regressed)

    all_diseases = sorted(set(
        list(base_metrics.get("per_disease_breakdown", {}).keys())
        + list(ft_metrics.get("per_disease_breakdown", {}).keys())
    ))
    per_disease_comp = {}
    for dis in all_diseases:
        b_d = base_metrics.get("per_disease_breakdown", {}).get(dis, {})
        ft_d = ft_metrics.get("per_disease_breakdown", {}).get(dis, {})
        per_disease_comp[dis] = {
            "samples": ft_d.get("total_samples", b_d.get("total_samples", 0)),
            "positive_samples": ft_d.get("positive_samples", 0),
            "negative_samples": ft_d.get("negative_samples", 0),
            "base_label_acc": b_d.get("label_accuracy", 0.0),
            "ft_label_acc": ft_d.get("label_accuracy", 0.0),
            "base_bertscore_recall": b_d.get("bertscore_recall", 0.0),
            "ft_bertscore_recall": ft_d.get("bertscore_recall", 0.0),
            "base_bertscore_f1": b_d.get("bertscore_f1", 0.0),
            "ft_bertscore_f1": ft_d.get("bertscore_f1", 0.0),
            "ft_rougeL_recall": ft_d.get("mean_rougeL_recall", 0.0),
            "ft_rougeL": ft_d.get("mean_rougeL", 0.0),
        }

    return {
        "total_evaluated": total,
        "clinical_metrics": clinical_metrics,
        "semantic_metrics": semantic_metrics,
        "protocol_metrics": protocol_metrics,
        "reasoning_text_deltas": lexical_metrics,
        "case_transitions": {
            "clinical_improved_count": len(clin_improved),
            "clinical_retained_count": len(clin_retained),
            "clinical_regressed_count": len(clin_regressed),
            "clinical_both_incorrect_count": len(clin_both_err),
            "net_clinical_gain": net_clinical_gain,
            "net_clinical_gain_pct": round((net_clinical_gain / max(1, total)) * 100.0, 2),
            "ft_improved_count": len(prot_improved),
            "both_correct_count": len(prot_retained),
            "ft_regressed_count": len(prot_regressed),
            "both_incorrect_count": len(prot_both_err),
            "net_diagnostic_gain": net_diagnostic_gain,
            "net_diagnostic_gain_pct": round((net_diagnostic_gain / max(1, total)) * 100.0, 2),
        },
        "per_disease_comparison": per_disease_comp,
        "merged_cases": merged_cases,
    }


# ================= 10. Formatted Report Presentation =================
def print_comparison_report(comparison: Dict[str, Any]):
    print("\n" + "=" * 98)
    print(" CLINICAL LLM EVALUATION REPORT: BASE MODEL vs FINE-TUNED (QLoRA)")
    print(" Label-Aware Adjudication (POSITIVE / NEGATIVE) & Semantic Assessment across 17 Diseases")
    print("=" * 98)

    print("\n[TRACK 1] LABEL-AWARE DIAGNOSTIC ADJUDICATION (POSITIVE Sensitivity & NEGATIVE Specificity)")
    print(f"{'Evaluation Dimension':<48} | {'Base Model':<11} | {'Fine-Tuned':<11} | {'Delta':<10} | {'Rel. Gain'}")
    print("-" * 98)
    for dim, v in comparison["clinical_metrics"].items():
        sign = "+" if v["delta"] >= 0 else ""
        print(
            f"{dim:<48} | {v['base'] * 100:>9.2f}% | {v['fine_tuned'] * 100:>9.2f}% | "
            f"{sign}{v['delta'] * 100:>8.2f}% | {sign}{v['relative_change_pct']:>8.2f}%"
        )

    print("\n" + "-" * 98)
    print("[TRACK 2] PRIMARY SEMANTIC SIMILARITY (BERTScore & Clinical Grounding)")
    print(f"{'Semantic Metric':<48} | {'Base Model':<11} | {'Fine-Tuned':<11} | {'Delta':<10} | {'Rel. Gain'}")
    print("-" * 98)
    for dim, v in comparison["semantic_metrics"].items():
        sign = "+" if v["delta"] >= 0 else ""
        print(
            f"{dim:<48} | {v['base']:>11.4f} | {v['fine_tuned']:>11.4f} | "
            f"{sign}{v['delta']:>9.4f} | {sign}{v['relative_change_pct']:>8.2f}%"
        )

    print("\n" + "-" * 98)
    print("[TRACK 3] 3-PART OUTPUT FORMAT & LEXICAL OVERLAP (ROUGE-L Recall & F1)")
    print(f"{'Metric':<48} | {'Base Model':<11} | {'Fine-Tuned':<11} | {'Delta':<10} | {'Rel. Gain'}")
    print("-" * 98)
    for dim, v in comparison["protocol_metrics"].items():
        sign = "+" if v["delta"] >= 0 else ""
        print(
            f"{dim:<48} | {v['base'] * 100:>9.2f}% | {v['fine_tuned'] * 100:>9.2f}% | "
            f"{sign}{v['delta'] * 100:>8.2f}% | {sign}{v['relative_change_pct']:>8.2f}%"
        )
    for r_k, r_v in comparison["reasoning_text_deltas"].items():
        sign = "+" if r_v["delta"] >= 0 else ""
        print(
            f"{r_k:<48} | {r_v['base']:>11.4f} | {r_v['fine_tuned']:>11.4f} | "
            f"{sign}{r_v['delta']:>9.4f} | {sign}{r_v['relative_change_pct']:>8.2f}%"
        )

    trans = comparison["case_transitions"]
    tot = max(1, comparison["total_evaluated"])
    print("\n" + "-" * 98)
    print(" CASE-LEVEL CLINICAL ADJUDICATION TRANSITIONS")
    print("-" * 98)
    print(f"  - Fine-Tuned Corrected Base (Wins)    : {trans['clinical_improved_count']:>4} ({trans['clinical_improved_count'] / tot * 100:.1f}%)")
    print(f"  - Both Models Clinically Succeeded    : {trans['clinical_retained_count']:>4} ({trans['clinical_retained_count'] / tot * 100:.1f}%)")
    print(f"  - Base Succeeded, Fine-Tuned Erred    : {trans['clinical_regressed_count']:>4} ({trans['clinical_regressed_count'] / tot * 100:.1f}%)")
    print(f"  - Both Models Erred                   : {trans['clinical_both_incorrect_count']:>4} ({trans['clinical_both_incorrect_count'] / tot * 100:.1f}%)")
    print(f"  >>> Net Clinical Diagnostic Gain      : {trans['net_clinical_gain']:+d} cases ({trans['net_clinical_gain_pct']:+.2f}%)")

    print("\n" + "-" * 98)
    print(
        f"{'Target Disease':<20} | {'N (P/N)':<11} | {'Base Acc':<9} | {'FT Acc':<9} | "
        f"{'Base BS-R':<9} | {'FT BS-R':<9} | {'FT BS-F1':<9} | {'FT RG-LR'}"
    )
    print("-" * 98)
    for dis, s in comparison["per_disease_comparison"].items():
        n_str = f"{s['samples']} ({s['positive_samples']}/{s['negative_samples']})"
        print(
            f"{dis[:20]:<20} | {n_str:<11} | "
            f"{s['base_label_acc'] * 100:>8.1f}% | {s['ft_label_acc'] * 100:>8.1f}% | "
            f"{s['base_bertscore_recall']:>9.4f} | {s['ft_bertscore_recall']:>9.4f} | "
            f"{s['ft_bertscore_f1']:>9.4f} | {s['ft_rougeL_recall']:>8.4f}"
        )
    print("=" * 98 + "\n")


# ================= 11. Prompt Builder & Model Inference Runner =================
def format_prompt(
    candidate_disease: Optional[str] = None,
    claims: Optional[Union[List[Dict[str, Any]], str]] = None,
    question_text: Optional[str] = None,
    clinical_presentation: Optional[str] = None,
    include_candidate_hint: bool = True,
    retrieved_context: Optional[str] = None,
) -> str:
    if clinical_presentation:
        findings_text = clinical_presentation
    elif isinstance(claims, str):
        findings_text = claims
    elif isinstance(claims, list) and len(claims) > 0:
        findings_text = "\n\n".join(c["text"] for c in claims if isinstance(c, dict) and "text" in c)
    else:
        findings_text = ""

    return format_positive_diseases_prompt(
        clinical_findings=findings_text,
        question_text=question_text,
        target_disease=candidate_disease,
        include_candidate_hint=include_candidate_hint,
        retrieved_context=retrieved_context,
    )


def evaluate_model_on_cases(
    model,
    tokenizer,
    test_cases: List[Dict[str, Any]],
    max_new_tokens: int = 512,
    temperature: float = 0.0,
    model_tag: str = "Model",
    include_candidate_hint: bool = True,
    bertscore_model: str = DEFAULT_BERTSCORE_MODEL,
    use_llm_judge: bool = False,
    judge_model: str = "gemini-2.0-flash",
    embedding_model: Optional[str] = None,
    retrieved_contexts: Optional[Dict[str, str]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    import torch

    print(f"\n>>> Running Inference Evaluation for {model_tag} on {len(test_cases)} cases...")
    eval_records = []

    for idx, item in enumerate(test_cases, 1):
        pair_id = str(item.get("pair_id", f"sample_{idx}"))
        target_disease = item.get("target_disease", "")
        clinical_label = item.get("clinical_label", "POSITIVE")
        target_output = item.get("target_output") or item.get("ground_truth_reasoning", "")
        ref_assessment = item.get("assessment_and_confirmation") or parse_structured_3part_output(target_output)["assessment_text"]
        clinical_presentation = item.get("clinical_presentation", "")
        claims = item.get("claims", [])
        retrieved_ctx = retrieved_contexts.get(pair_id) if retrieved_contexts is not None else None

        prompt_str = format_prompt(
            candidate_disease=target_disease,
            claims=claims,
            clinical_presentation=clinical_presentation,
            include_candidate_hint=include_candidate_hint,
            retrieved_context=retrieved_ctx,
        )
        messages = [
            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
            {"role": "user", "content": prompt_str},
        ]
        chat_text = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = tokenizer(chat_text, return_tensors="pt").to(model.device)

        if hasattr(model, "config"):
            model.config.use_cache = True
        if hasattr(model, "generation_config") and model.generation_config is not None:
            model.generation_config.max_length = None

        with torch.no_grad():
            outputs = model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                temperature=temperature,
                do_sample=(temperature > 0.0),
                pad_token_id=tokenizer.eos_token_id,
                use_cache=True,
            )

        gen_tokens = outputs[0][inputs["input_ids"].shape[1]:]
        generated_text = tokenizer.decode(gen_tokens, skip_special_tokens=True).strip()

        parsed = parse_clinical_response(
            generated_text,
            target_disease=target_disease,
            claims=claims,
            clinical_label=clinical_label,
            clinical_presentation=clinical_presentation,
        )
        rouge = compute_rouge_scores(parsed["assessment_text"], ref_assessment)

        eval_records.append({
            "pair_id": pair_id,
            "case_id": item.get("case_id", ""),
            "target_disease": target_disease,
            "clinical_label": clinical_label,
            "prompt": prompt_str,
            "generated_text": generated_text,
            "assessment_and_confirmation": ref_assessment,
            "target_output": target_output,
            "ground_truth_reasoning": target_output,
            "retrieved_context_chars": len(retrieved_ctx) if retrieved_ctx else 0,
            "parsed": parsed,
            "rouge": rouge,
        })

        if idx % 25 == 0 or idx == len(test_cases):
            cur_lbl = sum(r["parsed"]["label_correct"] for r in eval_records) / len(eval_records)
            cur_clin = sum(r["parsed"]["fair_clinical_success"] for r in eval_records) / len(eval_records)
            cur_3p = sum(r["parsed"]["has_3part_format"] for r in eval_records) / len(eval_records)
            print(
                f"  [{model_tag}] [{idx:>3}/{len(test_cases)}] | "
                f"Label Acc: {cur_lbl * 100:.1f}% | Clinical Acc: {cur_clin * 100:.1f}% | 3-Part Format: {cur_3p * 100:.1f}%"
            )

    metrics = aggregate_clinical_evaluation_metrics(
        eval_records,
        bertscore_model=bertscore_model,
        allow_bertscore_download=True,
        use_llm_judge=use_llm_judge,
        judge_model=judge_model,
        embedding_model=embedding_model,
    )
    return eval_records, metrics


# ================= 12. Main Evaluation Routine =================
def _load_cases_from_source(data_path: str) -> List[Dict[str, Any]]:
    raw_list: List[Dict[str, Any]] = []
    if os.path.isdir(data_path):
        json_pattern = os.path.join(data_path, "**", "*.json")
        for fpath in sorted(glob.glob(json_pattern, recursive=True)):
            if os.path.basename(fpath).startswith(("manifest", "split_summary")):
                continue
            try:
                with open(fpath, "r", encoding="utf-8") as fp:
                    raw_list.append(json.load(fp))
            except Exception:
                pass
    elif data_path.endswith(".jsonl"):
        with open(data_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    raw_list.append(json.loads(line))
    elif data_path.endswith(".json"):
        with open(data_path, "r", encoding="utf-8") as f:
            content = json.load(f)
            raw_list = content if isinstance(content, list) else [content]

    cases = []
    for rec in raw_list:
        parsed = load_soap_record(rec)
        if parsed:
            cases.append({
                "case_id": parsed.get("case_id", ""),
                "pair_id": parsed["pair_id"],
                "target_disease": parsed["target_disease"],
                "clinical_label": parsed.get("clinical_label", "POSITIVE"),
                "quality_ranking_score": parsed.get("quality_ranking_score"),
                "split": parsed.get("split"),
                "clinical_presentation": parsed["clinical_presentation"],
                "assessment_and_confirmation": parsed["assessment_and_confirmation"],
                "target_output": parsed["target_output"],
                "ground_truth_reasoning": parsed["target_output"],
                "claims": parsed.get("claims", []),
            })
    return cases


def _log_eval_to_wandb(args, run_metadata: Dict[str, Any], payload: Dict[str, Any]) -> None:
    """Logs evaluation scalar metrics and per-disease table to Weights & Biases."""
    if not args.wandb_log or args.dry_run:
        return
    try:
        import wandb

        tags = [t.strip() for t in args.wandb_tags.split(",") if t.strip()] if args.wandb_tags else None
        model_tag = (args.base_model or "model").split("/")[-1]
        hint_tag = "nohint" if args.no_candidate_hint else "hint"
        run_name = args.wandb_run_name or f"eval_{args.eval_mode}_{model_tag}_{hint_tag}"

        run = wandb.init(
            entity=args.wandb_entity,
            project=args.wandb_project,
            name=run_name,
            tags=tags,
            config={**run_metadata, "include_candidate_hint": not args.no_candidate_hint},
            job_type="eval",
        )
        try:
            log_dict: Dict[str, Any] = {}
            if "comparison" in payload:
                comp = payload["comparison"]
                b_m = payload["base_metrics"]
                f_m = payload["finetuned_metrics"]

                b_lad = b_m.get("label_aware_diagnostics", {})
                f_lad = f_m.get("label_aware_diagnostics", {})
                b_sem = b_m.get("semantic_evaluation", {})
                f_sem = f_m.get("semantic_evaluation", {})
                b_clin = b_m.get("clinical_semantic_evaluation", {})
                f_clin = f_m.get("clinical_semantic_evaluation", {})
                b_lex = b_m.get("lexical_overlap", {})
                f_lex = f_m.get("lexical_overlap", {})
                b_prot = b_m.get("protocol_adherence", {})
                f_prot = f_m.get("protocol_adherence", {})
                trans = comp.get("case_transitions", {})

                scalar_pairs = [
                    ("balanced_accuracy", b_lad.get("balanced_accuracy"), f_lad.get("balanced_accuracy")),
                    ("macro_f1", b_lad.get("macro_f1"), f_lad.get("macro_f1")),
                    ("sensitivity", b_lad.get("positive_metrics", {}).get("sensitivity_recall"), f_lad.get("positive_metrics", {}).get("sensitivity_recall")),
                    ("specificity", b_lad.get("negative_metrics", {}).get("specificity_rule_out_accuracy"), f_lad.get("negative_metrics", {}).get("specificity_rule_out_accuracy")),
                    ("clinical_success_rate", b_clin.get("fair_clinical_success_rate"), f_clin.get("fair_clinical_success_rate")),
                    ("bertscore_recall", b_sem.get("bertscore_recall"), f_sem.get("bertscore_recall")),
                    ("bertscore_f1", b_sem.get("bertscore_f1"), f_sem.get("bertscore_f1")),
                    ("bertscore_precision", b_sem.get("bertscore_precision"), f_sem.get("bertscore_precision")),
                    ("rougeL_recall", b_lex.get("mean_rougeL_recall"), f_lex.get("mean_rougeL_recall")),
                    ("rougeL_f1", b_lex.get("mean_rougeL"), f_lex.get("mean_rougeL")),
                    ("avg_hallucinations", b_clin.get("avg_hallucinations_per_case"), f_clin.get("avg_hallucinations_per_case")),
                    ("disease_header_match", b_prot.get("disease_in_header_rate"), f_prot.get("disease_in_header_rate")),
                ]
                for key, b_v, f_v in scalar_pairs:
                    if b_v is not None:
                        log_dict[f"eval/base_{key}"] = b_v
                    if f_v is not None:
                        log_dict[f"eval/ft_{key}"] = f_v
                    if b_v is not None and f_v is not None:
                        log_dict[f"eval/delta_{key}"] = round(f_v - b_v, 4)

                log_dict["eval/wins"] = trans.get("clinical_improved_count", 0)
                log_dict["eval/regressions"] = trans.get("clinical_regressed_count", 0)
                log_dict["eval/net_clinical_gain"] = trans.get("net_clinical_gain", 0)

                table = wandb.Table(
                    columns=[
                        "disease", "samples", "pos", "neg", "base_acc", "ft_acc",
                        "ft_sens", "ft_spec", "base_bertscore_f1", "ft_bertscore_f1", "ft_rougeL_recall",
                    ]
                )
                ft_pd = f_m.get("per_disease_breakdown", {})
                for dis, s in sorted(comp.get("per_disease_comparison", {}).items()):
                    det = ft_pd.get(dis, {})
                    table.add_data(
                        dis,
                        s.get("samples", 0),
                        s.get("positive_samples", 0),
                        s.get("negative_samples", 0),
                        s.get("base_label_acc"),
                        s.get("ft_label_acc"),
                        det.get("positive_sensitivity"),
                        det.get("negative_specificity"),
                        s.get("base_bertscore_f1"),
                        s.get("ft_bertscore_f1"),
                        s.get("ft_rougeL_recall"),
                    )
                log_dict["eval/per_disease_table"] = table
            else:
                lad = payload.get("label_aware_diagnostics", {})
                sem = payload.get("semantic_evaluation", {})
                clin = payload.get("clinical_semantic_evaluation", {})
                lex = payload.get("lexical_overlap", {})
                prot = payload.get("protocol_adherence", {})
                log_dict.update({
                    "eval/balanced_accuracy": lad.get("balanced_accuracy"),
                    "eval/macro_f1": lad.get("macro_f1"),
                    "eval/sensitivity": lad.get("positive_metrics", {}).get("sensitivity_recall"),
                    "eval/specificity": lad.get("negative_metrics", {}).get("specificity_rule_out_accuracy"),
                    "eval/clinical_success_rate": clin.get("fair_clinical_success_rate"),
                    "eval/bertscore_recall": sem.get("bertscore_recall"),
                    "eval/bertscore_f1": sem.get("bertscore_f1"),
                    "eval/bertscore_precision": sem.get("bertscore_precision"),
                    "eval/rougeL_recall": lex.get("mean_rougeL_recall"),
                    "eval/rougeL_f1": lex.get("mean_rougeL"),
                    "eval/avg_hallucinations": clin.get("avg_hallucinations_per_case"),
                    "eval/disease_header_match": prot.get("disease_in_header_rate"),
                })
                table = wandb.Table(
                    columns=[
                        "disease", "samples", "pos", "neg", "label_acc",
                        "sens", "spec", "bertscore_f1", "rougeL_recall",
                    ]
                )
                for dis, s in sorted(payload.get("per_disease_breakdown", {}).items()):
                    table.add_data(
                        dis,
                        s.get("total_samples", 0),
                        s.get("positive_samples", 0),
                        s.get("negative_samples", 0),
                        s.get("label_accuracy"),
                        s.get("positive_sensitivity"),
                        s.get("negative_specificity"),
                        s.get("bertscore_f1"),
                        s.get("mean_rougeL_recall"),
                    )
                log_dict["eval/per_disease_table"] = table

            run.log(log_dict)
            for k, v in log_dict.items():
                if not isinstance(v, wandb.Table):
                    run.summary[k] = v
            print(f"[SUCCESS] Logged evaluation results to W&B: {args.wandb_entity}/{args.wandb_project} ({run_name})")
        finally:
            run.finish()
    except Exception as e:
        print(f"[WARNING] W&B eval logging skipped: {e}")


def main():
    default_adapter = "checkpoints/final_adapter"
    default_dataset = DEFAULT_TEST_FILE if os.path.exists(DEFAULT_TEST_FILE) else DEFAULT_SOAP_DIR

    parser = argparse.ArgumentParser(
        description="Hybrid LightRAG + SFT Label-Aware & Semantic Clinical Evaluation on 17 Infectious Diseases"
    )
    parser.add_argument(
        "--eval_mode",
        type=str,
        default="compare",
        choices=["compare", "finetuned", "base"],
        help="Evaluation mode: 'compare' (side-by-side base vs fine-tuned), 'finetuned', or 'base'",
    )
    parser.add_argument("--compare_base", action="store_true", help="Trigger comparative evaluation")
    parser.add_argument("--adapter_path", type=str, default=default_adapter, help="Path to saved LoRA adapter checkpoint")
    parser.add_argument("--base_model", type=str, default="meta-llama/Llama-3.1-8B-Instruct", help="Base model ID or path")
    parser.add_argument(
        "--dataset_path",
        type=str,
        default=default_dataset,
        help="Path to test benchmark JSONL file (defaults to dataset/test_benchmark.jsonl)",
    )
    parser.add_argument("--gt_file", type=str, default=None, help="[Alias for --dataset_path]")
    parser.add_argument("--output_dir", type=str, default="./eval_results/lightrag_hybrid", help="Output directory for evaluation artifacts")
    parser.add_argument("--report_dir", type=str, default="./output/lightrag_hybrid", help="Output directory for auto-generated Markdown evaluation report")
    parser.add_argument("--no_candidate_hint", action="store_true", help="Evaluate without candidate disease hint in prompt")
    parser.add_argument("--use_lightrag", action="store_true", help="Enable inference-time LightRAG context retrieval")
    parser.add_argument("--lightrag_working_dir", type=str, default=DEFAULT_LIGHTRAG_WORKING_DIR, help="Path to indexed LightRAG working directory")
    parser.add_argument("--lightrag_mode", type=str, default="mix", choices=["mix", "hybrid", "local", "global", "naive"], help="LightRAG query mode")
    parser.add_argument("--lightrag_top_k", type=int, default=10, help="LightRAG graph top_k entities/relations")
    parser.add_argument("--lightrag_chunk_top_k", type=int, default=5, help="LightRAG vector chunk_top_k")
    parser.add_argument("--lightrag_max_entity_tokens", type=int, default=600, help="Max tokens for retrieved entities")
    parser.add_argument("--lightrag_max_relation_tokens", type=int, default=600, help="Max tokens for retrieved relations")
    parser.add_argument("--lightrag_max_total_tokens", type=int, default=1500, help="Max total retrieved context tokens")
    parser.add_argument("--lightrag_embedding_model", type=str, default=DEFAULT_EMBEDDING_MODEL, help="Embedding model matching the LightRAG index")
    parser.add_argument("--rag_cache_path", type=str, default=None, help="Optional JSONL path to cache/load retrieved LightRAG contexts")
    parser.add_argument(
        "--bertscore_model",
        type=str,
        default=DEFAULT_BERTSCORE_MODEL,
        help="Encoder checkpoint for BERTScore (default: BiomedBERT, fallback: roberta-large)",
    )
    parser.add_argument(
        "--use_llm_judge",
        action="store_true",
        help="Score clinical content on 4 semantic criteria using LLM-as-a-Judge (or offline semantic rubric fallback)",
    )
    parser.add_argument("--judge_model", type=str, default="gemini-2.0-flash", help="Judge model name when --use_llm_judge is enabled")
    parser.add_argument(
        "--embedding_model",
        type=str,
        default=None,
        help="Optional SentenceTransformer checkpoint for 4-criteria semantic embedding similarity",
    )
    parser.add_argument("--test_ratio", type=float, default=0.15, help="Fraction reserved if evaluating a raw directory")
    parser.add_argument("--split_seed", type=int, default=42, help="Random seed for directory splitting")
    parser.add_argument("--max_samples", type=int, default=None, help="Limit number of test samples evaluated")
    parser.add_argument("--max_new_tokens", type=int, default=512, help="Maximum generation length per sample")
    parser.add_argument("--temperature", type=float, default=0.0, help="Sampling temperature (0.0 = greedy decoding)")
    parser.add_argument("--device", type=str, default="auto", choices=["auto", "cuda", "mps", "cpu"])
    parser.add_argument("--no_4bit", action="store_true", help="Disable 4-bit NF4 quantization")
    parser.add_argument("--dry_run", action="store_true", help="Validate label-aware and semantic metrics without GPU")
    parser.add_argument("--wandb_log", action="store_true", help="Log evaluation metrics and per-disease table to W&B")
    parser.add_argument("--wandb_entity", type=str, default="HealthCareAgent", help="W&B entity/team name")
    parser.add_argument("--wandb_project", type=str, default="health_care_agent", help="W&B project name")
    parser.add_argument("--wandb_run_name", type=str, default=None, help="Optional W&B evaluation run name")
    parser.add_argument("--wandb_tags", type=str, default=None, help="Optional comma-separated W&B tags")

    args = parser.parse_args()
    load_hf_token(login_hub=not args.dry_run)
    if args.compare_base:
        args.eval_mode = "compare"

    include_candidate_hint = not args.no_candidate_hint
    os.makedirs(args.output_dir, exist_ok=True)
    os.makedirs(args.report_dir, exist_ok=True)
    data_path = args.gt_file if args.gt_file is not None else args.dataset_path
    rag_cache_path = (
        args.rag_cache_path
        if args.rag_cache_path is not None
        else (os.path.join(args.output_dir, "retrieved_contexts.jsonl") if args.use_lightrag else None)
    )
    report_filename = "hybrid_eval_report.md" if args.use_lightrag else "finetune_eval_report.md"
    base_tag = "Base + LightRAG" if args.use_lightrag else "Base Model"
    ft_tag = "SFT + LightRAG" if args.use_lightrag else "Fine-Tuned"

    print("=" * 84)
    print(" Clinical LLM Label-Aware & Semantic Evaluation Suite (17 Diseases)")
    print(f" Evaluation Mode: {args.eval_mode.upper()}")
    print(f" Dataset:         {data_path}")
    print(f" Candidate Hint:  {include_candidate_hint}")
    print(f" Use LightRAG:    {args.use_lightrag}")
    if args.use_lightrag:
        print(f" LightRAG Dir:    {args.lightrag_working_dir}")
        print(
            f" LightRAG Config: mode={args.lightrag_mode}, top_k={args.lightrag_top_k}, "
            f"chunk_top_k={args.lightrag_chunk_top_k}, max_total_tokens={args.lightrag_max_total_tokens}"
        )
        print(f" RAG Cache Path:  {rag_cache_path}")
    print(f" BERTScore Model: {args.bertscore_model}")
    print(f" Base Model:      {args.base_model}")
    if args.eval_mode in ["compare", "finetuned"]:
        print(f" LoRA Adapter:    {args.adapter_path}")
    print(f" Output Dir:      {args.output_dir}")
    print(f" Report Dir:      {args.report_dir}")
    print(f" Execution:       {'DRY RUN (Simulated)' if args.dry_run else 'MODEL INFERENCE'}")
    print("=" * 84)

    if not os.path.exists(data_path):
        print(f"[ERROR] Dataset path not found: {data_path}")
        sys.exit(1)

    all_cases = _load_cases_from_source(data_path)

    if data_path.endswith(".jsonl") or (data_path.endswith(".json") and os.path.isfile(data_path)):
        test_cases = all_cases
        if args.max_samples is not None and args.max_samples < len(test_cases):
            # Take a balanced slice across diseases/labels if max_samples < total so dry-runs exercise both POSITIVE & NEGATIVE
            pos_c = [c for c in test_cases if c["clinical_label"] == "POSITIVE"]
            neg_c = [c for c in test_cases if c["clinical_label"] == "NEGATIVE"]
            if pos_c and neg_c and args.max_samples >= 2:
                n_pos = max(1, round(args.max_samples * len(pos_c) / len(test_cases)))
                n_neg = max(1, args.max_samples - n_pos)
                test_cases = pos_c[:n_pos] + neg_c[:n_neg]
            else:
                test_cases = test_cases[:args.max_samples]
    else:
        random.seed(args.split_seed)
        shuffled_indices = list(range(len(all_cases)))
        random.shuffle(shuffled_indices)
        num_test = int(len(all_cases) * args.test_ratio)
        test_indices = set(shuffled_indices[:num_test])
        test_cases = [all_cases[i] for i in sorted(test_indices)]
        if args.max_samples is not None and args.max_samples < len(test_cases):
            test_cases = test_cases[:args.max_samples]

    pos_n = sum(1 for c in test_cases if c["clinical_label"] == "POSITIVE")
    neg_n = sum(1 for c in test_cases if c["clinical_label"] == "NEGATIVE")
    print(f"\nTotal Dataset Records: {len(all_cases)}")
    print(f"Selected Benchmark Test Records: {len(test_cases)} (POSITIVE={pos_n}, NEGATIVE={neg_n})")

    # Dry-Run Mode
    if args.dry_run:
        print("\n--- Running Dry-Run Label-Aware & Semantic Comparative Validation ---")
        sim_contexts: Optional[Dict[str, str]] = None
        sim_retrieval_summary: Optional[Dict[str, Any]] = None
        if args.use_lightrag:
            sim_contexts, sim_retrieval_summary = build_simulated_rag_contexts(
                test_cases=test_cases,
                working_dir=args.lightrag_working_dir,
                mode=args.lightrag_mode,
                top_k=args.lightrag_top_k,
                chunk_top_k=args.lightrag_chunk_top_k,
                max_entity_tokens=args.lightrag_max_entity_tokens,
                max_relation_tokens=args.lightrag_max_relation_tokens,
                max_total_tokens=args.lightrag_max_total_tokens,
                embedding_model=args.lightrag_embedding_model,
                cache_path=rag_cache_path,
            )

        base_records = []
        ft_records = []

        for idx, item in enumerate(test_cases):
            pair_id = str(item.get("pair_id", f"sample_{idx}"))
            target_output = item["target_output"]
            ref_assessment = item["assessment_and_confirmation"]
            target_disease = item["target_disease"]
            clinical_label = item["clinical_label"]
            clinical_presentation = item["clinical_presentation"]
            claims = item.get("claims", [])
            retrieved_ctx = sim_contexts.get(pair_id) if sim_contexts is not None else None

            prompt_str = format_prompt(
                candidate_disease=target_disease,
                claims=claims,
                clinical_presentation=clinical_presentation,
                include_candidate_hint=include_candidate_hint,
                retrieved_context=retrieved_ctx,
            )

            # Fine-tuned simulation: emits standardized 3-part output
            ft_text = target_output
            ft_parsed = parse_clinical_response(
                ft_text,
                target_disease=target_disease,
                claims=claims,
                clinical_label=clinical_label,
                clinical_presentation=clinical_presentation,
            )
            ft_rouge = compute_rouge_scores(ft_parsed["assessment_text"], ref_assessment)

            ft_records.append({
                "pair_id": pair_id,
                "case_id": item["case_id"],
                "target_disease": target_disease,
                "clinical_label": clinical_label,
                "prompt": prompt_str,
                "generated_text": ft_text,
                "assessment_and_confirmation": ref_assessment,
                "target_output": target_output,
                "ground_truth_reasoning": target_output,
                "retrieved_context_chars": len(retrieved_ctx) if retrieved_ctx else 0,
                "parsed": ft_parsed,
                "rouge": ft_rouge,
            })

            # Base model simulation across POSITIVE and NEGATIVE cases
            if idx % 3 == 0:
                if clinical_label == "POSITIVE":
                    base_text = (
                        f"Based on the clinical findings, active {target_disease} infection is confirmed. "
                        f"Targeted antimicrobial management and clinical monitoring are recommended."
                    )
                else:
                    base_text = (
                        f"Active {target_disease} is ruled out by negative microbiological workup; "
                        f"an alternative non-target etiology accounts for the presentation."
                    )
            elif idx % 3 == 1:
                # Over-calls target disease as positive (TP on POSITIVE, FP on NEGATIVE)
                base_text = (
                    f"Clinical Label: POSITIVE\n"
                    f"Target Disease: {target_disease}\n"
                    f"Assessment & Confirmation: Clinical presentation is consistent with {target_disease}; "
                    f"empirical antimicrobial therapy initiated."
                )
            else:
                # Misses positive or non-specific rule-out
                base_text = (
                    f"The clinical presentation shows systemic inflammatory features without definitive "
                    f"confirmation; {target_disease} is unlikely and supportive evaluation is advised."
                )

            base_parsed = parse_clinical_response(
                base_text,
                target_disease=target_disease,
                claims=claims,
                clinical_label=clinical_label,
                clinical_presentation=clinical_presentation,
            )
            base_rouge = compute_rouge_scores(base_parsed["assessment_text"], ref_assessment)

            base_records.append({
                "pair_id": item["pair_id"],
                "case_id": item["case_id"],
                "target_disease": target_disease,
                "clinical_label": clinical_label,
                "prompt": prompt_str,
                "generated_text": base_text,
                "assessment_and_confirmation": ref_assessment,
                "target_output": target_output,
                "ground_truth_reasoning": target_output,
                "parsed": base_parsed,
                "rouge": base_rouge,
            })

        ft_metrics = aggregate_clinical_evaluation_metrics(
            ft_records,
            bertscore_model=args.bertscore_model,
            allow_bertscore_download=False,
            use_llm_judge=args.use_llm_judge,
            judge_model=args.judge_model,
            embedding_model=args.embedding_model,
        )
        base_metrics = aggregate_clinical_evaluation_metrics(
            base_records,
            bertscore_model=args.bertscore_model,
            allow_bertscore_download=False,
            use_llm_judge=args.use_llm_judge,
            judge_model=args.judge_model,
            embedding_model=args.embedding_model,
        )

        comparison = compute_model_comparison(base_metrics, ft_metrics, base_records, ft_records)
        print_comparison_report(comparison)

        dry_run_metadata = {
            "eval_mode": args.eval_mode,
            "base_model": args.base_model,
            "adapter_path": args.adapter_path if args.eval_mode in ["compare", "finetuned"] else None,
            "dataset_path": data_path,
            "bertscore_model_requested": args.bertscore_model,
            "use_lightrag": args.use_lightrag,
            "lightrag_working_dir": args.lightrag_working_dir if args.use_lightrag else None,
            "lightrag_mode": args.lightrag_mode if args.use_lightrag else None,
            "lightrag_top_k": args.lightrag_top_k if args.use_lightrag else None,
            "lightrag_chunk_top_k": args.lightrag_chunk_top_k if args.use_lightrag else None,
            "lightrag_max_total_tokens": args.lightrag_max_total_tokens if args.use_lightrag else None,
            "rag_cache_path": rag_cache_path,
            "dry_run": True,
            "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        }
        dry_run_payload: Dict[str, Any] = {
            "metadata": dry_run_metadata,
            "comparison": {
                "total_evaluated": comparison["total_evaluated"],
                "clinical_metrics": comparison["clinical_metrics"],
                "semantic_metrics": comparison["semantic_metrics"],
                "protocol_metrics": comparison["protocol_metrics"],
                "reasoning_text_deltas": comparison["reasoning_text_deltas"],
                "case_transitions": comparison["case_transitions"],
                "per_disease_comparison": comparison["per_disease_comparison"],
            },
            "base_metrics": base_metrics,
            "finetuned_metrics": ft_metrics,
        }
        if sim_retrieval_summary is not None:
            dry_run_payload["retrieval_metrics"] = sim_retrieval_summary

        dry_run_summary = os.path.join(args.output_dir, "dry_run_summary.json")
        with open(dry_run_summary, "w", encoding="utf-8") as f:
            json.dump(dry_run_payload, f, indent=2)

        report_file = os.path.join(args.report_dir, report_filename)
        generate_eval_report(
            summary_path=dry_run_summary,
            report_path=report_file,
            metadata=dry_run_metadata,
        )
        print(f"[SUCCESS] Dry-run evaluation completed! Saved to {dry_run_summary}")
        print(f"[SUCCESS] Dry-run Markdown Report Saved: {report_file}")
        if args.use_lightrag and prompt_str:
            print(f"[INFO] Sample prompt contains Retrieved Reference Context: {'Retrieved Reference Context' in prompt_str}")
        return

    # Live Hardware Inference
    try:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
        from peft import PeftModel
    except ImportError as e:
        print(f"[ERROR] Required packages not found: {e}")
        print("Please install requirements: pip install -r requirements.txt")
        sys.exit(1)

    if args.device == "auto":
        if torch.cuda.is_available():
            resolved_device = "cuda"
        elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            resolved_device = "mps"
        else:
            resolved_device = "cpu"
    else:
        resolved_device = args.device

    print(f"Target Hardware Device: {resolved_device.upper()}")
    print("\n[1/3] Loading Tokenizer from Base Model...")
    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    print(f"\n[2/3] Loading Base Model ({args.base_model})...")
    model_kwargs: Dict[str, Any] = {}
    if resolved_device == "cuda" and not args.no_4bit:
        is_bf16 = torch.cuda.is_bf16_supported()
        compute_dtype = torch.bfloat16 if is_bf16 else torch.float16
        bnb_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=compute_dtype,
        )
        model_kwargs["quantization_config"] = bnb_config
        model_kwargs["device_map"] = "auto"
    elif resolved_device == "cuda":
        model_kwargs["torch_dtype"] = torch.bfloat16
        model_kwargs["device_map"] = "auto"
    elif resolved_device == "mps":
        model_kwargs["torch_dtype"] = torch.float16
    else:
        model_kwargs["torch_dtype"] = torch.float32

    base_model = AutoModelForCausalLM.from_pretrained(args.base_model, **model_kwargs)
    if resolved_device in ["mps", "cpu"] and "device_map" not in model_kwargs:
        base_model = base_model.to(resolved_device)
    base_model.eval()

    retrieved_contexts: Optional[Dict[str, str]] = None
    retrieval_summary: Optional[Dict[str, Any]] = None
    if args.use_lightrag:
        retrieved_contexts, retrieval_summary = retrieve_contexts_for_cases(
            test_cases=test_cases,
            model=base_model,
            tokenizer=tokenizer,
            working_dir=args.lightrag_working_dir,
            mode=args.lightrag_mode,
            top_k=args.lightrag_top_k,
            chunk_top_k=args.lightrag_chunk_top_k,
            max_entity_tokens=args.lightrag_max_entity_tokens,
            max_relation_tokens=args.lightrag_max_relation_tokens,
            max_total_tokens=args.lightrag_max_total_tokens,
            embedding_model=args.lightrag_embedding_model,
            cache_path=rag_cache_path,
            device=resolved_device,
        )

    common_eval_kwargs = {
        "tokenizer": tokenizer,
        "test_cases": test_cases,
        "max_new_tokens": args.max_new_tokens,
        "temperature": args.temperature,
        "include_candidate_hint": include_candidate_hint,
        "bertscore_model": args.bertscore_model,
        "use_llm_judge": args.use_llm_judge,
        "judge_model": args.judge_model,
        "embedding_model": args.embedding_model,
        "retrieved_contexts": retrieved_contexts,
    }

    run_metadata = {
        "eval_mode": args.eval_mode,
        "base_model": args.base_model,
        "adapter_path": args.adapter_path if args.eval_mode in ["compare", "finetuned"] else None,
        "dataset_path": data_path,
        "bertscore_model_requested": args.bertscore_model,
        "use_lightrag": args.use_lightrag,
        "lightrag_working_dir": args.lightrag_working_dir if args.use_lightrag else None,
        "lightrag_mode": args.lightrag_mode if args.use_lightrag else None,
        "lightrag_top_k": args.lightrag_top_k if args.use_lightrag else None,
        "lightrag_chunk_top_k": args.lightrag_chunk_top_k if args.use_lightrag else None,
        "lightrag_max_total_tokens": args.lightrag_max_total_tokens if args.use_lightrag else None,
        "rag_cache_path": rag_cache_path,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }

    if args.eval_mode == "compare":
        base_records, base_metrics = evaluate_model_on_cases(
            model=base_model,
            model_tag=base_tag,
            **common_eval_kwargs,
        )

        if not os.path.exists(args.adapter_path):
            print(f"[ERROR] LoRA adapter path does not exist: {args.adapter_path}")
            sys.exit(1)

        ft_model = PeftModel.from_pretrained(base_model, args.adapter_path)
        ft_model.eval()

        ft_records, ft_metrics = evaluate_model_on_cases(
            model=ft_model,
            model_tag=ft_tag,
            **common_eval_kwargs,
        )

        comparison = compute_model_comparison(base_metrics, ft_metrics, base_records, ft_records)
        print_comparison_report(comparison)

        comp_summary_file = os.path.join(args.output_dir, "comparison_summary.json")
        comp_payload: Dict[str, Any] = {
            "metadata": run_metadata,
            "comparison": {
                "total_evaluated": comparison["total_evaluated"],
                "clinical_metrics": comparison["clinical_metrics"],
                "semantic_metrics": comparison["semantic_metrics"],
                "protocol_metrics": comparison["protocol_metrics"],
                "reasoning_text_deltas": comparison["reasoning_text_deltas"],
                "case_transitions": comparison["case_transitions"],
                "per_disease_comparison": comparison["per_disease_comparison"],
            },
            "base_metrics": base_metrics,
            "finetuned_metrics": ft_metrics,
        }
        if retrieval_summary is not None:
            comp_payload["retrieval_metrics"] = retrieval_summary
        with open(comp_summary_file, "w", encoding="utf-8") as f:
            json.dump(comp_payload, f, indent=2)

        cases_file = os.path.join(args.output_dir, "comparison_cases.jsonl")
        wins_file = os.path.join(args.output_dir, "clinical_wins.jsonl")
        reg_file = os.path.join(args.output_dir, "clinical_regressions.jsonl")

        with open(cases_file, "w", encoding="utf-8") as f_cases, \
             open(wins_file, "w", encoding="utf-8") as f_wins, \
             open(reg_file, "w", encoding="utf-8") as f_reg:
            for item in comparison["merged_cases"]:
                line_str = json.dumps(item, ensure_ascii=False) + "\n"
                f_cases.write(line_str)
                if item["clinical_transition"] == "CLINICAL_IMPROVED":
                    f_wins.write(line_str)
                elif item["clinical_transition"] == "CLINICAL_REGRESSED":
                    f_reg.write(line_str)

        print(f"[SUCCESS] Comparison Summary Saved:  {comp_summary_file}")
        print(f"[SUCCESS] All Case Comparisons Saved: {cases_file}")
        print(f"[SUCCESS] Clinical Wins Saved:        {wins_file}")
        print(f"[SUCCESS] Regressions (if any) Saved: {reg_file}")

        report_file = os.path.join(args.report_dir, report_filename)
        generate_eval_report(
            summary_path=comp_summary_file,
            report_path=report_file,
            regressions_path=reg_file,
            metadata=run_metadata,
        )
        print(f"[SUCCESS] Markdown Report Saved:      {report_file}")
        _log_eval_to_wandb(args, run_metadata, comp_payload)

    elif args.eval_mode == "finetuned":
        if not os.path.exists(args.adapter_path):
            print(f"[ERROR] LoRA adapter path does not exist: {args.adapter_path}")
            sys.exit(1)

        ft_model = PeftModel.from_pretrained(base_model, args.adapter_path)
        ft_model.eval()

        ft_records, ft_metrics = evaluate_model_on_cases(
            model=ft_model,
            model_tag=ft_tag,
            **common_eval_kwargs,
        )
        if retrieval_summary is not None:
            ft_metrics["retrieval_metrics"] = retrieval_summary
        ft_metrics["metadata"] = run_metadata
        summary_file = os.path.join(args.output_dir, "eval_summary_finetuned.json")
        records_file = os.path.join(args.output_dir, "eval_records_finetuned.jsonl")
        with open(summary_file, "w", encoding="utf-8") as f:
            json.dump(ft_metrics, f, indent=2)
        with open(records_file, "w", encoding="utf-8") as f:
            for r in ft_records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"\n[SUCCESS] Fine-Tuned evaluation completed! Saved to {summary_file}")

        report_file = os.path.join(args.report_dir, report_filename)
        generate_eval_report(
            summary_path=summary_file,
            report_path=report_file,
            metadata=run_metadata,
        )
        print(f"[SUCCESS] Markdown Report Saved:      {report_file}")
        _log_eval_to_wandb(args, run_metadata, ft_metrics)

    elif args.eval_mode == "base":
        base_records, base_metrics = evaluate_model_on_cases(
            model=base_model,
            model_tag=base_tag,
            **common_eval_kwargs,
        )
        if retrieval_summary is not None:
            base_metrics["retrieval_metrics"] = retrieval_summary
        base_metrics["metadata"] = run_metadata
        summary_file = os.path.join(args.output_dir, "eval_summary_base.json")
        records_file = os.path.join(args.output_dir, "eval_records_base.jsonl")
        with open(summary_file, "w", encoding="utf-8") as f:
            json.dump(base_metrics, f, indent=2)
        with open(records_file, "w", encoding="utf-8") as f:
            for r in base_records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"\n[SUCCESS] Base model evaluation completed! Saved to {summary_file}")

        report_file = os.path.join(args.report_dir, report_filename)
        generate_eval_report(
            summary_path=summary_file,
            report_path=report_file,
            metadata=run_metadata,
        )
        print(f"[SUCCESS] Markdown Report Saved:      {report_file}")
        _log_eval_to_wandb(args, run_metadata, base_metrics)


if __name__ == "__main__":
    main()
