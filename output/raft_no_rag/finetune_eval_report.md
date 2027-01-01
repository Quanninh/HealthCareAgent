# Clinical LLM Evaluation Report (Fine-Tuned Model)

## Run Metadata

| Field | Value |
| :--- | :--- |
| **Evaluation Mode** | `finetuned` |
| **Base Model** | `meta-llama/Llama-3.1-8B-Instruct` |
| **Fine-Tuned Adapter** | `/home/koikk/HealthCareAgent/checkpoints/raft_adapter` |
| **Benchmark Dataset** | `/home/koikk/HealthCareAgent/dataset/test_benchmark.jsonl` |
| **Cases Evaluated** | 315 (198 `POSITIVE` / 117 `NEGATIVE`) |
| **BERTScore Backend** | `roberta-large` |
| **Reasoning Recall Backend** | `local_embedding:sentence-transformers/all-MiniLM-L6-v2` |
| **Generated At** | 2027-01-01 09:52:01 UTC |

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Score |
| :--- | ---: |
| POSITIVE Sensitivity / Recall | 88.38% |
| NEGATIVE Specificity / Rule-Out Accuracy | 80.34% |
| Balanced Accuracy (POS + NEG) | 84.36% |
| Binary Macro-F1 (POS + NEG) | 84.36% |
| POSITIVE F1-Score | 88.38% |
| NEGATIVE F1-Score | 80.34% |
| Clinical Adjudication Success Rate | 85.40% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fine-Tuned Model | 175 | 23 | 94 | 23 | 88.38% | 80.34% | 88.38% | 80.34% | 84.36% | 84.36% |

## Track 2: Semantic Similarity & Open-Diagnosis Metrics

| Metric | Score |
| :--- | ---: |
| BERTScore Recall | 0.8556 |
| BERTScore F1 | 0.8612 |
| BERTScore Precision | 0.8673 |
| Semantic Presentation Grounding | 0.4188 |
| Reasoning Recall (Clinical Steps) | 0.5009 |
| Strict Reasoning Recall | 0.3698 |
| Open Diagnosis F1 | 82.46% |
| Open Diagnosis Exact Match Rate | 77.46% |
| Avg Hallucinations per Case | 0.22 |

### Reasoning Recall by Clinical Facet

| Facet | Recall |
| :--- | ---: |
| Diagnosis | 0.6477 |
| Evidence | 0.6466 |
| Differential | 0.5579 |
| Management | 0.4187 |
| General | 0.2233 |

## Track 3: Protocol Adherence & Lexical Overlap

| Metric | Score |
| :--- | ---: |
| 3-Part Output Structure Compliance | 100.00% |
| Target Disease Header Match | 73.65% |
| Etiologic Subtype Mention | 98.10% |
| Joint 3-Part Format + Label Success | 85.40% |
| ROUGE-L Recall (Length-Fair) | 0.2313 |
| ROUGE-L F1 | 0.2427 |
| ROUGE-1 F1 | 0.3311 |
| ROUGE-2 F1 | 0.1191 |

## Per-Disease Breakdown

| Disease | N (P/N) | Label Acc | Sensitivity | Specificity | BERTScore Recall | BERTScore F1 | ROUGE-L Recall |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 95.45% | 100.00% | 88.89% | 0.8666 | 0.8745 | 0.2590 |
| Brucellosis | 24 (14/10) | 75.00% | 78.57% | 70.00% | 0.8488 | 0.8570 | 0.1978 |
| COVID-19 | 20 (13/7) | 80.00% | 84.62% | 71.43% | 0.8504 | 0.8534 | 0.2143 |
| Cryptococcosis | 20 (14/6) | 100.00% | 100.00% | 100.00% | 0.8526 | 0.8601 | 0.2383 |
| Cytomegalovirus | 21 (11/10) | 90.48% | 90.91% | 90.00% | 0.8598 | 0.8673 | 0.2240 |
| Dengue | 20 (12/8) | 60.00% | 41.67% | 87.50% | 0.8639 | 0.8646 | 0.2670 |
| Echinococcosis | 22 (14/8) | 90.91% | 100.00% | 75.00% | 0.8889 | 0.8880 | 0.3418 |
| HIV_AIDS | 13 (7/6) | 76.92% | 57.14% | 100.00% | 0.8289 | 0.8394 | 0.1560 |
| Histoplasmosis | 14 (9/5) | 92.86% | 100.00% | 80.00% | 0.8522 | 0.8663 | 0.2515 |
| Leishmaniasis | 24 (14/10) | 95.83% | 100.00% | 90.00% | 0.8482 | 0.8537 | 0.1894 |
| Leprosy | 8 (5/3) | 62.50% | 80.00% | 33.33% | 0.8371 | 0.8468 | 0.1920 |
| Malaria | 20 (13/7) | 75.00% | 100.00% | 28.57% | 0.8556 | 0.8576 | 0.2543 |
| Neurocysticercosis | 9 (6/3) | 100.00% | 100.00% | 100.00% | 0.8418 | 0.8460 | 0.1389 |
| Nocardiosis | 10 (7/3) | 70.00% | 100.00% | 0.00% | 0.8393 | 0.8462 | 0.1734 |
| Pneumocystis | 20 (12/8) | 100.00% | 100.00% | 100.00% | 0.8647 | 0.8740 | 0.2515 |
| Syphilis | 21 (14/7) | 95.24% | 92.86% | 100.00% | 0.8607 | 0.8748 | 0.2719 |
| Tuberculosis | 27 (20/7) | 77.78% | 75.00% | 85.71% | 0.8491 | 0.8437 | 0.1988 |
