"""
entity_extractor.py: Clinical entity extraction pipeline using
scispaCy (NER + AbbreviationDetector + UMLS EntityLinker) + MedSpaCy (ConText).

Outputs JSONL matching schemas.ClinicalEntity directly for stage2_diagnosis.py.

Pipeline order:
  1. en_core_sci_scibert (or en_core_sci_lg): sentence splitting + biomedical NER
  2. abbreviation_detector: resolves inline PubMed acronyms (e.g., BPH, GBS, SAT)
  3. scispacy_linker (umls): maps spans to UMLS CUIs, canonical names, and TUIs
  4. medspacy_context (ConText): sets assertion, temporality, and experiencer
"""
from __future__ import annotations

import argparse
import json
import os
import warnings
from typing import Dict, Iterable, List, Optional

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "True")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
warnings.filterwarnings("ignore", category=UserWarning)

import spacy
import medspacy  # noqa: F401 - registers "medspacy_context" pipe factory
from medspacy.context import ConTextRule
from scispacy.abbreviation import AbbreviationDetector  # noqa: F401 - registers "abbreviation_detector"
from scispacy.linking import EntityLinker  # noqa: F401 - registers "scispacy_linker"

from schemas import ClinicalEntity


# ─── UMLS Semantic Type (TUI) -> Stage-2-Relevant Categories ───────────────
# Focused on the 3 categories that drive Stage 2 diagnosis (diseases, symptoms,
# and confirmatory labs/pathogens/biomarkers). Medications (T121/T195/T200) and
# generic imaging procedure names (T060) are excluded to avoid Stage 1 review
# noise; actual abnormal imaging findings (e.g., pleural effusion) still come
# through under prior_condition / symptom.
TUI_TO_CATEGORY: Dict[str, str] = {
    # lab_finding (procedures, results, pathogens, and immunologic/protein biomarkers)
    "T059": "lab_finding",      # Laboratory Procedure
    "T034": "lab_finding",      # Laboratory or Test Result
    "T005": "lab_finding",      # Virus (e.g., Dengue virus)
    "T007": "lab_finding",      # Bacterium (e.g., Brucella abortus, B. melitensis)
    "T204": "lab_finding",      # Eukaryote / Parasite (e.g., Leishmania, Plasmodium)
    "T004": "lab_finding",      # Fungus
    "T129": "lab_finding",      # Immunologic Factor (e.g., ANA, RF, ACPA, p-ANCA, IgM)
    "T116": "lab_finding",      # Amino Acid, Peptide, or Protein (e.g., CRP, ferritin)
    # prior_condition / diagnosis
    "T047": "prior_condition",  # Disease or Syndrome
    "T046": "prior_condition",  # Pathologic Function
    "T191": "prior_condition",  # Neoplastic Process
    "T048": "prior_condition",  # Mental or Behavioral Dysfunction
    "T019": "prior_condition",  # Congenital Abnormality
    "T037": "prior_condition",  # Injury or Poisoning
    # symptom
    "T184": "symptom",          # Sign or Symptom
    "T033": "symptom",          # Finding
}

# Tie-breaking priority when a UMLS concept carries multiple TUIs
CATEGORY_PRIORITY: List[str] = [
    "lab_finding",
    "prior_condition",
    "symptom",
]

# Non-clinical generic modifier words / CUIs frequently tagged as T033 (Finding)
NOISE_CUIS = {
    "C1446409",  # Positive
    "C0205160",  # Negative
    "C0205307",  # Normal
    "C0184511",  # Improved
    "C1457868",  # Worse / Worsened
    "C0392756",  # Reduced / Decrease
    "C0442805",  # Increase / Increased
    "C0241889",  # Family history (finding)
    "C0231221",  # Asymptomatic
    "C0011900",  # Diagnosis
    "C0011923",  # Diagnostic Imaging
}

NOISE_SPANS = {
    "positive",
    "negative",
    "normal",
    "improved",
    "improvement",
    "worsened",
    "decrease",
    "decreased",
    "reduced",
    "increase",
    "increased",
    "elevated",
    "asymptomatic",
    "family history",
    "family history of",
    "history",
    "history of",
    "diagnosis",
    "diagnosed",
    "findings",
    "finding",
    "symptoms",
    "symptom",
    "test",
    "tests",
    "imaging",
}

# PubMed case-report phrasing + clause-boundary terminators to prevent scope leaks
PUBMED_CONTEXT_RULES: List[ConTextRule] = [
    # Lab / imaging negation phrasing common in PubMed prose
    ConTextRule("unremarkable", "NEGATED_EXISTENCE", direction="BACKWARD"),
    ConTextRule("were all normal", "NEGATED_EXISTENCE", direction="BACKWARD"),
    ConTextRule("was normal", "NEGATED_EXISTENCE", direction="BACKWARD"),
    ConTextRule("within normal limits", "NEGATED_EXISTENCE", direction="BACKWARD"),
    ConTextRule("within the normal range", "NEGATED_EXISTENCE", direction="BACKWARD"),
    ConTextRule("was negative", "NEGATED_EXISTENCE", direction="BACKWARD"),
    ConTextRule("were negative", "NEGATED_EXISTENCE", direction="BACKWARD"),
    # Uncertainty / differential diagnosis phrasing
    ConTextRule("was suggested", "POSSIBLE_EXISTENCE", direction="BACKWARD"),
    ConTextRule("suspected", "POSSIBLE_EXISTENCE", direction="BIDIRECTIONAL"),
    ConTextRule("likely", "POSSIBLE_EXISTENCE", direction="FORWARD"),
    # Historical phrasing (bounded by clause-boundary TERMINATE walls below so
    # lists like "known case of A, B, and C presented with fever" tag A, B, C
    # as historical while keeping fever current)
    ConTextRule("known case of", "HISTORICAL", direction="FORWARD"),
    ConTextRule("prior to this presentation", "HISTORICAL", direction="FORWARD"),
    # Clause-boundary terminators to stop negation/historical scope from leaking
    ConTextRule("presented", "TERMINATE", direction="TERMINATE"),
    ConTextRule("admitted", "TERMINATE", direction="TERMINATE"),
    ConTextRule("complaining of", "TERMINATE", direction="TERMINATE"),
    ConTextRule("developed", "TERMINATE", direction="TERMINATE"),
    ConTextRule("attributed to", "TERMINATE", direction="TERMINATE"),
    ConTextRule("likelihood of", "TERMINATE", direction="TERMINATE"),
    ConTextRule("however", "TERMINATE", direction="TERMINATE"),
]


def build_extraction_pipeline(
    model_name: str = "en_core_sci_scibert",
    linker_threshold: float = 0.75,
    add_pubmed_rules: bool = True,
) -> spacy.language.Language:
    """
    Build the unified scispaCy + MedSpaCy extraction pipeline.

    Pipe order is intentional:
      NER -> abbreviation_detector -> scispacy_linker (UMLS) -> medspacy_context
    """
    nlp = spacy.load(model_name)

    # 1. Resolve inline PubMed abbreviations BEFORE UMLS linking
    nlp.add_pipe("abbreviation_detector")

    # 2. UMLS Entity Linker (caches ~1 GB index in ~/.scispacy/datasets/ on first run)
    nlp.add_pipe(
        "scispacy_linker",
        config={
            "resolve_abbreviations": True,
            "linker_name": "umls",
            "max_entities_per_mention": 1,
            "threshold": linker_threshold,
        },
    )

    # 3. MedSpaCy ConText AFTER NER so it annotates doc.ents
    nlp.add_pipe("medspacy_context")
    if add_pubmed_rules:
        context = nlp.get_pipe("medspacy_context")
        context.add(PUBMED_CONTEXT_RULES)

    return nlp


def map_tuis_to_category(tuis: Iterable[str]) -> Optional[str]:
    """Map a UMLS concept's Semantic Types (TUIs) to one of the 5 project categories."""
    matched = {TUI_TO_CATEGORY[t] for t in tuis if t in TUI_TO_CATEGORY}
    for category in CATEGORY_PRIORITY:
        if category in matched:
            return category
    return None


def extract_entities_from_doc(
    doc: spacy.tokens.Doc,
    linker,
    deduplicate_per_sentence: bool = True,
) -> List[ClinicalEntity]:
    """Convert an annotated spaCy Doc into schema-valid ClinicalEntity objects."""
    entities: List[ClinicalEntity] = []
    seen = set()

    for ent in doc.ents:
        kb_ents = getattr(ent._, "kb_ents", None)
        if not kb_ents:
            continue

        cui, score = kb_ents[0]
        if cui in NOISE_CUIS or ent.text.strip().lower() in NOISE_SPANS:
            continue

        kb_ent = linker.kb.cui_to_entity.get(cui)
        if kb_ent is None:
            continue

        category = map_tuis_to_category(kb_ent.types)
        if category is None:
            continue

        sentence_context = ent.sent.text.strip()
        if deduplicate_per_sentence:
            dedup_key = (cui, sentence_context)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

        if ent._.is_negated:
            assertion = "negated"
        elif ent._.is_uncertain:
            assertion = "suspected"
        else:
            assertion = "affirmed"

        temporality = "historical" if ent._.is_historical else "current"
        experiencer = "family_member" if ent._.is_family else "patient"

        entities.append(
            ClinicalEntity(
                entity_id=f"E{len(entities) + 1}",
                text_span=ent.text,
                category=category,
                modality=None,
                anatomical_site=None,
                assertion=assertion,
                temporality=temporality,
                experiencer=experiencer,
                sentence_context=sentence_context,
                ontology_mapping={
                    "umls_cui": cui,
                    "standard_name": kb_ent.canonical_name,
                    "status": "Mapped",
                    "score": round(float(score), 4),
                    "tuis": list(kb_ent.types),
                },
            )
        )

    return entities


def extract_entities(
    nlp: spacy.language.Language,
    text: str,
    deduplicate_per_sentence: bool = True,
) -> List[ClinicalEntity]:
    """Run the pipeline on a single clinical narrative string."""
    doc = nlp(text)
    linker = nlp.get_pipe("scispacy_linker")
    return extract_entities_from_doc(
        doc,
        linker=linker,
        deduplicate_per_sentence=deduplicate_per_sentence,
    )


def extract_jsonl(
    input_path: str,
    output_path: str,
    model_name: str = "en_core_sci_scibert",
    linker_threshold: float = 0.75,
    batch_size: int = 16,
    limit: Optional[int] = None,
    case_id: Optional[str] = None,
) -> int:
    """
    Batch-extract clinical entities from a PubMed cases JSONL file and write
    a Stage-1-compatible JSONL file.
    """
    records = []
    with open(input_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if case_id and rec.get("case_id") != case_id:
                continue
            records.append(rec)
            if limit is not None and len(records) >= limit:
                break

    if not records:
        raise ValueError(f"No matching cases found in {input_path} (case_id={case_id!r}).")

    print(f"Loading pipeline ({model_name} + abbreviation_detector + scispacy_linker[umls] + medspacy_context)...")
    nlp = build_extraction_pipeline(model_name=model_name, linker_threshold=linker_threshold)
    linker = nlp.get_pipe("scispacy_linker")

    texts = [r.get("case_presentation", "") for r in records]
    print(f"Extracting entities for {len(records)} case(s)...")

    with open(output_path, "w", encoding="utf-8") as out_f:
        for rec, doc in zip(records, nlp.pipe(texts, batch_size=batch_size)):
            entities = extract_entities_from_doc(doc, linker=linker)
            output_record = {
                "case_id": rec.get("case_id"),
                "source_pmc": rec.get("source_pmc"),
                "title": rec.get("title"),
                "demographics": rec.get("demographics"),
                "case_presentation": rec.get("case_presentation", ""),
                "clinical_entities": [e.model_dump() for e in entities],
            }
            out_f.write(json.dumps(output_record, ensure_ascii=False) + "\n")

    print(f"Saved {len(records)} case(s) to {output_path}")
    return len(records)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract clinical entities using scispaCy + MedSpaCy (Stage-1-compatible JSONL)."
    )
    parser.add_argument(
        "--input",
        default="extracted_cases_100per_disease.jsonl",
        help="Input JSONL containing raw case_presentation text.",
    )
    parser.add_argument(
        "--output",
        default="extracted_cases_scispacy.jsonl",
        help="Output JSONL path.",
    )
    parser.add_argument(
        "--model",
        default="en_core_sci_scibert",
        help="scispaCy model name (default: en_core_sci_scibert).",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.75,
        help="Minimum UMLS linker similarity score (default: 0.75).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=16,
        help="Batch size for nlp.pipe (default: 16).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of cases to process.",
    )
    parser.add_argument(
        "--case-id",
        default=None,
        help="Optional single case_id to process (e.g., PMC8639279_01).",
    )
    args = parser.parse_args()

    extract_jsonl(
        input_path=args.input,
        output_path=args.output,
        model_name=args.model,
        linker_threshold=args.threshold,
        batch_size=args.batch_size,
        limit=args.limit,
        case_id=args.case_id,
    )


if __name__ == "__main__":
    main()
