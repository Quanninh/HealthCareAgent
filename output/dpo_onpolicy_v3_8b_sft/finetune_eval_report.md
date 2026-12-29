# Clinical LLM Evaluation Report (Fine-Tuned Model)

## Run Metadata

| Field | Value |
| :--- | :--- |
| **Evaluation Mode** | `finetuned` |
| **Base Model** | `meta-llama/Llama-3.1-8B-Instruct` |
| **Fine-Tuned Adapter** | `/home/koikk/HealthCareAgent/checkpoints/dpo_onpolicy_v3_8b_sft/final_dpo_adapter` |
| **Benchmark Dataset** | `dataset/test_benchmark.jsonl` |
| **Cases Evaluated** | 315 (198 `POSITIVE` / 117 `NEGATIVE`) |
| **BERTScore Backend** | `roberta-large` |
| **Generated At** | 2026-12-28 09:14:25 UTC |

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Score |
| :--- | ---: |
| POSITIVE Sensitivity / Recall | 89.90% |
| NEGATIVE Specificity / Rule-Out Accuracy | 82.91% |
| Balanced Accuracy (POS + NEG) | 86.40% |
| Binary Macro-F1 (POS + NEG) | 86.40% |
| POSITIVE F1-Score | 89.90% |
| NEGATIVE F1-Score | 82.91% |
| Clinical Adjudication Success Rate | 87.30% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fine-Tuned Model | 178 | 20 | 97 | 20 | 89.90% | 82.91% | 89.90% | 82.91% | 86.40% | 86.40% |

## Track 2: Semantic Similarity & Open-Diagnosis Metrics

| Metric | Score |
| :--- | ---: |
| BERTScore Recall | 0.8597 |
| BERTScore F1 | 0.8644 |
| BERTScore Precision | 0.8698 |
| Semantic Presentation Grounding | 0.4199 |
| Open Diagnosis F1 | 84.13% |
| Open Diagnosis Exact Match Rate | 78.41% |
| Avg Hallucinations per Case | 0.21 |

## Track 3: Protocol Adherence & Lexical Overlap

| Metric | Score |
| :--- | ---: |
| 3-Part Output Structure Compliance | 100.00% |
| Target Disease Header Match | 74.92% |
| Etiologic Subtype Mention | 98.41% |
| Joint 3-Part Format + Label Success | 87.30% |
| ROUGE-L Recall (Length-Fair) | 0.2431 |
| ROUGE-L F1 | 0.2540 |
| ROUGE-1 F1 | 0.3431 |
| ROUGE-2 F1 | 0.1279 |

## Per-Disease Breakdown

| Disease | N (P/N) | Label Acc | Sensitivity | Specificity | BERTScore Recall | BERTScore F1 | ROUGE-L Recall |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 95.45% | 100.00% | 88.89% | 0.8652 | 0.8726 | 0.2472 |
| Brucellosis | 24 (14/10) | 83.33% | 85.71% | 80.00% | 0.8535 | 0.8600 | 0.2142 |
| COVID-19 | 20 (13/7) | 70.00% | 84.62% | 42.86% | 0.8579 | 0.8579 | 0.2345 |
| Cryptococcosis | 20 (14/6) | 100.00% | 100.00% | 100.00% | 0.8589 | 0.8659 | 0.2662 |
| Cytomegalovirus | 21 (11/10) | 95.24% | 100.00% | 90.00% | 0.8653 | 0.8704 | 0.2389 |
| Dengue | 20 (12/8) | 75.00% | 75.00% | 75.00% | 0.8650 | 0.8644 | 0.2466 |
| Echinococcosis | 22 (14/8) | 95.45% | 100.00% | 87.50% | 0.8848 | 0.8857 | 0.3500 |
| HIV_AIDS | 13 (7/6) | 69.23% | 57.14% | 83.33% | 0.8366 | 0.8445 | 0.1801 |
| Histoplasmosis | 14 (9/5) | 92.86% | 100.00% | 80.00% | 0.8600 | 0.8739 | 0.2667 |
| Leishmaniasis | 24 (14/10) | 95.83% | 100.00% | 90.00% | 0.8568 | 0.8599 | 0.2052 |
| Leprosy | 8 (5/3) | 75.00% | 80.00% | 66.67% | 0.8390 | 0.8487 | 0.2148 |
| Malaria | 20 (13/7) | 70.00% | 84.62% | 42.86% | 0.8563 | 0.8603 | 0.2557 |
| Neurocysticercosis | 9 (6/3) | 100.00% | 100.00% | 100.00% | 0.8475 | 0.8517 | 0.1775 |
| Nocardiosis | 10 (7/3) | 80.00% | 85.71% | 66.67% | 0.8392 | 0.8473 | 0.1930 |
| Pneumocystis | 20 (12/8) | 100.00% | 100.00% | 100.00% | 0.8700 | 0.8768 | 0.2534 |
| Syphilis | 21 (14/7) | 95.24% | 92.86% | 100.00% | 0.8639 | 0.8772 | 0.2940 |
| Tuberculosis | 27 (20/7) | 81.48% | 75.00% | 100.00% | 0.8567 | 0.8512 | 0.2124 |
