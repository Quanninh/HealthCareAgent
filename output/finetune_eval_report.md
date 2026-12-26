# Clinical LLM Fine-Tuning Evaluation Report

Base vs. QLoRA Fine-Tuned comparison across 17 infectious diseases (`POSITIVE` and `NEGATIVE` diagnostic adjudication).

## Run Metadata

| Field | Value |
| :--- | :--- |
| **Evaluation Mode** | `compare` |
| **Base Model** | `meta-llama/Llama-3.1-8B-Instruct` |
| **Fine-Tuned Adapter** | `/home/koikk/HealthCareAgent/checkpoints/final_adapter` |
| **Benchmark Dataset** | `dataset/test_benchmark.jsonl` |
| **Cases Evaluated** | 315 (198 `POSITIVE` / 117 `NEGATIVE`) |
| **BERTScore Backend** | `roberta-large` |
| **Generated At** | 2026-12-18 15:27:36 UTC |

## Executive Summary

- **Balanced Accuracy:** 82.98% → **86.91%** (+3.93%)
- **Binary Macro-F1:** 81.36% → **87.04%** (+5.68%)
- **POSITIVE Sensitivity / Recall:** 78.79% → **90.91%**
- **NEGATIVE Specificity (Rule-Out Accuracy):** 87.18% → **82.91%**
- **Clinical Adjudication Success Rate:** 81.90% → **87.94%** (277/315)
- **Net Clinical Gain:** **+19 cases** (+6.03%) — 38 wins vs. 19 regressions
- **Semantic & Lexical Quality:** BERTScore F1 0.8262 → **0.8649**; ROUGE-L Recall 0.1932 → **0.2406**; ROUGE-L F1 0.1114 → **0.2569**
- **Avg Hallucinations / Case:** 0.22 → **0.22**
- **100.0% Fine-Tuned Accuracy Diseases (4):** `Aspergillosis`, `Cryptococcosis`, `Pneumocystis`, `Syphilis`

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| POSITIVE Sensitivity / Recall | 78.79% | 90.91% | +12.12% | +15.38% |
| NEGATIVE Specificity / Rule-Out Accuracy | 87.18% | 82.91% | -4.27% | -4.90% |
| Balanced Accuracy (POS + NEG) | 82.98% | 86.91% | +3.93% | +4.74% |
| Binary Macro-F1 (POS + NEG) | 81.36% | 87.04% | +5.68% | +6.98% |
| POSITIVE F1-Score | 84.55% | 90.45% | +5.90% | +6.98% |
| NEGATIVE F1-Score | 78.16% | 83.62% | +5.46% | +6.99% |
| Clinical Adjudication Success Rate | 81.90% | 87.94% | +6.04% | +7.37% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Base Model | 156 | 42 | 102 | 15 | 78.79% | 87.18% | 91.23% | 70.83% | 82.98% | 81.36% |
| Fine-Tuned | 180 | 18 | 97 | 20 | 90.91% | 82.91% | 90.00% | 84.35% | 86.91% | 87.04% |

## Track 2: Semantic Similarity & Clinical Grounding

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| BERTScore Recall (Length-Fair Primary) | 0.8302 | 0.8579 | +0.0277 | +3.34% |
| BERTScore F1 | 0.8262 | 0.8649 | +0.0387 | +4.68% |
| BERTScore Precision | 0.8227 | 0.8726 | +0.0499 | +6.07% |
| Semantic Presentation Grounding | 0.5246 | 0.4129 | -0.1117 | -21.29% |

### Open-Diagnosis & Grounding Breakdown

| Metric | Base Model | Fine-Tuned | Delta |
| :--- | ---: | ---: | ---: |
| Open Diagnosis Precision | 74.66% | 83.25% | +8.59% |
| Open Diagnosis Recall | 80.32% | 87.94% | +7.62% |
| Open Diagnosis F1 | 76.39% | 84.73% | +8.34% |
| Open Diagnosis Exact Match Rate | 69.84% | 79.05% | +9.21% |
| Avg Hallucinations per Case | 0.22 | 0.22 | +0.00 |
| Evidence-Grounded Reasoning Rate | 100.00% | 100.00% | +0.00% |

## Track 3: 3-Part Protocol Adherence & Lexical Overlap

### Protocol Adherence

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| 3-Part Output Structure Compliance | 99.68% | 100.00% | +0.32% | +0.32% |
| Target Disease Header Match | 42.22% | 73.97% | +31.75% | +75.20% |
| Etiologic Subtype Mention | 90.48% | 96.83% | +6.35% | +7.02% |
| Joint 3-Part Format + Label Success | 81.59% | 87.94% | +6.35% | +7.78% |

### Lexical Overlap (ROUGE)

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| ROUGE-L Recall (Length-Fair) | 0.1932 | 0.2406 | +0.0474 | +24.53% |
| ROUGE-L F1 | 0.1114 | 0.2569 | +0.1455 | +130.61% |
| ROUGE-1 F1 | 0.1847 | 0.3442 | +0.1595 | +86.36% |
| ROUGE-2 F1 | 0.0379 | 0.1309 | +0.0930 | +245.38% |

## Case-Level Clinical Adjudication Transitions

| Transition | Cases | Share |
| :--- | ---: | ---: |
| Fine-Tuned Corrected Base (Wins) | 38 | 12.06% |
| Both Models Clinically Succeeded | 239 | 75.87% |
| Base Succeeded, Fine-Tuned Erred (Regressions) | 19 | 6.03% |
| Both Models Erred | 19 | 6.03% |
| **Net Clinical Diagnostic Gain** | **+19** | **+6.03%** |

## Per-Disease Breakdown (17 Diseases)

| Disease | N (P/N) | Base Acc | FT Acc | Acc Delta | FT Sens | FT Spec | Base BS-F1 | FT BS-F1 | FT ROUGE-L Rec |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 100.00% | 100.00% | +0.00% | 100.00% | 100.00% | 0.8389 | 0.8744 | 0.2546 |
| Brucellosis | 24 (14/10) | 75.00% | 83.33% | +8.33% | 85.71% | 80.00% | 0.8193 | 0.8609 | 0.2154 |
| COVID-19 | 20 (13/7) | 65.00% | 70.00% | +5.00% | 84.62% | 42.86% | 0.8177 | 0.8650 | 0.2310 |
| Cryptococcosis | 20 (14/6) | 90.00% | 100.00% | +10.00% | 100.00% | 100.00% | 0.8331 | 0.8674 | 0.2667 |
| Cytomegalovirus | 21 (11/10) | 85.71% | 95.24% | +9.53% | 100.00% | 90.00% | 0.8253 | 0.8698 | 0.2494 |
| Dengue | 20 (12/8) | 45.00% | 75.00% | +30.00% | 75.00% | 75.00% | 0.8270 | 0.8672 | 0.2428 |
| Echinococcosis | 22 (14/8) | 90.91% | 95.45% | +4.54% | 100.00% | 87.50% | 0.8431 | 0.8864 | 0.3374 |
| HIV_AIDS | 13 (7/6) | 76.92% | 69.23% | -7.69% | 57.14% | 83.33% | 0.8168 | 0.8411 | 0.1661 |
| Histoplasmosis | 14 (9/5) | 92.86% | 92.86% | +0.00% | 100.00% | 80.00% | 0.8334 | 0.8726 | 0.2705 |
| Leishmaniasis | 24 (14/10) | 100.00% | 95.83% | -4.17% | 100.00% | 90.00% | 0.8285 | 0.8582 | 0.1970 |
| Leprosy | 8 (5/3) | 75.00% | 87.50% | +12.50% | 100.00% | 66.67% | 0.8163 | 0.8531 | 0.2233 |
| Malaria | 20 (13/7) | 80.00% | 70.00% | -10.00% | 84.62% | 42.86% | 0.8160 | 0.8592 | 0.2561 |
| Neurocysticercosis | 9 (6/3) | 88.89% | 88.89% | +0.00% | 100.00% | 66.67% | 0.8173 | 0.8471 | 0.1524 |
| Nocardiosis | 10 (7/3) | 90.00% | 80.00% | -10.00% | 85.71% | 66.67% | 0.8150 | 0.8489 | 0.1947 |
| Pneumocystis | 20 (12/8) | 95.00% | 100.00% | +5.00% | 100.00% | 100.00% | 0.8376 | 0.8791 | 0.2534 |
| Syphilis | 21 (14/7) | 71.43% | 100.00% | +28.57% | 100.00% | 100.00% | 0.8190 | 0.8751 | 0.2863 |
| Tuberculosis | 27 (20/7) | 74.07% | 81.48% | +7.41% | 75.00% | 100.00% | 0.8234 | 0.8505 | 0.2062 |

## Clinical Regressions Summary

| # | Pair ID | Target Disease | Ground Truth | Base Pred | Fine-Tuned Pred | FT BERTScore F1 |
| ---: | :--- | :--- | :---: | :---: | :---: | ---: |
| 1 | `PMC3628232_01::Brucellosis` | Brucellosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8431 |
| 2 | `PMC5629881_01::Brucellosis` | Brucellosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8498 |
| 3 | `PMC8321507_02::COVID-19` | COVID-19 | NEGATIVE | NEGATIVE | POSITIVE | 0.8979 |
| 4 | `PMC10310455_01::COVID-19` | COVID-19 | NEGATIVE | NEGATIVE | POSITIVE | 0.8516 |
| 5 | `PMC8377194_01::COVID-19` | COVID-19 | POSITIVE | POSITIVE | NEGATIVE | 0.8408 |
| 6 | `PMC7792440_01::Cytomegalovirus` | Cytomegalovirus | NEGATIVE | NEGATIVE | POSITIVE | 0.8469 |
| 7 | `PMC4421882_01::Dengue` | Dengue | NEGATIVE | NEGATIVE | POSITIVE | 0.8353 |
| 8 | `PMC6884810_01::Dengue` | Dengue | NEGATIVE | NEGATIVE | POSITIVE | 0.8962 |
| 9 | `PMC10883445_01::Echinococcosis` | Echinococcosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8835 |
| 10 | `PMC10204149_01::Histoplasmosis` | Histoplasmosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8809 |
| 11 | `PMC7591031_01::HIV_AIDS` | HIV_AIDS | NEGATIVE | NEGATIVE | POSITIVE | 0.8723 |
| 12 | `PMC11363842_01::HIV_AIDS` | HIV_AIDS | POSITIVE | POSITIVE | NEGATIVE | 0.8218 |
| 13 | `PMC11363842_01::Tuberculosis` | Tuberculosis | POSITIVE | POSITIVE | NEGATIVE | 0.7903 |
| 14 | `PMC6560963_01::Leishmaniasis` | Leishmaniasis | NEGATIVE | NEGATIVE | POSITIVE | 0.8215 |
| 15 | `PMC8548179_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8685 |
| 16 | `PMC2836925_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8498 |
| 17 | `PMC2822792_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8286 |
| 18 | `PMC2874368_01::Nocardiosis` | Nocardiosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8058 |
| 19 | `PMC5350300_01::Tuberculosis` | Tuberculosis | POSITIVE | POSITIVE | NEGATIVE | 0.8331 |
