"""
stage2_diagnosis.py: VPD-aligned multi-label disease prediction using independent
binary Snorkel LabelModels directly on scispaCy + MedSpaCy extracted cases.

Architecture:
  - Direct consumption of entity_extractor.py JSONL (no Stage 1 verification needed).
  - 9 orthogonal, protocol-aligned Labeling Functions per disease (cardinality=2):
      Positive (+1 / ABSTAIN) — Valid Positive Diagnosis (VPD) evidence only (no E3 bloat):
        1. E1 confirmatory labs (text, relational affirmation, dynamic titers)
        2. E2 strong serology / diagnostic algorithms
        3. Grounded UMLS CUI lab confirmation (from scispaCy + MedSpaCy affirmed current patient)
        4. Explicit confirmed diagnosis phrasing (guarded against negation/differential/homonym)
      Negative (0 / ABSTAIN) — Protocol Failure Flags (E0, F1-F5):
        5. E0 explicit negative lab / ruled out (text + MedSpaCy negated entities)
        6. F1/F5 lexical homonyms, vaccination & discourse-only context
        7. F2 document scope (aggregate cohorts, case series, reviews, non-human cases)
        8. F3/F4 historical, family-member, or differential-only mentions (MedSpaCy + text)
        9. Alternative confirmed non-target diagnosis
"""
import argparse
import json
import os
import re
import sys

os.environ["KMP_DUPLICATE_LIB_OK"] = "True"
os.environ["PYTHONWARNINGS"] = "ignore:resource_tracker:UserWarning"

# Compatibility patch for macOS Python 3.10 multiprocessing resource_tracker warning
try:
    import multiprocessing.resource_tracker
    _orig_register = multiprocessing.resource_tracker.register

    def _safe_register(name, rtype):
        if rtype == "semaphore":
            return
        return _orig_register(name, rtype)

    multiprocessing.resource_tracker.register = _safe_register
except Exception:
    pass

import numpy as np
import pandas as pd

try:
    from snorkel.labeling import labeling_function, PandasLFApplier
    from snorkel.labeling.model import LabelModel, MajorityLabelVoter
    SNORKEL_AVAILABLE = True
except ImportError as e:
    SNORKEL_AVAILABLE = False
    print(f"WARNING: Snorkel failed to import: {e}")

    def labeling_function(name=None):
        def decorator(f):
            return f
        return decorator

    PandasLFApplier = None
    LabelModel = None
    MajorityLabelVoter = None

from schemas import BinaryDiseaseLabel
from clinical_knowledge import (
    DISEASES,
    DISEASE_LAB_CUIS,
    DISEASE_E1_LABS,
    DISEASE_E2_SEROLOGY,
    DISEASE_EXCLUSIONS_LAB,
    DISEASE_HOMONYMS,
    DISEASE_ORGANISMS,
    GENERIC_AND_SPURIOUS_CUI_BLACKLIST,
    COHORT_AND_AGGREGATE_PATTERNS,
    SINGLE_PATIENT_ANCHOR_PATTERNS,
    NON_HUMAN_PATTERNS,
    CONCLUDING_DIAGNOSIS_PATTERNS,
    COMMON_NON_TARGET_DISEASE_TERMS,
    GENERIC_COMPLICATION_BLACKLIST,
    is_valid_relational_affirmation,
    is_valid_e2_relational_affirmation,
    parse_brucellosis_titer,
    parse_leptospirosis_titer,
    parse_leishmaniasis_titer,
)

# Precompiled global regex patterns
COMPILED_COHORT_PATTERNS = [re.compile(p, re.IGNORECASE) for p in COHORT_AND_AGGREGATE_PATTERNS]
COMPILED_NON_HUMAN_PATTERNS = [re.compile(p, re.IGNORECASE) for p in NON_HUMAN_PATTERNS]
COMPILED_SINGLE_PATIENT_ANCHOR = re.compile(SINGLE_PATIENT_ANCHOR_PATTERNS[0], re.IGNORECASE)
COMPILED_CONCLUDING_DIAGNOSIS_PATTERNS = [re.compile(p, re.IGNORECASE) for p in CONCLUDING_DIAGNOSIS_PATTERNS]


# ═══════════════════════════════════════════════════════════════════════════════
#  Shared Clinical Predicate Helpers (Single Source of Truth for LFs & Gate)
# ═══════════════════════════════════════════════════════════════════════════════

# change if text span in the entities extraction match with targets lists
def _span_match(spans: list, targets: list) -> bool:
    if not targets or not spans:
        return False
    for span in spans:
        s_lower = str(span).lower()
        for target in targets:
            if target in s_lower:
                return True
    return False

# check if the text contains elements in the targets lists
def _text_contains(text: str, targets: list) -> bool:
    if not text or not targets:
        return False
    t_lower = str(text).lower()
    for target in targets:
        if target in t_lower:
            return True
    return False

# check for matching regex in the text
def _regex_matches(text: str, compiled_patterns: list) -> bool:
    if not text or not compiled_patterns:
        return False
    for p in compiled_patterns:
        if p.search(text):
            return True
    return False

# get a list of disease term from a specific disease
def _disease_terms(disease_name: str) -> list:
    d_clean = disease_name.lower().replace("_", " ").replace("-", " ")
    orgs = DISEASE_ORGANISMS.get(disease_name, [d_clean])
    terms = [d_clean] + [o.lower() for o in orgs if o]
    return list(dict.fromkeys(terms)) # this is for removing duplicates


def is_out_of_scope(case_text: str, title_text: str) -> bool:
    """Protocol Steps 1 & 2 (F2): Detect aggregate cohorts, case series, reviews, and non-human cases."""
    combined = f"{title_text}. {case_text}" if title_text else case_text
    if not combined:
        return False

    is_single = bool(COMPILED_SINGLE_PATIENT_ANCHOR.search(case_text[:300]))
    is_cohort = (not is_single) and _regex_matches(combined, COMPILED_COHORT_PATTERNS)

    is_animal = _regex_matches(combined, COMPILED_NON_HUMAN_PATTERNS)
    if is_animal and "canine" in combined and any(t in combined for t in ["tooth", "teeth", "incisor", "fossa"]):
        is_animal = any(
            p.search(combined)
            for p in COMPILED_NON_HUMAN_PATTERNS
            if p.pattern != r"\bcanine\b"
        )

    if (
        is_animal
        and any(t in combined for t in ["bite", "bitten", "scratch", "cows were tested"])
        and any(h in combined for h in ["girl", "boy", "man", "woman", "child", "infant", "patient"])
    ):
        is_animal = any(
            p.search(combined)
            for p in COMPILED_NON_HUMAN_PATTERNS
            if p.pattern not in (
                r"\b(in|of)\s+a\s+(cat|dog|feline|canine|alpaca|cria|tiger|ferret)\b",
                r"\bcows were\b",
            )
        )

    return is_cohort or is_animal


def is_disease_explicitly_negated(text: str, disease_name: str) -> bool:
    """Check if narrative text explicitly contradicts or rules out this specific disease."""
    if not text:
        return False
    t_lower = text.lower()
    for org in _disease_terms(disease_name):
        org_esc = re.escape(org)
        patterns = [
            rf"\b(negative|nonreactive|non-reactive|sterile)\s+(for|in)\s+[^.\n]{{0,15}}\b{org_esc}\b",
            rf"\b(no evidence of|no growth of|tested negative for|discarded|ruled out)\s+[^.\n]{{0,15}}\b{org_esc}\b",
            rf"\b{org_esc}\b\s+(was|were|tested|proved)\s+(negative|ruled out|discarded|excluded|nonreactive)\b",
            rf"\b{org_esc}\s+(negative|nonreactive|non-reactive)\b",
            rf"\bdid not belong to the {org_esc}\b",
        ]
        for p in patterns:
            if re.search(p, t_lower):
                return True
    return False


def has_e1_evidence(x, disease_name: str) -> bool:
    """E1: Confirmatory molecular/culture/microscopy lab evidence (text, relational, or dynamic titer)."""
    e1_labs = DISEASE_E1_LABS.get(disease_name, [])
    case_text = getattr(x, "case_presentation", "")
    title_text = getattr(x, "title", "")
    affirmed_spans = getattr(x, "affirmed_spans", [])
    combined = f"{title_text}. {case_text}" if title_text else case_text

    if _span_match(affirmed_spans, e1_labs) or _text_contains(case_text, e1_labs):
        return True
    if is_valid_relational_affirmation(combined, disease_name):
        return True
    if disease_name == "Leptospirosis" and parse_leptospirosis_titer(case_text, 400):
        return True
    return False


def has_e2_evidence(x, disease_name: str) -> bool:
    """E2: Disease-specific strong serology or diagnostic algorithm evidence."""
    e2_serology = DISEASE_E2_SEROLOGY.get(disease_name, [])
    case_text = getattr(x, "case_presentation", "")
    title_text = getattr(x, "title", "")
    affirmed_spans = getattr(x, "affirmed_spans", [])
    combined = f"{title_text}. {case_text}" if title_text else case_text

    if _span_match(affirmed_spans, e2_serology) or _text_contains(case_text, e2_serology):
        return True
    if is_valid_e2_relational_affirmation(combined, disease_name):
        return True
    if disease_name == "Brucellosis" and parse_brucellosis_titer(case_text):
        return True
    if disease_name == "Leptospirosis" and parse_leptospirosis_titer(case_text, 100):
        return True
    if disease_name == "Leishmaniasis" and parse_leishmaniasis_titer(case_text, 800):
        return True
    return False


def has_grounded_cui_evidence(x, disease_name: str) -> bool:
    """Grounded UMLS CUI match for disease-specific labs (from scispaCy + MedSpaCy)."""
    lt_cuis = DISEASE_LAB_CUIS.get(disease_name, set())
    affirmed_cuis = getattr(x, "affirmed_cuis", set())
    return bool(affirmed_cuis & lt_cuis)


def has_homonym_or_discourse(case_text: str, title_text: str, disease_name: str) -> bool:
    """F1/F5: Lexical homonyms, vaccination AEs, and epidemiological/discourse-only mentions."""
    homonyms = DISEASE_HOMONYMS.get(disease_name, [])
    if not homonyms:
        return False
    combined = f"{title_text}. {case_text}" if title_text else case_text
    return _text_contains(combined, homonyms)


def has_e0_negation(x, disease_name: str) -> bool:
    """E0: Explicit negative laboratory test or explicit clinical rule-out (text + MedSpaCy)."""
    exc_labs = DISEASE_EXCLUSIONS_LAB.get(disease_name, [])
    case_text = getattr(x, "case_presentation", "")
    title_text = getattr(x, "title", "")
    combined = f"{title_text}. {case_text}" if title_text else case_text
    affirmed_spans = getattr(x, "affirmed_spans", [])
    negated_spans = getattr(x, "negated_spans", [])

    if _text_contains(case_text, exc_labs) or _span_match(affirmed_spans, exc_labs):
        return True
    if is_disease_explicitly_negated(combined, disease_name):
        return True

    # MedSpaCy-negated entity matching this disease/organism
    d_terms = _disease_terms(disease_name)
    if _span_match(negated_spans, d_terms):
        return True

    return False


def has_explicit_confirmed_dx(x, disease_name: str) -> bool:
    """
    Explicit clinician confirmation in title or concluding narrative
    (guarded against out-of-scope, homonyms, and explicit negation).
    """
    case_text = getattr(x, "case_presentation", "")
    title_text = getattr(x, "title", "")
    if is_out_of_scope(case_text, title_text):
        return False
    if has_homonym_or_discourse(case_text, title_text, disease_name):
        return False
    if has_e0_negation(x, disease_name):
        return False

    d_terms = _disease_terms(disease_name)
    tail_text = case_text[-800:].lower() if len(case_text) > 800 else case_text.lower()
    title_lower = title_text.lower()

    # 1. Concluding diagnostic frames explicitly naming this disease
    for pattern in COMPILED_CONCLUDING_DIAGNOSIS_PATTERNS:
        for match in pattern.finditer(tail_text):
            groups = [g for g in match.groups() if g and len(g.strip()) >= 3]
            if groups:
                extracted = groups[-1].strip().lower()
                if any(term in extracted for term in d_terms):
                    return True

    # 2. Explicit affirmation phrases in title or concluding narrative (no bare "case of")
    for term in d_terms:
        if len(term) < 4:
            continue
        t_esc = re.escape(term)
        if re.search(
            rf"\b(diagnosed with|confirmed diagnosis of|definitive diagnosis of|confirmed)\s+(?:acute\s+|severe\s+|pulmonary\s+|visceral\s+|cutaneous\s+|cerebral\s+)?{t_esc}\b",
            f"{title_lower}. {tail_text}",
        ):
            return True

    return False


def has_temporal_or_differential_only(x, disease_name: str) -> bool:
    """
    F3/F4: Disease appears only as historical, family-member, or suspected/differential
    (via MedSpaCy context or explicit text patterns), without E1/E2 confirmation.
    """
    case_text = getattr(x, "case_presentation", "")
    non_active_spans = getattr(x, "non_active_spans", [])
    affirmed_spans = getattr(x, "affirmed_spans", [])
    d_terms = _disease_terms(disease_name)

    # MedSpaCy signal: disease is mentioned ONLY in historical/family/suspected spans, never affirmed current patient
    if _span_match(non_active_spans, d_terms) and not _span_match(affirmed_spans, d_terms):
        return True

    # Explicit text-level historical / differential / family framing
    for term in d_terms:
        if len(term) < 4:
            continue
        t_esc = re.escape(term)
        if re.search(
            rf"\b(history of|past history of|previous|childhood|differential diagnosis[^\.\n]{{0,30}}|suspected|considered|mother had|father had|family history of)\s+[^.\n]{{0,15}}\b{t_esc}\b",
            case_text,
        ):
            return True
    return False


def has_alternative_confirmed_dx(case_text: str, title_text: str, disease_name: str) -> bool:
    """Detect an explicit non-target confirmed diagnosis in title or concluding narrative."""
    tail_text = case_text[-600:].lower() if len(case_text) > 600 else case_text.lower() # take the last 600 chars from case text
    title_lower = title_text.lower()
    d_terms = _disease_terms(disease_name)
    in_title = any(term in title_lower for term in d_terms)

    for non_target in COMMON_NON_TARGET_DISEASE_TERMS:
        nt_pat = rf"\b{re.escape(non_target)}\b"
        if re.search(nt_pat, title_lower) or re.search(nt_pat, tail_text):
            if not any(term in non_target for term in d_terms):
                if in_title and not re.search(nt_pat, title_lower):
                    continue
                return True

    for pattern in COMPILED_CONCLUDING_DIAGNOSIS_PATTERNS:
        match = pattern.search(tail_text)
        if match:
            groups = [g for g in match.groups() if g and len(g.strip()) >= 3]
            if groups:
                extracted = groups[-1].strip().lower()
                if any(comp in extracted for comp in GENERIC_COMPLICATION_BLACKLIST):
                    continue
                if any(term in extracted for term in d_terms):
                    continue
                if in_title:
                    continue
                return True

    return False


# ═══════════════════════════════════════════════════════════════════════════════
#  Dynamic VPD-Aligned Labeling Function Factory (9 LFs per Disease)
# ═══════════════════════════════════════════════════════════════════════════════

def make_lfs_for_disease(disease_name: str) -> list:
    """
    Generate 9 orthogonal, VPD-aligned labeling functions per disease (cardinality=2):
      Positive (+1): E1 confirmatory lab, E2 strong serology, grounded UMLS CUI, explicit confirmed dx.
      Negative (0):  E0 negative lab, F1/F5 homonym/vaccine/discourse, F2 scope/cohort/animal,
                     F3/F4 historical/family/differential, alternative confirmed dx.
    """
    sanitized = disease_name.lower().replace("-", "_").replace(" ", "_")

    # ── Positive LFs (+1 / ABSTAIN) ───────────────────────────────────────────
    @labeling_function(name=f"lf_{sanitized}_e1_confirmatory_lab")
    def lf_e1_lab(x, d_name=disease_name):
        if has_e1_evidence(x, d_name):
            return BinaryDiseaseLabel.POSITIVE
        return BinaryDiseaseLabel.ABSTAIN

    @labeling_function(name=f"lf_{sanitized}_e2_strong_serology")
    def lf_e2_serology(x, d_name=disease_name):
        if has_e2_evidence(x, d_name):
            return BinaryDiseaseLabel.POSITIVE
        return BinaryDiseaseLabel.ABSTAIN

    @labeling_function(name=f"lf_{sanitized}_grounded_cui")
    def lf_grounded_cui(x, d_name=disease_name):
        if has_grounded_cui_evidence(x, d_name):
            return BinaryDiseaseLabel.POSITIVE
        return BinaryDiseaseLabel.ABSTAIN

    @labeling_function(name=f"lf_{sanitized}_explicit_confirmed_dx")
    def lf_explicit_dx(x, d_name=disease_name):
        if has_explicit_confirmed_dx(x, d_name):
            return BinaryDiseaseLabel.POSITIVE
        return BinaryDiseaseLabel.ABSTAIN

    # ── Negative LFs (0 / ABSTAIN) ────────────────────────────────────────────
    @labeling_function(name=f"lf_{sanitized}_neg_e0_lab")
    def lf_neg_e0_lab(x, d_name=disease_name):
        if has_e1_evidence(x, d_name):
            return BinaryDiseaseLabel.ABSTAIN
        if has_e0_negation(x, d_name):
            return BinaryDiseaseLabel.NEGATIVE
        return BinaryDiseaseLabel.ABSTAIN

    @labeling_function(name=f"lf_{sanitized}_neg_homonym_discourse")
    def lf_neg_homonym(x, d_name=disease_name):
        if has_e1_evidence(x, d_name):
            return BinaryDiseaseLabel.ABSTAIN
        if has_homonym_or_discourse(
            getattr(x, "case_presentation", ""),
            getattr(x, "title", ""),
            d_name,
        ):
            return BinaryDiseaseLabel.NEGATIVE
        return BinaryDiseaseLabel.ABSTAIN

    @labeling_function(name=f"lf_{sanitized}_neg_scope_cohort_animal")
    def lf_neg_scope(x):
        if is_out_of_scope(
            getattr(x, "case_presentation", ""),
            getattr(x, "title", ""),
        ):
            return BinaryDiseaseLabel.NEGATIVE
        return BinaryDiseaseLabel.ABSTAIN

    @labeling_function(name=f"lf_{sanitized}_neg_temporal_diff")
    def lf_neg_temporal_diff(x, d_name=disease_name):
        if has_e1_evidence(x, d_name) or has_e2_evidence(x, d_name):
            return BinaryDiseaseLabel.ABSTAIN
        if has_temporal_or_differential_only(x, d_name):
            return BinaryDiseaseLabel.NEGATIVE
        return BinaryDiseaseLabel.ABSTAIN

    @labeling_function(name=f"lf_{sanitized}_neg_alternative_dx")
    def lf_neg_alt_dx(x, d_name=disease_name):
        if has_e1_evidence(x, d_name):
            return BinaryDiseaseLabel.ABSTAIN
        if has_alternative_confirmed_dx(
            getattr(x, "case_presentation", ""),
            getattr(x, "title", ""),
            d_name,
        ):
            return BinaryDiseaseLabel.NEGATIVE
        return BinaryDiseaseLabel.ABSTAIN

    return [
        lf_e1_lab,
        lf_e2_serology,
        lf_grounded_cui,
        lf_explicit_dx,
        lf_neg_e0_lab,
        lf_neg_homonym,
        lf_neg_scope,
        lf_neg_temporal_diff,
        lf_neg_alt_dx,
    ]


DISEASE_LFS = {disease: make_lfs_for_disease(disease) for disease in DISEASES.keys()}


# ═══════════════════════════════════════════════════════════════════════════════
#  Model Training & Prediction
# ═══════════════════════════════════════════════════════════════════════════════

def build_disease_model(df_patients: pd.DataFrame, lfs: list, disease_name: str) -> tuple:
    """
    Train an independent binary Snorkel LabelModel for a single disease.
    Returns (P(POSITIVE) array, L_matrix).
    """
    applier = PandasLFApplier(lfs=lfs)
    L_train = applier.apply(df=df_patients)

    non_abstain = (L_train != -1).sum()
    if non_abstain == 0:
        print(f"  [{disease_name}] WARNING: All LFs abstained. Returning 0.0 for all cases.")
        return np.zeros(len(df_patients)), L_train

    try:
        model = LabelModel(cardinality=2, verbose=False)
        model.fit(L_train=L_train, n_epochs=500, seed=42)
        probs = model.predict_proba(L_train)
        print(f"  [{disease_name}] LabelModel trained successfully.")
    except Exception as e:
        print(f"  [{disease_name}] LabelModel failed ({e}), falling back to MajorityLabelVoter.")
        voter = MajorityLabelVoter(cardinality=2)
        probs = voter.predict_proba(L_train)

    return probs[:, 1], L_train


def _classify_label(prob: float, pos_threshold: float = 0.60, neg_threshold: float = 0.40) -> str:
    if prob >= pos_threshold:
        return "POSITIVE"
    elif prob <= neg_threshold:
        return "NEGATIVE"
    return "UNCERTAIN"


def build_patient_dataframe(raw_data: list) -> pd.DataFrame:
    """
    Build the patient DataFrame directly from scispaCy + MedSpaCy extracted JSONL records.
    """
    patient_cases = []
    for case in raw_data:
        affirmed_cuis = set()
        affirmed_spans = []
        negated_spans = []
        non_active_spans = []

        for ent in case.get("clinical_entities", []):
            assertion = (ent.get("assertion") or "affirmed").lower()
            temporality = (ent.get("temporality") or "current").lower()
            experiencer = (ent.get("experiencer") or "patient").lower()
            span = (ent.get("text_span") or "").strip().lower()

            ont = ent.get("ontology_mapping") or {}
            cui = ont.get("umls_cui")
            std_name = (ont.get("standard_name") or "").strip().lower()

            names = [n for n in (span, std_name) if n]

            if assertion == "negated":
                negated_spans.extend(names)
            elif temporality != "current" or experiencer != "patient" or assertion == "suspected":
                non_active_spans.extend(names)
            else:
                affirmed_spans.extend(names)
                if cui and cui not in GENERIC_AND_SPURIOUS_CUI_BLACKLIST:
                    affirmed_cuis.add(cui)

        patient_cases.append({
            "case_id": case["case_id"],
            "affirmed_cuis": affirmed_cuis,
            "affirmed_spans": affirmed_spans,
            "negated_spans": negated_spans,
            "non_active_spans": non_active_spans,
            "case_presentation": str(case.get("case_presentation") or "").lower(),
            "title": str(case.get("title") or "").lower(),
        })

    return pd.DataFrame(patient_cases)


def run_stage2_multilabel_diagnosis(
    raw_data: list,
    pos_threshold: float = 0.60,
    neg_threshold: float = 0.40,
) -> tuple:
    if not SNORKEL_AVAILABLE:
        print("Snorkel not available. Cannot run Stage 2.")
        return pd.DataFrame(), {}

    df_patients = build_patient_dataframe(raw_data)

    print(f"\n{'='*65}")
    print("  STAGE 2: VPD-ALIGNED MULTI-LABEL DISEASE PREDICTION")
    print(f"  Patients: {len(df_patients)} | Threshold: POSITIVE >= {pos_threshold}, NEGATIVE <= {neg_threshold}")
    print(f"{'='*65}\n")

    L_matrices = {}
    for disease_name, lfs in DISEASE_LFS.items():
        print(f"Training {disease_name} binary classifier...")
        probs, L_matrix = build_disease_model(df_patients, lfs, disease_name)
        L_matrices[disease_name] = L_matrix

        col_name = disease_name.lower().replace("-", "_").replace(" ", "_")
        df_patients[f"p_{col_name}"] = probs
        df_patients[f"{col_name}_label"] = df_patients[f"p_{col_name}"].apply(
            lambda p: _classify_label(p, pos_threshold, neg_threshold)
        )

    def _get_top_disease(row):
        case_text = row["case_presentation"]
        title_text = row["title"]

        # Protocol Steps 1 & 2 (F2): Global document scope gate
        if is_out_of_scope(case_text, title_text):
            return "UNKNOWN (Insufficient Evidence)"

        candidate_scores = []
        for d in DISEASES.keys():
            col = d.lower().replace("-", "_").replace(" ", "_")
            p = float(row[f"p_{col}"])
            if p < 0.50:
                continue

            has_e1 = has_e1_evidence(row, d)
            has_cui = has_grounded_cui_evidence(row, d)
            has_e2 = has_e2_evidence(row, d)
            has_dx = has_explicit_confirmed_dx(row, d)

            # Hard VPD exclusions when no E1 confirmatory lab overrides them
            if not has_e1:
                if has_e0_negation(row, d):
                    continue
                if has_homonym_or_discourse(case_text, title_text, d):
                    continue

            # Step 11 VPD requirement: must have E1, E2, explicit confirmed dx, or grounded CUI
            if not (has_e1 or has_e2 or has_dx or has_cui):
                continue

            d_terms = _disease_terms(d)
            in_title = any(term in title_text for term in d_terms)

            # Let Snorkel's calibrated probability drive ranking directly;
            # break near-ties (within 0.02) by title presence and VPD evidence strength.
            candidate_scores.append((
                d,
                round(p / 0.02) * 0.02,  # primary: Snorkel P(POSITIVE) (0.02 tie-band)
                1 if in_title else 0,    # tie-breaker 1: primary disease in title
                1 if has_e1 else 0,      # tie-breaker 2: E1 confirmatory lab
                1 if has_dx else 0,      # tie-breaker 3: explicit confirmed diagnosis
                1 if has_e2 else 0,      # tie-breaker 4: E2 strong serology
                p,                       # tie-breaker 5: exact Snorkel probability
            ))

        if not candidate_scores:
            return "UNKNOWN (Insufficient Evidence)"

        candidate_scores.sort(key=lambda item: item[1:], reverse=True)
        return candidate_scores[0][0]

    df_patients["predicted_disease"] = df_patients.apply(_get_top_disease, axis=1)
    return df_patients, L_matrices


# ═══════════════════════════════════════════════════════════════════════════════
#  Output Formatting & Saving
# ═══════════════════════════════════════════════════════════════════════════════

def save_diagnosis_outputs(
    df_patients: pd.DataFrame,
    report_file: str = "final_diagnosis_report.json",
    csv_file: str = "final_labels.csv",
):
    results = []
    for _, row in df_patients.iterrows():
        diagnoses = {}
        for disease_name in DISEASES.keys():
            col = disease_name.lower().replace("-", "_").replace(" ", "_")
            diagnoses[col] = {
                "probability": round(float(row[f"p_{col}"]), 4),
                "label": row[f"{col}_label"],
            }

        results.append({
            "case_id": row["case_id"],
            "predicted_disease": row["predicted_disease"],
            "diagnoses": diagnoses,
            "evidence_used": row["affirmed_spans"],
        })

    with open(report_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"\nSaved diagnosis report to {report_file}")

    cols = ["case_id", "predicted_disease"]
    for disease_name in DISEASES.keys():
        col = disease_name.lower().replace("-", "_").replace(" ", "_")
        cols.extend([f"p_{col}", f"{col}_label"])

    df_patients[cols].to_csv(csv_file, index=False)
    print(f"Saved tabular labels to {csv_file}")
    return results


# ═══════════════════════════════════════════════════════════════════════════════
#  CLI Entry Point
# ═══════════════════════════════════════════════════════════════════════════════

def main():
    default_input = (
        "extracted_cases_scispacy.jsonl"
        if os.path.exists("extracted_cases_scispacy.jsonl")
        else "extracted_cases_100per_disease.jsonl"
    )
    parser = argparse.ArgumentParser(
        description="Run VPD-aligned multi-label Snorkel disease prediction."
    )
    parser.add_argument(
        "--input",
        default=default_input,
        help="Input JSONL file produced by entity_extractor.py.",
    )
    parser.add_argument(
        "--pos-threshold",
        type=float,
        default=0.60,
        help="Probability threshold for POSITIVE label (default: 0.60).",
    )
    parser.add_argument(
        "--neg-threshold",
        type=float,
        default=0.40,
        help="Probability threshold for NEGATIVE label (default: 0.40).",
    )
    parser.add_argument(
        "--diagnostics",
        action="store_true",
        help="Print per-disease Snorkel LFAnalysis diagnostics.",
    )
    args = parser.parse_args()

    print(f"Loading patient cases from {args.input}...")
    with open(args.input, "r", encoding="utf-8") as f:
        raw_data = [json.loads(line) for line in f if line.strip()]
    print(f"Loaded {len(raw_data)} cases.")

    df_patients, L_matrices = run_stage2_multilabel_diagnosis(
        raw_data,
        pos_threshold=args.pos_threshold,
        neg_threshold=args.neg_threshold,
    )

    if not df_patients.empty:
        save_diagnosis_outputs(df_patients)
        if args.diagnostics:
            from evaluate_pipeline import print_lf_diagnostics
            print("\n" + "=" * 65)
            print("  STAGE 2 LABELING FUNCTION DIAGNOSTICS")
            print("=" * 65)
            for disease_name, lfs in DISEASE_LFS.items():
                print(f"\n--- {disease_name} LFs ---")
                print_lf_diagnostics(L_matrices[disease_name], lfs)

    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
