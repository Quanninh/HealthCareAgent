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
| **Generated At** | 2027-01-01 08:13:21 UTC |

## LightRAG Retrieval Summary

| Recall@1 | Recall@3 | Recall@5 | MRR@1 | MRR@3 | MRR@5 | Avg Context Chars | Non-Empty Context Rate |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.4444 | 0.6190 | 0.7175 | 0.4444 | 0.5217 | 0.5439 | 4336.0 | 100.00% |

## Track 1: Label-Aware Diagnostic Adjudication

| Metric | Score |
| :--- | ---: |
| POSITIVE Sensitivity / Recall | 90.40% |
| NEGATIVE Specificity / Rule-Out Accuracy | 77.78% |
| Balanced Accuracy (POS + NEG) | 84.09% |
| Binary Macro-F1 (POS + NEG) | 84.50% |
| POSITIVE F1-Score | 88.83% |
| NEGATIVE F1-Score | 80.18% |
| Clinical Adjudication Success Rate | 85.71% |

### Confusion Matrix (POSITIVE vs. NEGATIVE)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| SFT + LightRAG | 179 | 19 | 91 | 26 | 90.40% | 77.78% | 87.32% | 82.73% | 84.09% | 84.50% |

## Track 2: Semantic Similarity & Open-Diagnosis Metrics

| Metric | Score |
| :--- | ---: |
| BERTScore Recall | 0.8563 |
| BERTScore F1 | 0.8629 |
| BERTScore Precision | 0.8700 |
| Semantic Presentation Grounding | 0.4178 |
| Reasoning Recall (Clinical Steps) | 0.5033 |
| Strict Reasoning Recall | 0.3656 |
| Open Diagnosis F1 | 82.43% |
| Open Diagnosis Exact Match Rate | 76.51% |
| Avg Hallucinations per Case | 0.24 |

### Reasoning Recall by Clinical Facet

| Facet | Recall |
| :--- | ---: |
| Diagnosis | 0.6667 |
| Evidence | 0.6531 |
| Differential | 0.6237 |
| Management | 0.4132 |
| General | 0.2136 |

## Track 3: Protocol Adherence & Lexical Overlap

| Metric | Score |
| :--- | ---: |
| 3-Part Output Structure Compliance | 100.00% |
| Target Disease Header Match | 73.65% |
| Etiologic Subtype Mention | 97.46% |
| Joint 3-Part Format + Label Success | 85.71% |
| ROUGE-L Recall (Length-Fair) | 0.2338 |
| ROUGE-L F1 | 0.2477 |
| ROUGE-1 F1 | 0.3358 |
| ROUGE-2 F1 | 0.1252 |

## Per-Disease Breakdown

| Disease | N (P/N) | Label Acc | Sensitivity | Specificity | BERTScore Recall | BERTScore F1 | ROUGE-L Recall |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 95.45% | 100.00% | 88.89% | 0.8626 | 0.8697 | 0.2487 |
| Brucellosis | 24 (14/10) | 83.33% | 85.71% | 80.00% | 0.8540 | 0.8617 | 0.2102 |
| COVID-19 | 20 (13/7) | 70.00% | 92.31% | 28.57% | 0.8516 | 0.8519 | 0.2230 |
| Cryptococcosis | 20 (14/6) | 100.00% | 100.00% | 100.00% | 0.8514 | 0.8596 | 0.2364 |
| Cytomegalovirus | 21 (11/10) | 90.48% | 90.91% | 90.00% | 0.8637 | 0.8703 | 0.2325 |
| Dengue | 20 (12/8) | 65.00% | 58.33% | 75.00% | 0.8595 | 0.8619 | 0.2548 |
| Echinococcosis | 22 (14/8) | 95.45% | 100.00% | 87.50% | 0.8883 | 0.8873 | 0.3256 |
| HIV_AIDS | 13 (7/6) | 76.92% | 71.43% | 83.33% | 0.8267 | 0.8385 | 0.1515 |
| Histoplasmosis | 14 (9/5) | 92.86% | 100.00% | 80.00% | 0.8570 | 0.8710 | 0.2556 |
| Leishmaniasis | 24 (14/10) | 95.83% | 100.00% | 90.00% | 0.8498 | 0.8586 | 0.1989 |
| Leprosy | 8 (5/3) | 62.50% | 80.00% | 33.33% | 0.8330 | 0.8466 | 0.1837 |
| Malaria | 20 (13/7) | 70.00% | 92.31% | 28.57% | 0.8556 | 0.8604 | 0.2689 |
| Neurocysticercosis | 9 (6/3) | 100.00% | 100.00% | 100.00% | 0.8445 | 0.8483 | 0.1507 |
| Nocardiosis | 10 (7/3) | 80.00% | 100.00% | 33.33% | 0.8367 | 0.8473 | 0.1896 |
| Pneumocystis | 20 (12/8) | 100.00% | 100.00% | 100.00% | 0.8687 | 0.8785 | 0.2483 |
| Syphilis | 21 (14/7) | 90.48% | 92.86% | 85.71% | 0.8576 | 0.8715 | 0.2708 |
| Tuberculosis | 27 (20/7) | 77.78% | 75.00% | 85.71% | 0.8545 | 0.8542 | 0.2123 |
