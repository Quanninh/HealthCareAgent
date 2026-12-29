# RAFT (Retrieval-Augmented Fine-Tuning) Implementation Guideline — SFT Scope

This guideline covers the end-to-end **SFT-side implementation of RAFT** on `meta-llama/Llama-3.1-8B-Instruct` so the fine-tuned model becomes robust to LightRAG retrieved context (including noisy or irrelevant retrievals) without modifying the LightRAG pipeline itself.

> **Scope Boundary:** LightRAG indexing, retrieval parameters, and graph construction (`lightrag_rag_kb_wd`, `hybrid_eval/lightrag_retriever.py`) are treated as a **read-only black box** owned by another team member. All steps below live strictly on the SFT dataset, prompt, training, and evaluation side.

---

## 0. Baseline Diagnosis & SFT Objective

From [comparison_4way_rag_sft.md](../output/lightrag_hybrid/comparison_4way_rag_sft.md) (315 held-out cases in `dataset/test_benchmark.jsonl`, `--no_candidate_hint`):

| Model | Macro-F1 | Balanced Acc | POS Sensitivity | NEG Specificity | Target Disease Header Match |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Base (No RAG) | 81.36% | 82.98% | 78.79% | 87.18% | 42.22% |
| **SFT (No RAG)** | **87.04%** | **86.91%** | **90.91%** | 82.91% | **73.97%** |
| Base + LightRAG | 75.30% (`-6.06%`) | 78.11% | 68.18% (`-10.61%`) | **88.03%** | 39.68% |
| SFT + LightRAG | 77.23% (`-9.81%`) | 79.00% | 74.24% (`-16.67%`) | 83.76% | 58.41% (`-15.56%`) |

### What SFT-Side RAFT Can Fix
Your current SFT adapter (`checkpoints/final_adapter`) was trained **exclusively on clean No-RAG prompts**. When ~4.3 KB of LightRAG context is injected at test time:
- SFT suffers a **`-9.81%` Macro-F1 drop** (`-16.67%` POSITIVE sensitivity, `-15.56%` target disease header match) — losing even more than the unfinetuned Base model (`-6.06%`).
- Auditing [retrieved_contexts.jsonl](../eval_results/lightrag_hybrid/retrieved_contexts.jsonl) shows that current LightRAG outputs frequently contain unrelated diseases (`Recall@1 = 0.4444`) and other patients' negative lab findings under generic `"Patient"` KG triples, which distract the SFT model into flipping `POSITIVE -> NEGATIVE`.

**RAFT solves this on the SFT side** by training the model directly on LightRAG-augmented prompts across a controlled mix of **relevant (oracle + distractor)**, **irrelevant (distractor-only)**, and **No-RAG** examples — teaching the adapter to:
1. Extract useful clinical clues when LightRAG retrieves the right disease.
2. **Ignore distractors and other patients' triples** instead of flipping `POSITIVE -> NEGATIVE`.
3. Preserve full standalone performance (`~87%` Macro-F1) when LightRAG is off or returns unhelpful context, and automatically scale up whenever the LightRAG team improves retrieval quality.

---

## Phase 1: Prompt Alignment (SFT Side)

Make sure the prompt template used during **RAFT training** matches the prompt template used during **evaluation** byte-for-byte.

- **Option 1 (Zero changes to `core/prompts.py`):** Reuse `format_positive_diseases_prompt(..., retrieved_context=...)` from [core/prompts.py](../core/prompts.py) verbatim so your RAFT adapter is a 100% drop-in replacement for `checkpoints/final_adapter` in `eval_lightrag_hybrid.slurm`.
- **Option 2 (Recommended small prompt improvement if your team agrees):** Move `context_block` **after** `Clinical Presentation` (instead of before) and explicitly label it as *other patients' historical reference cases*:
  ```text
  Current Patient Clinical Presentation:
  {clinical_findings}

  Retrieved Reference Context (Other Historical Patients — Supporting Background Only):
  The excerpts below come from different historical cases and may contain unrelated diseases or distractors. Base your diagnosis strictly on the Current Patient Clinical Presentation above.
  {retrieved_context}

  Question: {question_text}
  ```
- **Candidate Hint Consistency:** Since evaluation runs with `--no_candidate_hint` (`"Which diseases is the patient positive?"`), train RAFT with `--no_candidate_hint` (matching your existing SFT run).

---

## Phase 2: RAFT Dataset Construction (`raft/build_raft_dataset.py`)

> **Strict Leakage Rule:** Build RAFT train/val splits **only** from `dataset/train_sft.jsonl` (1,756 records, 1,606 unique `case_id`s), using contexts retrieved **only** from `lightrag_rag_kb_wd` (`dataset/rag_knowledge_base.jsonl`, 436 records, 394 unique `case_id`s). **Never** touch `dataset/test_benchmark.jsonl` (315 records).

### 2.1 Step 1 — Collect Black-Box LightRAG Contexts for `train_sft.jsonl`
Use the existing LightRAG retriever as-is (via `hybrid_eval/lightrag_retriever.py` or a cached `.jsonl` exported by your LightRAG teammate) to retrieve contexts for all 1,756 records in `dataset/train_sft.jsonl`:
- Save to `dataset/raft_dataset/train_sft_lightrag_contexts.jsonl` (resumable by `pair_id`).
- Keep the `ir_metrics` (`recall@1`, `recall@3`, `recall@5`) recorded by the retriever so you know which training retrievals were **hits** vs. **misses**.

### 2.2 Step 2 — Patient-Level Train/Val Split
Split `dataset/train_sft.jsonl` **grouped by `case_id`** (never by row) to prevent multi-disease patient leakage:
- `dataset/raft_dataset/train_raft.jsonl` (~90%, ~1,580 records)
- `dataset/raft_dataset/val_raft.jsonl` (~10%, ~176 records)
- Assert:
  - `len(train_case_ids & val_case_ids) == 0`
  - `len((train_case_ids | val_case_ids) & test_case_ids) == 0`
  - `len((train_case_ids | val_case_ids) & kb_case_ids) == 0`

### 2.3 Step 3 — Assign RAFT Buckets (60 / 25 / 15)
Following Zhang et al. (2024, *RAFT*), assign each record (stratified by `target_disease` × `clinical_label`) into one of three buckets:

| RAFT Bucket | Share | ~Count | Context Injected into User Prompt | Purpose |
| :--- | :---: | :---: | :--- | :--- |
| **A. Hit / Oracle + Distractor** | **60%** | ~1,054 | Real LightRAG context when it hits the target disease (`recall@5 == 1.0`). If real LightRAG missed for a Bucket A case, prepend 1 concise oracle reference snippet from a random same-disease case in `dataset/rag_knowledge_base.jsonl` alongside the real LightRAG distractor output. | Teach the model to leverage useful clinical evidence amidst noisy LightRAG triples. |
| **B. Distractor-Only (Hard Negatives)** | **25%** | ~439 | Real LightRAG misses (`recall@5 == 0.0`) or a cached LightRAG context from a *different* disease (especially high-confusion pairs like TB vs. Histoplasmosis, Dengue vs. Malaria, Brucellosis vs. Leishmaniasis, Leprosy vs. other). | Teach the model **not** to flip `POSITIVE -> NEGATIVE` or adopt the distractor disease when LightRAG fails. |
| **C. No-RAG** | **15%** | ~263 | Empty `retrieved_context` (standard No-RAG prompt). | Prevent catastrophic forgetting of standalone clinical reasoning (`87.04%` baseline). |

### 2.4 Target Completion Format
Keep the exact `DEFAULT_SYSTEM_PROMPT` and 3-part ground truth completion from `train_sft.jsonl`:
```text
Clinical Label: <POSITIVE or NEGATIVE>
Target Disease: <Confirmed or ruled-out disease>
Assessment & Confirmation: <Definitive diagnosis, confirmatory evidence, differentials ruled out, and management/outcome>
```
*(Do not add synthetic CoT/citation tags unless you also update the evaluation parser and accept lower ROUGE/BERTScore against the existing gold references.)*

---

## Phase 3: QLoRA RAFT Training (`raft/train_raft_qlora.py`)

### 3.1 Initialization Strategy
- **Option A (Primary — Clean RAFT from Base):** Train QLoRA directly from `meta-llama/Llama-3.1-8B-Instruct` on `train_raft.jsonl`.
  - *Why:* Avoids double-training on the same 1,756 completions in `train_sft.jsonl` (reduces overfitting/memorization) and follows standard RAFT practice.
- **Option B (Fast Ablation — Continual RAFT from SFT):** Resume from `checkpoints/final_adapter` with a lower LR (`3e-5`) for `1–2` epochs.
  - *Why:* Quick experiment to check if warm-starting from your `87.04%` SFT adapter converges faster; select whichever gets lower `val_raft` loss across Buckets A + B + C.

### 3.2 Key Training Details
Extend `finetune/train_qlora.py` (or create `raft/train_raft_qlora.py`) with:

1. **Completion-Only Loss Masking (Critical):**
   - Keep `DataCollatorForCompletionOnlyLM` so loss is computed **only on the assistant's 3-part response**, **never** on the retrieved LightRAG context tokens.
2. **Longer Context Window (`max_seq_length`):**
   - LightRAG context adds ~1,100 tokens (~4,336 chars avg) on top of the patient presentation (~600–900 tokens) and completion (~150–250 tokens).
   - Set `max_seq_length=3072` (or `4096`) and log token-length percentiles (p50 / p95 / p99 / max) before training to verify the assistant response is **never truncated**.
3. **Hyperparameters (Single A100 40GB/80GB):**

| Hyperparameter | Option A (From Base) | Option B (From `final_adapter`) |
| :--- | :---: | :---: |
| Base Model | `meta-llama/Llama-3.1-8B-Instruct` | `Llama-3.1-8B-Instruct` + `final_adapter` |
| Quantization | 4-bit NF4 + double quant (`bf16`) | 4-bit NF4 + double quant (`bf16`) |
| LoRA `r` / `alpha` / `dropout` | `16` / `32` / `0.05` | `16` / `32` / `0.05` |
| Target Modules | `q,k,v,o,gate,up,down_proj` | `q,k,v,o,gate,up,down_proj` |
| Learning Rate | `1e-4` (cosine, 5% warmup) | `3e-5` (cosine, 10% warmup) |
| Epochs | `3` (eval every 0.5 epoch, load best `val_raft` loss) | `1–2` |
| Effective Batch Size | `16` (`per_device=2`, `grad_accum=8`) | `16` (`per_device=2`, `grad_accum=8`) |
| `max_seq_length` | `3072` (or `4096`) | `3072` (or `4096`) |
| Gradient Checkpointing | `True` | `True` |

### 3.3 Slurm Run Commands
Match your existing cluster setup (`/data/koikk/huggingface`, `/home/koikk/.venv/bin/python`, `a100:1`):

```bash
# 1. Build RAFT train/val JSONL from cached LightRAG train contexts
sbatch raft/build_raft_dataset.slurm

# 2. Train RAFT QLoRA adapter -> checkpoints/raft_adapter
sbatch raft/train_raft_qlora.slurm

# 3. Evaluate RAFT + LightRAG on held-out test_benchmark.jsonl (315 cases)
sbatch eval_lightrag_hybrid.slurm \
    --eval_mode finetuned \
    --adapter_path /home/koikk/Project/HealthCareAgent/checkpoints/raft_adapter \
    --output_dir /home/koikk/Project/HealthCareAgent/eval_results/raft_lightrag \
    --report_dir /home/koikk/Project/HealthCareAgent/output/raft_lightrag
```

---

## Phase 4: SFT Evaluation & Ablation Matrix

Evaluate `checkpoints/raft_adapter` on `dataset/test_benchmark.jsonl` (315 cases, `--no_candidate_hint`) across three conditions:

| Experiment | Command Difference | What It Verifies |
| :--- | :--- | :--- |
| **1. `RAFT + LightRAG`** | Default (`--use_lightrag`) | Recovers the `-9.81%` Macro-F1 drop vs. `SFT + LightRAG` (`77.23%`) and matches/beats `SFT (No RAG)` (`87.04%`). |
| **2. `RAFT (No RAG)`** | Omit `--use_lightrag` | Verifies no catastrophic forgetting vs. `SFT (No RAG)` (`87.04%`). |
| **3. `RAFT + Distractor-Only`** | Feed shuffled wrong-disease contexts | Stress-tests distractor immunity (especially on `Leprosy`, `Nocardiosis`, `Dengue`, `Brucellosis`, where SFT+LightRAG regressed most). |

### Target Success Criteria (with Current Black-Box LightRAG)

| Metric | SFT (No RAG) | SFT + LightRAG (Before) | RAFT + LightRAG Target |
| :--- | :---: | :---: | :---: |
| **Binary Macro-F1** | 87.04% | 77.23% | **≥ 87.0% – 89.0%** |
| **Balanced Accuracy** | 86.91% | 79.00% | **≥ 87.0%** |
| **POSITIVE Sensitivity** | 90.91% | 74.24% | **≥ 89.5%** (eliminate the `-16.67%` drop) |
| **NEGATIVE Specificity** | 82.91% | 83.76% | **≥ 84.0%** |
| **Target Disease Header Match** | 73.97% | 58.41% | **≥ 74.0%** |
| **3-Part Format Compliance** | 100.00% | 100.00% | **100.00%** |

> **Note:** With the current noisy LightRAG outputs, RAFT's primary win is eliminating the `-9.81%` regression and matching/slightly exceeding `87.04%`. Once your LightRAG teammate improves retrieval quality (e.g., populating `Document Chunks` and raising `Recall@1`), the same RAFT adapter is already trained to exploit that signal for larger gains.

---

## Phase 5: Optional Post-RAFT DPO (Your DPO Track)

After `RAFT + LightRAG` stabilizes:
- Run your existing on-policy DPO pipeline (`RLHF/generate_sft_candidates.py` → `RLHF/judge_onpolicy_dpo.py` → `RLHF/train_dpo.py`) **starting from `checkpoints/raft_adapter`** using the **RAFT (LightRAG-augmented) prompts**.
- This directly targets remaining RAG-specific failure cases (e.g., `NEGATIVE -> POSITIVE` false positives induced by retrieved context or residual `POSITIVE -> NEGATIVE` flips).

---

## SFT Implementation Checklist

- [ ] **Step 1:** Export / cache LightRAG contexts for `dataset/train_sft.jsonl` (1,756 cases) using the team's existing retriever.
- [ ] **Step 2:** Implement `raft/build_raft_dataset.py` (patient-grouped 90/10 split, 60/25/15 RAFT buckets, zero-leakage assertions, token-length diagnostics).
- [ ] **Step 3:** Implement `raft/train_raft_qlora.py` + Slurm script (`DataCollatorForCompletionOnlyLM`, `max_seq_length=3072`, Option A from Base; optional Option B ablation from `final_adapter`).
- [ ] **Step 4:** Evaluate `checkpoints/raft_adapter` in `RAFT + LightRAG`, `RAFT (No RAG)`, and `RAFT + Distractor-Only` modes on `dataset/test_benchmark.jsonl`.
- [ ] **Step 5 (Optional):** Layer on-policy DPO (`RLHF/`) on top of `checkpoints/raft_adapter` using RAFT prompts.
