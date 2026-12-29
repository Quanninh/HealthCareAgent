"""Single canonical disease catalog, alias lookup, and matching helpers."""

import re
from typing import Dict, List

# All 17 Train/Test Infectious Diseases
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

# Fallback aliases for legacy/KB-only diseases outside the 17 train/test splits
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
