# Clinical LLM Evaluation Report (Fine-Tuned Model)

## Run Metadata

| Field | Value |
| :--- | :--- |
| **Evaluation Mode** | `finetuned` |
| **Base Model** | `meta-llama/Llama-3.1-8B-Instruct` |
| **Fine-Tuned Adapter** | `/home/koikk/HealthCareAgent/checkpoints/dpo_8b_sft/final_dpo_adapter` |
| **Benchmark Dataset** | `dataset/test_benchmark.jsonl` |
| **Cases Evaluated** | 315 (198 `POSITIVE` / 117 `NEGATIVE`) |
| **BERTScore Backend** | `roberta-large` |
| **Generated At** | 2026-12-21 19:59:39 UTC |

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Score |
| :--- | ---: |
| POSITIVE Sensitivity / Recall | 89.39% |
| NEGATIVE Specificity / Rule-Out Accuracy | 84.62% |
| Balanced Accuracy (POS + NEG) | 87.00% |
| Binary Macro-F1 (POS + NEG) | 86.81% |
| POSITIVE F1-Score | 90.08% |
| NEGATIVE F1-Score | 83.54% |
| Clinical Adjudication Success Rate | 87.62% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fine-Tuned Model | 177 | 21 | 99 | 18 | 89.39% | 84.62% | 90.77% | 82.50% | 87.00% | 86.81% |

## Track 2: Semantic Similarity & Open-Diagnosis Metrics

| Metric | Score |
| :--- | ---: |
| BERTScore Recall | 0.8582 |
| BERTScore F1 | 0.8638 |
| BERTScore Precision | 0.8699 |
| Semantic Presentation Grounding | 0.4117 |
| Open Diagnosis F1 | 84.60% |
| Open Diagnosis Exact Match Rate | 78.73% |
| Avg Hallucinations per Case | 0.19 |

## Track 3: Protocol Adherence & Lexical Overlap

| Metric | Score |
| :--- | ---: |
| 3-Part Output Structure Compliance | 99.68% |
| Target Disease Header Match | 73.97% |
| Etiologic Subtype Mention | 97.78% |
| Joint 3-Part Format + Label Success | 87.62% |
| ROUGE-L Recall (Length-Fair) | 0.2358 |
| ROUGE-L F1 | 0.2506 |
| ROUGE-1 F1 | 0.3418 |
| ROUGE-2 F1 | 0.1271 |

## Per-Disease Breakdown

| Disease | N (P/N) | Label Acc | Sensitivity | Specificity | BERTScore Recall | BERTScore F1 | ROUGE-L Recall |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 95.45% | 100.00% | 88.89% | 0.8666 | 0.8743 | 0.2540 |
| Brucellosis | 24 (14/10) | 79.17% | 85.71% | 70.00% | 0.8539 | 0.8598 | 0.2053 |
| COVID-19 | 20 (13/7) | 70.00% | 76.92% | 57.14% | 0.8586 | 0.8590 | 0.2227 |
| Cryptococcosis | 20 (14/6) | 100.00% | 100.00% | 100.00% | 0.8624 | 0.8688 | 0.2729 |
| Cytomegalovirus | 21 (11/10) | 90.48% | 100.00% | 80.00% | 0.8619 | 0.8671 | 0.2202 |
| Dengue | 20 (12/8) | 75.00% | 75.00% | 75.00% | 0.8684 | 0.8708 | 0.2618 |
| Echinococcosis | 22 (14/8) | 100.00% | 100.00% | 100.00% | 0.8785 | 0.8831 | 0.3161 |
| HIV_AIDS | 13 (7/6) | 84.62% | 71.43% | 100.00% | 0.8308 | 0.8403 | 0.1621 |
| Histoplasmosis | 14 (9/5) | 92.86% | 100.00% | 80.00% | 0.8595 | 0.8756 | 0.2867 |
| Leishmaniasis | 24 (14/10) | 95.83% | 100.00% | 90.00% | 0.8527 | 0.8570 | 0.2066 |
| Leprosy | 8 (5/3) | 75.00% | 80.00% | 66.67% | 0.8402 | 0.8513 | 0.2078 |
| Malaria | 20 (13/7) | 75.00% | 84.62% | 57.14% | 0.8545 | 0.8598 | 0.2550 |
| Neurocysticercosis | 9 (6/3) | 100.00% | 100.00% | 100.00% | 0.8446 | 0.8473 | 0.1479 |
| Nocardiosis | 10 (7/3) | 70.00% | 71.43% | 66.67% | 0.8364 | 0.8417 | 0.1694 |
| Pneumocystis | 20 (12/8) | 100.00% | 100.00% | 100.00% | 0.8660 | 0.8752 | 0.2381 |
| Syphilis | 21 (14/7) | 95.24% | 92.86% | 100.00% | 0.8616 | 0.8727 | 0.2834 |
| Tuberculosis | 27 (20/7) | 81.48% | 75.00% | 100.00% | 0.8551 | 0.8514 | 0.2025 |
