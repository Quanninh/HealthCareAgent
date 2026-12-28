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
| **Generated At** | 2026-12-08 13:24:11 UTC |

## Executive Summary

- **Balanced Accuracy:** 73.39% → **88.81%** (+15.42%)
- **Binary Macro-F1:** 74.68% → **90.38%** (+15.70%)
- **POSITIVE Sensitivity / Recall:** 92.93% → **98.99%**
- **NEGATIVE Specificity (Rule-Out Accuracy):** 53.85% → **78.63%**
- **Clinical Adjudication Success Rate:** 78.41% → **91.43%** (288/315)
- **Net Clinical Gain:** **+41 cases** (+13.02%) — 45 wins vs. 4 regressions
- **Semantic & Lexical Quality:** BERTScore F1 0.8266 → **0.8672**; ROUGE-L Recall 0.1905 → **0.2448**; ROUGE-L F1 0.1125 → **0.2616**
- **Avg Hallucinations / Case:** 0.33 → **0.18**
- **100.0% Fine-Tuned Accuracy Diseases (4):** `Aspergillosis`, `Cryptococcosis`, `Pneumocystis`, `Syphilis`

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| POSITIVE Sensitivity / Recall | 92.93% | 98.99% | +6.06% | +6.52% |
| NEGATIVE Specificity / Rule-Out Accuracy | 53.85% | 78.63% | +24.78% | +46.02% |
| Balanced Accuracy (POS + NEG) | 73.39% | 88.81% | +15.42% | +21.01% |
| Binary Macro-F1 (POS + NEG) | 74.68% | 90.38% | +15.70% | +21.02% |
| POSITIVE F1-Score | 84.40% | 93.56% | +9.16% | +10.85% |
| NEGATIVE F1-Score | 64.95% | 87.20% | +22.25% | +34.26% |
| Clinical Adjudication Success Rate | 78.41% | 91.43% | +13.02% | +16.61% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Base Model | 184 | 14 | 63 | 54 | 92.93% | 53.85% | 77.31% | 81.82% | 73.39% | 74.68% |
| Fine-Tuned | 196 | 2 | 92 | 25 | 98.99% | 78.63% | 88.69% | 97.87% | 88.81% | 90.38% |

## Track 2: Semantic Similarity & Clinical Grounding

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| BERTScore Recall (Length-Fair Primary) | 0.8283 | 0.8603 | +0.0320 | +3.86% |
| BERTScore F1 | 0.8266 | 0.8672 | +0.0406 | +4.91% |
| BERTScore Precision | 0.8254 | 0.8748 | +0.0494 | +5.98% |
| Semantic Presentation Grounding | 0.5008 | 0.4128 | -0.0880 | -17.57% |

### Open-Diagnosis & Grounding Breakdown

| Metric | Base Model | Fine-Tuned | Delta |
| :--- | ---: | ---: | ---: |
| Open Diagnosis Precision | 71.64% | 86.93% | +15.29% |
| Open Diagnosis Recall | 78.41% | 91.43% | +13.02% |
| Open Diagnosis F1 | 73.81% | 88.36% | +14.55% |
| Open Diagnosis Exact Match Rate | 65.40% | 82.86% | +17.46% |
| Avg Hallucinations per Case | 0.33 | 0.18 | -0.15 |
| Evidence-Grounded Reasoning Rate | 100.00% | 100.00% | +0.00% |

## Track 3: 3-Part Protocol Adherence & Lexical Overlap

### Protocol Adherence

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| 3-Part Output Structure Compliance | 100.00% | 100.00% | +0.00% | +0.00% |
| Target Disease Header Match | 99.68% | 98.73% | -0.95% | -0.95% |
| Etiologic Subtype Mention | 86.35% | 95.24% | +8.89% | +10.30% |
| Joint 3-Part Format + Label Success | 78.41% | 91.43% | +13.02% | +16.61% |

### Lexical Overlap (ROUGE)

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| ROUGE-L Recall (Length-Fair) | 0.1905 | 0.2448 | +0.0543 | +28.50% |
| ROUGE-L F1 | 0.1125 | 0.2616 | +0.1491 | +132.53% |
| ROUGE-1 F1 | 0.1859 | 0.3523 | +0.1664 | +89.51% |
| ROUGE-2 F1 | 0.0373 | 0.1312 | +0.0939 | +251.74% |

## Case-Level Clinical Adjudication Transitions

| Transition | Cases | Share |
| :--- | ---: | ---: |
| Fine-Tuned Corrected Base (Wins) | 45 | 14.29% |
| Both Models Clinically Succeeded | 243 | 77.14% |
| Base Succeeded, Fine-Tuned Erred (Regressions) | 4 | 1.27% |
| Both Models Erred | 23 | 7.30% |
| **Net Clinical Diagnostic Gain** | **+41** | **+13.02%** |

## Per-Disease Breakdown (17 Diseases)

| Disease | N (P/N) | Base Acc | FT Acc | Acc Delta | FT Sens | FT Spec | Base BS-F1 | FT BS-F1 | FT ROUGE-L Rec |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 90.91% | 100.00% | +9.09% | 100.00% | 100.00% | 0.8352 | 0.8738 | 0.2604 |
| Brucellosis | 24 (14/10) | 83.33% | 87.50% | +4.17% | 100.00% | 70.00% | 0.8203 | 0.8648 | 0.2146 |
| COVID-19 | 20 (13/7) | 60.00% | 75.00% | +15.00% | 100.00% | 28.57% | 0.8201 | 0.8653 | 0.2465 |
| Cryptococcosis | 20 (14/6) | 95.00% | 100.00% | +5.00% | 100.00% | 100.00% | 0.8346 | 0.8700 | 0.2704 |
| Cytomegalovirus | 21 (11/10) | 71.43% | 90.48% | +19.05% | 100.00% | 80.00% | 0.8307 | 0.8665 | 0.2424 |
| Dengue | 20 (12/8) | 65.00% | 90.00% | +25.00% | 91.67% | 87.50% | 0.8264 | 0.8749 | 0.2659 |
| Echinococcosis | 22 (14/8) | 81.82% | 95.45% | +13.63% | 100.00% | 87.50% | 0.8395 | 0.8867 | 0.3267 |
| HIV_AIDS | 13 (7/6) | 61.54% | 92.31% | +30.77% | 85.71% | 100.00% | 0.8160 | 0.8498 | 0.1734 |
| Histoplasmosis | 14 (9/5) | 85.71% | 92.86% | +7.15% | 100.00% | 80.00% | 0.8304 | 0.8731 | 0.2661 |
| Leishmaniasis | 24 (14/10) | 75.00% | 91.67% | +16.67% | 100.00% | 80.00% | 0.8255 | 0.8619 | 0.1998 |
| Leprosy | 8 (5/3) | 75.00% | 87.50% | +12.50% | 100.00% | 66.67% | 0.8196 | 0.8526 | 0.2101 |
| Malaria | 20 (13/7) | 55.00% | 75.00% | +20.00% | 100.00% | 28.57% | 0.8203 | 0.8631 | 0.2635 |
| Neurocysticercosis | 9 (6/3) | 88.89% | 88.89% | +0.00% | 100.00% | 66.67% | 0.8168 | 0.8530 | 0.1584 |
| Nocardiosis | 10 (7/3) | 80.00% | 80.00% | +0.00% | 100.00% | 33.33% | 0.8114 | 0.8509 | 0.2000 |
| Pneumocystis | 20 (12/8) | 85.00% | 100.00% | +15.00% | 100.00% | 100.00% | 0.8346 | 0.8777 | 0.2547 |
| Syphilis | 21 (14/7) | 80.95% | 100.00% | +19.05% | 100.00% | 100.00% | 0.8230 | 0.8778 | 0.2840 |
| Tuberculosis | 27 (20/7) | 92.59% | 96.30% | +3.71% | 100.00% | 85.71% | 0.8276 | 0.8548 | 0.2255 |

## Clinical Regressions Summary

| # | Pair ID | Target Disease | Ground Truth | Base Pred | Fine-Tuned Pred | FT BERTScore F1 |
| ---: | :--- | :--- | :---: | :---: | :---: | ---: |
| 1 | `PMC10170589_01::Brucellosis` | Brucellosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8268 |
| 2 | `PMC10070335_01::HIV_AIDS` | HIV_AIDS | POSITIVE | POSITIVE | NEGATIVE | 0.8393 |
| 3 | `PMC8548179_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8925 |
| 4 | `PMC2836925_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8486 |
