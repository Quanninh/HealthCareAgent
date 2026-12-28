# Clinical LLM Evaluation Report (Fine-Tuned Model)

## Run Metadata

| Field | Value |
| :--- | :--- |
| **Evaluation Mode** | `finetuned` |
| **Base Model** | `meta-llama/Llama-3.1-8B-Instruct` |
| **Fine-Tuned Adapter** | `/home/koikk/HealthCareAgent/checkpoints/dpo_onpolicy_8b_sft/final_dpo_adapter` |
| **Benchmark Dataset** | `dataset/test_benchmark.jsonl` |
| **Cases Evaluated** | 315 (198 `POSITIVE` / 117 `NEGATIVE`) |
| **BERTScore Backend** | `roberta-large` |
| **Generated At** | 2026-12-27 14:27:30 UTC |

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Score |
| :--- | ---: |
| POSITIVE Sensitivity / Recall | 90.40% |
| NEGATIVE Specificity / Rule-Out Accuracy | 75.21% |
| Balanced Accuracy (POS + NEG) | 82.81% |
| Binary Macro-F1 (POS + NEG) | 83.37% |
| POSITIVE F1-Score | 88.18% |
| NEGATIVE F1-Score | 78.57% |
| Clinical Adjudication Success Rate | 84.76% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fine-Tuned Model | 179 | 19 | 88 | 29 | 90.40% | 75.21% | 86.06% | 82.24% | 82.81% | 83.37% |

## Track 2: Semantic Similarity & Open-Diagnosis Metrics

| Metric | Score |
| :--- | ---: |
| BERTScore Recall | 0.8649 |
| BERTScore F1 | 0.8583 |
| BERTScore Precision | 0.8521 |
| Semantic Presentation Grounding | 0.4619 |
| Open Diagnosis F1 | 80.50% |
| Open Diagnosis Exact Match Rate | 73.65% |
| Avg Hallucinations per Case | 0.29 |

## Track 3: Protocol Adherence & Lexical Overlap

| Metric | Score |
| :--- | ---: |
| 3-Part Output Structure Compliance | 100.00% |
| Target Disease Header Match | 73.02% |
| Etiologic Subtype Mention | 99.37% |
| Joint 3-Part Format + Label Success | 84.76% |
| ROUGE-L Recall (Length-Fair) | 0.2575 |
| ROUGE-L F1 | 0.2259 |
| ROUGE-1 F1 | 0.3250 |
| ROUGE-2 F1 | 0.1086 |

## Per-Disease Breakdown

| Disease | N (P/N) | Label Acc | Sensitivity | Specificity | BERTScore Recall | BERTScore F1 | ROUGE-L Recall |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 90.91% | 100.00% | 77.78% | 0.8730 | 0.8683 | 0.2757 |
| Brucellosis | 24 (14/10) | 75.00% | 85.71% | 60.00% | 0.8613 | 0.8533 | 0.2350 |
| COVID-19 | 20 (13/7) | 70.00% | 84.62% | 42.86% | 0.8679 | 0.8593 | 0.2788 |
| Cryptococcosis | 20 (14/6) | 100.00% | 100.00% | 100.00% | 0.8619 | 0.8592 | 0.2583 |
| Cytomegalovirus | 21 (11/10) | 95.24% | 100.00% | 90.00% | 0.8666 | 0.8620 | 0.2339 |
| Dengue | 20 (12/8) | 90.00% | 91.67% | 87.50% | 0.8733 | 0.8644 | 0.2926 |
| Echinococcosis | 22 (14/8) | 90.91% | 100.00% | 75.00% | 0.8910 | 0.8797 | 0.3463 |
| HIV_AIDS | 13 (7/6) | 69.23% | 71.43% | 66.67% | 0.8426 | 0.8443 | 0.1978 |
| Histoplasmosis | 14 (9/5) | 92.86% | 100.00% | 80.00% | 0.8671 | 0.8629 | 0.2793 |
| Leishmaniasis | 24 (14/10) | 95.83% | 100.00% | 90.00% | 0.8593 | 0.8513 | 0.2345 |
| Leprosy | 8 (5/3) | 87.50% | 100.00% | 66.67% | 0.8581 | 0.8569 | 0.2708 |
| Malaria | 20 (13/7) | 60.00% | 69.23% | 42.86% | 0.8541 | 0.8459 | 0.2471 |
| Neurocysticercosis | 9 (6/3) | 88.89% | 100.00% | 66.67% | 0.8585 | 0.8499 | 0.1998 |
| Nocardiosis | 10 (7/3) | 60.00% | 71.43% | 33.33% | 0.8485 | 0.8447 | 0.2036 |
| Pneumocystis | 20 (12/8) | 100.00% | 100.00% | 100.00% | 0.8768 | 0.8704 | 0.2781 |
| Syphilis | 21 (14/7) | 95.24% | 100.00% | 85.71% | 0.8660 | 0.8627 | 0.2783 |
| Tuberculosis | 27 (20/7) | 70.37% | 70.00% | 71.43% | 0.8557 | 0.8435 | 0.2160 |
