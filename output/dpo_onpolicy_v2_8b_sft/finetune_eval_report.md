# Clinical LLM Evaluation Report (Fine-Tuned Model)

## Run Metadata

| Field | Value |
| :--- | :--- |
| **Evaluation Mode** | `finetuned` |
| **Base Model** | `meta-llama/Llama-3.1-8B-Instruct` |
| **Fine-Tuned Adapter** | `/home/koikk/HealthCareAgent/checkpoints/dpo_onpolicy_v2_8b_sft/final_dpo_adapter` |
| **Benchmark Dataset** | `dataset/test_benchmark.jsonl` |
| **Cases Evaluated** | 315 (198 `POSITIVE` / 117 `NEGATIVE`) |
| **BERTScore Backend** | `roberta-large` |
| **Generated At** | 2026-12-28 03:37:22 UTC |

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Score |
| :--- | ---: |
| POSITIVE Sensitivity / Recall | 90.40% |
| NEGATIVE Specificity / Rule-Out Accuracy | 83.76% |
| Balanced Accuracy (POS + NEG) | 87.08% |
| Binary Macro-F1 (POS + NEG) | 87.08% |
| POSITIVE F1-Score | 90.40% |
| NEGATIVE F1-Score | 83.76% |
| Clinical Adjudication Success Rate | 87.94% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fine-Tuned Model | 179 | 19 | 98 | 19 | 90.40% | 83.76% | 90.40% | 83.76% | 87.08% | 87.08% |

## Track 2: Semantic Similarity & Open-Diagnosis Metrics

| Metric | Score |
| :--- | ---: |
| BERTScore Recall | 0.8586 |
| BERTScore F1 | 0.8650 |
| BERTScore Precision | 0.8719 |
| Semantic Presentation Grounding | 0.4146 |
| Open Diagnosis F1 | 84.97% |
| Open Diagnosis Exact Match Rate | 79.68% |
| Avg Hallucinations per Case | 0.20 |

## Track 3: Protocol Adherence & Lexical Overlap

| Metric | Score |
| :--- | ---: |
| 3-Part Output Structure Compliance | 100.00% |
| Target Disease Header Match | 73.65% |
| Etiologic Subtype Mention | 97.78% |
| Joint 3-Part Format + Label Success | 87.94% |
| ROUGE-L Recall (Length-Fair) | 0.2398 |
| ROUGE-L F1 | 0.2544 |
| ROUGE-1 F1 | 0.3432 |
| ROUGE-2 F1 | 0.1282 |

## Per-Disease Breakdown

| Disease | N (P/N) | Label Acc | Sensitivity | Specificity | BERTScore Recall | BERTScore F1 | ROUGE-L Recall |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 100.00% | 100.00% | 100.00% | 0.8650 | 0.8750 | 0.2524 |
| Brucellosis | 24 (14/10) | 79.17% | 85.71% | 70.00% | 0.8532 | 0.8614 | 0.2125 |
| COVID-19 | 20 (13/7) | 70.00% | 84.62% | 42.86% | 0.8594 | 0.8630 | 0.2300 |
| Cryptococcosis | 20 (14/6) | 100.00% | 100.00% | 100.00% | 0.8604 | 0.8678 | 0.2688 |
| Cytomegalovirus | 21 (11/10) | 95.24% | 100.00% | 90.00% | 0.8637 | 0.8696 | 0.2403 |
| Dengue | 20 (12/8) | 75.00% | 75.00% | 75.00% | 0.8674 | 0.8673 | 0.2550 |
| Echinococcosis | 22 (14/8) | 95.45% | 100.00% | 87.50% | 0.8835 | 0.8852 | 0.3334 |
| HIV_AIDS | 13 (7/6) | 69.23% | 57.14% | 83.33% | 0.8309 | 0.8424 | 0.1664 |
| Histoplasmosis | 14 (9/5) | 92.86% | 100.00% | 80.00% | 0.8588 | 0.8731 | 0.2617 |
| Leishmaniasis | 24 (14/10) | 95.83% | 100.00% | 90.00% | 0.8545 | 0.8609 | 0.2038 |
| Leprosy | 8 (5/3) | 87.50% | 100.00% | 66.67% | 0.8466 | 0.8564 | 0.2483 |
| Malaria | 20 (13/7) | 75.00% | 84.62% | 57.14% | 0.8506 | 0.8558 | 0.2479 |
| Neurocysticercosis | 9 (6/3) | 100.00% | 100.00% | 100.00% | 0.8451 | 0.8495 | 0.1530 |
| Nocardiosis | 10 (7/3) | 80.00% | 85.71% | 66.67% | 0.8368 | 0.8452 | 0.1783 |
| Pneumocystis | 20 (12/8) | 100.00% | 100.00% | 100.00% | 0.8697 | 0.8790 | 0.2577 |
| Syphilis | 21 (14/7) | 95.24% | 92.86% | 100.00% | 0.8609 | 0.8747 | 0.2866 |
| Tuberculosis | 27 (20/7) | 81.48% | 75.00% | 100.00% | 0.8547 | 0.8516 | 0.2007 |
