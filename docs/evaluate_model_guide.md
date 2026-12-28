# `evaluate_model.py` — Detailed Architecture & Metrics Guide

[`finetune/evaluate_model.py`](../finetune/evaluate_model.py) is the benchmarking and comparative evaluation suite for the clinical QLoRA pipeline. It evaluates a **base model**, a **fine-tuned model** (base + LoRA adapter), or **both side-by-side (`compare`)** on a held-out test split (default `test_benchmark.jsonl`) across **17 infectious diseases** (`POSITIVE` confirmation and `NEGATIVE` rule-out cases).

---

## 1. End-to-End Execution Flow (`main`, lines 1745–2140)

1. **CLI Parsing & HF Authentication (lines 1745–1822):**
   * Parses CLI flags and calls `load_hf_token(login_hub=not args.dry_run)` to load `HF_TOKEN` from `os.environ`, `finetune/.env`, or `.env`.
   * If `--compare_base` is passed, forces `eval_mode = "compare"`.
   * Sets `include_candidate_hint = not args.no_candidate_hint`.
2. **Dataset Loading & Slicing (`_load_cases_from_source`, lines 1703–1742, 1823–1850):**
   * Accepts a `.jsonl` file, a `.json` file, or a SOAP directory; parses each record via `load_soap_record`.
   * When `--max_samples` is smaller than a `.jsonl`/`.json` dataset, it takes a **label-balanced slice** proportional to the dataset's `POSITIVE`/`NEGATIVE` ratio (lines 1827–1836).
   * When evaluating a raw directory, it reserves `test_ratio` (default `0.15`) using `split_seed` (default `42`).
3. **Dry-Run vs. Model Loading (lines 1853–2042):**
   * **`--dry_run`:** Skips GPU/model loading, simulates realistic base vs. fine-tuned predictions, and runs the full parsing, aggregation (`allow_bertscore_download=False`), comparison, and report-printing pipeline to verify metrics without a GPU.
   * **Real Inference:** Selects device (`auto` $\rightarrow$ `cuda` $\rightarrow$ `mps` $\rightarrow$ `cpu`). Loads `AutoTokenizer` (from `adapter_path` if present in `finetuned`/`compare` mode, else `base_model`) and `AutoModelForCausalLM` (4-bit NF4 `BitsAndBytesConfig` on CUDA unless `--no_4bit` is passed).
4. **Generation & Scoring (`evaluate_model_on_cases`, lines 1603–1699):**
   * Builds the user prompt with `format_prompt` $\rightarrow$ `format_positive_diseases_prompt(..., include_candidate_hint=...)`.
   * Wraps `[system: DEFAULT_SYSTEM_PROMPT, user: prompt_str]` with `tokenizer.apply_chat_template(..., add_generation_prompt=True)`.
   * Generates up to `--max_new_tokens` (default `512`) with `--temperature` (default `0.0` greedy decoding; `do_sample=(temperature > 0.0)`).
   * Slices off the prompt tokens (`outputs[0][input_len:]`), decodes the completion, and runs `parse_clinical_response` + `compute_rouge_scores`.
   * Prints live progress every 25 cases (`Label Acc`, `Clinical Acc`, `3-Part Format`), then calls `aggregate_clinical_evaluation_metrics`.
5. **Mode-Specific Export (lines 2044–2139):**
   * `compare`: Evaluates `base_model`, attaches `PeftModel.from_pretrained(base_model, args.adapter_path)`, evaluates `ft_model`, runs `compute_model_comparison`, prints the comparative report, and writes `comparison_summary.json`, `comparison_cases.jsonl`, `clinical_wins.jsonl`, and `clinical_regressions.jsonl`.
   * `finetuned`: Evaluates `ft_model` and writes `eval_summary_finetuned.json` and `eval_records_finetuned.jsonl`.
   * `base`: Evaluates `base_model` and writes `eval_summary_base.json` and `eval_records_base.jsonl`.

---

## 2. How Outputs Are Parsed & Adjudicated (Sections 4, 5, and 7)

Because base models often ignore formatting instructions while fine-tuned models follow the 3-part schema, `evaluate_model.py` uses **header-first parsing with clause-level semantic fallback** instead of brittle exact-string matching.

### A. 17-Disease Alias Catalog (`DISEASE_ALIASES`, lines 344–484)
Maps each canonical disease key (e.g., `aspergillosis`, `brucellosis`, `covid-19`, `tuberculosis`) to synonyms, abbreviations, and causative organisms (e.g., `a. fumigatus`, `b. melitensis`, `sars-cov-2`, `abpa`). Helper functions `normalize_disease_name`, `get_disease_aliases`, and `check_disease_match` handle underscores, hyphens, and partial/alias matches.

### B. 3-Part Structure Extraction (`parse_structured_3part_output`, lines 487–536)
Applies case-insensitive regexes (allowing optional Markdown `**bold**` markers) for:
1. `Clinical Label: (POSITIVE|NEGATIVE)` $\rightarrow$ `has_clinical_label_header`
2. `Target Disease: <text>` $\rightarrow$ `has_target_disease_header`
3. `Assessment & Confirmation: <prose>` $\rightarrow$ `has_assessment_header`

* `has_3part_format` is `True` only when **all three** headers are present.
* If `Assessment & Confirmation:` is missing, it strips any leading `Clinical Label:` / `Target Disease:` lines and uses the remaining prose as `assessment_text`.

### C. Negation & Rule-Out Adjudication (`is_target_disease_negated`, lines 558–625)
Prevents `NEGATIVE` cases from being misclassified as `POSITIVE` just because the target disease name appears in the explanation:
1. **Header check:** If `Clinical Label: NEGATIVE` (matching `target_disease` or without a conflicting disease), returns `True`. If `Clinical Label: POSITIVE` for `target_disease`, returns `False`.
2. **Clause-level scan:** Splits `assessment_text` into sentences/clauses and checks each clause mentioning an alias of `target_disease`:
   * Lines starting with `Differentials ruled out:`, `Ruled out:`, or `Alternative diagnosis:` mark the disease as negated.
   * `_CLAUSE_NEGATION_RE` looks for exclusion cues (`ruled out`, `excluded`, `negative`, `not detected`, `seronegative`, `unlikely`, `no evidence of`, `incidental`, `colonization`, `contaminant`, `misinterpretation`, `resolved prior`, `historical sensitization`, `mimicking`, `vaccine`, etc.).
   * `_EXPLICIT_POSITIVE_DIAG_RE_TMPL` looks for affirmative cues (`confirmed`, `proven`, `probable`, `definitive diagnosis`, `diagnosed with`, `active`, `acute`, `disseminated`) unless immediately followed/preceded by exclusion phrasing.
   * Returns `True` if negated in any clause and not affirmed in any clause (or if overall text states `"patient is negative"` / `"diagnosis: negative"` without affirmation).

### D. Positive Disease Extraction (`extract_predicted_positive_diseases`, lines 628–673)
1. Strips explicit `"Differentials ruled out: ..."` and `"Ruled out: ..."` segments from `assessment_text`.
2. Adds `Target Disease:` if `Clinical Label: POSITIVE`.
3. Scans the remaining text for any of the 17 `DISEASE_ALIASES` keys, adding a disease only if it is **not** negated by `is_target_disease_negated`.

### E. Binary Verdict (`adjudicate_target_label`, lines 676–735)
Determines `predicted_label` (`"POSITIVE"`, `"NEGATIVE"`, or `"UNCERTAIN"`) with respect to `target_disease`:
* **`Clinical Label: POSITIVE`:** `POSITIVE` if the header disease matches `target_disease` (and isn't negated in the body) or if `target_disease` is in the positive set; `NEGATIVE` if the model declared a *different* disease positive without affirming `target_disease` (e.g., open-ended mode on a `NEGATIVE` case).
* **`Clinical Label: NEGATIVE`:** `NEGATIVE` unless `target_disease` was affirmatively placed in the positive set.
* **No `Clinical Label:` header (fallback):** `POSITIVE` if mentioned positively and not negated; `NEGATIVE` if response has $\ge 5$ words without affirming `target_disease`; otherwise `UNCERTAIN`.
* `label_correct = (predicted_label == ground_truth_label)`.

### F. Differential & Hallucination Scoring (`evaluate_open_differential_diagnosis`, lines 738–809)
* **For `NEGATIVE` cases:** `rule_out_ok` is `True` (`1.0`) when `predicted_label != "POSITIVE"` and `target_disease` is not in `predicted_diseases`. If falsely asserted positive, `target_disease` is recorded in `false_positive_hallucinations` (`num_hallucinations = 1`).
* **For `POSITIVE` cases:** Computes set-level `disease_precision`, `disease_recall`, `disease_f1`, `exact_match` against `{gt_clean}`, and counts extra ungrounded diseases as `false_positive_hallucinations`.

### G. Per-Sample Composite Flags (`parse_clinical_response`, lines 938–1032)
* **`evidence_grounded_reasoning`:** `word_count >= 10` **and** at least one clinical/diagnostic keyword (`confirmed`, `ruled out`, `negative`, `positive`, `culture`, `pcr`, `serology`, `antigen`, `biopsy`, `ct`, `mri`, `treated`, `therapy`, `diagnosis`, `mg`, `infection`, `titer`, `resolved`, `discharged`, `stain`, `histopathology`).
* **`presentation_grounding_score`:** Semantic overlap between `assessment_text` and the patient's `clinical_presentation`.
* **`has_subtype`:** Detects parenthetical subtypes or species tokens (`fumigatus`, `melitensis`, `falciparum`, `sars-cov-2`, `tuberculosis`, etc.).
* **`fair_clinical_success`:** `label_correct and evidence_grounded_reasoning` (format-agnostic clinical success).
* **`strict_protocol_success` (`format_and_label_success`):** `label_correct and has_3part_format and evidence_grounded_reasoning`.

---

## 3. Scoring Metrics & Formulas (Sections 1–3, 6, and 8)

### Pillar 1: Label-Aware Diagnostic Adjudication (`label_aware_diagnostics`, lines 1052–1085)
From the binary confusion matrix over `POSITIVE` and `NEGATIVE` ground-truth cases (`TP`, `FN`, `TN`, `FP`):
* **POSITIVE Sensitivity / Recall:** $\text{TP} / (\text{TP} + \text{FN})$
* **NEGATIVE Specificity (Rule-Out Accuracy):** $\text{TN} / (\text{TN} + \text{FP})$
* **Balanced Accuracy:** $0.5 \times (\text{Sensitivity} + \text{Specificity})$
* **POSITIVE Precision (PPV) & F1 / NEGATIVE NPV & F1 $\rightarrow$ Binary Macro-F1:** $0.5 \times (\text{F1}_{\text{POS}} + \text{F1}_{\text{NEG}})$
* **Explicit Rule-Out Rate:** Fraction of `NEGATIVE` cases with `Clinical Label: NEGATIVE` or explicit negation cues.

### Pillar 2: Primary Semantic Similarity (`semantic_evaluation`, lines 177–342, 1086–1125)
* **BERTScore (`compute_bert_score_detailed`):** Runs on `(pred_assessment, ref_assessment)` pairs using `bert_score.score` with a 3-step fallback:
  1. `microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext` (or `--bertscore_model`), passing `num_layers=9` for BiomedBERT/PubMedBERT/BioBERT checkpoints.
  2. `roberta-large` if the primary checkpoint fails to load.
  3. `_contextual_char_ngram_scores` (`backend: "contextual_char_ngram_fallback"`) when `allow_download=False` (`--dry_run`) or offline.
  Reports corpus-level and per-sample `bertscore_precision`, `bertscore_recall` (length-fair primary), and `bertscore_f1`.
* **Optional 4-Criteria Semantic Scorer (lines 812–935, 1103–1125):** Activated by `--use_llm_judge` or `--embedding_model`. Splits each assessment into 4 facets (`primary_diagnosis_or_ruleout`, `confirmatory_evidence_alignment`, `differential_diagnosis_accuracy`, `management_plan_consistency`) and scores them via an LLM judge (`--judge_model`), `SentenceTransformer` cosine similarity, or a local lexical fallback.

### Pillar 3: Length-Fair Lexical Overlap (`lexical_overlap`, lines 30–139, 1145–1150)
* **`compute_rouge_scores`:** Tokenizes lowercased whitespace words and computes:
  * **ROUGE-1** (unigram F1 & Recall)
  * **ROUGE-2** (bigram F1 & Recall)
  * **ROUGE-L** (Longest Common Subsequence F1 & Recall — `mean_rougeL_recall` is highlighted as length-fair).
* **`compute_bleu_scores` (lines 104–138):** Defined as a precision-oriented helper (`bleu1`, `bleu2`, `bleu4` with brevity penalty and `safe_log` smoothing), though active Pillar 3 reporting uses `compute_rouge_scores`.
* **Exact Match & Token F1 (lines 141–175):** `normalize_text_for_eval`, `compute_exact_match`, and `compute_token_f1` helpers.

### Per-Disease Breakdown (`per_disease_breakdown`, lines 1151–1189)
Groups all evaluated records by `target_disease` (all 17 diseases) and reports `total_samples`, `positive_samples`, `negative_samples`, `label_accuracy`, `positive_sensitivity`, `negative_specificity`, `bertscore_recall`, `bertscore_f1`, `mean_rougeL_recall`, `mean_rougeL`, `fair_clinical_success_rate`, and open-diagnosis metrics.

---

## 4. Head-to-Head Comparison & Report Output (Sections 9–10, lines 1271–1576)

In `compare` mode, `compute_model_comparison` produces:
* **Metric Deltas (`base`, `fine_tuned`, `delta`, `relative_change_pct`):**
  * `clinical_metrics` (Sensitivity, Specificity, Balanced Accuracy, Macro-F1, Overall Label Accuracy, Fair Clinical Success, Disease Precision/Recall/F1, Hallucinations/Case)
  * `semantic_metrics` (BERTScore Recall, F1, Precision, Presentation Grounding, Evidence-Grounded Rate, optional 4-Criteria Score)
  * `protocol_metrics` (3-Part Format Rate, Disease in Header, Subtype Rate, Format+Label Success, ROUGE-L Recall, ROUGE-L F1)
* **Case-Level Transitions (`case_transitions`):**
  * `clinical_improved` (`CLINICAL_IMPROVED`: Base failed `fair_clinical_success`, Fine-Tuned succeeded)
  * `clinical_regressed` (`CLINICAL_REGRESSED`: Base succeeded, Fine-Tuned failed)
  * `both_clinical_correct` / `both_clinical_failed` / `net_clinical_gain`
  * Plus `strict_protocol_improved` and `strict_protocol_regressed`
* **Per-Disease Comparison:** Side-by-side Base vs. Fine-Tuned accuracy, sensitivity, specificity, BERTScore Recall/F1, and ROUGE-L Recall for every disease.

---

## 5. CLI Flags & Output Artifacts Reference

### Key CLI Arguments (lines 1752–1797)
| Flag | Default | Description |
| :--- | :--- | :--- |
| `--eval_mode` | `compare` | `compare`, `finetuned`, or `base` (`--compare_base` forces `compare`) |
| `--base_model` | `meta-llama/Meta-Llama-3-8B-Instruct` | Base Hugging Face model ID or local path |
| `--adapter_path` | `./qlora_sft_output/final_adapter` | Path to trained LoRA adapter directory |
| `--dataset_path` / `--gt_file` | `finetune/dataset/test_benchmark.jsonl` (if present) | Benchmark `.jsonl`, `.json`, or SOAP directory |
| `--output_dir` | `./eval_results` | Directory for exported JSON/JSONL artifacts |
| `--no_candidate_hint` | `False` | Omit `Candidate Target Disease` hint (open-ended diagnosis mode) |
| `--bertscore_model` | `microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext` | BERTScore encoder checkpoint |
| `--use_llm_judge` / `--judge_model` | `False` / `gemini-2.0-flash` | Enable 4-criteria LLM-as-a-Judge scoring |
| `--embedding_model` | `None` | Optional SentenceTransformer checkpoint for 4-criteria scoring |
| `--max_samples` | `None` | Cap evaluated samples (uses balanced POS/NEG slice on `.jsonl`) |
| `--max_new_tokens` / `--temperature` | `512` / `0.0` | Generation length and decoding temperature (`0.0` = greedy) |
| `--device` / `--no_4bit` | `auto` / `False` | Device selection (`auto`, `cuda`, `mps`, `cpu`) and 4-bit NF4 toggle |
| `--dry_run` | `False` | Validate full pipeline with simulated outputs and no GPU |

### Exported Files (`--output_dir`)
* **`compare` mode:** `comparison_summary.json`, `comparison_cases.jsonl`, `clinical_wins.jsonl`, `clinical_regressions.jsonl`
* **`finetuned` mode:** `eval_summary_finetuned.json`, `eval_records_finetuned.jsonl`
* **`base` mode:** `eval_summary_base.json`, `eval_records_base.jsonl`
