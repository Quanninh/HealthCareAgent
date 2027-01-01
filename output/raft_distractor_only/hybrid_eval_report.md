# Clinical LLM Evaluation Report (SFT + LightRAG)

## Run Metadata

| Field | Value |
| :--- | :--- |
| **Evaluation Mode** | `finetuned` |
| **Base Model** | `meta-llama/Llama-3.1-8B-Instruct` |
| **Fine-Tuned Adapter** | `/home/koikk/HealthCareAgent/checkpoints/raft_adapter` |
| **Benchmark Dataset** | `/home/koikk/HealthCareAgent/dataset/test_benchmark.jsonl` |
| **Cases Evaluated** | 315 (198 `POSITIVE` / 117 `NEGATIVE`) |
| **BERTScore Backend** | `roberta-large` |
| **LightRAG Enabled** | `True` |
| **LightRAG Mode & Budget** | `mode=mix`, `top_k=10`, `chunk_top_k=5`, `max_total_tokens=1500` |
| **LightRAG Working Dir** | `/home/koikk/HealthCareAgent/lightrag_rag_kb_wd` |
| **Reasoning Recall Backend** | `local_embedding:sentence-transformers/all-MiniLM-L6-v2` |
| **Generated At** | 2027-01-01 11:16:27 UTC |

## LightRAG Retrieval Summary

| Recall@1 | Recall@3 | Recall@5 | MRR@1 | MRR@3 | MRR@5 | Avg Context Chars | Non-Empty Context Rate |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 4384.3 | 100.00% |

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Score |
| :--- | ---: |
| POSITIVE Sensitivity / Recall | 88.38% |
| NEGATIVE Specificity / Rule-Out Accuracy | 76.92% |
| Balanced Accuracy (POS + NEG) | 82.65% |
| Binary Macro-F1 (POS + NEG) | 82.88% |
| POSITIVE F1-Score | 87.50% |
| NEGATIVE F1-Score | 78.26% |
| Clinical Adjudication Success Rate | 84.13% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| SFT + LightRAG | 175 | 23 | 90 | 27 | 88.38% | 76.92% | 86.63% | 79.65% | 82.65% | 82.88% |

## Track 2: Semantic Similarity & Open-Diagnosis Metrics

| Metric | Score |
| :--- | ---: |
| BERTScore Recall | 0.8559 |
| BERTScore F1 | 0.8629 |
| BERTScore Precision | 0.8706 |
| Semantic Presentation Grounding | 0.4164 |
| Reasoning Recall (Clinical Steps) | 0.4939 |
| Strict Reasoning Recall | 0.3549 |
| Open Diagnosis F1 | 80.95% |
| Open Diagnosis Exact Match Rate | 75.56% |
| Avg Hallucinations per Case | 0.25 |

### Reasoning Recall by Clinical Facet

| Facet | Recall |
| :--- | ---: |
| Diagnosis | 0.6364 |
| Evidence | 0.6465 |
| Differential | 0.5921 |
| Management | 0.3943 |
| General | 0.2201 |

## Track 3: Protocol Adherence & Lexical Overlap

| Metric | Score |
| :--- | ---: |
| 3-Part Output Structure Compliance | 100.00% |
| Target Disease Header Match | 72.06% |
| Etiologic Subtype Mention | 96.19% |
| Joint 3-Part Format + Label Success | 84.13% |
| ROUGE-L Recall (Length-Fair) | 0.2305 |
| ROUGE-L F1 | 0.2467 |
| ROUGE-1 F1 | 0.3359 |
| ROUGE-2 F1 | 0.1231 |

## Per-Disease Breakdown

| Disease | N (P/N) | Label Acc | Sensitivity | Specificity | BERTScore Recall | BERTScore F1 | ROUGE-L Recall |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 95.45% | 100.00% | 88.89% | 0.8652 | 0.8734 | 0.2479 |
| Brucellosis | 24 (14/10) | 83.33% | 85.71% | 80.00% | 0.8496 | 0.8587 | 0.2004 |
| COVID-19 | 20 (13/7) | 65.00% | 84.62% | 28.57% | 0.8589 | 0.8630 | 0.2345 |
| Cryptococcosis | 20 (14/6) | 100.00% | 100.00% | 100.00% | 0.8516 | 0.8608 | 0.2376 |
| Cytomegalovirus | 21 (11/10) | 90.48% | 90.91% | 90.00% | 0.8645 | 0.8702 | 0.2236 |
| Dengue | 20 (12/8) | 60.00% | 50.00% | 75.00% | 0.8583 | 0.8589 | 0.2459 |
| Echinococcosis | 22 (14/8) | 86.36% | 100.00% | 62.50% | 0.8861 | 0.8882 | 0.3333 |
| HIV_AIDS | 13 (7/6) | 76.92% | 57.14% | 100.00% | 0.8273 | 0.8382 | 0.1586 |
| Histoplasmosis | 14 (9/5) | 85.71% | 100.00% | 60.00% | 0.8575 | 0.8747 | 0.2625 |
| Leishmaniasis | 24 (14/10) | 95.83% | 100.00% | 90.00% | 0.8482 | 0.8570 | 0.1946 |
| Leprosy | 8 (5/3) | 87.50% | 100.00% | 66.67% | 0.8307 | 0.8521 | 0.1820 |
| Malaria | 20 (13/7) | 75.00% | 100.00% | 28.57% | 0.8581 | 0.8617 | 0.2631 |
| Neurocysticercosis | 9 (6/3) | 88.89% | 83.33% | 100.00% | 0.8388 | 0.8431 | 0.1377 |
| Nocardiosis | 10 (7/3) | 70.00% | 100.00% | 0.00% | 0.8352 | 0.8463 | 0.1643 |
| Pneumocystis | 20 (12/8) | 100.00% | 100.00% | 100.00% | 0.8701 | 0.8790 | 0.2565 |
| Syphilis | 21 (14/7) | 80.95% | 78.57% | 85.71% | 0.8540 | 0.8679 | 0.2553 |
| Tuberculosis | 27 (20/7) | 81.48% | 75.00% | 100.00% | 0.8514 | 0.8487 | 0.2018 |
