"""Abstract RAG retriever interface and local placeholder clinical retriever.

TODO (Future Real RAG Integration):
    Replace `PlaceholderRAGRetriever` with a `ChromaRAGRetriever(RAGRetriever)`
    that loads the finalized `rag_knowledge_base.jsonl` into a local ChromaDB
    collection embedded with `BAAI/bge-m3` (offline/local embeddings), then
    inject that instance into `DiagnosisOrchestrator` in `main.py`.
    Set `is_placeholder = False` and `status = "ready"` on the real retriever.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal

from schemas import RetrievedCase

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has",
        "have", "he", "her", "his", "in", "is", "it", "of", "on", "or", "patient",
        "presents", "she", "that", "the", "their", "this", "to", "was", "with",
        "year", "old", "male", "female", "man", "woman", "days", "day", "history",
    }
)


@dataclass(frozen=True)
class _MockClinicalCase:
    case_id: str
    title: str
    diagnosis: str
    snippet: str
    keywords: tuple[str, ...]


class RAGRetriever(ABC):
    """Abstract retriever interface for clinical case knowledge bases."""

    is_placeholder: bool = True
    status: Literal["placeholder", "ready"] = "placeholder"

    @abstractmethod
    def retrieve(self, query: str, top_k: int = 3) -> list[RetrievedCase]:
        """Retrieve up to `top_k` relevant clinical reference cases for `query`."""


class PlaceholderRAGRetriever(RAGRetriever):
    """In-memory stub retriever with 8 anonymized infectious-disease reference cases.

    Uses lightweight normalized token + clinical keyword overlap scoring (0.0..1.0)
    with zero external dependencies or model downloads. Every returned item sets
    `is_placeholder=True` so the UI clearly distinguishes stub data from production RAG.
    """

    is_placeholder: bool = True
    status: Literal["placeholder", "ready"] = "placeholder"

    _CASES: tuple[_MockClinicalCase, ...] = (
        _MockClinicalCase(
            case_id="CASE-MOCK-001",
            title="Acute Febrile Illness with Retro-Orbital Pain & Thrombocytopenia",
            diagnosis="Dengue Fever (with Warning Signs)",
            snippet=(
                "28yo with 4 days of high fever (39.5°C), severe retro-orbital headache, myalgias, "
                "maculopapular rash, and petechiae. Labs: platelets 62,000/µL, rising hematocrit, "
                "mildly elevated AST/ALT; positive NS1 antigen. Managed with careful isotonic fluid "
                "monitoring and daily CBC/hematocrit checks."
            ),
            keywords=(
                "dengue", "fever", "retro-orbital", "headache", "myalgia", "rash",
                "petechiae", "thrombocytopenia", "platelets", "hematocrit", "ns1", "bleeding",
            ),
        ),
        _MockClinicalCase(
            case_id="CASE-MOCK-002",
            title="Cyclical High Fever & Rigors Following Endemic Region Travel",
            diagnosis="Plasmodium falciparum Malaria",
            snippet=(
                "34yo returning from a malaria-endemic area with paroxysmal high fevers, drenching "
                "rigors, diaphoresis, mild jaundice, anemia, and splenomegaly. Thick/thin peripheral "
                "blood smears and malaria RDT confirmed P. falciparum parasitemia; prompt antimalarial "
                "therapy and blood glucose/renal monitoring initiated."
            ),
            keywords=(
                "malaria", "falciparum", "rigors", "chills", "travel", "endemic", "mosquito",
                "cyclical", "paroxysmal", "anemia", "splenomegaly", "smear", "jaundice",
            ),
        ),
        _MockClinicalCase(
            case_id="CASE-MOCK-003",
            title="Stepwise Persistent Fever, Abdominal Pain & Relative Bradycardia",
            diagnosis="Typhoid (Enteric) Fever",
            snippet=(
                "22yo with 8 days of progressively rising fever, dull diffuse abdominal pain, "
                "anorexia, intermittent diarrhea/constipation, relative bradycardia, and faint "
                "salmon-colored rose spots on the trunk. Blood culture grew Salmonella enterica "
                "serovar Typhi."
            ),
            keywords=(
                "typhoid", "enteric", "salmonella", "stepwise", "abdominal", "rose", "spots",
                "bradycardia", "diarrhea", "constipation", "prolonged", "fever", "contaminated",
            ),
        ),
        _MockClinicalCase(
            case_id="CASE-MOCK-004",
            title="Productive Cough, Pleuritic Chest Pain & Focal Lung Crackles",
            diagnosis="Community-Acquired Pneumonia (CAP)",
            snippet=(
                "56yo with 3 days of fever, productive purulent sputum, right-sided pleuritic chest "
                "pain, tachypnea, and SpO2 92%. Auscultation showed focal right lower lobe crackles "
                "and egophony; chest radiograph confirmed lobar consolidation. Severity stratified "
                "via CURB-65."
            ),
            keywords=(
                "pneumonia", "cap", "cough", "sputum", "purulent", "pleuritic", "chest",
                "crackles", "dyspnea", "hypoxia", "consolidation", "tachypnea", "lobar",
            ),
        ),
        _MockClinicalCase(
            case_id="CASE-MOCK-005",
            title="Acute Severe Headache, Neck Stiffness, Photophobia & Altered Mentation",
            diagnosis="Acute Bacterial Meningitis",
            snippet=(
                "19yo with abrupt onset of high fever, severe generalized headache, photophobia, "
                "nuchal rigidity, and emerging confusion. CSF analysis showed neutrophilic "
                "pleocytosis, elevated protein, and low glucose; urgent empiric IV antimicrobial "
                "evaluation and airway/neurologic monitoring prioritized."
            ),
            keywords=(
                "meningitis", "stiff", "neck", "nuchal", "rigidity", "photophobia", "headache",
                "confusion", "altered", "mentation", "csf", "kernig", "brudzinski", "fever",
            ),
        ),
        _MockClinicalCase(
            case_id="CASE-MOCK-006",
            title="Fever, Calf Myalgia, Conjunctival Suffusion & Acute Kidney Injury After Flood Exposure",
            diagnosis="Leptospirosis (Weil's Disease Spectrum)",
            snippet=(
                "41yo exposed to floodwater 9 days prior presenting with abrupt fever, intense calf "
                "and lumbar myalgias, non-purulent conjunctival suffusion, scleral icterus, and "
                "rising serum creatinine. Leptospira PCR and IgM serology supported diagnosis."
            ),
            keywords=(
                "leptospirosis", "weil", "flood", "floodwater", "calf", "myalgia", "conjunctival",
                "suffusion", "jaundice", "icterus", "kidney", "renal", "creatinine",
            ),
        ),
        _MockClinicalCase(
            case_id="CASE-MOCK-007",
            title="Chronic Cough, Night Sweats, Weight Loss & Apical Cavitary Lesion",
            diagnosis="Pulmonary Tuberculosis",
            snippet=(
                "47yo with 6 weeks of persistent cough with occasional hemoptysis, low-grade evening "
                "fevers, drenching night sweats, and 7 kg unintentional weight loss. Chest radiograph "
                "demonstrated right upper lobe cavitary infiltrate; sputum AFB smear and NAAT "
                "(GeneXpert) detected Mycobacterium tuberculosis."
            ),
            keywords=(
                "tuberculosis", "tb", "chronic", "cough", "hemoptysis", "night", "sweats",
                "weight", "loss", "cavitary", "apical", "afb", "sputum", "mycobacterium",
            ),
        ),
        _MockClinicalCase(
            case_id="CASE-MOCK-008",
            title="High Fever, Flank Pain, Dysuria & Early Sepsis Physiology",
            diagnosis="Acute Pyelonephritis with Sepsis Risk",
            snippet=(
                "64yo with 2 days of dysuria, urinary frequency, high fever (39.4°C), rigors, "
                "left costovertebral angle tenderness, tachycardia, and borderline hypotension. "
                "Urinalysis showed pyuria and bacteriuria; elevated serum lactate prompted sepsis "
                "bundle workup with blood and urine cultures."
            ),
            keywords=(
                "pyelonephritis", "flank", "dysuria", "urinary", "uti", "costovertebral", "cva",
                "sepsis", "hypotension", "lactate", "tachycardia", "pyuria", "rigors",
            ),
        ),
    )

    def retrieve(self, query: str, top_k: int = 3) -> list[RetrievedCase]:
        k = max(1, min(top_k, len(self._CASES)))
        query_tokens = _tokenize(query)

        scored: list[tuple[float, _MockClinicalCase]] = []
        for case in self._CASES:
            score = self._score_case(query_tokens, query.lower(), case)
            scored.append((score, case))

        scored.sort(key=lambda pair: (-pair[0], pair[1].case_id))

        return [
            RetrievedCase(
                case_id=case.case_id,
                title=case.title,
                diagnosis=case.diagnosis,
                snippet=case.snippet,
                score=score,
                is_placeholder=True,
            )
            for score, case in scored[:k]
        ]

    def _score_case(
        self,
        query_tokens: set[str],
        query_lower: str,
        case: _MockClinicalCase,
    ) -> float:
        if not query_tokens:
            return 0.0

        case_tokens = _tokenize(f"{case.title} {case.diagnosis} {case.snippet}") | set(
            case.keywords
        )
        overlap = query_tokens & case_tokens
        keyword_hits = sum(
            1
            for kw in case.keywords
            if kw in query_tokens or (len(kw) >= 4 and kw in query_lower)
        )

        # Blend query token recall with domain keyword match density, normalized to [0.0, 1.0].
        token_recall = len(overlap) / max(len(query_tokens), 1)
        keyword_signal = min(keyword_hits / 4.0, 1.0)
        raw_score = (0.45 * token_recall) + (0.55 * keyword_signal)
        return round(min(max(raw_score, 0.0), 1.0), 3)


def _tokenize(text: str) -> set[str]:
    raw_tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)?", text.lower())
    return {tok for tok in raw_tokens if len(tok) >= 2 and tok not in _STOPWORDS}
