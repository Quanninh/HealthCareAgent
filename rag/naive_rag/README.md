# NaiveRAG v3 — Modular Clinical Diagnosis Baseline

Standalone, SOLID implementation of **Naive RAG** aligned 100% with the team's shared `core/evaluation` pipeline (`test_benchmark.jsonl`, clean S+O prose, 3-part clinical format, and configurable Hugging Face base model).

## Architecture (SOLID)

| File | Responsibility |
|---|---|
| `config.py` | `NaiveRAGConfig` dataclass, 21-disease pool, canonical disease normalization |
| `interfaces.py` | `TestCase`, `RetrievedChunk`, and ABCs (`Preprocessor`, `Retriever`, `Generator`) |
| `preprocessor.py` | `SoapPreprocessor` (clean S+O prose without headers, matches `core/dataset.py`) |
| `retriever.py` | `ChromaNaiveRetriever` (persistent ChromaDB `BAAI/bge-m3`, reuses pre-built `chroma_db/` without re-embedding, IR Recall@k / MRR@k) |
| `generator.py` | `HuggingFaceGenerator` (any HF CausalLM, default `meta-llama/Llama-3.1-8B-Instruct`, optional 4-bit NF4 & optional LoRA adapter, 3-part clinical prompt) |
| `naive_rag_v3.py` | Thin CLI entrypoint & `NaiveRAGPipeline` orchestrator |

## Setup

```bash
pip install -r requirements.txt
huggingface-cli login   # account with access to meta-llama/Llama-3.1-8B-Instruct
```

## Quickstart

### 1. Fast CPU Smoke Test (No GPU)
```bash
python naive_rag_v3.py --mock --test-file test_benchmark.jsonl --max-cases 5
```

### 2. Full 315-Case Run (Reusing Pre-Computed `chroma_db/`)
```bash
python naive_rag_v3.py \
  --model meta-llama/Llama-3.1-8B-Instruct \
  --test-file test_benchmark.jsonl \
  --persist-dir chroma_db \
  --embed-device cpu \
  --4bit \
  --output-dir results_naiverag_8b
```

### Useful Flags
- `--model <hf_model_id>`: swap any Hugging Face CausalLM (no hardcoded model).
- `--adapter <path>`: optionally attach a LoRA adapter (default `None` for pure base baseline).
- `--no-4bit`: load in `bfloat16` (for A100 40GB+). Default `--4bit` (~5.5 GB VRAM) fits T4/L4/RTX GPUs.
- `--kb-file <path>`: only needed if `chroma_db/` does not exist yet (or with `--force-rebuild-kb`).
- `--start-case N --end-case M`: run a 1-indexed slice of `test_benchmark.jsonl`.
- `--only-positive`: filter `POSITIVE` cases only.

## Outputs

Saved in `--output-dir`:
- `naive_rag_results.jsonl` — per-case 3-part predictions (`pair_id`, `case_id`, `target_disease`, `clinical_label`, `generated_text`, `retrieved_contexts`, `target_output`), directly scorable by `core/evaluation`.
- `run_metadata.json` — model config and IR retrieval metrics (`Recall@5`, `Top-1`, `MRR@5`).
