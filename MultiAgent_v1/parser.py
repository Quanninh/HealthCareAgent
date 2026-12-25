"""Parser converting Khoi's native 3-part output into GeneratorOutput."""

import re
from typing import List

from config import DISEASE_POOL, canonical_disease, norm_disease
from schemas import Claim, GeneratorOutput


class ThreePartOutputParser:
    """Parses `Clinical Label / Target Disease / Assessment & Confirmation` output."""

    def parse(self, raw_output: str) -> GeneratorOutput:
        text = (raw_output or "").strip()
        warnings: List[str] = []

        # 1. Extract Clinical Label
        label_match = re.search(
            r"Clinical\s+Label\s*:\s*(POSITIVE|NEGATIVE)",
            text,
            flags=re.IGNORECASE,
        )
        if label_match:
            clinical_label = label_match.group(1).strip().upper()
        else:
            clinical_label = "UNKNOWN"
            warnings.append("Missing 'Clinical Label:' header.")

        # 2. Extract Target Disease (candidate)
        disease_match = re.search(
            r"Target\s+Disease\s*:\s*([^\n\r]+)",
            text,
            flags=re.IGNORECASE,
        )
        if disease_match:
            candidate = canonical_disease(disease_match.group(1).strip())
        else:
            candidate = ""
            warnings.append("Missing 'Target Disease:' header.")

        # 3. Extract Assessment & Confirmation prose
        assess_match = re.search(
            r"Assessment\s*(?:&|and)\s*Confirmation\s*:\s*(.+)$",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if assess_match:
            raw_assessment = assess_match.group(1).strip()
        else:
            raw_assessment = text
            warnings.append("Missing 'Assessment & Confirmation:' header.")

        trace = self._split_into_claims(raw_assessment)
        differential = self._extract_differentials(raw_assessment, candidate)

        return GeneratorOutput(
            clinical_label=clinical_label,
            candidate=candidate,
            raw_assessment=raw_assessment,
            raw_output=text,
            trace=trace,
            differential=differential,
            parse_warnings=warnings,
        )

    def _split_into_claims(self, assessment: str) -> List[Claim]:
        """Split assessment prose into sentence-level claims with sequential IDs."""
        if not assessment:
            return []
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", assessment)
        claims: List[Claim] = []
        for sent in sentences:
            cleaned = sent.strip()
            if len(cleaned) <= 5:
                continue
            claim_id = f"C{len(claims) + 1}"
            claims.append(Claim(claim_id=claim_id, text=cleaned))
        return claims

    def _extract_differentials(self, assessment: str, candidate: str) -> List[str]:
        """Best-effort extraction of other pool diseases mentioned in assessment."""
        if not assessment:
            return []
        text_norm = norm_disease(assessment)
        candidate_norm = norm_disease(candidate)
        differentials: List[str] = []

        for disease in DISEASE_POOL:
            d_norm = norm_disease(disease)
            if d_norm == candidate_norm:
                continue
            if re.search(r"\b" + re.escape(d_norm) + r"\b", text_norm):
                differentials.append(disease)
        return differentials
