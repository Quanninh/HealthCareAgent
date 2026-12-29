# Clinical LLM Hybrid LightRAG + SFT Evaluation Report

Base + LightRAG vs. SFT + LightRAG comparison across 17 infectious diseases (`POSITIVE` and `NEGATIVE` diagnostic adjudication).

## Run Metadata

| Field | Value |
| :--- | :--- |
| **Evaluation Mode** | `compare` |
| **Base Model** | `meta-llama/Llama-3.1-8B-Instruct` |
| **Fine-Tuned Adapter** | `/home/koikk/Project/HealthCareAgent/checkpoints/final_adapter` |
| **Benchmark Dataset** | `dataset/test_benchmark.jsonl` |
| **Cases Evaluated** | 315 (198 `POSITIVE` / 117 `NEGATIVE`) |
| **BERTScore Backend** | `roberta-large` |
| **LightRAG Enabled** | `True` |
| **LightRAG Mode & Budget** | `mode=mix`, `top_k=10`, `chunk_top_k=5`, `max_total_tokens=1500` |
| **LightRAG Working Dir** | `/home/koikk/Project/HealthCareAgent/lightrag_rag_kb_wd` |
| **Generated At** | 2026-12-28 05:28:29 UTC |

## Executive Summary

- **Balanced Accuracy:** 78.11% → **79.00%** (+0.89%)
- **Binary Macro-F1:** 75.30% → **77.23%** (+1.93%)
- **POSITIVE Sensitivity / Recall:** 68.18% → **74.24%**
- **NEGATIVE Specificity (Rule-Out Accuracy):** 88.03% → **83.76%**
- **Clinical Adjudication Success Rate:** 75.56% → **77.78%** (245/315)
- **Net Clinical Gain:** **+7 cases** (+2.22%) — 36 wins vs. 29 regressions
- **Semantic & Lexical Quality:** BERTScore F1 0.8273 → **0.8583**; ROUGE-L Recall 0.1743 → **0.2087**; ROUGE-L F1 0.1187 → **0.2288**
- **Avg Hallucinations / Case:** 0.18 → **0.27**
- **100.0% SFT + LightRAG Accuracy Diseases (2):** `Neurocysticercosis`, `Pneumocystis`

## LightRAG Retrieval Summary

| Recall@1 | Recall@3 | Recall@5 | MRR@1 | MRR@3 | MRR@5 | Avg Context Chars | Non-Empty Context Rate |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.4444 | 0.6190 | 0.7175 | 0.4444 | 0.5217 | 0.5439 | 4336.0 | 100.00% |

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Base + LightRAG | SFT + LightRAG | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| POSITIVE Sensitivity / Recall | 68.18% | 74.24% | +6.06% | +8.89% |
| NEGATIVE Specificity / Rule-Out Accuracy | 88.03% | 83.76% | -4.27% | -4.85% |
| Balanced Accuracy (POS + NEG) | 78.11% | 79.00% | +0.89% | +1.14% |
| Binary Macro-F1 (POS + NEG) | 75.30% | 77.23% | +1.93% | +2.56% |
| POSITIVE F1-Score | 77.81% | 80.77% | +2.96% | +3.80% |
| NEGATIVE F1-Score | 72.79% | 73.68% | +0.89% | +1.22% |
| Clinical Adjudication Success Rate | 75.56% | 77.78% | +2.22% | +2.94% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Base + LightRAG | 135 | 63 | 103 | 14 | 68.18% | 88.03% | 90.60% | 62.05% | 78.11% | 75.30% |
| SFT + LightRAG | 147 | 51 | 98 | 19 | 74.24% | 83.76% | 88.55% | 65.77% | 79.00% | 77.23% |

## Track 2: Semantic Similarity & Clinical Grounding

| Metric | Base + LightRAG | SFT + LightRAG | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| BERTScore Recall (Length-Fair Primary) | 0.8250 | 0.8490 | +0.0240 | +2.91% |
| BERTScore F1 | 0.8273 | 0.8583 | +0.0310 | +3.75% |
| BERTScore Precision | 0.8299 | 0.8683 | +0.0384 | +4.63% |
| Semantic Presentation Grounding | 0.5112 | 0.4001 | -0.1111 | -21.73% |

### Open-Diagnosis & Grounding Breakdown

| Metric | Base + LightRAG | SFT + LightRAG | Delta |
| :--- | ---: | ---: | ---: |
| Open Diagnosis Precision | 72.65% | 72.91% | +0.26% |
| Open Diagnosis Recall | 75.56% | 77.78% | +2.22% |
| Open Diagnosis F1 | 73.60% | 74.44% | +0.84% |
| Open Diagnosis Exact Match Rate | 69.84% | 68.57% | -1.27% |
| Avg Hallucinations per Case | 0.18 | 0.27 | +0.09 |
| Evidence-Grounded Reasoning Rate | 100.00% | 100.00% | +0.00% |

## Track 3: 3-Part Protocol Adherence & Lexical Overlap

### Protocol Adherence

| Metric | Base + LightRAG | SFT + LightRAG | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| 3-Part Output Structure Compliance | 100.00% | 100.00% | +0.00% | +0.00% |
| Target Disease Header Match | 39.68% | 58.41% | +18.73% | +47.20% |
| Etiologic Subtype Mention | 79.37% | 94.60% | +15.23% | +19.19% |
| Joint 3-Part Format + Label Success | 75.56% | 77.78% | +2.22% | +2.94% |

### Lexical Overlap (ROUGE)

| Metric | Base + LightRAG | SFT + LightRAG | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| ROUGE-L Recall (Length-Fair) | 0.1743 | 0.2087 | +0.0344 | +19.74% |
| ROUGE-L F1 | 0.1187 | 0.2288 | +0.1101 | +92.75% |
| ROUGE-1 F1 | 0.1912 | 0.3173 | +0.1261 | +65.95% |
| ROUGE-2 F1 | 0.0376 | 0.1120 | +0.0744 | +197.87% |

## Case-Level Clinical Adjudication Transitions

| Transition | Cases | Share |
| :--- | ---: | ---: |
| Fine-Tuned Corrected Base (Wins) | 36 | 11.43% |
| Both Models Clinically Succeeded | 209 | 66.35% |
| Base Succeeded, Fine-Tuned Erred (Regressions) | 29 | 9.21% |
| Both Models Erred | 41 | 13.02% |
| **Net Clinical Diagnostic Gain** | **+7** | **+2.22%** |

## Per-Disease Breakdown (17 Diseases)

| Disease | N (P/N) | Base Acc | FT Acc | Acc Delta | FT Sens | FT Spec | Base BS-F1 | FT BS-F1 | FT ROUGE-L Rec |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 95.45% | 95.45% | +0.00% | 92.31% | 100.00% | 0.8380 | 0.8713 | 0.2417 |
| Brucellosis | 24 (14/10) | 70.83% | 58.33% | -12.50% | 57.14% | 60.00% | 0.8166 | 0.8516 | 0.1790 |
| COVID-19 | 20 (13/7) | 50.00% | 70.00% | +20.00% | 69.23% | 71.43% | 0.8206 | 0.8472 | 0.1873 |
| Cryptococcosis | 20 (14/6) | 95.00% | 95.00% | +0.00% | 92.86% | 100.00% | 0.8362 | 0.8651 | 0.2451 |
| Cytomegalovirus | 21 (11/10) | 85.71% | 85.71% | +0.00% | 90.91% | 80.00% | 0.8329 | 0.8632 | 0.2195 |
| Dengue | 20 (12/8) | 60.00% | 50.00% | -10.00% | 33.33% | 75.00% | 0.8256 | 0.8591 | 0.2220 |
| Echinococcosis | 22 (14/8) | 86.36% | 86.36% | +0.00% | 78.57% | 100.00% | 0.8439 | 0.8777 | 0.2796 |
| HIV_AIDS | 13 (7/6) | 69.23% | 76.92% | +7.69% | 71.43% | 83.33% | 0.8168 | 0.8384 | 0.1455 |
| Histoplasmosis | 14 (9/5) | 85.71% | 85.71% | +0.00% | 88.89% | 80.00% | 0.8359 | 0.8720 | 0.2549 |
| Leishmaniasis | 24 (14/10) | 95.83% | 95.83% | +0.00% | 100.00% | 90.00% | 0.8291 | 0.8573 | 0.1806 |
| Leprosy | 8 (5/3) | 62.50% | 25.00% | -37.50% | 0.00% | 66.67% | 0.8151 | 0.8292 | 0.1059 |
| Malaria | 20 (13/7) | 65.00% | 65.00% | +0.00% | 76.92% | 42.86% | 0.8187 | 0.8592 | 0.2290 |
| Neurocysticercosis | 9 (6/3) | 88.89% | 100.00% | +11.11% | 100.00% | 100.00% | 0.8249 | 0.8516 | 0.1558 |
| Nocardiosis | 10 (7/3) | 40.00% | 40.00% | +0.00% | 28.57% | 66.67% | 0.8128 | 0.8385 | 0.1482 |
| Pneumocystis | 20 (12/8) | 75.00% | 100.00% | +25.00% | 100.00% | 100.00% | 0.8339 | 0.8719 | 0.2219 |
| Syphilis | 21 (14/7) | 57.14% | 80.95% | +23.81% | 71.43% | 100.00% | 0.8190 | 0.8608 | 0.2281 |
| Tuberculosis | 27 (20/7) | 77.78% | 74.07% | -3.71% | 65.00% | 100.00% | 0.8264 | 0.8457 | 0.1829 |

## Clinical Regressions Summary

| # | Pair ID | Target Disease | Ground Truth | Base Pred | Fine-Tuned Pred | FT BERTScore F1 |
| ---: | :--- | :--- | :---: | :---: | :---: | ---: |
| 1 | `PMC6252175_01::Aspergillosis` | Aspergillosis | POSITIVE | POSITIVE | NEGATIVE | 0.8610 |
| 2 | `PMC7263116_01::Brucellosis` | Brucellosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8649 |
| 3 | `PMC5629881_01::Brucellosis` | Brucellosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8350 |
| 4 | `PMC10149839_02::COVID-19` | COVID-19 | NEGATIVE | NEGATIVE | POSITIVE | 0.8491 |
| 5 | `PMC10310455_01::COVID-19` | COVID-19 | NEGATIVE | NEGATIVE | POSITIVE | 0.8530 |
| 6 | `PMC7468504_01::COVID-19` | COVID-19 | POSITIVE | POSITIVE | NEGATIVE | 0.8307 |
| 7 | `PMC7792440_01::Cytomegalovirus` | Cytomegalovirus | NEGATIVE | NEGATIVE | POSITIVE | 0.8644 |
| 8 | `PMC4421882_01::Dengue` | Dengue | NEGATIVE | NEGATIVE | POSITIVE | 0.8390 |
| 9 | `PMC11718385_01::Dengue` | Dengue | POSITIVE | POSITIVE | NEGATIVE | 0.8466 |
| 10 | `PMC7020867_01::Dengue` | Dengue | POSITIVE | POSITIVE | NEGATIVE | 0.8869 |
| 11 | `PMC4352732_01::Dengue` | Dengue | POSITIVE | POSITIVE | NEGATIVE | 0.8685 |
| 12 | `PMC4160901_01::Brucellosis` | Brucellosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8422 |
| 13 | `PMC6240708_01::Echinococcosis` | Echinococcosis | POSITIVE | POSITIVE | NEGATIVE | 0.8863 |
| 14 | `PMC8213113_01::Echinococcosis` | Echinococcosis | POSITIVE | POSITIVE | NEGATIVE | 0.8819 |
| 15 | `PMC2684251_01::Echinococcosis` | Echinococcosis | POSITIVE | POSITIVE | NEGATIVE | 0.8820 |
| 16 | `PMC6587139_01::Dengue` | Dengue | NEGATIVE | NEGATIVE | POSITIVE | 0.8450 |
| 17 | `PMC7591031_01::HIV_AIDS` | HIV_AIDS | NEGATIVE | NEGATIVE | POSITIVE | 0.8863 |
| 18 | `PMC10423897_01::HIV_AIDS` | HIV_AIDS | POSITIVE | POSITIVE | NEGATIVE | 0.8358 |
| 19 | `PMC6560963_01::Leishmaniasis` | Leishmaniasis | NEGATIVE | NEGATIVE | POSITIVE | 0.8229 |
| 20 | `PMC5726683_01::Leprosy` | Leprosy | NEGATIVE | NEGATIVE | POSITIVE | 0.8302 |
| 21 | `PMC7411477_01::Leprosy` | Leprosy | POSITIVE | POSITIVE | NEGATIVE | 0.8452 |
| 22 | `PMC7083362_01::Leprosy` | Leprosy | POSITIVE | POSITIVE | NEGATIVE | 0.8164 |
| 23 | `PMC9300819_01::Leprosy` | Leprosy | POSITIVE | POSITIVE | NEGATIVE | 0.8127 |
| 24 | `PMC6388674_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8317 |
| 25 | `PMC8548179_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8969 |
| 26 | `PMC2822792_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8159 |
| 27 | `PMC4998259_01::Nocardiosis` | Nocardiosis | POSITIVE | POSITIVE | NEGATIVE | 0.8591 |
| 28 | `PMC2647170_01::Cytomegalovirus` | Cytomegalovirus | NEGATIVE | NEGATIVE | POSITIVE | 0.8459 |
| 29 | `PMC6779781_01::Tuberculosis` | Tuberculosis | POSITIVE | POSITIVE | NEGATIVE | 0.8445 |
