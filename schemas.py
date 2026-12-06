"""
schemas.py: Formal label space definitions and typed data models.

Defines the binary disease label enumeration used by Snorkel in stage2_diagnosis.py,
plus Pydantic data models for scispaCy/MedSpaCy entity extraction and diagnosis output.
"""
from enum import IntEnum
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field


# ─── Disease Diagnosis Label Space ─────────────────────────────────────
class BinaryDiseaseLabel(IntEnum):
    """Independent binary label for each disease classifier."""
    ABSTAIN  = -1
    NEGATIVE =  0
    POSITIVE =  1


# ─── Pydantic Data Models ──────────────────────────────────────────────
class ClinicalEntity(BaseModel):
    """Represents a single extracted clinical entity from a case report."""
    entity_id: str
    text_span: str
    category: str
    modality: Optional[str] = None
    anatomical_site: Optional[str] = None
    assertion: str           # "affirmed", "negated", "suspected"
    temporality: str         # "current", "historical"
    experiencer: str         # "patient", "family_member", "other"
    sentence_context: str
    ontology_mapping: Optional[Dict[str, Any]] = None


class DiseaseDiagnosis(BaseModel):
    probability: float
    label: str

class DiagnosisResult(BaseModel):
    """Multi-label diagnosis output for a single patient case."""
    case_id: str
    diagnoses: Dict[str, DiseaseDiagnosis] = Field(default_factory=dict)
    evidence_used: List[str] = Field(default_factory=list)
