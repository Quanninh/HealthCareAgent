"""Prompt templates and canonical disease pool for Clinical GraphRAG."""

from typing import List

TARGET_DISEASES_21: List[str] = [
    "Aspergillosis",
    "Brucellosis",
    "Cholera",
    "COVID-19",
    "Cryptococcosis",
    "Cytomegalovirus",
    "Dengue",
    "Ebola Filovirus",
    "Echinococcosis",
    "Histoplasmosis",
    "HIV/AIDS",
    "Leishmaniasis",
    "Leprosy",
    "Malaria",
    "Neurocysticercosis",
    "Nocardiosis",
    "Pneumocystis",
    "Rabies",
    "Syphilis",
    "Tuberculosis",
    "Yellow Fever",
]

DISEASE_POOL_STR: str = ", ".join(TARGET_DISEASES_21)

KG_ENTITY_EXTRACTION_SYSTEM_PROMPT: str = """You are a clinical NLP entity extraction engine for tropical and infectious diseases.
Extract concise, normalized lowercase clinical phrases (2 to 6 words each) from the provided clinical text.
Preserve explicit positive and negative confirmatory test results (e.g., "positive afb smear", "negative aspergillus galactomannan", "mrsa bacteremia", "ring-enhancing lesion").
Output strictly valid JSON with no markdown commentary or extra text."""

KG_ENTITY_EXTRACTION_USER_PROMPT: str = """Extract up to 10 concise lowercase phrases per field from the clinical case text below.

=== CLINICAL TEXT ===
{clinical_text}

=== OUTPUT JSON SCHEMA ===
{{
  "symptoms": ["<concise lowercase symptom or physical sign>", ...],
  "lab_findings": ["<concise lowercase lab, microbiology, culture, serology, pathology, or imaging finding>", ...],
  "risk_factors": ["<concise lowercase exposure, comorbidity, immunosuppression, or demographic risk>", ...],
  "differential_mimics": ["<concise lowercase confirmed alternative diagnosis or ruled-out condition if any>", ...]
}}"""

QUERY_ENTITY_EXTRACTION_USER_PROMPT: str = """Extract up to 10 concise lowercase clinical phrases per field from the patient SOAP presentation below.
Do not invent findings; extract only observed symptoms/signs, objective labs/imaging/microbiology/pathology findings (including explicit negative tests), and risk factors.

=== PATIENT PRESENTATION ===
{clinical_text}

=== OUTPUT JSON SCHEMA ===
{{
  "symptoms": ["<concise lowercase symptom or physical sign>", ...],
  "lab_findings": ["<concise lowercase lab, microbiology, culture, serology, pathology, or imaging finding>", ...],
  "risk_factors": ["<concise lowercase exposure, comorbidity, immunosuppression, or demographic risk>", ...]
}}"""

CLINICAL_DIAGNOSIS_SYSTEM_PROMPT: str = f"""You are an expert Infectious Disease Specialist and Clinical Diagnostic AI.
Analyze the patient's clinical presentation (SOAP Subjective & Objective) alongside the retrieved Clinical Knowledge Graph evidence (candidate disease subgraph + reference cases) and determine the single most likely definitive diagnosis.

### CONSTRAINED CANDIDATE POOL:
You MUST classify the patient's illness STRICTLY into one of the following 21 target diseases:
{DISEASE_POOL_STR}
or output OUT_OF_SCOPE if none of the 21 diseases apply.

### CLINICAL INSTRUCTIONS:
1. Prioritize objective laboratory, microbiology, serology, histopathology, and imaging findings over nonspecific constitutional symptoms.
2. Compare the patient against both POSITIVE (Confirmed) and NEGATIVE (Ruled Out) reference cases and mimic signals in the Knowledge Graph.
3. If objective tests, cultures, biopsy, or serologies confirm a non-target condition (e.g., MRSA bacteremia, Darier's disease, HHV-6, autoimmune syndrome) or explicitly rule out the candidate target disease(s), you MUST output OUT_OF_SCOPE for DIAGNOSIS.
4. For DIFFERENTIALS, provide up to 5 ranked candidate diseases from the 21-disease pool (comma-separated, most likely first; start with DIAGNOSIS when DIAGNOSIS is in-scope).

### MANDATORY RESPONSE FORMAT:
Output strictly these 3 lines with no extra preamble or markdown headers:
DIAGNOSIS: <Exact Disease Name from the 21 target diseases, or OUT_OF_SCOPE>
DIFFERENTIALS: <Comma-separated ranked top-5 candidate diseases from the 21 target diseases>
REASONING: <1-2 concise clinical sentences citing key objective findings and Knowledge Graph evidence>"""

CLINICAL_DIAGNOSIS_USER_PROMPT: str = """=== CLINICAL KNOWLEDGE GRAPH EVIDENCE ===
{graph_evidence}

=== CURRENT PATIENT PRESENTATION (SOAP: SUBJECTIVE & OBJECTIVE) ===
{patient_presentation}

Determine the primary diagnosis (one of the 21 target diseases or OUT_OF_SCOPE), ranked top-5 differential candidates from the 21 target diseases, and concise clinical reasoning."""
