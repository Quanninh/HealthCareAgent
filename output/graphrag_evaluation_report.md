# Clinical GraphRAG Evaluation Report

- **Generated At:** 2026-12-14 14:54:02
- **Generator & Extractor Model:** `meta-llama/Llama-3.1-8B-Instruct`
- **Embedding Model:** `sentence-transformers/all-MiniLM-L6-v2`
- **Knowledge Graph Directory:** `graphrag_kb_wd`
- **Setup:** Zero-Leakage KB (`dataset/rag_knowledge_base.jsonl`, 436 records) -> Held-out Eval (`dataset/test_benchmark.jsonl`, SOAP Subjective + Objective only)

## 1. Executive Summary (`Diag_Acc(%)`, `Recall@1,3,5`, `MRR@1,3,5`)

| Stage             |   Samples |   Diag_Acc(%) |   Recall@1 |   Recall@3 |   Recall@5 |   MRR@1 |   MRR@3 |   MRR@5 |   Diff_Recall@1 |   Diff_Recall@3 |   Diff_Recall@5 |   Diff_MRR@1 |   Diff_MRR@3 |   Diff_MRR@5 |
|:------------------|----------:|--------------:|-----------:|-----------:|-----------:|--------:|--------:|--------:|----------------:|----------------:|----------------:|-------------:|-------------:|-------------:|
| GraphRAG_Positive |       198 |         70.71 |     0.5202 |     0.7727 |     0.8737 |  0.5202 |  0.6296 |  0.6519 |          0.7121 |          0.8586 |          0.8889 |       0.7121 |       0.7769 |       0.784  |
| GraphRAG_Negative |       117 |         17.09 |     0.2479 |     0.5556 |     0.6752 |  0.2479 |  0.3818 |  0.4095 |          0.2735 |          0.453  |          0.547  |       0.2735 |       0.349  |       0.3699 |
| GraphRAG_Overall  |       315 |         50.79 |     0.419  |     0.6921 |     0.8    |  0.419  |  0.5376 |  0.5619 |          0.5492 |          0.7079 |          0.7619 |       0.5492 |       0.618  |       0.6302 |

## 2. Per-Disease Breakdown (Positive Test Cases)

| Target Disease | N | Diag_Acc(%) | Recall@1 | Recall@3 | Recall@5 | MRR@5 | Diff_Recall@5 | Diff_MRR@5 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Aspergillosis** | 13 | 76.92 | 0.3077 | 0.5385 | 0.9231 | 0.4821 | 1.0000 | 0.8846 |
| **Brucellosis** | 14 | 85.71 | 0.5000 | 0.7143 | 0.7857 | 0.6095 | 0.9286 | 0.8929 |
| **COVID-19** | 13 | 76.92 | 0.7692 | 1.0000 | 1.0000 | 0.8846 | 1.0000 | 0.8718 |
| **Cryptococcosis** | 14 | 78.57 | 0.2857 | 0.6429 | 0.7857 | 0.4845 | 0.8571 | 0.8214 |
| **Cytomegalovirus** | 11 | 36.36 | 0.2727 | 0.6364 | 0.8182 | 0.4758 | 0.8182 | 0.5606 |
| **Dengue** | 12 | 83.33 | 0.9167 | 0.9167 | 1.0000 | 0.9333 | 1.0000 | 0.9167 |
| **Echinococcosis** | 14 | 85.71 | 0.6429 | 0.9286 | 0.9286 | 0.7619 | 0.9286 | 0.8810 |
| **HIV/AIDS** | 7 | 57.14 | 0.4286 | 0.8571 | 0.8571 | 0.6190 | 0.8571 | 0.7619 |
| **Histoplasmosis** | 9 | 66.67 | 0.2222 | 0.5556 | 0.7778 | 0.3833 | 0.7778 | 0.7222 |
| **Leishmaniasis** | 14 | 100.00 | 0.7143 | 0.9286 | 0.9286 | 0.8095 | 1.0000 | 1.0000 |
| **Leprosy** | 5 | 80.00 | 0.8000 | 0.8000 | 0.8000 | 0.8000 | 0.8000 | 0.8000 |
| **Malaria** | 13 | 69.23 | 0.5385 | 0.8462 | 1.0000 | 0.7051 | 1.0000 | 0.7885 |
| **Neurocysticercosis** | 6 | 100.00 | 0.6667 | 0.8333 | 1.0000 | 0.7833 | 1.0000 | 1.0000 |
| **Nocardiosis** | 7 | 14.29 | 0.2857 | 0.2857 | 0.2857 | 0.2857 | 0.2857 | 0.1714 |
| **Pneumocystis** | 12 | 66.67 | 0.5833 | 0.7500 | 0.8333 | 0.6694 | 0.9167 | 0.7917 |
| **Syphilis** | 14 | 50.00 | 0.4286 | 0.7857 | 0.8571 | 0.5893 | 0.8571 | 0.6310 |
| **Tuberculosis** | 20 | 60.00 | 0.5000 | 0.8500 | 0.9500 | 0.6808 | 0.8000 | 0.6642 |

## 3. Qualitative Audit Samples (First 5 Cases)

### Sample 1: `PMC9374324_01::Aspergillosis` (NEGATIVE)
- **Target Disease:** `Aspergillosis` | **Predicted:** `OUT_OF_SCOPE` | **Status:** `CORRECT`
- **Ranked Differentials:** `Aspergillosis; Cytomegalovirus; Histoplasmosis; Leprosy; Nocardiosis`
- **Retrieval IR:** R@1=`0.0`, R@3=`0.0`, R@5=`0.0`, MRR@5=`0.0`
- **Differential IR:** Diff_R@1=`1.0`, Diff_R@3=`1.0`, Diff_R@5=`1.0`, Diff_MRR@5=`1.0`
- **Reasoning:** The patient's clinical presentation of recurrent exudative, crusted, pruritic, and painful skin lesions over his scalp, face, and neck, accompanied by high fever and elevated inflammatory markers, initially suggested a possible fungal infection. However, the negative fungal beta-D-glucan, bacterial endotoxin, and Aspergillus antigen testing, along with the normal head CT, chest CT, and abdominal ultrasound, make Aspergillosis less likely. The presence of superficial fungal spores on direct fungal microscopy of the skin crusts and dermoscopy findings of irregular dark-reddish-brown and yellow crust-like structures on a pink background and along hair shafts are suggestive of a superficial fungal infection. However, the biopsy findings of epidermal hyperkeratosis, irregular acanthosis, follicular角 (keratotic) plugging, dyskeratotic corps ronds and grains, superficial dermal vasodilation, and lymphohistiocytic infiltration are characteristic of Darier's disease, a genetic disorder that affects the skin. The patient's family history of Darier's disease further supports this diagnosis.

### Sample 2: `PMC5986952_01::Aspergillosis` (NEGATIVE)
- **Target Disease:** `Aspergillosis` | **Predicted:** `Cryptococcosis` | **Status:** `INCORRECT`
- **Ranked Differentials:** `Cryptococcosis; Aspergillosis; Pneumocystis; Cytomegalovirus; Yellow Fever`
- **Retrieval IR:** R@1=`1.0`, R@3=`1.0`, R@5=`1.0`, MRR@5=`1.0`
- **Differential IR:** Diff_R@1=`0.0`, Diff_R@3=`1.0`, Diff_R@5=`1.0`, Diff_MRR@5=`0.5`
- **Reasoning:** The patient's recurrent episodes of angioedema, fever, myalgias, oliguria, and weight gain, along with marked hypereosinophilia and elevated eosinophil cationic protein, are suggestive of a chronic hypereosinophilic syndrome. The negative specific IgE antibodies for Aspergillus fumigatus and Echinococcus, as well as the negative molecular testing for BCR-ABL, JAK2 V617F, c-KIT D816V, and FIP1L1-PDGFRA, make Aspergillosis and Echinococcosis less likely. The patient's presentation and laboratory findings, including the polyclonal Th2-skewed CD3+CD8- profile, are more consistent with a diagnosis of Cryptococcosis, particularly given the matched symptoms and risks in the Knowledge Graph subgraph.

### Sample 3: `PMC8052165_01::Aspergillosis` (NEGATIVE)
- **Target Disease:** `Aspergillosis` | **Predicted:** `OUT_OF_SCOPE` | **Status:** `CORRECT`
- **Ranked Differentials:** `Tuberculosis; Nocardiosis; Leprosy; Cryptococcosis; Aspergillosis`
- **Retrieval IR:** R@1=`0.0`, R@3=`0.0`, R@5=`1.0`, MRR@5=`0.25`
- **Differential IR:** Diff_R@1=`0.0`, Diff_R@3=`0.0`, Diff_R@5=`1.0`, Diff_MRR@5=`0.2`
- **Reasoning:** The patient's presentation of septic shock, worsening tachycardia, hypotension, hypoxemia, and purulent drainage at the venipuncture site, alongside laboratory findings of leukocytosis, elevated ESR, and D-dimer, suggests a severe infection. However, the presence of MRSA in blood and wound cultures, along with the development of septic pulmonary emboli and suppurative septic thrombophlebitis, indicates a non-target condition (MRSA bacteremia). The clinical presentation does not strongly align with the top-ranked candidate diseases in the Knowledge Graph, and the patient's recent history of multiple sclerosis, chronic migraines, and seizure disorder, alongside the negative HIV-1/2 testing, further complicates the diagnosis.

### Sample 4: `PMC5957066_01::Aspergillosis` (NEGATIVE)
- **Target Disease:** `Aspergillosis` | **Predicted:** `Pneumocystis` | **Status:** `INCORRECT`
- **Ranked Differentials:** `Pneumocystis; COVID-19; Cytomegalovirus; Malaria; Ebola Filovirus`
- **Retrieval IR:** R@1=`0.0`, R@3=`1.0`, R@5=`1.0`, MRR@5=`0.3333333333333333`
- **Differential IR:** Diff_R@1=`0.0`, Diff_R@3=`0.0`, Diff_R@5=`0.0`, Diff_MRR@5=`0.0`
- **Reasoning:** The patient's presentation of fever, cough, and hypoxemia, alongside bilateral nodular lung infiltrates on chest CT, and negative Aspergillus antigen, Candida albicans antigen, beta-D-glucan, and CMV pp65 antigen tests, strongly suggest Pneumocystis pneumonia. The patient's immunocompromised status due to relapsed lymphoma and secondary hypogammaglobulinemia further supports this diagnosis.

### Sample 5: `PMC4379640_01::Aspergillosis` (POSITIVE)
- **Target Disease:** `Aspergillosis` | **Predicted:** `Aspergillosis` | **Status:** `CORRECT`
- **Ranked Differentials:** `Aspergillosis; COVID-19; Nocardiosis; Cholera; Dengue`
- **Retrieval IR:** R@1=`0.0`, R@3=`0.0`, R@5=`0.0`, MRR@5=`0.0`
- **Differential IR:** Diff_R@1=`1.0`, Diff_R@3=`1.0`, Diff_R@5=`1.0`, Diff_MRR@5=`1.0`
- **Reasoning:** The patient's presentation of acute severe respiratory distress, cardiogenic shock, and echocardiographic findings of a vegetation mass on the mitral valve, along with microbiological culture of the excised mitral valve tissue growing Aspergillus fumigatus, strongly supports a diagnosis of Aspergillosis. The patient's recent history of elective mitral valve repair and ascending aortic aneurysm repair may have predisposed her to this opportunistic infection.
