# Clinical LLM Fine-Tuning Evaluation Report

Base vs. QLoRA Fine-Tuned comparison across 17 infectious diseases (`POSITIVE` and `NEGATIVE` diagnostic adjudication).

## Run Metadata

| Field | Value |
| :--- | :--- |
| **Evaluation Mode** | `compare` |
| **Base Model** | `meta-llama/Llama-3.2-3B-Instruct` |
| **Fine-Tuned Adapter** | `/home/koikk/HealthCareAgent/checkpoints_llama32_3b/final_adapter` |
| **Benchmark Dataset** | `dataset/test_benchmark.jsonl` |
| **Cases Evaluated** | 315 (198 `POSITIVE` / 117 `NEGATIVE`) |
| **BERTScore Backend** | `roberta-large` |
| **Generated At** | 2026-12-18 07:01:20 UTC |

## Executive Summary

- **Balanced Accuracy:** 74.84% → **77.91%** (+3.07%)
- **Binary Macro-F1:** 73.08% → **77.72%** (+4.64%)
- **POSITIVE Sensitivity / Recall:** 70.20% → **82.32%**
- **NEGATIVE Specificity (Rule-Out Accuracy):** 79.49% → **73.50%**
- **Clinical Adjudication Success Rate:** 73.65% → **79.05%** (249/315)
- **Net Clinical Gain:** **+17 cases** (+5.40%) — 52 wins vs. 35 regressions
- **Semantic & Lexical Quality:** BERTScore F1 0.8249 → **0.8579**; ROUGE-L Recall 0.1826 → **0.2159**; ROUGE-L F1 0.1142 → **0.2321**
- **Avg Hallucinations / Case:** 0.20 → **0.25**
- **100.0% Fine-Tuned Accuracy Diseases (0):** None

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| POSITIVE Sensitivity / Recall | 70.20% | 82.32% | +12.12% | +17.26% |
| NEGATIVE Specificity / Rule-Out Accuracy | 79.49% | 73.50% | -5.99% | -7.54% |
| Balanced Accuracy (POS + NEG) | 74.84% | 77.91% | +3.07% | +4.10% |
| Binary Macro-F1 (POS + NEG) | 73.08% | 77.72% | +4.64% | +6.35% |
| POSITIVE F1-Score | 77.01% | 83.16% | +6.15% | +7.99% |
| NEGATIVE F1-Score | 69.14% | 72.27% | +3.13% | +4.53% |
| Clinical Adjudication Success Rate | 73.65% | 79.05% | +5.40% | +7.33% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Base Model | 139 | 59 | 93 | 24 | 70.20% | 79.49% | 85.28% | 61.18% | 74.84% | 73.08% |
| Fine-Tuned | 163 | 35 | 86 | 31 | 82.32% | 73.50% | 84.02% | 71.07% | 77.91% | 77.72% |

## Track 2: Semantic Similarity & Clinical Grounding

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| BERTScore Recall (Length-Fair Primary) | 0.8262 | 0.8507 | +0.0245 | +2.97% |
| BERTScore F1 | 0.8249 | 0.8579 | +0.0330 | +4.00% |
| BERTScore Precision | 0.8241 | 0.8658 | +0.0417 | +5.06% |
| Semantic Presentation Grounding | 0.5227 | 0.4120 | -0.1107 | -21.18% |

### Open-Diagnosis & Grounding Breakdown

| Metric | Base Model | Fine-Tuned | Delta |
| :--- | ---: | ---: | ---: |
| Open Diagnosis Precision | 69.23% | 75.34% | +6.11% |
| Open Diagnosis Recall | 72.38% | 79.05% | +6.67% |
| Open Diagnosis F1 | 70.23% | 76.56% | +6.33% |
| Open Diagnosis Exact Match Rate | 66.35% | 71.75% | +5.40% |
| Avg Hallucinations per Case | 0.20 | 0.25 | +0.05 |
| Evidence-Grounded Reasoning Rate | 100.00% | 100.00% | +0.00% |

## Track 3: 3-Part Protocol Adherence & Lexical Overlap

### Protocol Adherence

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| 3-Part Output Structure Compliance | 100.00% | 100.00% | +0.00% | +0.00% |
| Target Disease Header Match | 37.78% | 71.75% | +33.97% | +89.92% |
| Etiologic Subtype Mention | 87.94% | 96.83% | +8.89% | +10.11% |
| Joint 3-Part Format + Label Success | 73.65% | 79.05% | +5.40% | +7.33% |

### Lexical Overlap (ROUGE)

| Metric | Base Model | Fine-Tuned | Delta | Rel. Gain |
| :--- | ---: | ---: | ---: | ---: |
| ROUGE-L Recall (Length-Fair) | 0.1826 | 0.2159 | +0.0333 | +18.24% |
| ROUGE-L F1 | 0.1142 | 0.2321 | +0.1179 | +103.24% |
| ROUGE-1 F1 | 0.1839 | 0.3195 | +0.1356 | +73.74% |
| ROUGE-2 F1 | 0.0357 | 0.1049 | +0.0692 | +193.84% |

## Case-Level Clinical Adjudication Transitions

| Transition | Cases | Share |
| :--- | ---: | ---: |
| Fine-Tuned Corrected Base (Wins) | 52 | 16.51% |
| Both Models Clinically Succeeded | 197 | 62.54% |
| Base Succeeded, Fine-Tuned Erred (Regressions) | 35 | 11.11% |
| Both Models Erred | 31 | 9.84% |
| **Net Clinical Diagnostic Gain** | **+17** | **+5.40%** |

## Per-Disease Breakdown (17 Diseases)

| Disease | N (P/N) | Base Acc | FT Acc | Acc Delta | FT Sens | FT Spec | Base BS-F1 | FT BS-F1 | FT ROUGE-L Rec |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 90.91% | 86.36% | -4.55% | 84.62% | 88.89% | 0.8359 | 0.8678 | 0.2362 |
| Brucellosis | 24 (14/10) | 62.50% | 70.83% | +8.33% | 78.57% | 60.00% | 0.8153 | 0.8572 | 0.2176 |
| COVID-19 | 20 (13/7) | 50.00% | 70.00% | +20.00% | 76.92% | 57.14% | 0.8172 | 0.8585 | 0.1975 |
| Cryptococcosis | 20 (14/6) | 95.00% | 95.00% | +0.00% | 92.86% | 100.00% | 0.8318 | 0.8589 | 0.2213 |
| Cytomegalovirus | 21 (11/10) | 80.95% | 80.95% | +0.00% | 90.91% | 70.00% | 0.8268 | 0.8617 | 0.2176 |
| Dengue | 20 (12/8) | 55.00% | 65.00% | +10.00% | 58.33% | 75.00% | 0.8280 | 0.8632 | 0.2344 |
| Echinococcosis | 22 (14/8) | 90.91% | 86.36% | -4.55% | 92.86% | 75.00% | 0.8412 | 0.8751 | 0.3044 |
| HIV_AIDS | 13 (7/6) | 53.85% | 76.92% | +23.07% | 57.14% | 100.00% | 0.8159 | 0.8371 | 0.1468 |
| Histoplasmosis | 14 (9/5) | 92.86% | 85.71% | -7.15% | 100.00% | 60.00% | 0.8298 | 0.8631 | 0.2321 |
| Leishmaniasis | 24 (14/10) | 95.83% | 95.83% | +0.00% | 100.00% | 90.00% | 0.8260 | 0.8611 | 0.1839 |
| Leprosy | 8 (5/3) | 75.00% | 50.00% | -25.00% | 60.00% | 33.33% | 0.8173 | 0.8209 | 0.1583 |
| Malaria | 20 (13/7) | 70.00% | 70.00% | +0.00% | 84.62% | 42.86% | 0.8141 | 0.8567 | 0.2325 |
| Neurocysticercosis | 9 (6/3) | 66.67% | 66.67% | +0.00% | 66.67% | 66.67% | 0.8219 | 0.8455 | 0.1386 |
| Nocardiosis | 10 (7/3) | 40.00% | 80.00% | +40.00% | 85.71% | 66.67% | 0.8134 | 0.8374 | 0.1587 |
| Pneumocystis | 20 (12/8) | 75.00% | 95.00% | +20.00% | 100.00% | 87.50% | 0.8341 | 0.8685 | 0.2232 |
| Syphilis | 21 (14/7) | 57.14% | 80.95% | +23.81% | 85.71% | 71.43% | 0.8205 | 0.8663 | 0.2649 |
| Tuberculosis | 27 (20/7) | 74.07% | 66.67% | -7.40% | 65.00% | 71.43% | 0.8215 | 0.8422 | 0.1825 |

## Clinical Regressions Summary

| # | Pair ID | Target Disease | Ground Truth | Base Pred | Fine-Tuned Pred | FT BERTScore F1 |
| ---: | :--- | :--- | :---: | :---: | :---: | ---: |
| 1 | `PMC5986952_01::Aspergillosis` | Aspergillosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8460 |
| 2 | `PMC9911907_01::Aspergillosis` | Aspergillosis | POSITIVE | POSITIVE | NEGATIVE | 0.8974 |
| 3 | `PMC10183181_01::Aspergillosis` | Aspergillosis | POSITIVE | POSITIVE | NEGATIVE | 0.8832 |
| 4 | `PMC3628232_01::Brucellosis` | Brucellosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8403 |
| 5 | `PMC8321507_02::COVID-19` | COVID-19 | NEGATIVE | NEGATIVE | POSITIVE | 0.8714 |
| 6 | `PMC10310455_01::COVID-19` | COVID-19 | NEGATIVE | NEGATIVE | POSITIVE | 0.8609 |
| 7 | `PMC8113859_01::Cytomegalovirus` | Cytomegalovirus | NEGATIVE | NEGATIVE | POSITIVE | 0.8714 |
| 8 | `PMC7792440_01::Cytomegalovirus` | Cytomegalovirus | NEGATIVE | NEGATIVE | POSITIVE | 0.8533 |
| 9 | `PMC4421882_01::Dengue` | Dengue | NEGATIVE | NEGATIVE | POSITIVE | 0.8625 |
| 10 | `PMC6884810_01::Dengue` | Dengue | NEGATIVE | NEGATIVE | POSITIVE | 0.8690 |
| 11 | `PMC4352732_01::Dengue` | Dengue | POSITIVE | POSITIVE | NEGATIVE | 0.8638 |
| 12 | `PMC10883445_01::Echinococcosis` | Echinococcosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8379 |
| 13 | `PMC4160901_01::Brucellosis` | Brucellosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8455 |
| 14 | `PMC10118874_01::Echinococcosis` | Echinococcosis | POSITIVE | POSITIVE | NEGATIVE | 0.8491 |
| 15 | `PMC9529637_01::Brucellosis` | Brucellosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8490 |
| 16 | `PMC10204149_01::Histoplasmosis` | Histoplasmosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8582 |
| 17 | `PMC4587436_01::Histoplasmosis` | Histoplasmosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8518 |
| 18 | `PMC11363842_01::Tuberculosis` | Tuberculosis | POSITIVE | POSITIVE | NEGATIVE | 0.7877 |
| 19 | `PMC6560963_01::Leishmaniasis` | Leishmaniasis | NEGATIVE | NEGATIVE | POSITIVE | 0.8490 |
| 20 | `PMC4283928_01::Leprosy` | Leprosy | NEGATIVE | NEGATIVE | POSITIVE | 0.7154 |
| 21 | `PMC10018284_01::Leprosy` | Leprosy | NEGATIVE | NEGATIVE | POSITIVE | 0.8228 |
| 22 | `PMC8548179_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8587 |
| 23 | `PMC2836925_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8437 |
| 24 | `PMC5288520_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8154 |
| 25 | `PMC2822792_01::Malaria` | Malaria | NEGATIVE | NEGATIVE | POSITIVE | 0.8333 |
| 26 | `PMC3323262_01::Malaria` | Malaria | POSITIVE | POSITIVE | NEGATIVE | 0.8227 |
| 27 | `PMC4535012_01::Neurocysticercosis` | Neurocysticercosis | POSITIVE | POSITIVE | NEGATIVE | 0.8603 |
| 28 | `PMC2874368_01::Pneumocystis` | Pneumocystis | NEGATIVE | NEGATIVE | POSITIVE | 0.8702 |
| 29 | `PMC2647170_01::Cytomegalovirus` | Cytomegalovirus | NEGATIVE | NEGATIVE | POSITIVE | 0.8572 |
| 30 | `PMC6473054_01::Syphilis` | Syphilis | NEGATIVE | NEGATIVE | POSITIVE | 0.8232 |
| 31 | `PMC6589315_01::Syphilis` | Syphilis | NEGATIVE | NEGATIVE | POSITIVE | 0.8516 |
| 32 | `PMC9869191_01::Tuberculosis` | Tuberculosis | NEGATIVE | NEGATIVE | POSITIVE | 0.7896 |
| 33 | `PMC5379782_01::Tuberculosis` | Tuberculosis | NEGATIVE | NEGATIVE | POSITIVE | 0.8596 |
| 34 | `PMC12854188_01::Tuberculosis` | Tuberculosis | POSITIVE | POSITIVE | NEGATIVE | 0.7979 |
| 35 | `PMC4296413_01::Tuberculosis` | Tuberculosis | POSITIVE | POSITIVE | NEGATIVE | 0.8141 |
