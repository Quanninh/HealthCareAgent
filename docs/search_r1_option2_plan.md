# Implementation Plan: Self-Contained Search-R1 vs. RAG on `rag_knowledge_base.jsonl`

This plan outlines a **self-contained, apples-to-apples** implementation of **Search-R1 (Option 2 — Answer + Clinical Reasoning)** using **only [`dataset/rag_knowledge_base.jsonl`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/dataset/rag_knowledge_base.jsonl)** (no external corpora required). General clinical queries are generated from `rag_knowledge_base.jsonl`, split strictly by `case_id` into Train (80%) and Test (20%), and both **Standard RAG** and **Search-R1** search the exact same indexed corpus.

---

## 1. End-to-End Architecture

```mermaid
flowchart LR
    A["rag_knowledge_base.jsonl\n(436 records, 394 unique case_ids,\n21 diseases incl. 4 rare)"] --> B["Chunk & Index\n(~1,200–1,800 chunks)\nLocal FAISS / BM25 Server"]
    A --> C["Generate General Queries\n(Indirect, Rule-Out, Multi-Hop)\n~2–3 queries per record"]
    C --> D["Stratified Split by case_id\n(Zero Case Overlap)"]
    D -->|"80% case_ids (~700–1,000 queries)"| E["Stage 2: Search-R1 RL (GRPO)\nWarm-start from QLoRA SFT\n+ Composite Reward"]
    B <-->|"<search> / <information>"| E
    D -->|"20% case_ids (~180–260 queries)"| F["Held-Out Test Evaluation\nStandard RAG vs. Search-R1"]
    B --> F
    E --> F
```

---

## 2. Dataset & Split Strategy (Strict `case_id` Isolation)

All 436 records (`394` unique `case_id`s across 21 diseases, including the 4 rare diseases `cholera`, `ebola filovirus`, `rabies`, `yellow fever`) are in [`dataset/rag_knowledge_base.jsonl`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/dataset/rag_knowledge_base.jsonl).

| Component | Source | Scope | Notes |
| :--- | :--- | :--- | :--- |
| **Shared Search Corpus** | [`dataset/rag_knowledge_base.jsonl`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/dataset/rag_knowledge_base.jsonl) | All 436 records (chunked into ~150–200 word passages) | Indexed identically for both **Standard RAG** and **Search-R1**. |
| **Stage 1 Warm-Start (Already Done)** | [`dataset/train_sft.jsonl`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/dataset/train_sft.jsonl) | 1,756 records (17 diseases) | Existing QLoRA SFT checkpoint from [`finetune/train_qlora.py`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/train_qlora.py). Not reused for RL. |
| **Search-R1 RL Train Queries** | Generated from 80% of `case_id`s in `rag_knowledge_base.jsonl` | ~315 unique `case_id`s → ~700–1,000 queries | Stratified by `target_disease` so all 21 diseases are covered. |
| **Held-Out Test Queries** | Generated from remaining 20% of `case_id`s in `rag_knowledge_base.jsonl` | ~79 unique `case_id`s → ~180–260 queries | Strictly unseen by Search-R1 during RL; includes all 4 rare diseases. |

> **Why this is fair:**
> - Both **Standard RAG** and **Search-R1** retrieve from the **exact same 436-document index**.
> - Both are evaluated on the **exact same held-out Test Queries** derived from `case_id`s Search-R1 never saw during RL training.
> - Every query retains its source `document_id`(s) in metadata so retrieval Hit@k / Recall@k can be measured exactly.

---

## 3. Query Generation Design (3 Query Types)

To ensure the benchmark tests **clinical reasoning + multi-turn search** (not trivial keyword matching where 1-turn RAG already saturates):

1. **Indirect / Symptom-Based Queries (~40%):**
   - Describe an atypical presentation or lab/imaging pattern from `retrieval_context` **without naming the disease**, asking for the definitive diagnosis and confirmatory evidence from `gold_diagnosis`.
   - *Example:* *"A patient with metastatic colon cancer and malignant bowel obstruction has negative routine stool cultures—which unexpected bacterial co-infection was detected via multiplex stool PCR, and how was it treated?"*
2. **Confirmatory & Rule-Out Queries (~35%):**
   - Target `NEGATIVE` mimic cases and diagnostic pitfalls (why a disease was ruled out despite suggestive findings, or which confirmatory test broke the tie).
   - *Example:* *"When initial head CT and CSF analysis are unremarkable in a patient with dysphagia and a remote dog bite, what diagnostic method confirmed paralytic rabies?"*
3. **Multi-Hop / Cross-Case Queries (~25%):**
   - Pair 2 records from the **same split** (both in the 80% train `case_id`s, or both in the 20% test `case_id`s) so the model must issue **2+ `<search>` turns** to synthesize the answer.
   - *Example:* *"Compare the definitive diagnostic methods used for non-diarrheal cholera vs. paralytic rabies when standard initial workups were negative."*

### Query JSONL Schema
```json
{
  "query_id": "q_0001",
  "split": "train",
  "query_type": "indirect",
  "target_diseases": ["cholera"],
  "source_document_ids": ["PMC10885837_01"],
  "question": "...",
  "short_answer": "Non-diarrheal Vibrio cholerae (EAEC/EPEC co-infection) confirmed by BioFire multiplex stool PCR",
  "reference_reason": "Definitive diagnosis: Confirmed non-diarrheal Vibrio cholerae co-infection ... Treated with IV ciprofloxacin 400 mg q12h for 5 days..."
}
```

---

## 4. Prompt & Multi-Turn Rollout Format (Option 2)

```text
Answer the clinical question using the medical case knowledge base.
First reason inside <think> and </think>. Whenever you need evidence from clinical cases, issue a concise query inside <search> and </search>; top matching passages will appear inside <information> and </information>. You may search multiple times.
When ready, provide your final response inside <answer> and </answer> with both a concise answer and clinical justification:
Diagnosis / Answer: <concise direct answer>
Clinical Reasoning: <evidence-grounded clinical explanation citing confirmatory findings and management/rule-out logic>

Question: {question}
```

---

## 5. Step-by-Step Implementation Phases

### Phase 1: Build the Local `rag_knowledge_base.jsonl` Retrieval Server
1. Create `search_r1/build_index.py`:
   - Read all 436 records from [`dataset/rag_knowledge_base.jsonl`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/dataset/rag_knowledge_base.jsonl).
   - Chunk `retrieval_context` + `gold_diagnosis` into ~150–200 word passages (preserving `document_id`, `target_disease`, `clinical_label` in metadata).
   - Build a local **FAISS** index (e.g., `intfloat/e5-base-v2` or `ncbi/MedCPT-Article-Encoder`) and/or **BM25** index.
2. Create `search_r1/retrieval_server.py` (FastAPI + Uvicorn on `http://127.0.0.1:8000/retrieve`):
   - Accepts `{"queries": [...], "topk": 3}` and returns formatted passages + `document_id` metadata.

### Phase 2: Generate & Split Queries (`search_r1/generate_queries.py`)
1. Stratify the 394 unique `case_id`s in `rag_knowledge_base.jsonl` into **80% train / 20% test** (ensuring each of the 21 diseases — including `cholera`, `ebola filovirus`, `rabies`, `yellow fever` — has at least 1–2 cases in test).
2. Generate 2–3 queries per case (indirect, rule-out, and within-split multi-hop) using a strong LLM with strict quality checks (no leakage of test `case_id`s into train multi-hop queries).
3. Export `search_r1/data/train.parquet` and `search_r1/data/test.parquet` in Search-R1's `veRL` format.

### Phase 3: Stage 1 Warm-Start Checkpoint
1. Merge your QLoRA adapter from [`finetune/train_qlora.py`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/train_qlora.py) into the base model (`merge_and_unload()`).
2. *(Optional)* Run 1 light cold-start SFT epoch on ~50 synthetic `<think> → <search> → <information> → <answer>` traces so the model cleanly emits XML tags before RL begins.

### Phase 4: Composite Reward Function (`search_r1/reward.py`)
Combine fast verifiable signals with reasoning quality (plus KL penalty against the frozen SFT reference model):

- **Format Reward (`0.15`):** Valid `<think>...</think>` and `<answer>...</answer>` tags, containing both `Diagnosis / Answer:` and `Clinical Reasoning:`.
- **Answer / Retrieval Accuracy (`0.45`):**
  - Verifiable match on key target disease / entity in `Diagnosis / Answer:` (using normalized aliases from `DISEASE_ALIASES` in [`finetune/evaluate_model.py`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/evaluate_model.py) + token F1 against `short_answer`).
- **Clinical Reasoning Reward (`0.40`, gated on answer correctness):**
  - Semantic similarity against `reference_reason` (ROUGE-L Recall / BERTScore for fast online RL, or async LLM-as-a-judge rubric score).
- **KL Penalty (`kl_loss_coef = 0.005`):** Prevents clinical prose degradation during GRPO.

### Phase 5: Search-R1 RL Training (`veRL` + GRPO)
- **Algorithm:** GRPO (`n=4` or `n=5` rollouts per prompt, no critic network needed).
- **Retrieved-Token Masking:** `state_masking=True` (zero loss on `<information>...</information>` tokens).
- **Rollout Limits:** `max_turns=3`, `topk=3`, `max_prompt_length=1024`, `max_response_length=2048`.
- **Monitoring:** Track mean reward, answer accuracy, reasoning score, average `<search>` turns (verify multi-hop queries trigger ~2 turns), and KL divergence.

### Phase 6: Fair Side-by-Side Evaluation (Standard RAG vs. Search-R1)
Run both systems on the **exact same 20% held-out Test Queries** against the **exact same 436-doc index**:

| Baseline | Description |
| :--- | :--- |
| **1. Closed-Book SFT** | QLoRA SFT model with no retrieval |
| **2. Standard RAG (1-Turn)** | Same SFT model + single-turn top-$k$ retrieval from `rag_knowledge_base.jsonl` |
| **3. Search-R1 (Option 2)** | Multi-turn RL policy searching `rag_knowledge_base.jsonl` |

**Evaluation Metrics:**
1. **LLM-as-a-Judge (Primary):** Independent judge model (`temperature=0.0`, blind A-vs-B win rate + 1–5 clinical rubric on Diagnostic Accuracy, Confirmatory Evidence, and Completeness against `reference_reason`).
2. **Retrieval Effectiveness:** Source `document_id` **Hit@k / Recall@k** (overall and broken down by *Indirect*, *Rule-Out*, and *Multi-Hop* queries, plus *4 Rare Diseases*).
3. **Lexical / Semantic Overlap:** BERTScore (BiomedBERT) and ROUGE-L Recall against `reference_reason`.
4. **Efficiency:** Average `<search>` turns per query and end-to-end latency (s/query).
