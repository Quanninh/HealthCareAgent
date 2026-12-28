# `evaluate_model.py` — Deep-Dive Guide (Sections 5 to 9)

This document explains the exact logic, regexes, decision branches, and aggregation formulas for **Sections 5 through 9** of [`finetune/evaluate_model.py`](../finetune/evaluate_model.py) (lines 486–1503).

---

## Section 5: 3-Part Response Parsing & Negation / Label Adjudication (lines 486–810)

Section 5 extracts the model's structured output (if present) and determines whether the model **confirmed (`POSITIVE`)** or **ruled out (`NEGATIVE`)** the target disease—even when an unstructured base model omits the 3-part headers.

### 5.1 `parse_structured_3part_output(response_text)` (lines 487–536)
Extracts the three expected sections using case-insensitive regexes (allowing optional Markdown `**bold**` around header names):
* **`Clinical Label:`** matches `POSITIVE` or `NEGATIVE` $\rightarrow$ `clinical_label` (`"POSITIVE"`, `"NEGATIVE"`, or `None`) and `has_clinical_label_header`.
* **`Target Disease:`** matches the rest of the line (`[^\n*]+`) $\rightarrow$ `target_disease` (or `None`) and `has_target_disease_header`.
* **`Assessment & Confirmation:`** matches everything to the end of the response (`re.DOTALL`) $\rightarrow$ `assessment_text` and `has_assessment_header`.
* **`has_3part_format`:** `True` **only** when all three headers matched.
* **Fallback when `Assessment & Confirmation:` is missing:** Strips any leading `Clinical Label:` / `Target Disease:` lines and treats the remaining text as `assessment_text` (or the full response if nothing remains).

### 5.2 `is_target_disease_negated(text, target_disease)` (lines 558–625)
Determines whether `target_disease` is ruled out in `text`. Why it exists: in `NEGATIVE` cases, a correct clinical answer still mentions the target disease to explain *why* it was excluded, so simple keyword matching would misclassify a rule-out as `POSITIVE`.

Logic in 4 stages:
1. **Empty guard:** Returns `False` if `text` or `target_disease` is empty.
2. **3-Part header fast path (lines 567–573):**
   * If `Clinical Label: NEGATIVE` and `Target Disease:` is empty or matches `target_disease` $\rightarrow$ returns `True`.
   * If `Clinical Label: POSITIVE` and `Target Disease:` matches `target_disease` $\rightarrow$ returns `False`.
3. **Clause-level prose scan (lines 575–615):**
   * Splits `assessment_text` on `;`, newlines, or sentence boundaries (`[.!?]\s+`).
   * For each clause containing any alias of `target_disease` (from `get_disease_aliases`):
     * **Differential header lines (lines 596–598):** Clauses starting with `Differentials (ruled out):`, `Ruled out:`, or `Alternative diagnosis:` set `negated_in_any_clause = True`.
     * **Exclusion vs. affirmation cues (lines 600–612):**
       * `_CLAUSE_NEGATION_RE` matches rule-out phrases (`ruled out`, `excluded`, `negative`, `not detected`, `seronegative`, `no evidence of`, `incidental`, `colonization`, `contaminant`, `misinterpretation`, `resolved prior`, `historical sensitization`, `mimicking`, `vaccine`, etc.).
       * `_EXPLICIT_POSITIVE_DIAG_RE_TMPL` matches affirmative phrases (`confirmed`, `proven`, `probable`, `definitive diagnosis`, `diagnosed with`, `active`, `acute`, `disseminated` followed within 35 chars by the alias), provided the alias isn't immediately negated before or after.
       * If explicitly affirmed (or mentioned with no negation cue) $\rightarrow$ `affirmed_in_any_clause = True`; otherwise if negated $\rightarrow$ `negated_in_any_clause = True`.
   * Returns `True` if `negated_in_any_clause and not affirmed_in_any_clause` (any positive affirmation overrides negation).
4. **Document-level fallback (lines 617–625):**
   If no clause affirmed the disease, checks for `"patient is negative"`, `"diagnosis: negative"`, or `"clinical label: negative"`; returns `True` if found, else `False`.

### 5.3 `extract_predicted_positive_diseases(text)` (lines 628–673)
Extracts the sorted list of canonical disease keys (from `DISEASE_ALIASES`, 17 diseases) that `text` positively diagnoses:
1. Strips explicit `"Differentials ruled out: ..."` and `"Ruled out: ..."` blocks from `assessment_text` (lines 640–646) so ruled-out differentials aren't scanned as positive diagnoses.
2. If `Clinical Label: POSITIVE` and `Target Disease:` normalizes to a catalog key, adds it immediately.
3. Scans the remaining text for each catalog disease's aliases; adds a disease only if it matched **and** `not is_target_disease_negated(text, dis_key)` (and wasn't explicitly labeled `NEGATIVE` in the header).

### 5.4 `adjudicate_target_label(response_text, target_disease, ground_truth_label="POSITIVE")` (lines 676–735)
Produces the final binary verdict (`"POSITIVE"`, `"NEGATIVE"`, or `"UNCERTAIN"`) with respect to `target_disease`:
* Checks `hdr_label` (`"POSITIVE"`, `"NEGATIVE"`, or `None`), `hdr_matches_target`, `target_negated`, and `target_in_positive_set`.
* **If `hdr_label == "POSITIVE"`:**
  * Predicts `"POSITIVE"` if the header matches `target_disease` (or header disease is missing and `target_in_positive_set`), unless `target_disease` is negated in the body without matching the header.
  * If the header names a *different* disease as `POSITIVE` (e.g., open-ended mode on a `NEGATIVE` case), predicts `"POSITIVE"` only if `target_in_positive_set`, else `"NEGATIVE"`.
* **If `hdr_label == "NEGATIVE"`:**
  * Predicts `"NEGATIVE"` if the header matches `target_disease`, header disease is missing, or `target_disease` is not in the positive set; otherwise `"POSITIVE"`.
* **If `hdr_label is None` (unstructured fallback):**
  * `"POSITIVE"` if `target_in_positive_set and not target_negated`.
  * `"NEGATIVE"` if the response has $\ge 5$ words without affirming `target_disease`.
  * `"UNCERTAIN"` if $< 5$ words.
* Computes `label_correct = (predicted_label == gt_label)` and `explicit_rule_out = bool(hdr_label == "NEGATIVE" or target_negated)`.

### 5.5 `evaluate_open_differential_diagnosis(response_text, target_disease, clinical_label="POSITIVE")` (lines 738–809)
Scores set-level disease identification and false-positive hallucinations:
* **When `gt_label == "NEGATIVE"` (lines 757–776):**
  * `falsely_positive = (adjudication["predicted_label"] == "POSITIVE") or (gt_clean in pred_set)`.
  * `rule_out_ok = not falsely_positive`; `score = 1.0 if rule_out_ok else 0.0`.
  * Sets `disease_precision`, `disease_recall`, `disease_f1`, and `exact_match` to `score` (avoids `0/0` when the ground-truth positive set is empty) and records `[gt_clean]` in `false_positive_hallucinations` if wrong.
* **When `gt_label == "POSITIVE"` (lines 778–809):**
  * Compares `pred_set` against `gt_set = {gt_clean}` (including non-catalog fallback for diseases outside `DISEASE_ALIASES`).
  * Computes `TP`, `FP`, `FN`, `disease_precision`, `disease_recall`, `disease_f1`, `exact_match`, and `false_positive_hallucinations = sorted(pred_set - gt_set)`.

---

## Section 6: Optional 4-Criteria Semantic Scorer (lines 812–935)

Activated only when `--use_llm_judge` or `--embedding_model` is passed (otherwise skipped in `aggregate_clinical_evaluation_metrics`).

### 6.1 `_split_clinical_facets(assessment_text)` (lines 821–842)
Splits `assessment_text` into sentences and routes them into the 4 keys in `FOUR_CRITERIA_KEYS`:
1. `primary_diagnosis_or_ruleout` (starts with the first sentence)
2. `confirmatory_evidence_alignment` (sentences mentioning `culture`, `pcr`, `biopsy`, `ct`, `mri`, `serolog`, `titer`, `antigen`, `smear`, `confirmed`, `ngs`, `mngs`, `assay`)
3. `differential_diagnosis_accuracy` (sentences mentioning `ruled out`, `excluded`, `negative`, `differential`, `colonization`, `misinterpretation`, `unlikely`)
4. `management_plan_consistency` (sentences mentioning `treated`, `therapy`, `mg`, `daily`, `oral`, `intravenous`, `iv `, `discharged`, `resolved`, `taper`, `regimen`, `recovery`, `outcome`, `follow-up`)

Any empty facet falls back to the full `assessment_text`.

### 6.2 `score_four_clinical_criteria(...)` (lines 845–934)
Scores each of the 4 criteria on `[0.0, 1.0]` plus `overall_4criteria_score` (mean of the 4) using a 3-tier backend:
1. **LLM-as-a-Judge (`use_llm_judge=True` + `GEMINI_API_KEY`/`GOOGLE_API_KEY`):** Sends reference and candidate assessments to the Gemini `generateContent` endpoint (`--judge_model`, default `gemini-2.0-flash`, `temperature=0.0`, JSON output) and clamps each score to `[0.0, 1.0]`.
2. **SentenceTransformer Embeddings (`embedding_model` provided):** Encodes the 4 predicted facets and 4 reference facets with `SentenceTransformer` (cached on `score_four_clinical_criteria._st_cache`), computes cosine similarity, and blends `primary_diagnosis_or_ruleout` as `0.5 * label_correct + 0.5 * sim_0`.
3. **Offline Contextual Fallback:** Uses `_contextual_char_ngram_scores` recall of `pred_assessment` against each reference facet, blending `primary_diagnosis_or_ruleout` as `0.6 * label_correct + 0.4 * r_sim_0`.

---

## Section 7: Clinical Response Parser (lines 937–1033)

### `parse_clinical_response(...)` (lines 938–1032)
Combines Sections 5 and 3 into a single per-sample dictionary consumed by Section 8:
1. Calls `parse_structured_3part_output`, `evaluate_open_differential_diagnosis`, and `adjudicate_target_label`.
2. **`disease_name_correct`:** `open_diag["target_detected"]` for `POSITIVE` cases; `open_diag["target_ruled_out"]` for `NEGATIVE` cases.
3. **`disease_in_header`:** Checks whether `Target Disease:` (or the first line if missing) matches `target_disease`.
4. **`has_subtype`:** Detects parenthetical qualifiers `\([^)]+\)` or pathogen/species keywords (`fumigatus`, `melitensis`, `falciparum`, `sars-cov-2`, `tuberculosis`, `jirovecii`, etc.).
5. **`evidence_grounded_reasoning`:** `True` when `word_count >= 10` **and** `text_lower` contains at least one clinical/diagnostic term (`confirmed`, `ruled out`, `negative`, `positive`, `culture`, `pcr`, `serology`, `antigen`, `biopsy`, `ct`, `mri`, `treated`, `therapy`, `diagnosis`, `mg`, `infection`, `titer`, `resolved`, `discharged`, `stain`, `histopathology`).
6. **`presentation_grounding_score`:** Calls `compute_presentation_grounding(assessment_text, pres_text)` against `clinical_presentation` (or joined `claims`).
7. **Composite success flags:**
   * **`fair_clinical_success`:** `label_correct and evidence_grounded_reasoning` (format-agnostic clinical success—does not penalize base models for missing the 3-part headers).
   * **`strict_protocol_success` (`format_and_label_success`):** `label_correct and has_3part_format and evidence_grounded_reasoning`.

---

## Section 8: Metrics Aggregation (lines 1035–1269)

### `aggregate_clinical_evaluation_metrics(...)` (lines 1036–1268)
Aggregates all parsed sample records into corpus-level and per-disease metrics:

1. **Binary Confusion Matrix & Label-Aware Diagnostics (`label_aware_diagnostics`, lines 1052–1084):**
   * Splits records into `pos_records` (`POSITIVE`) and `neg_records` (`NEGATIVE`).
   * `tp`, `fn`, `tn`, `fp` from `r["parsed"]["label_correct"]`.
   * **Sensitivity (Recall):** $\text{TP} / \max(1, |\text{POS}|)$
   * **Specificity (Rule-Out Accuracy):** $\text{TN} / \max(1, |\text{NEG}|)$
   * **Balanced Accuracy:** $0.5 \times (\text{Sensitivity} + \text{Specificity})$ (or whichever class is present if single-class)
   * **POSITIVE PPV & F1 / NEGATIVE NPV & F1 $\rightarrow$ Macro-F1:** $0.5 \times (\text{F1}_{\text{POS}} + \text{F1}_{\text{NEG}})$
   * **Overall Label Accuracy:** $(\text{TP} + \text{TN}) / \text{total}$
   * **Explicit Rule-Out Rate:** Fraction of `NEGATIVE` cases with `explicit_rule_out == True`.
2. **Primary Semantic Similarity (`semantic_evaluation`, lines 1086–1102):**
   * Batches `(pred_assessments, ref_assessments)` through `compute_bert_score_detailed`, attaches per-sample `r["bertscore"]`, and records `bertscore_backend`, `bertscore_precision`, `bertscore_recall`, and `bertscore_f1`.
   * Aggregates `presentation_grounding_score` and `evidence_grounded_reasoning_rate`.
3. **Optional 4-Criteria Scoring (lines 1103–1125):**
   * Runs `score_four_clinical_criteria` per record only when `use_llm_judge` or `embedding_model` is set; averages into `four_criteria_scores`.
4. **Differential, Format & Lexical Overlap Aggregates (lines 1127–1150, 1228–1265):**
   * `clinical_semantic_evaluation`: `disease_name_accuracy`, `open_diagnosis_{recall,precision,f1,exact_match_rate}`, `avg_hallucinations_per_case`, `fair_clinical_success_rate`.
   * `protocol_adherence`: `three_part_format_rate`, `disease_in_header_rate`, `subtype_identification_rate`, `format_and_label_success_rate`.
   * `lexical_overlap`: `mean_rougeL_recall`, `mean_rougeL`, `mean_rouge1`, `mean_rouge2`.
5. **Per-Disease Breakdown (`per_disease_breakdown`, lines 1151–1189):**
   * Groups records by `target_disease` and computes per-disease counts, `label_accuracy`, `positive_sensitivity`, `negative_specificity`, `bertscore_recall`, `bertscore_f1`, `mean_rougeL_recall`, `mean_rougeL`, and `fair_clinical_success_rate`.

---

## Section 9: Head-to-Head Comparative Analytics (lines 1271–1503)

### `compute_model_comparison(base_metrics, ft_metrics, base_records, ft_records)` (lines 1272–1502)
Used in `--eval_mode compare` to quantify Base vs. Fine-Tuned gains:

1. **Delta Helper (`get_delta_entry(b_val, ft_val)`, lines 1280–1288):**
   Returns `{"base": b_val, "fine_tuned": ft_val, "delta": round(ft_val - b_val, 4), "relative_change_pct": round((ft_val - b_val) / b_val * 100, 2)}` (with `0.0` relative change if `b_val <= 0`).
2. **4 Tracked Delta Groups (lines 1297–1393):**
   * **`clinical_metrics`:** `POSITIVE` Sensitivity, `NEGATIVE` Specificity, Balanced Accuracy, Binary Macro-F1, `POSITIVE` F1, `NEGATIVE` F1, Clinical Adjudication Success Rate.
   * **`semantic_metrics`:** BERTScore Recall, F1, Precision, Semantic Presentation Grounding (plus 4-criteria deltas if enabled).
   * **`protocol_metrics`:** 3-Part Output Structure Compliance, Target Disease Header Match, Etiologic Subtype Mention, Joint 3-Part Format + Label Success.
   * **`reasoning_text_deltas`:** ROUGE-L Recall, ROUGE-L F1, ROUGE-1 F1, ROUGE-2 F1.
3. **Case-Level Transitions (lines 1395–1456):**
   Zips `base_records` and `ft_records` in pairs and classifies each case on two axes:
   * **Clinical axis (`fair_clinical_success`):** `CLINICAL_IMPROVED` (Base failed, FT passed), `CLINICAL_RETAINED` (both passed), `CLINICAL_REGRESSED` (Base passed, FT failed), `CLINICAL_BOTH_INCORRECT` (both failed).
   * **Protocol axis (`strict_protocol_success`):** `FT_IMPROVED`, `BOTH_CORRECT`, `FT_REGRESSED`, `BOTH_INCORRECT`.
   * Computes `net_clinical_gain = len(clin_improved) - len(clin_regressed)` and `net_diagnostic_gain = len(prot_improved) - len(prot_regressed)` (and their percentages).
4. **Merged Case Records & Per-Disease Comparison (lines 1432–1478):**
   Builds `merged_cases` (written to `comparison_cases.jsonl`, `clinical_wins.jsonl`, and `clinical_regressions.jsonl`) and `per_disease_comparison` (side-by-side Base vs. FT metrics per disease).
