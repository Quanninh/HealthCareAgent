# On-Policy DPO Guideline: SFT Inference + Deterministic Triage + LLM-as-a-Judge

This guideline documents an **on-policy DPO preference construction pipeline** as an alternative to off-policy synthetic negative generation (`RLHF/generate_dpo_rejected.py`).

Instead of calling an external API to fabricate hallucinated `rejected` responses, we:
1. **Run inference with our own SFT model** on `dataset/train_sft.jsonl` to surface real model errors.
2. **Triage deterministically (free)** using our 3-part clinical parser to auto-reject clear label/format failures.
3. **Call an LLM-as-a-Judge via API** only on the remaining same-label cases (with randomized A/B order and SOAP grounding) to filter for clear clinical quality gaps.
4. **Feed the resulting preference pairs** into `RLHF/prepare_dpo_dataset.py` and `RLHF/train_dpo.py`.

---

## 1. Why On-Policy SFT Inference + Judge Beats Synthetic Rejected Generation

| Dimension | Off-Policy Synthetic (`generate_dpo_rejected.py`) | On-Policy SFT Inference + LLM Judge |
| :--- | :--- | :--- |
| **Negative Distribution** | External LLM hallucinations (off-policy) | Actual mistakes produced by your SFT model (on-policy) |
| **DPO Gradient Signal** | Weaker if SFT already assigns low probability to synthetic text | Stronger: directly suppresses the SFT model's real failure modes |
| **Style Shortcuts** | Risk of learning external API phrasing/style cues | Ground truth vs. SFT output—no third-party style artifact |
| **API Output Cost** | High (~180–250 output tokens per case) | Low (~60–80 JSON output tokens per judged case; 0 tokens for wrong-label cases) |

> **Strict Leakage Rule:** Run inference and build DPO pairs **only** from `dataset/train_sft.jsonl` (1,755 valid records). **Never** touch `dataset/test_benchmark.jsonl` during inference, judging, or DPO training.

---

## 2. End-to-End Pipeline Architecture

```mermaid
flowchart TD
    A["dataset/train_sft.jsonl (1,755 valid cases)"] --> B["Step 1: SFT Inference (K=4 samples, temp=0.8)"]
    B --> C["Step 2: Deterministic Triage (parse_structured_3part_output)"]
    C -->|"Wrong Clinical Label / Wrong Disease / Broken 3-Part Format"| D["Auto-Pair: chosen = GT, rejected = SFT (No API call)"]
    C -->|"All K candidates match GT label & format"| E["Pick 1 candidate (most divergent / longest non-identical)"]
    E --> F["Step 3: LLM-as-a-Judge API (SOAP + Randomized A/B GT vs SFT)"]
    F -->|"GT wins (margin: clear)"| G["Keep Pair: chosen = GT, rejected = SFT"]
    F -->|"TIE or margin: slight"| H["Discard (Low-signal noise)"]
    F -->|"SFT wins"| I["Quarantine Log (Manual audit; do NOT blindly flip GT)"]
    D --> J["dataset/raw_dpo_onpolicy.jsonl"]
    G --> J
    J --> K["Step 4: RLHF/prepare_dpo_dataset.py (Quality gates & patient-grouped split)"]
    K --> L["Step 5: RLHF/train_dpo.py -> Evaluate on test_benchmark.jsonl"]
```

---

## 3. Step-by-Step Implementation Guide

### Step 1: On-Policy SFT Candidate Generation

Because the SFT model (`checkpoints/final_adapter`) was trained on `dataset/train_sft.jsonl`, greedy decoding (`temperature=0.0`) will memorize many training answers and produce near-duplicates of the ground truth.

**Recommended sampling configuration:**
- **Prompts:** Reuse `DEFAULT_SYSTEM_PROMPT`, `load_soap_record()`, and `format_positive_diseases_prompt()` from `finetune/dataset_loader.py` for 100% prompt parity with SFT.
- **Sampling:** Generate **`K = 4`** stochastic completions per case with `temperature = 0.8`, `top_p = 0.9`, `do_sample = True`, `max_new_tokens = 384`.
- **Fallback if memorization is still too high (low error yield):** Generate candidates from an earlier checkpoint (e.g., `checkpoints/checkpoint-110`) which retains realistic clinical errors while preserving 3-part format compliance.
- **Output file:** Save raw generations to `dataset/sft_onpolicy_candidates.jsonl` (auto-resumable by `pair_id`) so inference only runs once on GPU.

---

### Step 2: Deterministic Clinical Triage (Free & Exact)

Before spending any API credits, parse every SFT candidate using `parse_structured_3part_output()` from `finetune/evaluate_model.py`:

1. **Priority 1 — Label Flip Failure (Highest Value):**
   - If any of the `K` candidates outputs the wrong `Clinical Label` (`POSITIVE` when GT is `NEGATIVE`, or `NEGATIVE` when GT is `POSITIVE`), immediately select it as `rejected` with `chosen = GT`.
   - Record `error_mode` as `FLIP_TO_POSITIVE` or `FLIP_TO_NEGATIVE`, and `selection_source = "deterministic_label_mismatch"`.
   - *Directly targets the SFT model's ~21% false-positive rate on `NEGATIVE` cases.*
2. **Priority 2 — Wrong Target Disease or Broken 3-Part Format:**
   - If no label flip occurred, check whether any candidate fails `has_3part_format` or names the wrong `Target Disease`. If so, mark `chosen = GT, rejected = SFT` (`selection_source = "deterministic_format_or_disease"`).
3. **Otherwise — Route to LLM-as-a-Judge:**
   - All `K` candidates got the right `Clinical Label`, `Target Disease`, and 3-part format.
   - Skip exact duplicates of GT; pick the candidate with the lowest token overlap (or highest divergence) from GT to send to the judge.

---

### Step 3: LLM-as-a-Judge (Same-Label Cases Only)

#### Core Safeguards
1. **SOAP Grounding:** Always include the patient's SOAP presentation (`clinical_presentation`) in the judge prompt so the judge verifies factual grounding rather than writing polish.
2. **Randomized A/B Order:** Randomly assign `(GT, SFT)` to `(Response A, Response B)` per case and record `gt_position` (`"A"` or `"B"`) to prevent position bias.
3. **Ground-Truth Anchor Rule:** Never automatically set `chosen = SFT, rejected = GT`. LLM judges can be fooled by fluent, verbose hallucinations. Only accept pairs where `GT` clearly wins; quarantine any case where the judge prefers `SFT` into a separate review file (`dataset/dpo_dataset/dpo_logs/judge_sft_preferred_audit.jsonl`).
4. **Drop Ties & Slight Margins:** Only keep pairs with `margin == "clear"`. Near-ties add gradient noise to DPO.

#### Judge System Prompt (Ready for OpenRouter)

```text
You are a senior infectious disease clinician evaluating two 3-part clinical adjudication responses (Response A and Response B) for the same patient SOAP note.

Evaluate strictly on clinical accuracy and factual grounding against the SOAP note:
1. Factual Grounding: Penalize any hallucinated lab values, microbiology, imaging findings, or treatments not supported by the SOAP note.
2. Confirmatory Evidence & Rule-Out Reasoning: Reward accurate citation of definitive confirmatory tests (culture, PCR, histopathology, serology) or valid rule-out reasoning (distinguishing colonization/historical antibodies from active disease).
3. Clinical Precision: Ignore verbosity or writing flair—a concise, factually grounded response is better than a longer response with unsupported claims.

Return ONLY a valid JSON object with no markdown fences or extra text:
{
  "winner": "A" | "B" | "TIE",
  "margin": "clear" | "slight",
  "hallucination_in_A": true | false,
  "hallucination_in_B": true | false,
  "reason": "One concise sentence explaining the clinical difference."
}
```

#### Judge User Prompt Template

```text
=== TARGET DISEASE ===
{target_disease}

=== CLINICAL PRESENTATION (SOAP NOTE) ===
{clinical_presentation}

=== RESPONSE A ===
{response_a}

=== RESPONSE B ===
{response_b}

Compare Response A and Response B and return the JSON verdict now:
```

#### Verdict Mapping Logic

| Mapped Winner | Margin | Action |
| :--- | :--- | :--- |
| `GT` | `clear` | **Keep** (`chosen = GT`, `rejected = SFT`, `error_mode = "UNGROUNDED_REASONING"`) |
| `GT` | `slight` | **Discard** (margin too small; low DPO signal) |
| `TIE` | any | **Discard** (no meaningful preference signal) |
| `SFT` | any | **Quarantine** to `judge_sft_preferred_audit.jsonl` (do not train on `rejected = GT` without manual review) |

---

## 4. Model Selection & Budget Plan (\$3.00 OpenRouter Budget)

### Exact Token Estimate (`dataset/train_sft.jsonl`)
- **Valid records:** `1,755`
- **Average SOAP note:** ~1,949 chars (~487 tokens)
- **Average target output:** ~738 chars (~184 tokens)
- **Per judge call:** ~1,200 input tokens (system prompt + SOAP + GT + SFT) and ~80 output tokens (compact JSON)
- **Worst-case total (100% judged, 0% skipped by triage):** **~2.12M input tokens**, **~0.14M output tokens**
- **Expected total (assuming ~20% auto-triaged free):** **~1.70M input tokens**, **~0.11M output tokens**

### OpenRouter Model Comparison

| Model | Approx. Rate (In / Out per 1M) | Est. Cost (All 1,755) | Fits \$3? | Recommendation |
| :--- | :--- | :--- | :--- | :--- |
| **`openai/gpt-4.1-mini`** | \$0.40 / \$1.60 | **~\$1.07** | **Yes** | **Best single-model judge.** Strong clinical grounding, strict JSON compliance, predictable output token count. |
| **`deepseek/deepseek-chat-v3`** | \$0.26 / \$1.03 | **~\$0.70** | **Yes** | Cheapest strong model; easily fits a 2-pass swapped A/B consistency check (~\$1.40 total). |
| **`google/gemini-2.5-flash`** | \$0.30 / \$2.50 | **~\$1.00** *(no thinking)* | **Yes** *(if thinking capped)* | Fast & accurate, **must cap/disable reasoning tokens** or hidden thinking output tokens will exceed \$3. |
| **`google/gemini-2.5-pro`** | \$1.25 / \$10.00 | **~\$4.05+** | **No** *(full set)* | Use only as a Stage-2 escalation judge on ~300–400 borderline cases. |
| **`anthropic/claude-sonnet`** | \$3.00 / \$15.00 | **~\$8.50** | **No** | Over budget for full-dataset judging. |

### Recommended \$3.00 Execution Strategies
- **Option A — Single Model + Swapped Confirmation (~\$1.50–\$2.00):**
  Use **`openai/gpt-4.1-mini`** on all same-label cases, then run a second swapped-order (`A <-> B`) confirmation pass only on cases where it outputs `GT` wins with `clear` margin. Keep only pairs where both passes agree.
- **Option B — Two-Tier Cascade (~\$2.00–\$2.50):**
  1. Deterministic triage (free).
  2. First pass with **`openai/gpt-4.1-mini`** (~\$0.85) or **`deepseek/deepseek-chat-v3`** (~\$0.55).
  3. Escalate ~300–400 disputed/borderline cases (`slight` margin or `SFT` preferred) to a heavy flagship model (**`openai/gpt-4.1`** or **`google/gemini-2.5-pro`**) for ~\$1.00–\$1.50.

> **Budget Guardrail:** Always track cumulative `prompt_tokens` and `completion_tokens` in the judge script and add a `--max_budget_usd 2.80` hard stop so a retry loop or unexpected token spike can never overspend.

---

## 5. Output Schema & Integration with Existing `RLHF/` Pipeline

Write accepted pairs to `dataset/raw_dpo_onpolicy.jsonl` in the exact schema expected by `RLHF/prepare_dpo_dataset.py`:

```json
{
  "case_id": "PMC8675614_01",
  "pair_id": "PMC8675614_01::Aspergillosis",
  "target_disease": "Aspergillosis",
  "clinical_label": "NEGATIVE",
  "error_mode": "FLIP_TO_POSITIVE",
  "selection_source": "deterministic_label_mismatch",
  "judge_model": null,
  "judge_reason": "SFT predicted POSITIVE on a NEGATIVE ground-truth case.",
  "input": "<SOAP clinical presentation>",
  "chosen": "<3-part ground truth output>",
  "rejected": "<3-part SFT output>"
}
```

### Compatibility Notes for `RLHF/prepare_dpo_dataset.py`
- Existing quality gates (`has_3part_format`, non-identical `chosen` vs `rejected`, word-count ratio `[0.5, 2.0]`, zero `test_benchmark.jsonl` leakage, patient-grouped `case_id` train/val split) all apply directly.
- If using `error_mode: "UNGROUNDED_REASONING"` for same-label judge-selected pairs, allow it alongside `FLIP_TO_POSITIVE`, `FLIP_TO_NEGATIVE`, and `UNGROUNDED_POSITIVE` in `validate_dpo_record()`.

---

## 6. Execution Checklist

1. **Pilot Inference (20–50 cases):** Run SFT sampling (`K=4, temp=0.8`) on a 50-case slice of `dataset/train_sft.jsonl`. Check:
   - What % trigger deterministic label-flip triage?
   - Are there enough non-identical candidates on `NEGATIVE` and `POSITIVE` cases?
   - *(If <15% produce usable errors, switch candidate generation to `checkpoints/checkpoint-110` or increase `K` to `6`.)*
2. **Pilot Judge Run (20 cases, <\$0.05):** Run `openai/gpt-4.1-mini` with randomized A/B order and inspect the JSON verdicts manually to verify the rubric catches clinical hallucinations without verbosity bias.
3. **Full Run with Budget Cap:** Run full inference on GPU, then run triage + judge with `--max_budget_usd 2.80` and resume support.
4. **Check Class Balance:** Verify both `NEGATIVE` (rule-out) and `POSITIVE` cases are well represented in the final `train_dpo.jsonl` (if one class is sparse, optionally supplement with a small fraction of synthetic pairs from `RLHF/generate_dpo_rejected.py`).
5. **Prepare, Train & Evaluate:**
   - Prepare split: `python3 RLHF/prepare_dpo_dataset.py --input_file dataset/raw_dpo_onpolicy.jsonl ...`
   - Train DPO: `RLHF/train_dpo.py` on top of `checkpoints/final_adapter`
   - Evaluate strictly on `dataset/test_benchmark.jsonl` via `finetune/evaluate_model.py` and compare `NEGATIVE` specificity + semantic grounding against the SFT baseline (`78.63%` specificity / `0.4128` grounding).
