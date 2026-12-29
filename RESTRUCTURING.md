# Codebase Restructuring Summary

This document summarizes the SOLID/DRY restructuring performed across the `HealthCareAgent` codebase to eliminate code duplication, separate responsibilities cleanly, remove unused wrappers/dead code, and establish a maintainable foundation for SFT, RAFT, DPO, and RAG evaluation.

---

## 1. Problems Addressed

1. **Heavy Copy-Paste Duplication (~3,300+ lines):**
   - `finetune/evaluate_model.py` (2,334 lines) and `hybrid_eval/evaluate_hybrid.py` (2,463 lines) were ~90% identical monoliths.
   - `finetune/dataset_loader.py` (505 lines) and `hybrid_eval/dataset_loader.py` (517 lines) had drifted in default paths (`finetune/dataset/` vs. `dataset/`), causing 3 failing unit tests.
   - `finetune/generate_eval_report.py` (500 lines) and `hybrid_eval/generate_eval_report.py` (545 lines) were ~85% identical.
   - `NoRAG/no_rag_v3.py` (306 lines) and `NaiveRAG/naive_rag_v3.py` (500 lines) duplicated disease normalization, SOAP extraction, test loading, Ollama inference, and Ragas judging.
2. **SOLID Violations:**
   - **SRP:** 2,400-line evaluation God-files and the 1,409-line notebook-exported `lightRAG.py` combined config, prompts, model/VRAM lifecycle, metrics, parsing, reporting, and CLI parsing in single files.
   - **DIP / OCP:** Instead of injecting a retriever abstraction into one shared evaluator, `hybrid_eval/` cloned `finetune/`.
3. **Import-Time Side Effects & Global State (`lightRAG.py`):**
   - `lightRAG.py` created hardcoded `/data/koikk/` directories, mutated `lightrag.prompt.PROMPTS` globally, and loaded `SentenceTransformer` at import time, alongside module-level global mutable model state.
4. **Unnecessary Wrappers & Dead Code:**
   - Pass-through alias functions, unused private re-exports, unused wrapper files, and deprecated no-op CLI flags accumulated across modules.

---

## 2. Restructured Architecture

```text
HealthCareAgent/
├── core/                              # Shared domain & evaluation package (Single Source of Truth)
│   ├── config.py                      # Canonical paths (dataset/, checkpoints/) & HF_TOKEN loader
│   ├── diseases.py                    # Canonical 17-disease alias table & matching helpers
│   ├── prompts.py                     # No-RAG & RAG/RAFT prompt builders + 3-part target formatter
│   ├── dataset.py                     # SOAP/JSONL & pre-formatted RAFT dataset loaders
│   ├── modeling.py                    # Shared 4-bit NF4 config & completion-only data collator
│   ├── retriever.py                   # ContextRetriever protocol (NullRetriever + LightRAGRetrieverAdapter)
│   └── evaluation/
│       ├── lexical.py                 # ROUGE (F1 + Recall), BLEU, Exact Match, Token F1
│       ├── semantic.py                # BERTScore (with offline fallback) & presentation grounding
│       ├── clinical_parser.py         # 3-part parser, negation detection, label adjudication, 4-criteria scorer
│       ├── aggregator.py              # Metric aggregation & head-to-head model comparison
│       ├── reporter.py                # Unified Markdown report generator (No-RAG & LightRAG)
│       └── runner.py                  # Unified evaluation CLI & inference engine
│
├── rag/                               # All standalone RAG implementations consolidated here
│   ├── data.py                        # Shared 21-disease pool normalization, SOAP S+O extraction, KB/test loaders
│   ├── retriever.py                   # ChromaNaiveRetriever (chunking, BAAI/bge-m3, ChromaDB, IR metrics)
│   ├── pipeline.py                    # Shared Ollama + Ragas evaluation runner (NoRAG & NaiveRAG)
│   ├── no_rag/                        # Moved from NoRAG/
│   │   ├── no_rag_v3.py               # Thin CLI entrypoint (306 -> 45 lines)
│   │   ├── NoRAG_v3.ipynb
│   │   ├── README.md
│   │   └── requirements.txt
│   ├── naive_rag/                     # Moved from NaiveRAG/
│   │   ├── naive_rag_v3.py            # Thin CLI entrypoint (500 -> 62 lines)
│   │   ├── NaiveRAG_v3.ipynb
│   │   ├── README.md
│   │   └── requirements.txt
│   └── lightrag/                      # Refactored from root lightRAG.py
│       ├── model_manager.py           # Encapsulated SequentialModelManager + JSON-repaired Ragas judge
│       ├── indexer.py                 # LightRAG KB indexing/loading + benchmark loaders
│       ├── evaluator.py               # LightRAG benchmark evaluation + Markdown reporting
│       ├── cli.py                     # Clean LightRAG CLI (replaces monolithic root lightRAG.py)
│       └── lightRAG.ipynb             # Moved from root
│
├── finetune/                          # QLoRA SFT training & No-RAG evaluation entrypoints
│   ├── dataset_loader.py              # Thin wrapper around core.dataset & core.prompts (505 -> 74 lines)
│   ├── evaluate_model.py              # Thin CLI wrapper around core.evaluation (2,334 -> 63 lines)
│   ├── generate_eval_report.py        # Thin wrapper around core.evaluation.reporter (500 -> 23 lines)
│   ├── train_qlora.py                 # Uses core.modeling; deprecated dead flags removed
│   └── inference_qlora.py
│
├── hybrid_eval/                       # Kept separate for LightRAG + SFT/RAFT hybrid evaluation
│   ├── evaluate_hybrid.py             # Thin CLI wrapper around core.evaluation.runner (2,463 -> 25 lines)
│   ├── lightrag_retriever.py          # Inference-time LightRAG context retriever & IR metrics
│   └── generate_4way_comparison.py    # 4-way Base/SFT/LightRAG comparison report generator
│
├── eval_lightrag_hybrid.slurm         # Kept at repo root (points to hybrid_eval/*)
├── RLHF/                              # DPO & on-policy DPO pipeline (compatible with finetune/core)
└── test/                              # Unit test suite (22/22 passing)
```

---

## 3. Removed Redundancy, Wrappers & Dead Code

- **Deleted unused/monolithic files:**
  - `lightRAG.py` (1,409-line monolith replaced by `rag/lightrag/{model_manager,indexer,evaluator,cli}.py`)
  - `hybrid_eval/dataset_loader.py` (unused pass-through wrapper file)
  - `hybrid_eval/generate_eval_report.py` (unused pass-through wrapper file)
  - Old top-level `NoRAG/` and `NaiveRAG/` directories (moved to `rag/no_rag/` and `rag/naive_rag/`)
- **Removed unnecessary pass-through wrapper methods & aliases:**
  - `compute_rouge_n` and `compute_rouge_l` (unused 1-line wrappers over `compute_rouge_*_stats`)
  - `compute_bert_score` (unused wrapper over `compute_bert_score_detailed`)
  - `load_clinical_soap_dataset` alias (callers now use `load_dataset_from_path` directly)
  - Unused private re-exports in `finetune/evaluate_model.py` and `hybrid_eval/evaluate_hybrid.py`
  - Unused helpers in `core/modeling.py` (`get_completion_only_collator`, `load_base_model_and_tokenizer`, `load_peft_adapter`)
- **Removed dead legacy code & flags:**
  - Deprecated online-distillation CLI flags (`--teacher_model`, `--no_teacher`, `--alpha`, `--temperature`, `--student_model`, `--gt_file`) and unused imports in `finetune/train_qlora.py`
  - Dead legacy dataset loaders in `lightRAG.py` referencing non-existent files (`model_inputs.jsonl`, `core_positive_1500/`, `patient_queries_pilot_30.jsonl`, `extracted_cases.jsonl`, `train_test_split.json`)
  - Redundant DataFrame columns (`query`/`input_text`, `sample_id`/`pair_id`) and hardcoded `/home/aminh/...` paths in `NoRAG`/`NaiveRAG`

---

## 4. Updated Entrypoint Quick Reference

| Workflow | Old Path | New Path |
| :--- | :--- | :--- |
| No-RAG v3 Baseline | `python NoRAG/no_rag_v3.py` | `python rag/no_rag/no_rag_v3.py` |
| Naive-RAG v3 Baseline | `python NaiveRAG/naive_rag_v3.py` | `python rag/naive_rag/naive_rag_v3.py` |
| LightRAG Index & Eval | `python lightRAG.py --mode ...` | `python rag/lightrag/cli.py --mode ...` |
| SFT QLoRA Training | `python finetune/train_qlora.py` | *(unchanged)* |
| No-RAG SFT Evaluation | `python finetune/evaluate_model.py` | *(unchanged)* |
| Hybrid LightRAG + SFT Eval | `python hybrid_eval/evaluate_hybrid.py` / `sbatch eval_lightrag_hybrid.slurm` | *(unchanged)* |

---

## 5. Verification

- `pytest -q test/`: **22 / 22 passed** (resolved the 3 previously failing dataset-path tests in `test/test_qlora_pipeline.py`).
- All `core/` and `rag/` modules compile and import cleanly under Python 3.9+ with **zero import-time side effects**.
- Dry-run CLI smoke tests verified for:
  - `finetune/train_qlora.py --dry_run`
  - `finetune/evaluate_model.py --dry_run`
  - `hybrid_eval/evaluate_hybrid.py --dry_run --use_lightrag --no_candidate_hint`
  - `rag/lightrag/cli.py --help`
