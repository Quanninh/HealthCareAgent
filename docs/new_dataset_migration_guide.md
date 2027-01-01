# Migration Guide: New 4-Field Clinical Dataset (`medgemma2_26b_4fields`) for Data I/O, SFT, RAFT & DPO

This document summarizes the schema, token-length profile, target output format, and required codebase updates to migrate the **Core Data I/O** (`core/`, `finetune/`), **RAFT** (`raft/`), and **DPO** (`RLHF/`) pipelines from `dataset_ver1` (closed-set 21-disease 3-part SOAP adjudication) to the new teacher-distilled dataset (`medgemma2_26b_4fields.jsonl`).

> [!NOTE]
> **Scope & Priority:**
> 1. **LightRAG is out of scope** (`rag/lightrag/*` and `hybrid_eval/lightrag_retriever.py` are owned by another team member and should not be modified here).
> 2. **Priority 1 is data input & output format migration** across `core/`, `finetune/`, `raft/`, and `RLHF/` (plus their Slurm scripts and unit tests).
> 3. `dataset/rag.jsonl` currently holds only 39 `zebra_rag_only` rows, but its distribution will be expanded later to cover additional diseases. RAFT code should handle open-world diagnoses and missing KB matches gracefully in the interim.

---

## 1. Dataset Split Summary

Source file: `dataset/original_dataset/medgemma2_26b_4fields.jsonl` (**2,722** rows, 0 null/empty fields, teacher model `google/medgemma-2-26B-A4B-it`).  
Prompt & schema specification: `dataset/original_dataset/student_prompt_and_schema.json`.

| Target File | Source `split` Value(s) | Rows | Unique `case_id` | Purpose |
| :--- | :--- | ---: | ---: | :--- |
| `dataset/finetune.jsonl` | `train_rag` (1,855) + `multi_mismatch` (212) | **2,067** | 2,067 | SFT / RAFT / DPO training |
| `dataset/test.jsonl` | `test_benchmark` (616) | **616** | 616 | Held-out evaluation & leakage guard |
| `dataset/rag.jsonl` | `zebra_rag_only` (39) *(temporary; will expand to other diseases)* | **39** | 39 | RAG knowledge base |

* **Zero patient overlap**: `finetune ∩ test = 0`, `finetune ∩ rag = 0`, `test ∩ rag = 0`.
* **1:1 identifier**: Every row has a unique `case_id` (there is no `pair_id` field).

---

## 2. Schema & Paradigm Shift (`dataset_ver1` vs. New Dataset)

| Dimension | Old Dataset (`dataset_ver1`) | New Dataset (`medgemma2_26b_4fields`) |
| :--- | :--- | :--- |
| **Top-level keys** | `case_id`, `pair_id`, `target_disease`, `clinical_label`, `quality_ranking_score`, `raw_case_text`, `soap_note`, `split` | **4 keys only**: `case_id`, `split`, `input`, `output` |
| **Input format** | Structured `soap_note` dict (`subjective` + `objective`), concatenated via `format_soap_presentation()` | Raw pre-confirmatory clinical narrative string (`input`: plain prose) |
| **Output format** | 3-part plain text (`Clinical Label:`, `Target Disease:`, `Assessment & Confirmation:`) | Structured **JSON object** (`output` dict) serialized via `json.dumps(row["output"], ensure_ascii=False)` with 5 required sections |
| **Diagnosis space** | Closed-set 21 infectious diseases + binary `POSITIVE`/`NEGATIVE` | **Open-world free-text** ranked `decision.working_diagnoses` (**4,039** unique strings in `finetune.jsonl`, **1,393** in `test.jsonl`) |
| **Decision metadata** | `clinical_label` (`POSITIVE` / `NEGATIVE`) | `data_sufficiency` (`sufficient` / `insufficient_data`) and `uncertainty` (`low` / `moderate` / `high`) |
| **RAG Knowledge Base** | `rag_knowledge_base.jsonl` covering 21 diseases with `retrieval_context` & `gold_diagnosis` | `dataset/rag.jsonl` in the same 4-field format *(currently 39 zebra rows; will be expanded with other diseases)* |

### Token-Length Profile (`finetune.jsonl`, estimated via `chars / 4`)

| Component | p50 | p95 | p99 | Max |
| :--- | ---: | ---: | ---: | ---: |
| System prompt (`student_prompt_and_schema.json`) | ~540 | ~540 | ~540 | ~540 |
| `input` (patient record) | ~492 | ~1,093 | ~1,457 | ~2,076 |
| `output` (compact JSON) | ~1,118 | ~1,414 | ~1,566 | ~2,088 |
| **Total without RAG (SFT / DPO)** | **~2,150** | **~3,050** | **~3,560** | **~4,700** |
| **Total with LightRAG (`max_total_tokens=1500`)** | **~3,650** | **~4,550** | **~5,060** | **~6,200** |

### Important Data Characteristics & Caveats
* `data_sufficiency` in `finetune.jsonl`: `sufficient` = 1,981, `insufficient_data` = 86.
* `uncertainty` in `finetune.jsonl`: `low` = 91, `moderate` = 1,601, `high` = 375.
* **Non-empty `working_diagnoses` on `insufficient_data`**: All 86 `insufficient_data` rows in `finetune.jsonl` (and all 104 across the full dataset) still have 1–5 `working_diagnoses` populated despite the prompt's `(with working_diagnoses = [])` instruction. Do **not** hard-reject non-empty `working_diagnoses` on `insufficient_data` during DPO validation.
* **Verbatim quote normalization**: Across all 2,722 rows, exact substring matching fails on 115 `+`/`-` quotes (83 in `finetune.jsonl`, 29 in `test.jsonl`, 3 in `rag.jsonl`) due to minor casing/whitespace differences, while **case- and whitespace-normalized matching has 0 failures**. Always normalize case and whitespace before checking verbatim quotes.
* **Teacher gate status (`QUARANTINE`) & `multi_mismatch`**: `student_prompt_and_schema.json` records `kept_by_gate_status: {"QUARANTINE": 1293, "PASS": 1429}` (not carried as a column in the 4-field export), and `finetune.jsonl` mixes `train_rag` (1,855) + `multi_mismatch` (212). Keep an eye on `multi_mismatch` rows when auditing DPO `chosen` anchors.

---

## 3. Target Output Format & Training Row Schemas

### 3.1 Model Assistant Output (5-Section JSON)

During training and inference, the model outputs **strictly one valid JSON object** (serialized as compact JSON via `json.dumps(row["output"], ensure_ascii=False)` with no markdown fences or extra prose).

Example (`PMC10186039_01` from `dataset/finetune.jsonl`, pretty-printed):

```json
{
  "cpa_slr": {
    "timeline": "Patient referred to cardiac emergency department for abdominal pain; CT scan performed; cardiac counseling requested prior to surgery.",
    "symptoms_and_signs": ["abdominal pain"],
    "location_and_travel": [],
    "risk_factors_and_chronic_history": [],
    "unknown_items": [
      "duration of abdominal pain",
      "specific location of abdominal pain",
      "history of previous hydatid disease or exposure to livestock/dogs",
      "cardiac symptoms or history of heart disease"
    ]
  },
  "problem_representation": "A 55-year-old woman presenting with abdominal pain and CT-confirmed multiple hydatid cysts of the liver, requiring preoperative cardiac evaluation for surgery.",
  "differential": {
    "likely": ["Hydatid disease (Echinococcosis)"],
    "less_likely": ["Other hepatic cystic lesions (e.g., simple cysts, pyogenic abscess)"],
    "must_not_miss": [
      "Anaphylactic reaction to cyst rupture",
      "Biliary obstruction/cholangitis"
    ],
    "evidence_matrix": [
      {
        "disease_name": "Hydatid disease (Echinococcosis)",
        "findings": [
          {
            "polarity": "+",
            "claim": "multiple hydatid cysts of the liver",
            "quote": "multiple hydatid cysts of the liver were reported"
          },
          {
            "polarity": "+",
            "claim": "abdominal pain",
            "quote": "referred to the cardiac emergency department of hospital due to abdominal pain"
          }
        ]
      }
    ]
  },
  "unexplained_check": {
    "abnormal_findings": ["multiple hydatid cysts of the liver", "abdominal pain"],
    "accounted_findings": [
      "multiple hydatid cysts of the liver (explained by CT findings)",
      "abdominal pain (explained by hydatid cysts)"
    ],
    "unexplained_findings": []
  },
  "decision": {
    "working_diagnoses": ["Hydatid disease (Echinococcosis)"],
    "data_sufficiency": "sufficient",
    "uncertainty": "low",
    "rationale": "The CT scan explicitly identifies multiple hydatid cysts of the liver, which explains the abdominal pain and the need for surgical intervention. The request for cardiac counseling is a standard preoperative precaution for a patient undergoing surgery for this condition."
  }
}
```

**Epistemic rules enforced by the schema & prompt:**
* `evidence_matrix[].findings[].polarity` ∈ `{"+", "-", "=", "?"}`.
* `"+"` and `"-"` **must** include a verbatim `quote` copied from `[PATIENT_RECORD]` (`input`).
* `"?"` (missing / not assessed) **must** have `quote == ""`; never treat `"?"` as `"-"`.
* No fabricated confirmatory tests, lab values, biopsy results, or `"X negative"` statements absent from `input`.

### 3.2 RAFT Training Row (`dataset/raft_dataset/train_raft.jsonl`)

```json
{
  "case_id": "PMC10186039_01",
  "split": "train_rag",
  "raft_bucket": "A_hit_oracle_distractor",
  "raft_context_source": "real_lightrag_hit",
  "retrieved_context": "...LightRAG excerpts...",
  "messages": [
    {"role": "system", "content": "<student_prompt.system_prompt>"},
    {
      "role": "user",
      "content": "[PATIENT_RECORD]\n<input>\n\n[RETRIEVED_REFERENCE_CONTEXT]\n<retrieved_context (omitted in Bucket C)>\n\nRespond strictly with one JSON object matching the required schema."
    },
    {"role": "assistant", "content": "{\"cpa_slr\":{...},\"problem_representation\":\"...\",\"differential\":{...},\"unexplained_check\":{...},\"decision\":{...}}"}
  ]
}
```

### 3.3 DPO Preference Row (`dataset/dpo_dataset/train_dpo_onpolicy.jsonl`)

```json
{
  "case_id": "PMC10186039_01",
  "split": "train_rag",
  "raft_bucket": "A_hit_oracle_distractor",
  "error_mode": "EPISTEMIC_VIOLATION",
  "selection_source": "deterministic_epistemic_check",
  "input": "<raw pre-confirmatory patient narrative>",
  "retrieved_context": "...LightRAG excerpts (empty string in Bucket C)...",
  "chosen": "{\"cpa_slr\":{...},...}",
  "rejected": "{\"cpa_slr\":{...},...}"
}
```

---

## 4. Shared Core Restructuring & SFT Data I/O Changes (`core/`, `finetune/`) — Priority 1

To avoid duplicating data I/O, prompt formatting, leakage checks, JSON validation, and QLoRA helpers across `finetune/`, `raft/`, and `RLHF/` (while keeping `RLHF/` completely free of live RAG/retriever code), consolidate shared methods into `core/` following `RESTRUCTURING.md`:

| Shared Responsibility | Target Module in `core/` | Consolidated Helpers Used by `finetune/`, `raft/`, and `RLHF/` |
| :--- | :--- | :--- |
| **Config & API keys** | `core/config.py` | Default dataset/schema paths + reuse `load_openrouter_api_key()` (remove local copies in `RLHF/judge_onpolicy_dpo.py` and `RLHF/generate_dpo_rejected.py`). |
| **Prompts & ChatML messages** | `core/prompts.py` | `DEFAULT_SYSTEM_PROMPT`, `format_clinical_prompt(input, retrieved_context=None)`, `build_clinical_messages(...)`, `serialize_clinical_output(output_obj)` (static prompt builder; no live RAG). |
| **JSONL I/O & leakage guards** | `core/dataset.py` | `read_jsonl()`, `write_jsonl()`, `load_4field_record()` (handles both raw 4-field and `train_raft.jsonl` rows), `load_context_cache()`, `load_case_ids()`, `assert_zero_leakage()`, `assert_not_test_file()`. |
| **5-section JSON & epistemic validator** | `core/evaluation/json_validator.py` *(new)* | `validate_clinical_json()`, `check_epistemic_grounding()` (strictly against `input`), `extract_working_diagnoses()`, open-world diagnosis overlap matching. |
| **Length & token diagnostics** | `core/diagnostics.py` *(new)* | `compute_percentiles()` (currently duplicated in `raft/build_raft_dataset.py` and `raft/train_raft_qlora.py`, also needed by `RLHF/train_dpo.py`) and `compute_length_diagnostics()`. |
| **QLoRA, tokenizer & adapter helpers** | `core/modeling.py` | Reuse `build_4bit_bnb_config()` in `RLHF/` + move `configure_pad_token()` (`raft/train_raft_qlora.py`), `get_eos_token_ids()` & `resolve_base_model_name()` (`RLHF/generate_sft_candidates.py`), and `flatten_saved_adapter_dir()` (`RLHF/train_dpo.py`). |

### 4.1 `core/config.py`
* Update default dataset paths:
  * `DEFAULT_TRAIN_FILE` → `dataset/finetune.jsonl`
  * `DEFAULT_TEST_FILE` → `dataset/test.jsonl`
  * `DEFAULT_KB_FILE` → `dataset/rag.jsonl`
* Add `DEFAULT_PROMPT_SCHEMA_FILE = os.path.join(DEFAULT_DATA_DIR, "original_dataset", "student_prompt_and_schema.json")`.

### 4.2 `core/prompts.py` & `finetune/dataset_loader.py`
* Replace `DEFAULT_SYSTEM_PROMPT` with `student_prompt.system_prompt` loaded from `student_prompt_and_schema.json`.
* Add a new 4-field user prompt builder (e.g., `format_clinical_prompt(clinical_findings, retrieved_context=None)`):
  ```text
  [PATIENT_RECORD]
  {input}

  [RETRIEVED_REFERENCE_CONTEXT] (optional, only when retrieved_context is non-empty)
  The excerpts below come from different historical cases and may contain unrelated diseases or distractors.
  Base your diagnosis and all verbatim `quote` fields strictly on [PATIENT_RECORD] above.
  {retrieved_context}

  Respond strictly with one JSON object matching the required schema.
  ```
* Replace `format_target_output()` with compact JSON serialization (`json.dumps(output_obj, ensure_ascii=False)`).
* **Backwards-compatible re-exports**: `RLHF/` (`generate_sft_candidates.py`, `train_dpo.py`, `generate_dpo_rejected.py`) and `finetune/` (`train_qlora.py`, `inference_qlora.py`) import `DEFAULT_SYSTEM_PROMPT`, `format_positive_diseases_prompt`, `format_target_output`, and `load_soap_record` via `finetune/dataset_loader.py`. Update `finetune/dataset_loader.py` and `core/prompts.py`'s `format_prompt()` alongside `core/prompts.py`, or keep thin wrapper aliases so imports do not break during incremental migration.

### 4.3 `core/dataset.py`
* Add `load_4field_record(record)` and route `load_soap_record()` to it when `input` and `output` (dict) are present:
  * `case_id = str(record["case_id"]).strip()` and `pair_id = case_id` (for compatibility with caches/logs).
  * `clinical_presentation = str(record["input"]).strip()`.
  * `output_obj = record["output"]` (validate `isinstance(output_obj, dict)`).
  * `target_output = json.dumps(output_obj, ensure_ascii=False)`.
  * Extract convenience metadata: `working_diagnoses = output_obj["decision"]["working_diagnoses"]`, `data_sufficiency = output_obj["decision"]["data_sufficiency"]`, `uncertainty = output_obj["decision"]["uncertainty"]`, `split = record.get("split")`.
* Update `load_dataset_from_path()`:
  * Drop `POSITIVE`/`NEGATIVE` `label_filter` assumptions (optionally allow filtering by `split` or `data_sufficiency`).
  * **Pre-formatted `messages` fast-path**: Update the branch for pre-formatted RAFT JSONL rows (`isinstance(rec.get("messages"), list)`) so it no longer injects fake `"clinical_label": "POSITIVE"` / `"dataset_label": "POSITIVE"` fields onto 4-field rows.

### 4.4 New JSON Schema & Epistemic Validator (`core/evaluation/json_validator.py`)
Replaces `parse_structured_3part_output()` across RAFT dry-runs and DPO triage/validation:
1. **JSON parse check**: `json.loads(text)` succeeds and returns a `dict` (no extra text or markdown fences outside JSON).
2. **Schema validation**: Matches `student_prompt.json_schema_openai` (all 5 top-level keys, nested required fields, `additionalProperties: false`, valid `polarity` / `data_sufficiency` / `uncertainty` enums).
3. **Epistemic grounding check**:
   * For every finding with `polarity in ("+", "-")`: `quote` is non-empty and appears verbatim (**case- and whitespace-normalized**) in `input`.
   * For every finding with `polarity == "?"`: `quote == ""`.
   * *(Advisory only — do not hard auto-reject without auditing against `finetune.jsonl` first)*: flag suspicious fabricated negative phrasing (e.g. `"no X test"` / `"X negative"`) when absent from `input`, since `cpa_slr.unknown_items` or `decision.rationale` may contain legitimate phrasing.

### 4.5 `core/diagnostics.py` *(new)* & `core/modeling.py`
* **`core/diagnostics.py`**: Extract shared `compute_percentiles()` and `compute_length_diagnostics()` used by `raft/build_raft_dataset.py`, `raft/train_raft_qlora.py`, and `RLHF/train_dpo.py`.
* **`core/modeling.py`**: Move shared tokenizer/adapter helpers (`configure_pad_token()`, `get_eos_token_ids()`, `resolve_base_model_name()`, `flatten_saved_adapter_dir()`) here, and have `RLHF/generate_sft_candidates.py` and `RLHF/train_dpo.py` call `core.modeling.build_4bit_bnb_config()` instead of constructing `BitsAndBytesConfig` inline.

### 4.6 `finetune/train_qlora.py` & `finetune/inference_qlora.py`
* **`finetune/train_qlora.py`**:
  * Increase default `--max_seq_length` from `1536` → **`4096`** (SFT without RAG has p99 ≈ 3,560, max ≈ 4,700).
  * Remove `POSITIVE`/`NEGATIVE` `--label_filter` / `dataset_label` assumptions in dry-run and summary logging.
* **`finetune/inference_qlora.py`**:
  * Increase default `--max_new_tokens` from `512` → **`2048`**.
  * Use the new 4-field loader and prompt builder.

---

## 5. RAFT Data I/O & Training Changes (`raft/`)

*(Note: LightRAG indexing and retrieval in `rag/lightrag/*` and `hybrid_eval/lightrag_retriever.py` are handled separately and excluded here.)*

### 5.1 `raft/build_raft_dataset.py`
* **Stratification (`build_raft_records`)**:
  * *Current*: Stratifies 60/25/15 buckets by `(normalize_disease_name(target_disease), clinical_label)`.
  * *Update*: Stratify by `(split, data_sufficiency)` or `(split, uncertainty)` since `finetune.jsonl` has `train_rag` vs. `multi_mismatch` and no closed-set disease or binary label.
* **Hit/Miss Detection (`_context_mentions_disease`)**:
  * *Current*: Checks `check_disease_match(raw_ctx, norm_disease)` against 21 disease aliases.
  * *Update*: Check whether `raw_ctx` mentions any diagnosis in `output["decision"]["working_diagnoses"]` (normalized open-world phrase match or embedding similarity threshold).
* **Bucket A Oracle Pool (`build_kb_oracle_index`, `_build_oracle_body`, `inject_oracle_into_context`)**:
  * Update `_build_oracle_body()` to build a reference snippet from `kb_rec["input"]` + `kb_rec["output"]["problem_representation"]` + `kb_rec["output"]["decision"]["working_diagnoses"]` instead of `retrieval_context` / `gold_diagnosis`.
  * Update **`inject_oracle_into_context()`**: replace `kb_rec.get("target_disease")` (used for `"entity1"` in the LightRAG relationship JSON block) with the primary diagnosis from `kb_rec["output"]["decision"]["working_diagnoses"]`.
  * Remove the hard `ValueError` on missing exact disease match in `build_kb_oracle_index()` so Bucket A handles open-world diagnoses (and the interim KB before `rag.jsonl` is expanded with other diseases) gracefully — only inject an oracle when a valid disease/similarity match exists, otherwise fall back cleanly rather than injecting an unrelated case.
* **Empirical Confusion Map & Bucket B Distractors (`build_empirical_confusion_map`, `pick_distractor_context`)**:
  * Replace `DISEASE_ALIASES`, `target_disease`, `clinical_label`, and `assessment_and_confirmation` with open-world distractors selected via `output["differential"]["less_likely"]` / `must_not_miss` or embedding similarity of `input`, asserting that the chosen distractor context does **not** mention any diagnosis in the current case's `output["decision"]["working_diagnoses"]`.
* **Row Construction (`_build_output_row`) & Length Diagnostics**:
  * Drop `target_disease`, `clinical_label`, `dataset_label`, `quality_ranking_score`, `assessment_and_confirmation`.
  * Emit new `messages` using the updated `core/prompts.py` and `json.dumps(output, ensure_ascii=False)`.
  * Update `compute_length_diagnostics()` thresholds to report `> 4096` and `> 6144` tokens.

### 5.2 `raft/build_distractor_eval_cache.py`
* Replace `target_disease` / `normalize_disease_name` / `check_disease_match` with open-world disjoint `working_diagnoses` distractor selection matching `raft/build_raft_dataset.py`.

### 5.3 `raft/train_raft_qlora.py`
* **`--max_seq_length`**: Increase default from `3072` to **`4096`–`6144`** (or coordinate LightRAG `max_total_tokens` ≈ 800–1000 so p99 fits inside `4096`), otherwise >50% of assistant JSON completions will be truncated mid-object.
* **`_validate_dry_run()`**:
  * Replace `"Current Patient Clinical Presentation:"` check with `"[PATIENT_RECORD]"` check (and `"Retrieved Reference Context"` check with `"[RETRIEVED_REFERENCE_CONTEXT]"`).
  * Replace `"Clinical Label:"` / `"Target Disease:"` / `"Assessment & Confirmation:"` checks with JSON schema validation on `msgs[2]["content"]`.
  * Replace `POSITIVE` / `NEGATIVE` counts with `split` (`train_rag`, `multi_mismatch`) and `data_sufficiency` counts.

### 5.4 RAFT Slurm Scripts (`raft/*.slurm`)
* **`raft/build_raft_dataset.slurm`**: Update hardcoded `--train_path` (`dataset/finetune.jsonl`), `--kb_path` (`dataset/rag.jsonl`), and `--test_path` (`dataset/test.jsonl`).
* **`raft/train_raft_qlora.slurm`**: Increase hardcoded `--max_seq_length 3072` → `4096` (or `6144`).
* **`raft/eval_raft_ablation.slurm`**: Update hardcoded `TEST_DATASET` (`dataset/test.jsonl`) and `--max_new_tokens 512` → `2048`.

---

## 6. DPO Data I/O & Training Changes (`RLHF/`)

> [!IMPORTANT]
> **RAFT → DPO Alignment:** Because DPO runs on top of the RAFT adapter, the DPO pipeline **must** preserve each case's `retrieved_context` and `raft_bucket` (reading from `dataset/raft_dataset/train_raft.jsonl` by default). This keeps the DPO prompt distribution aligned with the frozen RAFT reference policy across all 3 buckets (A: hit/oracle, B: distractor-only, C: no-RAG) and lets on-policy DPO directly penalize distractor copying and cross-patient quoting.

### 6.1 `RLHF/generate_sft_candidates.py`
* **Critical Token Budget Fix (`--max_new_tokens`)**: Increase default from `384` to **`2048`** (or `2560`). With p50 output ≈ 1,118 tokens and max ≈ 2,088 tokens, `384` truncates 100% of candidates into broken JSON.
* **Default Paths & Guardrails**:
  * `--input_file` → `dataset/raft_dataset/train_raft.jsonl` (with fallback support for plain `dataset/finetune.jsonl` when running non-RAFT SFT→DPO)
  * `--test_benchmark_file` → `dataset/test.jsonl`
  * Update filename leakage check to reject both `test_benchmark` and `test.jsonl`.
* **Loader & Prompting**:
  * Support both `train_raft.jsonl` rows (carrying `retrieved_context`, `raft_bucket`, `clinical_presentation`/`input`, `target_output`/`output`) and raw `load_4field_record()` rows.
  * Pass `retrieved_context` into `build_sft_messages()` using the new `student_prompt` system/user templates so generation matches the RAFT prompt distribution (empty `retrieved_context` in Bucket C omits `[RETRIEVED_REFERENCE_CONTEXT]`).
* **Record Schema & Preview Stats**:
  * Replace `target_disease` / `clinical_label` with `case_id`, `split`, `raft_bucket`, `input`, `retrieved_context`, `chosen` (compact JSON), `candidates`.
  * Update `_update_preview_stats()` to track JSON parse failures, schema errors, epistemic quote violations (including quoting from `retrieved_context` instead of `input`), and `working_diagnoses` mismatches.

### 6.2 `RLHF/judge_onpolicy_dpo.py`
* **Deterministic Triage (`triage_candidates`)**: Replace 3-part label-flip triage with a 4-tier hierarchy:
  1. **Priority 1 — `BROKEN_JSON_OR_SCHEMA`** (auto-pair): Candidate fails `json.loads()` or `json_schema_openai` validation.
  2. **Priority 2 — `EPISTEMIC_VIOLATION`** (auto-pair): `+`/`-` quote is not a case/whitespace-normalized verbatim substring of **`input` (`[PATIENT_RECORD]`)** — never `retrieved_context`, so quoting a historical RAG case is caught as an epistemic violation — or `?` has non-empty `quote`.
  3. **Priority 3 — `DIAGNOSIS_OR_SUFFICIENCY_MISMATCH`** (auto-pair): Wrong `data_sufficiency` or zero normalized overlap with ground-truth `working_diagnoses`.
  4. **Priority 4 — `REASONING_QUALITY`** (route to LLM Judge): Schema-valid & grounded but non-identical; pick the most divergent candidate and send to judge.
* **Length Ratio & Divergence Helpers**:
  * Update `_in_length_ratio()` to use **character count** instead of `.split()` word count (compact JSON has few whitespace delimiters).
  * Update `compute_candidate_divergence()` to compute token Jaccard over `problem_representation` + `decision.rationale` + `differential` instead of `parse_structured_3part_output()["assessment_text"]`.
* **Leakage Guardrail**: Update default `test_benchmark_file` to `dataset/test.jsonl` and reject both `test_benchmark` and `test.jsonl` in the input filename guard.
* **Judge Prompts (`JUDGE_SYSTEM_PROMPT`, `JUDGE_USER_PROMPT_TEMPLATE`)**:
  * Remove `{target_disease}` header and 3-part SOAP adjudication criteria.
  * Evaluate two 4-step JSON assessments strictly against `[PATIENT_RECORD]` on: (1) epistemic grounding & verbatim quotes from `[PATIENT_RECORD]`, (2) differential & `must_not_miss` / `unexplained_check` quality, (3) `working_diagnoses` accuracy & `uncertainty` calibration.
* **Output Fields**: Drop `target_disease` and `clinical_label`; emit `case_id`, `split`, `raft_bucket`, `error_mode`, `selection_source`, `input`, `retrieved_context`, `chosen`, `rejected`.

### 6.3 `RLHF/prepare_dpo_dataset.py`
* **`validate_dpo_record()`**:
  * Validate `chosen` against `json_schema_openai` instead of `parse_structured_3part_output()`.
  * Validate new `error_mode`s (`BROKEN_JSON_OR_SCHEMA`, `EPISTEMIC_VIOLATION`, `DIAGNOSIS_OR_SUFFICIENCY_MISMATCH`, `REASONING_QUALITY`), allowing invalid JSON in `rejected` only when `allow_broken_format_rejected=True` and `error_mode == "BROKEN_JSON_OR_SCHEMA"`.
  * Compute length ratios using **character count** (not `.split()` word count).
  * Preserve `retrieved_context` and `raft_bucket` on kept records.
* **Balancing & Splitting**:
  * Replace `clinical_label` (`POSITIVE`/`NEGATIVE`) stratification in `split_by_case_id()` with stratification by `(raft_bucket, error_mode)` or `(split, error_mode)` while grouping strictly by `case_id` (and retire/bypass `balance_positive_cases()` when `clinical_label` is absent).
  * Update `--test_benchmark_file` default to `dataset/test.jsonl`.
  * Update `_summarize_split()` to report `split`, `raft_bucket`, and `error_mode` distributions.

### 6.4 `RLHF/train_dpo.py`
* **Critical Sequence Length Fix (RAFT-DPO defaults)**:
  * `--max_prompt_length`: Increase from `1536` → **`3584`** (covers system prompt + `[PATIENT_RECORD]` + `[RETRIEVED_REFERENCE_CONTEXT]`; use `2560` only if running non-RAFT DPO without retrieved context).
  * `--max_length`: Increase from `2048` → **`5632`** (covers prompt + compact JSON completion; use `4608` for non-RAFT DPO).
* **`format_dpo_example()`**:
  * Use the new `student_prompt` system prompt and `[PATIENT_RECORD]` user template, always passing **`retrieved_context=record.get("retrieved_context")`** so RAFT-DPO prompts match RAFT training (Bucket C with empty `retrieved_context` omits the context block).
  * Serialize `chosen` / `rejected` with `json.dumps(..., ensure_ascii=False)` if stored as dicts.
* **`validate_dpo_inputs_dry_run()`**:
  * Replace `train_positive` / `train_negative` stats with `split`, `raft_bucket`, and `error_mode` counts, and log prompt/completion length percentiles against `max_prompt_length` and `max_length`.

### 6.5 `RLHF/generate_dpo_rejected.py` *(Optional — Off-Policy DPO only)*
* Rewrite `MMEDPO_SYSTEM_PROMPT`, `choose_error_mode()`, and `build_api_user_message()` to inject epistemic/clinical errors into the 5-section JSON instead of flipping 3-part `POSITIVE`/`NEGATIVE` labels.
* Increase `max_tokens` from `512` → **`2560`**.

---

## 7. Recommended Implementation Order & Verification

1. **Core Restructuring & SFT Data I/O Layer (Priority 1)**: Update `core/config.py`, `core/prompts.py`, `core/dataset.py`, `core/modeling.py`, `finetune/dataset_loader.py`, `finetune/train_qlora.py`, `finetune/inference_qlora.py`, and add `core/evaluation/json_validator.py` + `core/diagnostics.py`. Update `test/test_qlora_pipeline.py`.
2. **RAFT Data I/O & Training**: Update `raft/build_raft_dataset.py`, `raft/build_distractor_eval_cache.py`, `raft/train_raft_qlora.py`, and `raft/*.slurm`. Verify via `--dry_run` and update `test/test_raft_pipeline.py`.
3. **DPO Data I/O & Training**: Update `RLHF/generate_sft_candidates.py`, `RLHF/judge_onpolicy_dpo.py`, `RLHF/prepare_dpo_dataset.py`, and `RLHF/train_dpo.py` (plus `RLHF/generate_dpo_rejected.py` if using off-policy DPO). Verify via `--dry_run` and update `test/test_onpolicy_dpo_pipeline.py` and `test/test_dpo_pipeline.py`.
4. **Follow-up (Evaluation Engine)**: Once Data I/O migration is complete, update `core/evaluation/runner.py` (currently defaults `max_new_tokens=512` and parses 3-part SOAP outputs) to score open-world JSON outputs on `dataset/test.jsonl`.
