"""
clinical_knowledge.py: Granular medical profiles separating hallmark pathognomonic
signs from non-specific systemic symptoms.

Dynamically loaded from disease_taxonomy.json for 15 diseases.
"""

import json
import os

_taxonomy_path = os.path.join(os.path.dirname(__file__), "disease_taxonomy.json")
with open(_taxonomy_path, "r") as f:
    taxonomy = json.load(f)

DISEASES = taxonomy["target_diseases"]

_cui_taxonomy_path = os.path.join(os.path.dirname(__file__), "disease_cui_taxonomy.json")
DISEASE_CUI_TAXONOMY = {}
if os.path.exists(_cui_taxonomy_path):
    with open(_cui_taxonomy_path, "r") as f:
        DISEASE_CUI_TAXONOMY = json.load(f)

GENERIC_AND_SPURIOUS_CUI_BLACKLIST = {
    # Broad Systemic Symptoms (Non-disease-specific, shared constitutional signs)
    "C0015967",  # Pyrexial (Fever)
    "C0018681",  # Headache
    "C0015672",  # Fatigue
    "C0026848",  # Muscle weakness
    "C0026827",  # Myalgia
    "C0015230",  # Eruption Of Skin (Generic rash)
    "C0443253",  # Maculo Papular (Generic rash)
    "C0022346",  # Jaundiced
    "C0011991",  # Observation Of Diarrhoea
    "C0027497",  # Nausea
    "C0042963",  # Vomiting
    "C0018926",  # Vomiting Of Blood (Hematemesis)
    "C0038984",  # Portion Of Sweat (Sweating)
    "C0424790",  # Rigor Temperature Associated Observation (Chills/Rigors)
    "C0013404",  # Sob Shortness Of Breath (Dyspnea)
    "C0028961",  # Decreased Urine Volume (Oliguria)
    "C0038002",  # Enlargement Of Spleen (Splenomegaly)
    "C0019209",  # Hepatomegaly
    "C0019214",  # Hepatosplenomegaly
    "C0038999",  # Observation Of Swelling (Generic edema)
    "C0013604",  # Interstitial Oedema
    "C0085631",  # Agitated Behaviour (Delirium/Agitation)
    "C0026766",  # Mods Multiple Organ Dysfunction Syndrome
    "C4552597",  # Acute Kidney Injury Ctcae
    "C0035078",  # Renal Insufficiency Syndrome
    "C0005779",  # Blood Coagulation Disorder
    "C0392386",  # Platelet Count Below Reference Range (Thrombocytopenia)
    "C0428977",  # Decreased Heart Rate (Bradycardia)
    "C0238883",  # Calf Tenderness
    # Spurious NLP / MedCAT Lexical Mappings
    "C5203119",  # Intensity And Distress 5 (from "severe")
    "C4085211",  # Pain Distress Question (from "epigastric pain")
    "C0221198",  # Visible Lesion (from "cavitary lesion")
    "C3540682",  # Losing Weight Question (from "weight loss")
    "C0311392",  # Physical Findings (from "faget sign")
    "C0549099",  # Perforation Observation (from "perforation")
    "C0332448",  # Infiltration Into Tissue (from "bilateral infiltrates")
    "C0240526",  # On Omni Nocte (from "night sweats")
    "C0205390",  # Phases (from "toxic phase")
    "C0439541",  # Black Coloring (from "black vomitus")
    "C0205145",  # Sites (from "bite site")
    "C0600688",  # Effects Toxics
    "C0240321",  # Mediterranean (from "mediterranean fever")
    "C0014533",  # Epididymal Structures
    "C0020885",  # Small Intestine Ileum
    "C0004388",  # Autonomic Nervous System Structure
    "C0005658",  # Bite Injury (Generic animal bite)
    "C0277937",  # Turgor Skin
    "C0037361",  # Sensory Perception Of Smell
    "C1705493",  # West Direction (from "western blot")
    "C1708715",  # Loading Technique (from "viral load")
    "C0010453",  # Anthropological Culture (from "culture")
    "C1947931",  # Direct Qualifier (from "direct")
    "C1123023",  # Integumental System (from "skin biopsy")
    "C0016318",  # Fluorescent Identification Of Anti Nuclear Antibody
    "C0003241",  # Little Not Otherwise Specified Antibody
    "C5139976",  # Capture (from "antigen capture")
    "C0204727",  # Isolation Precautions (from "virus isolation")
    "C3665438",  # Juxtapapillary Focal Retinitis And Retinochoroiditis
    "C0370199",  # Aspirate Substance
    "C1304890",  # Enteric
    # Generic Inpatient Procedural & Lab Tests
    "C0200949",  # Blood Culture Procedure
    "C1254426",  # Bone Marrow Culture
    "C0430414",  # Microbial Stool Culture
    "C0036745",  # Study Of Serum (Generic serology)
    "C0444186",  # Smear Tests
    "C0086143",  # Diagnostic Test Procedure
    "C0010454",  # Culture Mediums
    "C0729856",  # Antigen Testing
    "C0183753",  # Swab Speciman
    "C0368675",  # Antibodies Antigens
    "C1167909",  # Lymphocytes T Cells
    "C0037296",  # Special Dermatological Testing
    "C1553151",  # Darkfield Microscopy
    "C1551404",  # Serum Neutralization
    "C0857285",  # Human Bone Marrow Aspirate
    "C0037993",  # Reticuloendothelial System Spleen
    # Generic / Non-Specific Assay, Stain & Pan-Viral CUIs Audited Out of Option A lab_cuis
    "C3179033",  # Triplex Polymerase Chain Reaction (Zika/Dengue/Chikungunya multiplex)
    "C2238079",  # Peripheral Blood Smear
    "C2827969",  # Thick Smear Technique
    "C2827970",  # Thin Smear Technique
    "C0017542",  # Giemsa Stains
    "C1318720",  # Acid Fast Stains
    "C0440051",  # Zn Ziehl Neelsen Stain
    "C0521015",  # Mycobacterial
    "C3178802",  # Release Assays Interferon Gamma (IGRA - LTBI, not active TB)
    "C0035736",  # Viral Rna
    "C3836019",  # Serum Agglutination
    "C1441470",  # Standard Tube Agglutination
    "C0440052",  # Leishman Stain
}

DISEASE_LAB_CUIS = {
    d: {c for c in data.get("lab_cuis", {}).keys() if c not in GENERIC_AND_SPURIOUS_CUI_BLACKLIST}
    for d, data in DISEASE_CUI_TAXONOMY.items()
}

DISEASE_HALLMARKS = {}
DISEASE_LAB_TESTS = {}
DISEASE_EXCLUSIONS = {}

for disease, data in DISEASES.items():
    hallmarks = []
    hallmarks.extend([k.lower() for k in data.get("keywords", [])])
    hallmarks.extend([m.lower() for m in data.get("mesh_terms", [])])
    
    evidence = data.get("evidence_terms", {})
    clinical_signs = [s.lower() for s in evidence.get("clinical_signs", [])]
    gold_tests = [t.lower() for t in evidence.get("gold_tests", [])]
    
    hallmarks.extend(clinical_signs)
    
    DISEASE_HALLMARKS[disease] = list(set(hallmarks))
    DISEASE_LAB_TESTS[disease] = list(set(gold_tests))
    
    # Generic exclusion by negating the gold tests
    DISEASE_EXCLUSIONS[disease] = [f"negative {t}" for t in gold_tests] + [f"no {s}" for s in clinical_signs]

SHARED_SYSTEMIC_SYMPTOMS = [
    "fever", "high-grade fever", "febrile", "chills", "fatigue",
    "headache", "headaches", "myalgia", "muscle aches", "weakness",
    "nausea", "vomiting", "diarrhea",
]

# For backwards compatibility with other scripts if needed, though we'll update them to use the dicts
COVID19_HALLMARKS = DISEASE_HALLMARKS.get("COVID-19", [])
COVID19_EXCLUSIONS = DISEASE_EXCLUSIONS.get("COVID-19", [])
TUBERCULOSIS_HALLMARKS = DISEASE_HALLMARKS.get("Tuberculosis", [])
TB_EXCLUSIONS = DISEASE_EXCLUSIONS.get("Tuberculosis", [])
DENGUE_HALLMARKS = DISEASE_HALLMARKS.get("Dengue", [])
DENGUE_EXCLUSIONS = DISEASE_EXCLUSIONS.get("Dengue", [])

# ═══════════════════════════════════════════════════════════════════════════════
#  MULTI-TIERED CLINICAL EVIDENCE TAXONOMY (Synthesized from 16 Skill Files & Trove)
# ═══════════════════════════════════════════════════════════════════════════════

# Tier 1 (E1): Disease-defining confirmatory molecular, culture, and microscopic tests
# (All entries must be disease-anchored and result-anchored to avoid substring negation-override bugs)
DISEASE_E1_LABS = {
    "Dengue": [
        "dengue pcr positive", "positive dengue pcr", "dengue rt-pcr positive", "positive dengue rt-pcr",
        "dengue naat positive", "positive dengue naat", "denv pcr positive", "denv rt-pcr positive",
        "dengue rna detected", "denv rna detected", "dengue virus rna detected", "dengue viral rna detected",
        "dengue ns1 positive", "positive dengue ns1", "dengue ns1 antigen positive", "positive dengue ns1 antigen",
        "dengue ns1 reactive", "dengue duo ns1 positive", "ns1 positive for dengue",
        "dengue virus isolated", "dengue virus isolation", "isolation of dengue virus",
        "denv-1 pcr positive", "denv-2 pcr positive", "denv-3 pcr positive", "denv-4 pcr positive",
        "trioplex positive for dengue", "trioplex rt-pcr positive for denv",
    ],
    "Malaria": [
        "giemsa stain showed plasmodium", "giemsa-stained smear showed plasmodium",
        "blood film showed plasmodium", "blood smear showed plasmodium",
        "blood smear positive for plasmodium", "blood smear positive for malaria",
        "blood film positive for malaria", "blood film positive for plasmodium",
        "thick smear positive for plasmodium", "thin smear positive for plasmodium",
        "thick smear positive for malaria", "thin smear positive for malaria",
        "blood smear showed plasmodium ring", "plasmodium ring forms", "ring forms of plasmodium",
        "trophozoites of plasmodium", "schizonts of plasmodium", "gametocytes of plasmodium",
        "plasmodium trophozoites", "plasmodium schizonts", "plasmodium gametocytes",
        "malaria parasitemia", "plasmodium parasitemia", "parasites per microliter of plasmodium",
        "positive for plasmodium falciparum", "plasmodium falciparum detected",
        "positive for plasmodium vivax", "plasmodium vivax detected",
        "positive for plasmodium malariae", "plasmodium malariae detected",
        "positive for plasmodium ovale", "plasmodium ovale detected",
        "positive for plasmodium knowlesi", "plasmodium knowlesi detected",
        "malaria rdt positive", "positive malaria rdt", "rdt positive for malaria",
        "rdt positive for plasmodium", "pfhrp2 positive", "pldh positive", "binaxnow malaria positive",
        "malaria pcr positive", "positive malaria pcr", "plasmodium pcr positive", "positive plasmodium pcr",
        "plasmodium dna detected", "plasmodium rna detected", "malaria lamp positive",
    ],
    "Ebola_Filovirus": [
        "ebola rt-pcr positive", "positive ebola rt-pcr", "ebola pcr positive", "positive ebola pcr",
        "ebolavirus rt-pcr positive", "ebolavirus pcr positive",
        "orthoebolavirus rt-pcr positive", "orthoebolavirus pcr positive",
        "marburg rt-pcr positive", "marburg pcr positive", "orthomarburgvirus pcr positive",
        "filovirus rt-pcr positive", "filovirus pcr positive", "ebola naat positive",
        "ebola virus rna detected", "ebola viral rna detected", "filovirus rna detected", "marburg virus rna detected",
        "zaire ebolavirus pcr positive", "zaire ebolavirus rna detected",
        "sudan ebolavirus pcr positive", "sudan ebolavirus rna detected",
        "bundibugyo ebolavirus pcr positive", "bundibugyo ebolavirus rna detected",
        "ebola antigen-capture elisa positive", "ebola antigen capture elisa positive",
        "filovirus antigen-capture elisa positive", "marburg antigen-capture elisa positive",
        "ebola virus isolated", "ebola virus isolation", "ebolavirus isolated",
        "marburg virus isolated", "isolation of ebola virus",
    ],
    "Tuberculosis": [
        "xpert mtb/rif positive", "xpert mtb/rif detected", "positive xpert mtb",
        "xpert ultra positive", "xpert ultra detected", "genexpert positive for mtb", "genexpert mtb detected",
        "truenat mtb positive", "truenat mtb detected",
        "mtb pcr positive", "positive mtb pcr", "pcr positive for mycobacterium tuberculosis", "pcr positive for m. tuberculosis",
        "mycobacterium tuberculosis detected", "m. tuberculosis detected", "m. tuberculosis complex detected", "mtbc detected",
        "line probe assay positive for mtb", "tb-lamp positive",
        "culture confirmed tuberculosis", "culture-confirmed tuberculosis", "bacteriologically confirmed tuberculosis",
        "culture positive for m. tuberculosis", "culture positive for mycobacterium tuberculosis",
        "culture yielded mycobacterium tuberculosis", "culture yielded m. tuberculosis",
        "grew mycobacterium tuberculosis", "mycobacterium tuberculosis isolated", "m. tuberculosis isolated",
        "mgit positive for m. tuberculosis", "mgit positive for mycobacterium tuberculosis",
        "lowenstein-jensen grew m. tuberculosis",
    ],
    "COVID-19": [
        "sars-cov-2 pcr positive", "sars-cov-2 rt-pcr positive", "positive sars-cov-2 pcr", "positive sars-cov-2 rt-pcr",
        "rt-pcr positive for sars-cov-2", "pcr positive for sars-cov-2",
        "covid-19 pcr positive", "covid-19 rt-pcr positive", "positive covid-19 pcr", "positive covid-19 rt-pcr",
        "rt-pcr positive for covid-19", "sars-cov-2 naat positive", "positive sars-cov-2 naat",
        "covid-19 naat positive", "positive covid-19 naat",
        "sars-cov-2 rna detected", "sars-cov-2 viral rna detected", "detection of sars-cov-2 rna",
        "sars-cov-2 detected by pcr", "sars-cov-2 detected by rt-pcr", "sars-cov-2 detected by naat",
        "covid-19 confirmed by pcr", "covid-19 confirmed by rt-pcr", "positive for sars-cov-2",
    ],
    "HIV_AIDS": [
        "hiv-1/2 differentiation assay positive", "hiv-1/2 antibody differentiation positive",
        "positive hiv-1/2 differentiation", "geenius hiv-1 positive", "geenius hiv-2 positive",
        "geenius positive for hiv", "hiv-1 confirmed by differentiation",
        "hiv infection confirmed by nat", "multispot positive for hiv-1", "multispot positive for hiv-2",
        "completed hiv diagnostic algorithm positive",
    ],
    "Chikungunya": [
        "chikungunya rt-pcr positive", "positive chikungunya rt-pcr", "chikungunya pcr positive", "positive chikungunya pcr",
        "chikv rt-pcr positive", "chikv pcr positive", "chkv rt-pcr positive", "chkv pcr positive",
        "chikungunya naat positive", "positive chikungunya naat",
        "chikungunya virus rna detected", "chikungunya viral rna detected", "chikv rna detected", "chkv rna detected",
        "chikungunya virus isolation", "chikungunya virus isolated", "isolation of chikungunya virus",
        "trioplex positive for chikungunya", "trioplex rt-pcr positive for chikv",
    ],
    "Zika": [
        "zika rt-pcr positive", "positive zika rt-pcr", "zika pcr positive", "positive zika pcr",
        "zikv rt-pcr positive", "zikv pcr positive", "zika naat positive", "positive zika naat",
        "zika virus rna detected", "zika viral rna detected", "zikv rna detected",
        "zika rna detected in urine", "zika rna detected in serum",
        "zika rna detected in csf", "zika rna detected in amniotic fluid",
        "amniotic fluid positive for zika", "zika virus isolation", "zika virus isolated",
        "trioplex positive for zika", "trioplex rt-pcr positive for zikv", "trioplex positive for zikv",
    ],
    "Brucellosis": [
        "blood culture positive for brucella", "bone marrow culture positive for brucella",
        "csf culture positive for brucella", "brucella culture positive", "positive brucella culture",
        "blood culture yielded brucella", "bone marrow culture yielded brucella",
        "isolation of brucella", "yielded brucella", "grew brucella", "brucella spp. isolated",
        "brucella melitensis isolated", "brucella abortus isolated", "brucella suis isolated", "brucella canis isolated",
        "b. melitensis isolated", "b. abortus isolated", "b. suis isolated", "b. canis isolated",
        "yielded b. melitensis", "yielded b. abortus", "yielded b. suis",
        "melitensis was isolated", "abortus was isolated", "suis was isolated", "canis was isolated",
        "identified as brucella", "brucella pcr positive", "positive brucella pcr",
        "rt-pcr positive for brucella", "brucella dna detected", "positive for brucella dna",
    ],
    "Leishmaniasis": [
        "leishmania amastigotes", "amastigotes of leishmania", "intracellular leishmania amastigotes",
        "leishman-donovan bodies", "ld bodies seen", "ld bodies identified", "presence of ld bodies",
        "bone marrow aspirate showing amastigotes", "bone marrow trephine showing amastigotes",
        "splenic aspirate showing amastigotes", "slit-skin smear showing amastigotes",
        "lymph node aspirate showing amastigotes", "skin biopsy showing leishmania amastigotes",
        "leishmania pcr positive", "positive leishmania pcr", "leishmania kdna pcr positive",
        "leishmania its2 pcr positive", "leishmania dna detected",
        "leishmania culture positive", "culture yielded leishmania", "nnn medium yielded leishmania",
        "leishmania promastigotes",
        "positive for leishmania donovani", "positive for leishmania infantum",
        "positive for leishmania major", "positive for leishmania tropica", "positive for leishmania braziliensis",
    ],
    "Typhoid_Fever": [
        "blood culture positive for salmonella typhi", "blood culture positive for s. typhi",
        "blood culture positive for salmonella paratyphi", "blood culture positive for s. paratyphi",
        "blood culture yielded salmonella typhi", "blood culture yielded s. typhi",
        "blood culture yielded salmonella paratyphi", "blood culture grew salmonella typhi",
        "bone marrow culture positive for salmonella typhi", "bone marrow culture positive for s. typhi",
        "bone marrow culture positive for salmonella paratyphi", "bone marrow culture yielded salmonella typhi",
        "salmonella typhi culture positive", "positive salmonella typhi culture", "s. typhi culture positive",
        "salmonella paratyphi culture positive", "s. paratyphi culture positive",
        "salmonella typhi isolated", "salmonella typhi was isolated", "s. typhi was isolated", "isolated salmonella typhi",
        "salmonella enterica serovar typhi isolated",
        "salmonella paratyphi isolated", "salmonella paratyphi a isolated", "salmonella paratyphi b isolated",
        "salmonella paratyphi c isolated", "salmonella paratyphi was isolated", "s. paratyphi was isolated", "isolated salmonella paratyphi",
    ],
    "Cholera": [
        "vibrio cholerae culture positive", "positive vibrio cholerae culture",
        "stool culture positive for vibrio cholerae", "stool culture yielded vibrio cholerae",
        "stool culture grew vibrio cholerae", "stool culture positive for v. cholerae", "stool culture yielded v. cholerae",
        "rectal swab culture positive for vibrio cholerae",
        "isolation of vibrio cholerae", "vibrio cholerae isolated", "vibrio cholerae was isolated",
        "v. cholerae isolated", "v. cholerae was isolated", "isolated vibrio cholerae",
        "vibrio cholerae o1 isolated", "vibrio cholerae o139 isolated",
        "yellow colonies on tcbs agar", "sucrose-fermenting colonies on tcbs agar",
        "tcbs agar grew vibrio", "tcbs agar yielded vibrio",
        "cholera pcr positive", "positive cholera pcr", "vibrio cholerae pcr positive", "v. cholerae pcr positive",
        "cholera toxin pcr positive", "ctxa pcr positive", "vibrio cholerae dna detected",
        "vibrio cholerae o1 seroagglutination", "vibrio cholerae o139 seroagglutination",
        "seroagglutination o1", "seroagglutination o139",
        "agglutination with o1 antisera", "agglutination with o139 antisera",
    ],
    "Rabies": [
        "rabies dfa positive", "positive rabies dfa", "dfa positive for rabies",
        "rabies direct fluorescent antibody positive", "direct fluorescent antibody test positive for rabies",
        "rabies fluorescent antibody test positive", "fluorescent antibody test positive for rabies",
        "rabies drit positive", "direct rapid immunohistochemical test positive for rabies",
        "rabies immunohistochemistry positive", "rabies viral antigen detected", "rabies antigen detected in brain",
        "rabies virus pcr positive", "positive rabies virus pcr",
        "rabies rt-pcr positive", "positive rabies rt-pcr", "rt-pcr positive for rabies",
        "lyssavirus rt-pcr positive", "rabies viral rna detected", "rabies virus isolated",
        "rabies neutralizing antibody detected in csf", "rabies antibody detected in csf", "rabies neutralizing antibody in csf",
    ],
    "Leptospirosis": [
        "leptospira pcr positive", "positive leptospira pcr", "leptospira rt-pcr positive",
        "leptospiral pcr positive", "pcr positive for leptospira",
        "leptospira dna detected", "leptospiral dna detected",
        "leptospira isolated", "isolation of leptospira", "leptospira culture positive",
        "culture positive for leptospira", "blood culture positive for leptospira", "emjh culture positive",
        "leptospira interrogans isolated", "leptospira interrogans pcr positive",
        "mat titer >= 1:400", "mat of 1:400", "mat result was positive at 1:400",
        "mat titer of 1:800", "mat titer of 1:1600", "mat was positive at 1:400",
        "four-fold rise in mat", "4-fold rise in mat", "fourfold rise in mat",
        "mat seroconversion", "four-fold rise in leptospira", "4-fold rise in leptospira",
    ],
    "Yellow_Fever": [
        "yellow fever rt-pcr positive", "positive yellow fever rt-pcr",
        "yellow fever pcr positive", "positive yellow fever pcr",
        "yfv rt-pcr positive", "yfv pcr positive", "rt-pcr positive for yellow fever",
        "yellow fever rna detected", "yellow fever viral rna detected", "yfv rna detected",
        "yellow fever virus isolated", "isolation of yellow fever virus",
        "prnt positive for yellow fever", "positive prnt for yellow fever", "yellow fever prnt positive",
        "yellow fever immunohistochemistry positive", "yellow fever viral antigen detected",
    ],
}

# Tier 2 (E2): Strong Evidence / Serology & Disease-Specific Diagnostic Algorithms
DISEASE_E2_SEROLOGY = {
    "Dengue": [
        "positive dengue igm", "dengue igm positive", "dengue igm reactive", "anti-dengue igm positive",
        "dengue serology positive", "positive dengue serology", "dengue duo positive", "dengue duo igm positive",
        "dengue mac-elisa positive", "positive dengue mac-elisa", "dengue igm mac-elisa",
        "dengue prnt positive", "positive dengue prnt", "plaque reduction neutralization test for dengue",
        "dengue neutralizing antibodies", "dengue seroconversion", "paired dengue serology",
        "four-fold rise in dengue", "4-fold rise in dengue",
    ],
    "Malaria": [
        "plasmodium species identified", "positive plasmodium antigen", "plasmodium antigen detected",
        "malaria antigen positive", "positive malaria antigen",
        "malaria serology positive", "positive malaria serology",
    ],
    "Ebola_Filovirus": [
        "ebola igm positive", "positive ebola igm", "ebola igm elisa positive",
        "ebola antibody-capture elisa positive", "ebola serology positive", "ebola seroconversion",
        "ebola convalescent antibody", "marburg igm positive", "filovirus igm positive",
        "filovirus antigen detected", "ebola antigen detection positive",
        "ebola rapid antigen positive", "ebola antigen rdt positive",
    ],
    "Tuberculosis": [
        "tuberculous granuloma", "showed caseating granuloma", "revealed caseating granuloma",
        "demonstrated caseating granuloma", "caseating granulomatous inflammation",
        "necrotizing granulomatous inflammation with afb",
        "showed caseous necrosis", "revealed caseous necrosis", "demonstrated caseous necrosis",
        "urine lf-lam positive", "positive urine lf-lam", "urine lam positive",
        "mycobacterial culture positive for tb", "mycobacterial culture positive for tuberculosis",
    ],
    "COVID-19": [
        "sars-cov-2 antigen positive", "positive sars-cov-2 antigen",
        "sars-cov-2 rapid antigen positive", "positive sars-cov-2 rapid antigen",
        "covid-19 antigen positive", "positive covid-19 antigen",
        "covid-19 rapid antigen positive", "positive covid-19 rapid antigen",
        "covid antigen positive", "sars-cov-2 nucleocapsid antigen positive",
        "positive rapid antigen test for sars-cov-2", "positive rapid antigen test for covid-19",
        "sars-cov-2 ag-rdt positive", "covid-19 lateral flow positive",
    ],
    "HIV_AIDS": [
        "hiv-1 rna detected", "hiv rna detected", "positive hiv-1 rna", "confirmed hiv-1 rna",
        "hiv-1 nat positive", "positive hiv-1 nat", "hiv nat positive", "positive hiv naat",
        "hiv-1 pcr positive", "positive hiv-1 pcr", "hiv pcr positive",
        "hiv-1 proviral dna positive", "hiv-1 viral load detected", "quantifiable hiv-1 rna",
        "concordant positive hiv serology",
        "hiv-1 western blot positive", "positive hiv western blot", "western blot positive for hiv",
        "hiv-positive", "hiv positive", "hiv-1 positive", "hiv-1-positive",
        "hiv seropositive", "hiv-seropositive", "anti-hiv positive", "anti-hiv-1 positive",
    ],
    "Chikungunya": [
        "positive chikungunya igm", "chikungunya igm positive", "chikungunya igm reactive",
        "positive chkv igm", "chkv igm positive", "chikv igm positive", "anti-chikungunya igm positive",
        "chikungunya serology positive", "positive chikungunya serology",
        "chikungunya prnt positive", "positive chikungunya prnt", "chikv prnt positive",
        "plaque reduction neutralization test for chikungunya", "chikungunya neutralizing antibodies",
        "chikungunya mac-elisa positive", "chikungunya igm mac-elisa",
        "chikungunya seroconversion", "four-fold rise in chikungunya", "4-fold rise in chikungunya",
    ],
    "Zika": [
        "positive zika igm", "zika igm positive", "zika igm reactive",
        "positive zikv igm", "zikv igm positive", "anti-zika igm positive",
        "zika serology positive", "positive zika serology",
        "zika prnt positive", "positive zika prnt", "zikv prnt positive",
        "plaque reduction neutralization test for zika", "zika neutralizing antibodies",
        "zika mac-elisa positive", "zika igm mac-elisa", "paired zika seroconversion",
    ],
    "Brucellosis": [
        "standard tube agglutination positive", "positive standard tube agglutination",
        "wright test positive", "positive wright test", "wright agglutination positive",
        "positive rose bengal", "rose bengal test positive", "rose bengal positive", "rose bengal plate test positive",
        "brucellacapt positive", "positive brucellacapt",
        "brucella agglutination positive", "positive brucella agglutination",
        "brucella serology positive", "positive brucella serology", "seropositive for brucella",
        "coombs test for brucella positive", "positive coombs test for brucella",
        "2-mercaptoethanol test positive for brucella", "brucella 2-mercaptoethanol positive",
        "bmat positive", "brucella microagglutination positive",
        "brucella igm positive", "brucella igg positive", "anti-brucella igm positive", "anti-brucella igg positive",
    ],
    "Leishmaniasis": [
        "positive rk39", "rk39 positive", "rk-39 positive", "positive rk-39", "rk39 reactive",
        "rk39 dipstick positive", "rk39 rapid test positive",
        "visceral leishmaniasis serology positive", "leishmania serology positive",
        "positive anti-leishmania antibodies", "anti-leishmania antibodies detected",
        "leishmania elisa positive", "leishmania ifa positive",
        "katex positive", "positive katex", "leishmania urine antigen positive",
    ],
    "Typhoid_Fever": [
        "s. typhi pcr positive", "positive s. typhi pcr",
        "salmonella typhi pcr positive", "positive salmonella typhi pcr",
        "s. paratyphi pcr positive", "salmonella paratyphi pcr positive",
        "salmonella typhi dna detected", "s. typhi dna detected",
        "stool culture positive for salmonella typhi", "stool culture positive for s. typhi",
        "stool culture yielded salmonella typhi", "urine culture positive for salmonella typhi",
        "urine culture positive for s. typhi",
        "stool culture positive for salmonella paratyphi", "urine culture positive for salmonella paratyphi",
    ],
    "Cholera": [
        "cholera rdt positive", "positive cholera rdt", "rdt positive for cholera", "rdt positive for vibrio cholerae",
        "crystal vc positive", "positive crystal vc", "cholera rapid test positive", "positive cholera rapid test",
        "rapid diagnostic test positive for cholera", "sd bioline cholera positive",
        "shooting-star motility", "darting motility immobilized by antisera",
    ],
    "Rabies": [
        "negri bodies seen", "negri bodies detected", "presence of negri bodies",
        "showed negri bodies", "revealed negri bodies", "demonstrated negri bodies",
        "saliva rt-pcr positive for rabies", "positive saliva rt-pcr for rabies",
        "rabies viral rna detected in saliva", "rabies rna in saliva",
        "ante-mortem rabies pcr positive", "antemortem rabies pcr positive",
        "rabies antigen in nuchal skin biopsy", "nuchal skin biopsy positive for rabies",
        "rffit positive", "positive rffit", "rapid fluorescent focus inhibition test positive",
        "favn positive for rabies", "rabies neutralizing antibody positive", "positive rabies neutralizing antibody",
        "rabies serology positive", "positive rabies serology",
    ],
    "Leptospirosis": [
        "leptospira igm positive", "positive leptospira igm", "leptospira igm reactive",
        "anti-leptospira igm positive", "leptospira igm elisa positive",
        "leptospirosis serology positive", "positive leptospirosis serology", "leptospira serology positive",
        "leptospira rapid test positive", "positive mat", "positive microscopic agglutination test",
        "mat titer >= 1:100", "mat titer of 1:100", "mat titer of 1:200",
    ],
    "Yellow_Fever": [
        "yellow fever igm positive", "positive yellow fever igm", "yellow fever igm reactive",
        "yfv igm positive", "positive yfv igm", "anti-yfv igm positive", "anti-yellow fever igm positive",
        "yellow fever mac-elisa positive", "yellow fever elisa igm positive",
        "yellow fever serology positive", "positive yellow fever serology",
        "yellow fever neutralizing antibodies", "four-fold rise in yellow fever", "seroconversion to yellow fever",
    ],
}

# Tier 3A (E3): Epidemiological Exposures, Vectors, Food/Water & Animal Reservoirs
DISEASE_E3_EPIDEMIOLOGY = {
    "Dengue": [
        "aedes", "mosquito bite", "mosquito bites", "endemic area", "tropical travel",
        "caribbean", "latin america", "southeast asia", "aedes aegypti",
    ],
    "Malaria": [
        "anopheles", "mosquito bite", "mosquito bites", "endemic area",
        "travel to africa", "sub-saharan", "no malaria prophylaxis", "chemoprophylaxis",
        "anopheles mosquito",
    ],
    "Ebola_Filovirus": [
        "bushmeat", "fruit bats", "contact with ebola", "outbreak area",
        "democratic republic of congo", "drc", "uganda", "west africa outbreak",
        "burial ceremony", "ebola treatment unit",
    ],
    "Tuberculosis": [
        "household contact with tb", "contact with active tb", "prison",
        "homeless shelter", "endemic country", "tb contact investigation",
    ],
    "COVID-19": [
        "exposure to covid", "household contact with covid", "covid cluster",
        "covid-19 contact",
    ],
    "HIV_AIDS": [
        "unprotected sexual", "intravenous drug", "iv drug use", "needle stick",
        "blood transfusion", "sex worker", "multiple sexual partners",
    ],
    "Chikungunya": [
        "aedes", "mosquito bite", "mosquito bites", "travel to endemic", "aedes albopictus",
    ],
    "Zika": [
        "aedes", "mosquito bite", "mosquito bites", "sexual transmission",
        "travel to endemic", "brazil", "latin america travel",
    ],
    "Brucellosis": [
        "unpasteurized milk", "raw milk", "unpasteurized cheese", "raw cheese",
        "unpasteurized dairy", "livestock", "sheep", "goats", "cattle",
        "veterinarian", "slaughterhouse", "stockbreeders", "stockbreeder", "farm animals",
    ],
    "Leishmaniasis": [
        "sandfly", "sand fly", "sandflies", "phlebotomus", "lutzomyia",
        "mediterranean travel", "endemic area", "middle east travel", "sandfly bite",
    ],
    "Typhoid_Fever": [
        "street food", "contaminated food", "contaminated water",
        "travel to south asia", "india", "pakistan", "bangladesh", "endemic travel",
    ],
    "Cholera": [
        "contaminated water", "raw seafood", "shellfish", "cholera outbreak",
        "refugee camp", "poor sanitation", "flooding and drinking water",
    ],
    "Rabies": [
        "dog bite", "bat bite", "bitten by a dog", "bitten by a bat",
        "stray dog", "animal bite", "animal scratch", "raccoon", "skunk",
        "fox", "monkey bite",
    ],
    "Leptospirosis": [
        "floodwater", "flooding", "flood", "sewer", "sewage", "rat urine",
        "rodents", "freshwater swimming", "rafting", "paddy field", "farming",
        "occupational exposure to water",
    ],
    "Yellow_Fever": [
        "haemagogus", "aedes", "jungle exposure", "travel to south america",
        "amazon", "travel to west africa", "endemic zone",
    ],
}

# Tier 4A: Explicit Negative Test Results Ruling Out the Target Disease
DISEASE_EXCLUSIONS_LAB = {
    "Dengue": [
        "dengue negative", "dengue pcr negative", "ns1 negative", "dengue igm negative",
        "negative for dengue", "ruled out dengue", "dengue was ruled out", "tested negative for dengue",
    ],
    "Malaria": [
        "smear negative for parasites", "no parasites seen", "malaria negative",
        "negative for malaria", "no plasmodium", "blood smear was negative",
        "rdt was negative for malaria", "ruled out malaria", "thick and thin smear were negative",
        "no malaria parasites", "tested negative for malaria",
    ],
    "Ebola_Filovirus": [
        "ebola negative", "ebola pcr negative", "negative for ebola", "ruled out ebola",
        "tested negative for ebola", "ebola was ruled out",
    ],
    "Tuberculosis": [
        "afb negative", "genexpert negative", "mtb pcr negative",
        "culture negative for m. tuberculosis", "negative for tb", "ruled out tuberculosis",
        "tuberculosis was ruled out", "tested negative for tb",
    ],
    "COVID-19": [
        "covid negative", "covid-19 negative", "sars-cov-2 negative",
        "pcr negative for sars-cov-2", "negative for covid-19", "rapid antigen negative",
        "tested negative for covid", "negative sars-cov-2", "sars-cov-2 was not detected",
        "tested negative for sars-cov-2",
    ],
    "HIV_AIDS": [
        "hiv negative", "nonreactive hiv", "non-reactive hiv", "hiv test was negative",
        "negative for hiv", "both hiv tests negative", "western blot negative",
        "elisa for hiv was negative", "hiv non-reactive", "undetectable hiv viral load",
        "tested negative for hiv",
    ],
    "Chikungunya": [
        "chikungunya negative", "chikungunya pcr negative", "chkv negative",
        "negative for chikungunya", "ruled out chikungunya", "tested negative for chikungunya",
    ],
    "Zika": [
        "zika negative", "zika pcr negative", "negative for zika", "ruled out zika",
        "tested negative for zika",
    ],
    "Brucellosis": [
        "brucella negative", "wright test negative", "rose bengal negative",
        "serology negative for brucella", "negative for brucellosis", "ruled out brucellosis",
        "tested negative for brucellosis",
    ],
    "Leishmaniasis": [
        "leishmania negative", "rk39 negative", "smear negative for leishmania",
        "negative for leishmaniasis", "ruled out leishmaniasis", "tested negative for leishmaniasis",
    ],
    "Typhoid_Fever": [
        "widal negative", "blood culture negative for salmonella",
        "negative for typhoid", "ruled out typhoid", "tested negative for typhoid",
    ],
    "Cholera": [
        "culture negative for vibrio", "negative for cholera", "ruled out cholera",
        "stool culture negative for vibrio", "tested negative for cholera",
    ],
    "Rabies": [
        "negative for rabies", "ruled out rabies", "tested negative for rabies",
    ],
    "Leptospirosis": [
        "mat negative", "leptospira negative", "negative for leptospirosis",
        "ruled out leptospirosis", "tested negative for leptospirosis",
    ],
    "Yellow_Fever": [
        "yellow fever negative", "yellow fever pcr negative", "negative for yellow fever",
        "ruled out yellow fever", "tested negative for yellow fever",
    ],
}

# Tier 4B: Spurious Homonyms & Discourse Mention Contexts (Filter out / Vote 0)
DISEASE_HOMONYMS = {
    "HIV_AIDS": [
        "walking aid", "walking aids", "mobility aid", "mobility aids",
        "hearing aid", "hearing aids", "visual aid", "visual aids",
        "first aid", "band aid", "teaching aid", "mother was hiv-positive",
        "maternal hiv", "partner had hiv",
    ],
    "Malaria": [
        "patent foramen ovale", "foramen ovale", "pfo closure", "pfo", "fossa ovalis",
    ],
    "Ebola_Filovirus": [
        "external ventricular drain", "evd drain", "evd catheter",
        "evd placement", "evd insertion",
        "ebola vaccine", "ebola vaccination", "rvsv-zebov", "ervebo",
    ],
    "COVID-19": [
        "covid-19 vaccine", "covid-19 vaccination", "covid vaccine", "covid vaccination",
        "received bnt162b2", "mrna-1273", "covishield", "sinovac",
        "pfizer-biontech vaccine", "astrazeneca vaccine", "moderna vaccine",
        "post-vaccination", "after vaccination", "received covid-19 vaccine",
        "during the covid-19 pandemic", "in the covid-19 era", "amidst the covid-19 pandemic",
        "during the pandemic", "covid-19 precautions", "ppe precautions",
    ],
    "Yellow_Fever": [
        "yellow fever vaccine", "yellow fever vaccination", "17d vaccine",
        "17d vaccination", "stamaril", "received yellow fever vaccine",
        "yf-vax", "yfv-17d", "yellow fever immunization", "yel-avd", "yel-and",
        "vaccine-associated viscerotropic", "vaccine-associated neurotropic",
    ],
    "Tuberculosis": [
        "bcg vaccine", "bcg vaccination", "family history of tb",
        "father had tb", "mother had tb",
    ],
    "Rabies": [
        "rabies vaccine", "rabies vaccination", "pre-exposure prophylaxis",
        "rabies post-exposure prophylaxis", "rabies pep",
        "rabies immunoglobulin", "rabies immune globulin", "hrig", "erig",
    ],
}

# ─────────────────────────────────────────────────────────────────────────────
# Concluding Diagnostic Frames & Alternative Disease Indicators
# ─────────────────────────────────────────────────────────────────────────────
# Explicit diagnostic confirmation phrasing typically found in title or concluding narrative
# (Excludes weak/treatment phrases like "consistent with" or "started on ... for" per Protocol Section 8)
CONCLUDING_DIAGNOSIS_PATTERNS = [
    r"\b(final|definitive|confirmed|discharge|primary|histological|pathological)\s+diagnosis\s+(?:was|is|of)\s+([a-zA-Z\s\-]{3,45})",
    r"\bwas\s+(?:finally\s+)?diagnosed\s+with\s+([a-zA-Z\s\-]{3,45})",
    r"\bdiagnosis\s+of\s+([a-zA-Z\s\-]{3,45})\s+was\s+(?:confirmed|established|made)\b",
    r"\b(?:biopsy|histopathology|surgical pathology|pathology)\s+(?:revealed|confirmed|showed)\s+([a-zA-Z\s\-]{3,45})",
]
# Explicit non-target disease entities frequently encountered in rule-out case series
COMMON_NON_TARGET_DISEASE_TERMS = [
    "familial mediterranean fever", "fmf",
    "adenocarcinoma", "carcinoma", "lymphoma", "leukemia", "sarcoma", "melanoma",
    "systemic lupus erythematosus", "lupus", "sle",
    "felty syndrome", "rheumatoid arthritis", "juvenile idiopathic arthritis",
    "acinetobacter", "pseudomonas", "klebsiella", "leptotrichia", "enterococcus",
    "kawasaki disease", "still's disease", "adult-onset still",
    "sarcoidosis", "syphilis", "treponema pallidum", "endocarditis",
    "pheochromocytoma", "iga vasculitis", "henoch-schonlein", "vasculitis",
    "hidradenitis suppurativa", "hereditary angioedema", "c1-inh",
    "chagas", "trypanosoma", "cruzi",
    "west nile", "west nile virus", "wnv",
    "cryptococcal", "cryptococcus", "cryptococcosis",
    "leprosy", "mycobacterium leprae", "hansen's disease",
    "cystic fibrosis",
    "lupus nephritis",
    "monkeypox", "mpox",
    "lassa fever",
    "powassan",
    "ramsay hunt", "herpes zoster",
    "cryptosporidium", "cryptosporidiosis",
    "patent foramen ovale", "foramen ovale", "atrial septal defect",
    "vitt", "vaccine-induced immune thrombotic thrombocytopenia",
    "coronary artery atresia",
    "compartment syndrome",
    "necrotizing soft tissue infection", "necrotizing fasciitis",
    "post dengue mania",
    "amebic liver abscess", "entamoeba histolytica",
    "mycobacterium mucogenicum", "non-tuberculous mycobacteria", "ntm",
]
# Generic complications of infectious diseases that must NEVER be flagged as "alternative diseases"
GENERIC_COMPLICATION_BLACKLIST = {
    "ards", "acute respiratory distress syndrome",
    "septic shock", "sepsis", "severe sepsis",
    "multi-organ failure", "multiorgan failure", "multiple organ dysfunction",
    "acute kidney injury", "aki", "renal failure",
    "hepatic failure", "acute liver failure",
    "cardiac arrest", "heart failure", "cardiogenic shock",
    "respiratory failure", "hypoxemic respiratory failure",
    "disseminated intravascular coagulation", "dic",
    "thrombocytopenia", "severe thrombocytopenia",
    "secondary bacterial pneumonia", "bacterial superinfection",
    "encephalopathy", "coagulopathy",
}

# Document Scope Filters: Aggregate Cohorts, Population Studies, and Reviews (Must be excluded)
COHORT_AND_AGGREGATE_PATTERNS = [
    r"\ba total of \d+ (cases|patients)\b",
    r"\bcohort of \d+\b",
    r"\bsystematic (scoping )?review\b",
    r"\bmeta-analysis\b",
    r"\bretrospective study on about \d+\b",
    r"\bmedian age was \d+ years\b",
    r"\bwe analyzed \d+ cases\b",
    r"\btables? \d+[-–\d]* presents? descriptive\b",
    r"\bwhole-of-society response\b",
    r"\bpopulation-level response\b",
    r"\brefugee population spread across\b",
]

# Single Patient Anchor Indicators (Demonstrates single human patient CCU)
SINGLE_PATIENT_ANCHOR_PATTERNS = [
    r"\b(a \d+[\s-]year[\s-]old|a \d+[\s-]month[\s-]old|the patient (is|was) a|a female patient|a male patient|presented with|was admitted (to|with)|born to a|neonate born)\b",
]

# Non-Human / Veterinary Document Patterns (Must be excluded)
NON_HUMAN_PATTERNS = [
    # Veterinary context & institutions
    r"\bveterinary\s+(clinic|hospital|faculty|school|medicine|college|center|service)\b",
    r"\bclinical nutrition service at the ontario veterinary college\b",
    r"\bin companion animals\b",
    r"\banimal cases?\b",
    
    # Explicit single-animal subjects in title or presentation
    r"\b(domestic short-?hair(ed)?|domestic cat|castrated male cat|neutered (male|female) cat)\b",
    r"\b(female|male)\s+(cat|dog|feline|canine)\b",
    r"\b(in|of)\s+a\s+(cat|dog|feline|canine|alpaca|cria|tiger|ferret)\b",
    r"\b(a|the)\s+\d+[\s-](year|month|day|week)[\s-]old[^\.\n]{0,40}\b(cat|dog|feline|canine|alpaca|cria|kitten|puppy|panda|tiger|bulldog|pomeranian|hound)\b",
    
    # Specific animal species/breeds when subjects
    r"\b(alpaca|cria|red panda|american bulldog|pomeranian)\b",
    r"\bcanine\s+(patient|case|leishmaniosis|distemper|parvovirus)\b",
    r"\bfeline\s+(patient|case|leishmaniosis|infectious peritonitis)\b",
    r"\bmeningoencephalomyelitis of unknown origin in cats\b",
    
    # Laboratory animal models
    r"\bmurine model\b",
    r"\bmice were inoculated\b",
    r"\brabbits were\b",
    r"\brats were infected\b",
    r"\bcows were\b",
]

# Pathogen / Organism keywords for Relational Evidence Grounding
DISEASE_ORGANISMS = {
    "Dengue": ["dengue", "denv", "denv-1", "denv-2", "denv-3", "denv-4"],
    "Malaria": ["malaria", "plasmodium", "falciparum", "vivax", "plasmodium ovale", "p. ovale", "malariae", "knowlesi"],
    "Ebola_Filovirus": ["ebola", "marburg", "filovirus", "ebolavirus", "zaire", "sudan ebolavirus", "bundibugyo ebolavirus", "orthoebolavirus", "orthomarburgvirus"],
    "Tuberculosis": ["tuberculosis", "m. tuberculosis", "mycobacterium tuberculosis", "mtb", "mtbc", "tb", "tuberculous", "tubercular"],
    "COVID-19": ["sars-cov-2", "covid-19", "coronavirus disease 2019", "covid19", "2019-ncov", "omicron", "covid"],
    "HIV_AIDS": ["hiv", "human immunodeficiency virus", "aids", "hiv-1", "hiv-2", "antiretroviral", "haart"],
    "Chikungunya": ["chikungunya", "chkv", "chikv", "chicungunha"],
    "Zika": ["zika", "zikv"],
    "Brucellosis": ["brucella", "brucellosis", "melitensis", "abortus", "suis", "canis", "b. melitensis", "b. abortus", "b. suis", "b. canis"],
    "Leishmaniasis": ["leishmania", "amastigote", "amastigotes", "ld body", "ld bodies", "kala-azar", "infantum", "donovani", "tropica", "braziliensis", "leishmania major", "leishmania mexicana", "leishmania panamensis", "leishmania guyanensis", "leishmania amazonensis", "leishmania chagasi", "leishmania aethiopica"],
    "Typhoid_Fever": ["salmonella typhi", "s. typhi", "salmonella paratyphi", "s. paratyphi", "typhoid fever", "enteric fever", "typhoid"],
    "Cholera": ["cholera", "vibrio cholerae", "v. cholerae", "vibrio cholera"],
    "Rabies": ["rabies", "lyssavirus", "negri bodies"],
    "Leptospirosis": ["leptospir", "weil disease", "leptospirosis", "leptospira interrogans"],
    "Yellow_Fever": ["yellow fever", "yfv"],
}

LAB_CONFIRMATORY_ROOTS = [
    "pcr", "rt-pcr", "naat", "culture", "isolate", "isolation", "smear",
    "film", "antigen", "ns1", "genexpert", "xpert", "elisa", "mat", "agglutination",
    "serology", "serological", "seropositive", "igm", "titer", "titre", "biopsy",
    "amastigote", "western blot", "viral load", "rdt", "diagnosed with",
    "confirmed", "identified as", "detected", "yielded", "flagged positive", "grew"
]

import re

# Strict negation regex with word boundaries
COMPILED_NEGATIONS = re.compile(
    r"\b(negative|not detected|no growth|non-reactive|nonreactive|undetectable|undetected|"
    r"non-caseating|noncaseating|false positive|false-positive|without evidence|"
    r"no parasites|no amastigotes|no negri|no acid-fast|did not reveal|did not demonstrate|"
    r"ruled out|no evidence|unremarkable|unrevealing|failed to detect|absence of|sterile|"
    r"did not show|misinterpretation|misinterpreted|misidentification|misidentified)\b",
    re.IGNORECASE,
)

COMPILED_HYPOTHETICAL = re.compile(
    r"\b(rule out|ruling out|differential diagnosis|pending|awaiting)\b",
    re.IGNORECASE,
)

COMPILED_AFFIRMATORY = re.compile(
    r"\b(positive|isolated|isolation|isolate|cultured|detected|detection|yielded|"
    r"flagged positive|grew|growth|demonstrated|confirmed|visualized|visualization|"
    r"revealed|identified|reactive|amplified|found|seen|present|seropositive|"
    r"seroconversion|four-fold|4-fold|fourfold|rising|elevated|concordant|quantifiable)\b",
    re.IGNORECASE,
)

COMPILED_PAST_OR_FAMILY = re.compile(
    r"\b(in childhood|years ago|months ago|past medical history|mother|father|parent|partner|wife|husband|brother|sister|differential diagnosis|suspected but excluded)\b",
    re.IGNORECASE
)

SPECIMEN_WORDS = [
    "blood", "serum", "sera", "plasma", "bone marrow", "csf", "cerebrospinal",
    "nasopharyngeal", "respiratory", "sputum", "stool", "feces", "urine",
    "saliva", "skin", "nuchal", "biopsy", "aspirate", "swab", "tissue",
    "specimen", "sample", "bottle", "bottles", "film", "smear", "trephine",
    "bal", "bronchoalveolar", "swabs"
]

AFFIRMATORY_ACTION_WORDS = [
    "positive", "isolated", "isolation", "isolate", "cultured", "culture",
    "detected", "detection", "yielded", "flagged positive", "grew", "growth",
    "demonstrated", "confirmed", "visualized", "visualization", "revealed",
    "identified", "reactive", "amplified", "found"
]


# ═══════════════════════════════════════════════════════════════════════════════
#  Dynamic Mathematical Titer Parsers (Phase 2)
# ═══════════════════════════════════════════════════════════════════════════════

def _is_negated_or_subthreshold_titer(window: str, match_start_in_window: int) -> bool:
    """Reject negated titers or '< 1:N' / 'below 1:N' comparisons in local window."""
    if COMPILED_NEGATIONS.search(window):
        return True
    prefix = window[:match_start_in_window]
    if re.search(r"(<|less than|below|under)\s*$", prefix):
        return True
    return False


def parse_brucellosis_titer(text: str) -> bool:
    """
    Dynamic mathematical titer parser for Brucellosis.
    Standard Tube Agglutination (STA), Wright agglutination, SAT, or Coombs titer >= 1:160
    is diagnostic in clinically compatible illness. Catches 1:160, 1:320, 1:400, 1:640, 1:800, 1:1280, etc.
    """
    if not text:
        return False
    for clause in re.split(r"[.\n;]", text.lower()):
        for m in re.finditer(r"\b1\s*[:/]\s*(\d+)\b", clause):
            try:
                denom = int(m.group(1))
            except ValueError:
                continue
            if denom < 160:
                continue
            start = max(0, m.start() - 60)
            end = min(len(clause), m.end() + 60)
            window = clause[start:end]
            if _is_negated_or_subthreshold_titer(window, m.start() - start):
                continue
            has_specific = re.search(
                r"(\bbrucell|\bwright\b|\bbrucellacapt\b|\bbmat\b|\bstandard tube agglutination\b|\bserum agglutination)",
                window,
            )
            has_sta_sat = re.search(r"\b(sta|sat)\b", window) and (
                "brucell" in clause or "agglutin" in clause
            )
            if has_specific or has_sta_sat:
                return True
    return False


def parse_leptospirosis_titer(text: str, min_denom: int = 100) -> bool:
    """
    Dynamic mathematical titer parser for Leptospirosis.
    Microscopic Agglutination Test (MAT) titer >= 1:400 (confirmatory E1) or >= 1:100 (E2).
    """
    if not text:
        return False
    for clause in re.split(r"[.\n;]", text.lower()):
        for m in re.finditer(r"\b1\s*[:/]\s*(\d+)\b", clause):
            try:
                denom = int(m.group(1))
            except ValueError:
                continue
            if denom < min_denom:
                continue
            start = max(0, m.start() - 60)
            end = min(len(clause), m.end() + 60)
            window = clause[start:end]
            if _is_negated_or_subthreshold_titer(window, m.start() - start):
                continue
            if re.search(r"(\bmat\b|microscopic agglutin|\bleptospir)", window):
                return True
    return False


def parse_leishmaniasis_titer(text: str, min_denom: int = 800) -> bool:
    """
    Dynamic mathematical titer parser for Leishmaniasis.
    Direct Agglutination Test (DAT) titer >= 1:800 (strong serology E2).
    """
    if not text:
        return False
    for clause in re.split(r"[.\n;]", text.lower()):
        for m in re.finditer(r"\b1\s*[:/]\s*(\d+)\b", clause):
            try:
                denom = int(m.group(1))
            except ValueError:
                continue
            if denom < min_denom:
                continue
            start = max(0, m.start() - 60)
            end = min(len(clause), m.end() + 60)
            window = clause[start:end]
            if _is_negated_or_subthreshold_titer(window, m.start() - start):
                continue
            if re.search(r"(\bdat\b|direct agglutin|\bleishmani)", window):
                return True
    return False


# ═══════════════════════════════════════════════════════════════════════════════
#  Clause-Level E1 & E2 Relational Evidence Matchers
# ═══════════════════════════════════════════════════════════════════════════════

_STEM_ROOTS = {
    "isolat", "serolog", "agglutin", "neutraliz", "histopatholog",
    "microscopic agglutin", "slide agglutin", "direct agglutin",
}


def _compile_root_regex(terms: list) -> re.Pattern | None:
    if not terms:
        return None
    parts = []
    for t in terms:
        esc = re.escape(t)
        if t in _STEM_ROOTS or t == "leptospir":
            parts.append(rf"\b{esc}")
        elif t in {
            "amastigote", "trophozoite", "schizont", "gametocyte",
            "promastigote", "ring form", "smear", "culture", "dipstick",
            "rapid test", "granuloma", "titer", "titre", "lesion", "abscess", "slide", "plate",
        }:
            parts.append(rf"\b{esc}s?\b")
        elif t == "biopsy":
            parts.append(r"\bbiops(?:y|ies)\b")
        else:
            parts.append(rf"\b{esc}\b")
    return re.compile("|".join(parts), re.IGNORECASE)


_DEFAULT_DIRECT_ACTIONS = [
    "isolated", "isolation", "grew", "growth", "yielded", "cultured",
    "detected", "detection", "amplified", "visualized", "identified",
    "demonstrated", "revealed", "confirmed", "positive", "reactive",
]

DISEASE_E1_RELATIONAL_SPECS = {
    "Dengue": {
        "roots": ["ns1", "pcr", "rt-pcr", "rrt-pcr", "naat", "rna", "isolat", "viral culture"],
        "unique_anchors": ["dengue ns1", "denv-1", "denv-2", "denv-3", "denv-4"],
        "direct_pathogens": ["dengue virus", "denv", "denv-1", "denv-2", "denv-3", "denv-4"],
        "direct_actions": ["isolated", "isolation", "detected", "detection", "amplified", "ns1"],
    },
    "Zika": {
        "roots": ["pcr", "rt-pcr", "rrt-pcr", "naat", "rna", "isolat", "viral culture"],
        "unique_anchors": [],
        "direct_pathogens": ["zika virus", "zikv"],
        "direct_actions": ["isolated", "isolation", "detected", "detection", "amplified", "pcr", "rt-pcr", "naat", "rna"],
    },
    "Chikungunya": {
        "roots": ["pcr", "rt-pcr", "rrt-pcr", "naat", "rna", "isolat", "viral culture"],
        "unique_anchors": [],
        "direct_pathogens": ["chikungunya virus", "chikv", "chkv"],
        "direct_actions": ["isolated", "isolation", "detected", "detection", "amplified", "pcr", "rt-pcr", "naat", "rna"],
    },
    "Yellow_Fever": {
        "roots": ["pcr", "rt-pcr", "rrt-pcr", "naat", "rna", "isolat", "prnt", "immunohistochemistry", "ihc", "viral antigen"],
        "unique_anchors": [],
        "direct_pathogens": ["yellow fever virus", "yfv"],
        "direct_actions": ["isolated", "isolation", "detected", "detection", "amplified", "pcr", "rt-pcr", "naat", "rna"],
    },
    "Malaria": {
        "roots": [
            "smear", "blood film", "thick film", "thin film", "giemsa", "rdt",
            "rapid diagnostic", "rapid test", "antigen", "pfhrp2", "pldh", "pcr",
            "lamp", "naat", "dna", "rna", "trophozoite", "schizont", "gametocyte",
            "ring form", "parasitemia", "microscopy",
        ],
        "unique_anchors": ["pfhrp2", "pldh", "binaxnow malaria"],
        "direct_pathogens": [
            "plasmodium", "plasmodium falciparum", "plasmodium vivax",
            "plasmodium malariae", "plasmodium ovale", "p. ovale", "plasmodium knowlesi",
        ],
        "direct_actions": _DEFAULT_DIRECT_ACTIONS,
        "allow_quant": True,
    },
    "Leishmaniasis": {
        "roots": [
            "amastigote", "leishman-donovan", "ld bodies", "promastigote", "pcr",
            "kdna", "its2", "dna", "culture", "nnn", "aspirate", "biopsy",
            "smear", "trephine", "microscopy",
        ],
        "unique_anchors": ["leishman-donovan"],
        "direct_pathogens": ["leishmania", "leishman-donovan", "amastigote", "amastigotes"],
        "direct_actions": _DEFAULT_DIRECT_ACTIONS,
    },
    "Ebola_Filovirus": {
        "roots": ["pcr", "rt-pcr", "naat", "rna", "antigen-capture", "antigen capture", "isolat", "viral culture"],
        "unique_anchors": [],
        "direct_pathogens": [
            "ebola virus", "ebolavirus", "orthoebolavirus", "zaire ebolavirus",
            "sudan ebolavirus", "bundibugyo ebolavirus", "marburg virus",
            "orthomarburgvirus", "filovirus",
        ],
        "direct_actions": _DEFAULT_DIRECT_ACTIONS,
    },
    "Tuberculosis": {
        "roots": [
            "xpert", "genexpert", "truenat", "pcr", "naat", "tb-lamp", "lamp",
            "line probe", "culture", "mgit", "lowenstein-jensen", "isolat",
            "grew", "yielded", "dna", "sputum", "bal", "bronchoalveolar",
            "pleural", "csf", "lymph node", "biopsy", "tissue",
        ],
        "unique_anchors": ["xpert mtb", "mtb/rif", "xpert ultra", "truenat mtb", "tb-lamp"],
        "direct_pathogens": ["mycobacterium tuberculosis", "m. tuberculosis", "mtb", "mtbc"],
        "direct_actions": _DEFAULT_DIRECT_ACTIONS,
    },
    "COVID-19": {
        "roots": ["pcr", "rt-pcr", "naat", "rna", "nucleic acid", "molecular"],
        "unique_anchors": [],
        "direct_pathogens": ["sars-cov-2", "2019-ncov"],
        "direct_actions": _DEFAULT_DIRECT_ACTIONS,
    },
    "HIV_AIDS": {
        "roots": [
            "differentiation", "geenius", "multispot", "completed algorithm", "confirmatory",
            "western blot", "pcr", "nat", "naat", "rna", "proviral", "viral load", "copies",
        ],
        "unique_anchors": [
            "geenius", "hiv-1/2 differentiation", "multispot",
            "hiv-1 rna", "hiv viral load", "hiv-1 viral load",
        ],
        "allow_quant": True,
    },
    "Brucellosis": {
        "roots": ["culture", "isolat", "grew", "yielded", "pcr", "rt-pcr", "dna"],
        "unique_anchors": [],
        "direct_pathogens": [
            "brucella", "brucella melitensis", "brucella abortus", "brucella suis",
            "brucella canis", "b. melitensis", "b. abortus", "b. suis", "b. canis",
        ],
        "direct_actions": ["isolated", "isolation", "grew", "growth", "yielded", "cultured", "detected", "detection", "amplified"],
    },
    "Typhoid_Fever": {
        "roots": ["blood culture", "bone marrow culture", "culture", "isolat", "grew", "yielded"],
        "unique_anchors": [],
        "forbidden": ["widal", "stool", "urine"],
        "direct_pathogens": ["salmonella typhi", "s. typhi", "salmonella paratyphi", "s. paratyphi", "serovar typhi"],
        "direct_actions": ["isolated", "isolation", "grew", "growth", "yielded", "cultured", "identified"],
    },
    "Cholera": {
        "roots": [
            "culture", "tcbs", "isolat", "grew", "yielded", "seroagglutination",
            "antisera", "pcr", "rt-pcr", "ctxa", "toxin", "dna",
        ],
        "unique_anchors": [],
        "direct_pathogens": ["vibrio cholerae", "v. cholerae"],
        "direct_actions": ["isolated", "isolation", "grew", "growth", "yielded", "cultured", "detected", "detection", "identified", "positive", "confirmed"],
    },
    "Rabies": {
        "roots": [
            "dfa", "dfat", "fluorescent antibody", "drit", "immunohistochemistry",
            "ihc", "viral antigen", "brain", "rt-pcr", "pcr", "rna", "isolat", "csf",
        ],
        "unique_anchors": [],
        "direct_pathogens": ["rabies virus", "lyssavirus"],
        "direct_actions": _DEFAULT_DIRECT_ACTIONS,
    },
    "Leptospirosis": {
        "roots": [
            "pcr", "rt-pcr", "naat", "dna", "culture", "isolat", "grew", "yielded",
            "emjh", "seroconversion", "four-fold", "4-fold", "fourfold",
        ],
        "unique_anchors": [],
        "direct_pathogens": ["leptospira", "leptospira interrogans"],
        "direct_actions": ["isolated", "isolation", "grew", "growth", "yielded", "cultured", "detected", "detection", "amplified"],
    },
}

DISEASE_E2_RELATIONAL_SPECS = {
    "Dengue": {
        "roots": [
            "igm", "mac-elisa", "elisa", "serolog", "seroconversion", "prnt",
            "neutraliz", "paired sera", "four-fold", "4-fold", "dengue duo",
            "antibody", "antibodies",
        ],
        "unique_anchors": ["dengue duo"],
    },
    "Zika": {
        "roots": [
            "igm", "mac-elisa", "elisa", "serolog", "seroconversion", "prnt",
            "neutraliz", "paired sera", "antibody", "antibodies",
        ],
        "unique_anchors": [],
    },
    "Chikungunya": {
        "roots": [
            "igm", "mac-elisa", "elisa", "serolog", "seroconversion", "prnt",
            "neutraliz", "paired sera", "four-fold", "4-fold", "antibody", "antibodies",
        ],
        "unique_anchors": [],
    },
    "Yellow_Fever": {
        "roots": [
            "igm", "mac-elisa", "elisa", "serolog", "seroconversion", "prnt",
            "neutraliz", "four-fold", "4-fold", "antibody", "antibodies",
        ],
        "unique_anchors": [],
    },
    "Malaria": {
        "roots": [
            "rdt", "rapid diagnostic", "rapid test", "antigen", "pfhrp2", "pldh",
            "smear", "blood film", "trophozoite", "schizont", "gametocyte",
            "ring form", "parasitemia", "serolog", "microscopy",
        ],
        "unique_anchors": ["pfhrp2", "pldh", "binaxnow malaria"],
        "allow_quant": True,
    },
    "Leishmaniasis": {
        "roots": [
            "rk39", "rk-39", "katex", "serolog", "elisa", "ifa", "dat",
            "direct agglutin", "igg", "antibody", "antibodies", "dipstick",
            "rapid test", "urine antigen",
        ],
        "unique_anchors": ["rk39", "rk-39", "katex"],
    },
    "Ebola_Filovirus": {
        "roots": ["igm", "elisa", "serolog", "seroconversion", "antibody", "antibodies", "antigen", "rdt", "rapid antigen", "lateral flow"],
        "unique_anchors": [],
    },
    "Tuberculosis": {
        "roots": [
            "caseating granuloma", "caseous necrosis", "tuberculous granuloma",
            "lf-lam", "lipoarabinomannan", "histopatholog", "biopsy", "granuloma",
            "culture", "pcr", "xpert", "genexpert", "naat",
            "sputum", "bal", "bronchoalveolar", "pleural", "csf", "lymph node",
        ],
        "unique_anchors": [
            "tuberculous granuloma", "urine lf-lam", "urine lam",
            "lipoarabinomannan", "caseating granuloma", "caseous necrosis",
        ],
        "forbidden": ["non-caseating", "noncaseating"],
    },
    "COVID-19": {
        "roots": ["antigen", "ag-rdt", "rapid antigen", "rapid test", "lateral flow", "nucleocapsid", "pcr", "rt-pcr", "naat", "swab"],
        "unique_anchors": [],
    },
    "HIV_AIDS": {
        "roots": [
            "rna", "viral load", "copies", "nat", "naat", "pcr", "proviral",
            "western blot", "elisa", "immunoassay", "4th generation", "fourth generation",
            "ag/ab", "antigen/antibody", "p24", "serolog", "seropositive",
            "antibody", "antibodies", "differentiation", "geenius", "rapid test",
        ],
        "unique_anchors": ["hiv-1 rna", "hiv viral load", "hiv-1 viral load"],
        "allow_quant": True,
    },
    "Brucellosis": {
        "roots": [
            "serolog", "seropositive", "agglutin", "sta", "sat", "wright",
            "rose bengal", "brucellacapt", "bmat", "coombs", "2-mercaptoethanol",
            "2-me", "elisa", "igm", "igg", "antibody", "antibodies",
            "titer", "titre", "paired",
        ],
        "unique_anchors": ["brucellacapt", "bmat"],
    },
    "Typhoid_Fever": {
        "roots": [
            "pcr", "rt-pcr", "naat", "dna", "stool culture", "urine culture",
            "blood culture", "bone marrow culture", "culture", "isolat",
        ],
        "unique_anchors": [],
        "forbidden": ["widal"],
    },
    "Cholera": {
        "roots": [
            "rdt", "rapid diagnostic", "rapid test", "dipstick", "crystal vc",
            "sd bioline", "antigen", "stool", "rectal swab", "tcbs", "culture",
            "pcr", "seroagglutination", "darkfield", "motility",
        ],
        "unique_anchors": ["crystal vc", "sd bioline cholera", "shooting-star motility"],
    },
    "Rabies": {
        "roots": [
            "negri", "saliva", "nuchal", "skin biopsy", "rffit", "favn",
            "neutraliz", "antibody", "antibodies", "serolog", "rt-pcr", "pcr",
            "rna", "dfa", "antigen",
        ],
        "unique_anchors": ["negri bodies", "negri body", "rffit", "favn"],
    },
    "Leptospirosis": {
        "roots": [
            "igm", "elisa", "serolog", "seropositive", "mat", "microscopic agglutin",
            "antibody", "antibodies", "rapid test", "lateral flow", "slide agglutin",
            "titer", "titre", "paired", "seroconversion",
        ],
        "unique_anchors": [],
    },
}

_CLAUSE_SPLIT_RE = re.compile(
    r"[.\n;]|,\s*(?:but|however|although|whereas|while|despite)\s+",
    re.IGNORECASE,
)
_MALARIA_QUANT_RE = re.compile(
    r"\b(?:[1-9]\d*(?:\.\d+)?|0\.[1-9]\d*)\s*(?:%|percent|parasites\s*/\s*[µu]?l)\b",
    re.IGNORECASE,
)
_HIV_QUANT_RE = re.compile(
    r"\b[1-9][\d,\.]*\s*(?:copies\s*/\s*ml|copies\s+per\s+ml|iu\s*/\s*ml)\b",
    re.IGNORECASE,
)
_COMPILED_SPECIMEN = _compile_root_regex(
    SPECIMEN_WORDS + ["oropharyngeal", "rectal", "pleural", "lymph node", "abscess", "lesion", "pus", "fluid", "slide", "plate", "agar"]
)
_COMPILED_E2_ONLY_TEST = re.compile(
    r"\b(igm|igg|elisa|mac-elisa|serolog\w*|widal|antibod(?:y|ies)|rapid antigen|ag-rdt|lateral flow)\b",
    re.IGNORECASE,
)
_COMPILED_RABIES_E2_ONLY = re.compile(
    r"\b(igm|igg|elisa|serolog\w*|saliva|nuchal|rffit|favn|negri)\b",
    re.IGNORECASE,
)
_COMPILED_CHOLERA_E2_ONLY = re.compile(
    r"\b(rdt|rapid diagnostic|rapid test|crystal vc|sd bioline|dipstick)\b",
    re.IGNORECASE,
)

_COMPILED_ORG_PATTERNS = {
    d: _compile_root_regex(orgs)
    for d, orgs in DISEASE_ORGANISMS.items()
}


def _compile_spec_dict(specs: dict) -> dict:
    compiled = {}
    for d, cfg in specs.items():
        compiled[d] = {
            "roots_re": _compile_root_regex(cfg.get("roots", [])),
            "anchors_re": _compile_root_regex(cfg.get("unique_anchors", [])),
            "forbidden_re": _compile_root_regex(cfg.get("forbidden", [])),
            "direct_pathogens_re": _compile_root_regex(cfg.get("direct_pathogens", [])),
            "direct_actions_re": _compile_root_regex(cfg.get("direct_actions", [])),
            "allow_quant": bool(cfg.get("allow_quant", False)),
        }
    return compiled


_COMPILED_E1_SPECS = _compile_spec_dict(DISEASE_E1_RELATIONAL_SPECS)
_COMPILED_E2_SPECS = _compile_spec_dict(DISEASE_E2_RELATIONAL_SPECS)


def _has_quantitative_burden(clause: str, disease_name: str) -> bool:
    if disease_name == "Malaria":
        if ("parasitemia" in clause or "plasmodium" in clause or "malaria" in clause) and _MALARIA_QUANT_RE.search(clause):
            return True
    elif disease_name == "HIV_AIDS":
        if ("hiv" in clause or "viral load" in clause or "rna" in clause) and _HIV_QUANT_RE.search(clause):
            if not re.search(r"<\s*\d", clause):
                return True
    return False


def _match_relational_clause(text: str, disease_name: str, compiled_specs: dict, is_e1: bool = False) -> bool:
    if not text:
        return False
    spec = compiled_specs.get(disease_name)
    org_re = _COMPILED_ORG_PATTERNS.get(disease_name)
    if not spec or not org_re:
        return False

    homonyms = DISEASE_HOMONYMS.get(disease_name, [])
    roots_re = spec["roots_re"]
    anchors_re = spec["anchors_re"]
    forbidden_re = spec["forbidden_re"]
    direct_pathogens_re = spec["direct_pathogens_re"]
    direct_actions_re = spec["direct_actions_re"]
    allow_quant = spec["allow_quant"]

    for raw_clause in _CLAUSE_SPLIT_RE.split(text.lower()):
        clause = raw_clause.strip()
        if not clause:
            continue
        if any(h in clause for h in homonyms):
            continue
        if forbidden_re and forbidden_re.search(clause):
            continue
        if COMPILED_NEGATIONS.search(clause):
            continue
        if COMPILED_PAST_OR_FAMILY.search(clause):
            continue
        if COMPILED_HYPOTHETICAL.search(clause):
            continue

        has_affirmatory = bool(COMPILED_AFFIRMATORY.search(clause))
        has_quant = allow_quant and _has_quantitative_burden(clause, disease_name)

        if has_affirmatory or has_quant:
            if anchors_re and anchors_re.search(clause):
                return True
            if org_re.search(clause) and (
                (roots_re and roots_re.search(clause)) or has_quant
            ):
                return True
            if is_e1 and disease_name != "HIV_AIDS":
                if org_re.search(clause) and _COMPILED_SPECIMEN and _COMPILED_SPECIMEN.search(clause) and has_affirmatory:
                    if not _COMPILED_E2_ONLY_TEST.search(clause):
                        return True

        if is_e1 and direct_pathogens_re and direct_actions_re:
            if direct_pathogens_re.search(clause) and direct_actions_re.search(clause):
                if _COMPILED_E2_ONLY_TEST.search(clause):
                    continue
                if disease_name == "Rabies" and _COMPILED_RABIES_E2_ONLY.search(clause) and not re.search(r"\b(dfa|dfat|brain|ihc|immunohistochemistry|csf)\b", clause):
                    continue
                if disease_name == "Cholera" and _COMPILED_CHOLERA_E2_ONLY.search(clause):
                    continue
                return True

    return False


def is_valid_relational_affirmation(text: str, disease_name: str) -> bool:
    """
    E1 clause-level relational affirmation:
    Validates [Disease/Organism + E1 Test Root/Specimen] or [Obligate Pathogen + Direct Detection]
    (or unambiguous E1 anchor) + [Affirmatory Result] in the same clause, guarded against
    negation, past/family history, hypotheticals, E2-only tests, and homonyms.
    """
    if not text:
        return False
    if disease_name == "Leptospirosis" and parse_leptospirosis_titer(text, min_denom=400):
        return True
    return _match_relational_clause(text, disease_name, _COMPILED_E1_SPECS, is_e1=True)


def is_valid_e2_relational_affirmation(text: str, disease_name: str) -> bool:
    """
    E2 clause-level relational affirmation:
    Validates [Disease/Organism + E2 Serology/Diagnostic Root] (or unambiguous E2 anchor)
    + [Affirmatory Result or Quantitative Burden] in the same clause, guarded against
    negation, past/family history, hypotheticals, forbidden tests, and homonyms.
    """
    if not text:
        return False
    return _match_relational_clause(text, disease_name, _COMPILED_E2_SPECS, is_e1=False)



