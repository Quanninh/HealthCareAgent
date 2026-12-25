# MultiAgent_v1 — Clinical Diagnosis Pipeline

Modular multi-agent clinical diagnosis pipeline (`SLM-G ↔ Dual-Stream SLM-E`) with bounded revision loops and pre-computed ChromaDB retrieval.

```text
SOAP v3 Input (S+O only)
  -> SoapPreprocessor (clean prose, zero answer leakage)
  -> ChromaRetriever (pre-computed persistent chroma_db/, BAAI/bge-m3)
  -> SLM-G (meta-llama/Llama-3.2-3B-Instruct + LoRA final_adapter)
  -> ThreePartOutputParser (clinical_label, candidate, C1..Cn trace, differential)
  -> Dual-Stream SLM-E (Qwen/Qwen2.5-14B-Instruct, fresh context per stream)
       - Stream 1 (Factuality): S+O grounding, backward check, header consistency
       - Stream 2 (Clinical Logic): constraints, contraindications, safety flag, differentials
  -> LoopController (max 3 iters, conf gate 0.70, no-progress stop, human-review fallback)
```

---

## 1. Folder Structure

| File / Folder | Purpose |
|---|---|
| `run_pipeline.py` | Main entrypoint to run the full pipeline from CLI |
| `build_kb_index.py` | One-time script to embed `rag_knowledge_base.jsonl` into `chroma_db/` |
| `chroma_db/` | Pre-computed persistent ChromaDB index (~17 MB) — **no re-embedding needed** |
| `config.py` | `PipelineConfig`, 21-disease pool, and disease normalization helpers |
| `schemas.py` | Typed dataclasses (`CaseInput`, `RetrievedChunk`, `GeneratorOutput`, `EvaluatorOutput`) |
| `interfaces.py` | Abstract base classes (`Preprocessor`, `Retriever`, `Generator`, `Evaluator`) |
| `preprocessor.py` | `SoapPreprocessor` (S+O only, matches fine-tuning format) |
| `retriever.py` | `ChromaRetriever` with persistent disk storage (`ensure_indexed`) |
| `generator.py` | `LlamaLoRAGenerator` wrapping base Llama-3.2-3B + LoRA adapter |
| `parser.py` | `ThreePartOutputParser` converting 3-part output to structured claims |
| `stream1_factuality.py` | Stream 1 factuality & backward verification evaluator |
| `stream2_clinical_logic.py` | Stream 2 clinical logic, contraindications & safety evaluator |
| `evaluator.py` | `DualStreamEvaluator` controller & JSON export helper |
| `controller.py` | `LoopController` (revision loop, stopping rules, fallback) |
| `tests/test_blocks_local.py` | Fast CPU mock unit tests for all pipeline blocks |

---

## 2. Requirements

Install Python dependencies:
```bash
pip install torch transformers peft accelerate bitsandbytes sentence-transformers chromadb langchain-text-splitters huggingface_hub
```

*(If using `uv`: `uv pip install ...` with the same package list.)*

### HuggingFace Access (Required for `SLM-G`)
`meta-llama/Llama-3.2-3B-Instruct` is a gated model:
1. Request access at https://huggingface.co/meta-llama/Llama-3.2-3B-Instruct
2. Log in with your Read token:
   ```bash
   huggingface-cli login
   ```

### Required External Assets
- **LoRA adapter:** `checkpoints_llama32_3b/final_adapter` from branch `finetune` (contains `adapter_config.json` and adapter weights)
- **Dataset (`v3`):** `rag_knowledge_base.jsonl` and `test_benchmark.jsonl`

---

## 3. Running the Pipeline

From inside `MultiAgent_v1/`:

### Fast CPU Smoke Test (No GPU / No Models)
```bash
python run_pipeline.py --mock --test test_benchmark.jsonl --max-cases 5
```

### Standard GPU Run — Colab L4 / T4 (default: 4-bit `SLM-E`)
```bash
python run_pipeline.py \
  --kb rag_knowledge_base.jsonl \
  --test test_benchmark.jsonl \
  --adapter checkpoints_llama32_3b/final_adapter \
  --persist-dir chroma_db \
  --embed-device cpu \
  --max-cases 5
```
*Note: `--embed-device cpu` saves ~2.3 GB VRAM so `Llama-3.2-3B` (~6.5 GB) and 4-bit `Qwen2.5-14B` (~9.5 GB) fit comfortably on a 22 GB L4 GPU. The persisted `chroma_db/` is reused directly — the KB is NOT re-embedded.*

### A100 GPU Run (full `bfloat16` `SLM-E`)
```bash
python run_pipeline.py \
  --kb rag_knowledge_base.jsonl \
  --test test_benchmark.jsonl \
  --adapter checkpoints_llama32_3b/final_adapter \
  --persist-dir chroma_db \
  --no-evaluator-4bit
```

### No-RAG Baseline Mode
```bash
python run_pipeline.py \
  --no-rag \
  --test test_benchmark.jsonl \
  --adapter checkpoints_llama32_3b/final_adapter \
  --max-cases 5
```

### Useful CLI Flags
- `--only-positive`: evaluate `POSITIVE` cases only
- `--max-cases N`: limit run to first `N` cases (omit for full benchmark)
- `--top-k K`: number of retrieved KB chunks (default `5`)
- `--max-iterations M`: max revision rounds in `LoopController` (default `3`)
- `--confidence-threshold T`: evaluator confidence gate (default `0.70`)
- `--output-dir DIR`: output directory (default `results`)

---

## 4. Outputs

Saved under `--output-dir` (default `results/`):
- `slmg_results.jsonl` — Iteration-1 `SLM-G` predictions, retrieved chunks, and parsed claims
- `slme_eval_results.json` — Dual-Stream `SLM-E` verdicts, localized errors, confidence, safety flags, and `required_evidence`
- `multiagent_v1_results.json` — Final loop decisions (`PASS`, `PASS_WITH_CAUTION`, `FALLBACK_NO_PROGRESS`, `FALLBACK_MAX_ITER`), `needs_human_review`, and full per-iteration history

---

## 5. Rebuilding `chroma_db/` (Only When KB Changes)

You do **not** need to run this if `chroma_db/` is already present. If `rag_knowledge_base.jsonl` is updated:
```bash
python build_kb_index.py \
  --kb rag_knowledge_base.jsonl \
  --persist-dir chroma_db \
  --force-rebuild
```

---

## 6. Local Unit Tests

```bash
python tests/test_blocks_local.py
```
Covers preprocessing, 3-part output parsing, Dual-Stream `SLM-E` (PASS/FAIL), and `LoopController` (immediate PASS, FAIL → revise → PASS, and no-progress fallback) using mocks.
