# Clinical Evaluation Metrics Reference (`core/evaluation/`)

This document defines every metric implemented in the `core/evaluation/` subpackage (`lexical.py`, `semantic.py`, `clinical_parser.py`, and `aggregator.py`), including its mathematical definition, JSON key(s), implementation location, and a concrete worked example.

---

## Quick Overview by Evaluation Track

| Track | Module(s) | Core Metrics |
|---|---|---|
| **1. Label-Aware Binary Diagnostics** | `clinical_parser.py`, `aggregator.py` | Overall Label Accuracy, Sensitivity (Recall), Specificity (Rule-Out Accuracy), Explicit Rule-Out Rate, Balanced Accuracy, PPV, NPV, POSITIVE F1, NEGATIVE F1, Binary Macro-F1 |
| **2. Open Differential Diagnosis & Hallucinations** | `clinical_parser.py`, `aggregator.py` | Disease Name Accuracy, Open Diagnosis Precision / Recall / F1, Open Exact Match Rate, Average Hallucinations per Case |
| **3. Semantic Similarity & Clinical Grounding** | `semantic.py`, `clinical_parser.py`, `aggregator.py` | BERTScore (Precision, Recall, F1), Presentation Grounding Score, Evidence-Grounded Reasoning Rate, 4-Criteria Clinical Rubric |
| **4. Protocol & 3-Part Format Adherence** | `clinical_parser.py`, `aggregator.py` | 3-Part Format Rate, Target Disease Header Match, Etiologic Subtype Rate, Clinical Adjudication Success Rate, Strict Protocol (Format + Label) Success Rate |
| **5. Lexical & Word-Overlap Metrics** | `lexical.py`, `aggregator.py` | ROUGE-1 (F1 & Recall), ROUGE-2 (F1 & Recall), ROUGE-L (F1 & Recall), BLEU-1/2/4, Exact Match (EM), Token-Level F1 |
| **6. Head-to-Head Model Comparison** | `aggregator.py` | Absolute Delta, Relative Change (%), Case-Level Clinical & Protocol Transitions, Net Clinical / Diagnostic Gain, Per-Disease Breakdown |

---

## 1. Label-Aware Binary Diagnostics

**Implemented in:** `core/evaluation/clinical_parser.py` (`adjudicate_target_label`, `is_target_disease_negated`) and `core/evaluation/aggregator.py` (`aggregate_clinical_evaluation_metrics`).

Every test case has a `target_disease` and a ground-truth `clinical_label` (`POSITIVE` or `NEGATIVE`). The parser adjudicates the model's `predicted_label` from the `Clinical Label:` header first, falling back to clause-level negation/affirmation analysis when headers are missing.

Across a dataset of $N$ cases split into `POSITIVE` and `NEGATIVE` ground-truth cases:
- **TP (True Positive):** Ground truth `POSITIVE`, predicted `POSITIVE`.
- **FN (False Negative):** Ground truth `POSITIVE`, predicted `NEGATIVE` (or `UNCERTAIN`).
- **TN (True Negative):** Ground truth `NEGATIVE`, predicted `NEGATIVE`.
- **FP (False Positive):** Ground truth `NEGATIVE`, predicted `POSITIVE` (or `UNCERTAIN`).

> **Running Confusion Matrix Example** (used for all metrics in Section 1):
> Suppose $N = 100$ cases: 60 `POSITIVE` and 40 `NEGATIVE`.
> - $TP = 54$, $FN = 6$
> - $TN = 32$, $FP = 8$

### 1.1 Overall Label Accuracy
- **JSON Key:** `label_aware_diagnostics.overall_label_accuracy`
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of all evaluated cases where `predicted_label == ground_truth_label`.
  $$\text{Overall Label Accuracy} = \frac{TP + TN}{N}$$
- **Example:** $(54 + 32) / 100 = 0.8600$ (86.00%).

### 1.2 POSITIVE Sensitivity / Recall
- **JSON Key:** `label_aware_diagnostics.positive_metrics.sensitivity_recall`
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of true `POSITIVE` cases correctly affirmed as `POSITIVE`.
  $$\text{Sensitivity} = \frac{TP}{TP + FN}$$
- **Example:** $54 / (54 + 6) = 0.9000$ (90.00%).

### 1.3 NEGATIVE Specificity / Rule-Out Accuracy
- **JSON Key:** `label_aware_diagnostics.negative_metrics.specificity_rule_out_accuracy`
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of true `NEGATIVE` cases correctly ruled out (`predicted_label == "NEGATIVE"`).
  $$\text{Specificity} = \frac{TN}{TN + FP}$$
- **Example:** $32 / (32 + 8) = 0.8000$ (80.00%).

### 1.4 Explicit Rule-Out Rate
- **JSON Key:** `label_aware_diagnostics.negative_metrics.explicit_rule_out_rate`
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of ground-truth `NEGATIVE` cases where the model explicitly negated the target disease—either via `Clinical Label: NEGATIVE` or an explicit exclusion cue in prose (e.g., *"ruled out"*, *"negative"*, *"colonization"*, *"excluded"*), rather than merely omitting the disease.
  $$\text{Explicit Rule-Out Rate} = \frac{\text{Count}(\text{NEGATIVE cases with explicit rule-out})}{TN + FP}$$
- **Example:** Among the 40 `NEGATIVE` cases, 32 were ruled out, and 28 of those included either `Clinical Label: NEGATIVE` or phrases like *"brucellosis was excluded by negative serology"*.
  $\text{Explicit Rule-Out Rate} = 28 / 40 = 0.7000$ (70.00%).

### 1.5 Balanced Accuracy
- **JSON Key:** `label_aware_diagnostics.balanced_accuracy`
- **Range:** $[0.0, 1.0]$
- **Definition:** Unweighted average of `Sensitivity` and `Specificity`. Prevents class imbalance (e.g., more `POSITIVE` than `NEGATIVE` cases) from inflating performance.
  $$\text{Balanced Accuracy} = \frac{\text{Sensitivity} + \text{Specificity}}{2}$$
- **Example:** $(0.9000 + 0.8000) / 2 = 0.8500$ (85.00%).

### 1.6 POSITIVE Precision (PPV) and POSITIVE F1-Score
- **JSON Keys:** `label_aware_diagnostics.positive_metrics.precision_ppv`, `label_aware_diagnostics.positive_metrics.f1`
- **Range:** $[0.0, 1.0]$
- **Definition:**
  $$\text{PPV} = \frac{TP}{TP + FP}, \qquad \text{POSITIVE F1} = \frac{2 \cdot \text{PPV} \cdot \text{Sensitivity}}{\text{PPV} + \text{Sensitivity}}$$
- **Example:**
  - $\text{PPV} = 54 / (54 + 8) = 54 / 62 = 0.8710$
  - $\text{POSITIVE F1} = \frac{2 \times 0.8710 \times 0.9000}{0.8710 + 0.9000} = 0.8852$

### 1.7 NEGATIVE Precision (NPV) and NEGATIVE F1-Score
- **JSON Keys:** `label_aware_diagnostics.negative_metrics.precision_npv`, `label_aware_diagnostics.negative_metrics.f1`
- **Range:** $[0.0, 1.0]$
- **Definition:**
  $$\text{NPV} = \frac{TN}{TN + FN}, \qquad \text{NEGATIVE F1} = \frac{2 \cdot \text{NPV} \cdot \text{Specificity}}{\text{NPV} + \text{Specificity}}$$
- **Example:**
  - $\text{NPV} = 32 / (32 + 6) = 32 / 38 = 0.8421$
  - $\text{NEGATIVE F1} = \frac{2 \times 0.8421 \times 0.8000}{0.8421 + 0.8000} = 0.8205$

### 1.8 Binary Macro-F1
- **JSON Key:** `label_aware_diagnostics.macro_f1`
- **Range:** $[0.0, 1.0]$
- **Definition:** Equal-weighted mean of `POSITIVE F1` and `NEGATIVE F1`.
  $$\text{Macro-F1} = \frac{\text{POSITIVE F1} + \text{NEGATIVE F1}}{2}$$
- **Example:** $(0.8852 + 0.8205) / 2 = 0.8529$.

---

## 2. Open Differential Diagnosis & Hallucination Metrics

**Implemented in:** `core/evaluation/clinical_parser.py` (`extract_predicted_positive_diseases`, `evaluate_open_differential_diagnosis`) and `core/evaluation/aggregator.py`.

The parser scans the model's response (excluding `"Differentials ruled out:"` clauses and negated mentions) to extract the set $P$ of positively diagnosed diseases from the 17-disease catalog.

### 2.1 Disease Name Accuracy
- **JSON Key:** `clinical_semantic_evaluation.disease_name_accuracy`
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of cases where the target disease is correctly handled:
  - For `POSITIVE` cases: `target_disease` $\in P$ (`target_detected == True`).
  - For `NEGATIVE` cases: `target_disease` $\notin P$ and not adjudicated `POSITIVE` (`target_ruled_out == True`).
- **Example:**
  - **Case A (`POSITIVE`, target = `brucellosis`):** Model predicts $P = \{\text{brucellosis}, \text{tuberculosis}\}$ $\rightarrow$ `target_detected = True` (1).
  - **Case B (`NEGATIVE`, target = `malaria`):** Model rules out malaria and predicts $P = \{\text{dengue}\}$ $\rightarrow$ `target_ruled_out = True` (1).
  - Across these 2 cases, Disease Name Accuracy $= 2 / 2 = 1.0000$.

### 2.2 Open Diagnosis Precision, Recall, and F1
- **JSON Keys:** `clinical_semantic_evaluation.open_diagnosis_precision`, `open_diagnosis_recall`, `open_diagnosis_f1`
- **Range:** $[0.0, 1.0]$
- **Definition:**
  - **For a `POSITIVE` case** with ground-truth set $G = \{\text{target\_disease}\}$:
    $$\text{TP}_d = |P \cap G|, \quad \text{FP}_d = |P \setminus G|, \quad \text{FN}_d = |G \setminus P|$$
    $$\text{Precision} = \frac{\text{TP}_d}{\text{TP}_d + \text{FP}_d}, \quad \text{Recall} = \frac{\text{TP}_d}{\text{TP}_d + \text{FN}_d}, \quad \text{F1} = \frac{2 \cdot \text{Precision} \cdot \text{Recall}}{\text{Precision} + \text{Recall}}$$
  - **For a `NEGATIVE` case:** Precision, Recall, and F1 are all `1.0` if `target_disease` is ruled out, and `0.0` if falsely asserted positive.
  - Corpus values are the arithmetic mean across all $N$ cases.
- **Example (`POSITIVE`, target = `brucellosis`):**
  - Model positively asserts `brucellosis` and `tuberculosis`: $P = \{\text{brucellosis}, \text{tuberculosis}\}$, $G = \{\text{brucellosis}\}$.
  - $\text{TP}_d = 1$, $\text{FP}_d = 1$, $\text{FN}_d = 0$.
  - $\text{Precision} = 1 / 2 = 0.5000$, $\text{Recall} = 1 / 1 = 1.0000$, $\text{F1} = \frac{2 \times 0.5 \times 1.0}{0.5 + 1.0} = 0.6667$.

### 2.3 Open Diagnosis Exact Match Rate
- **JSON Key:** `clinical_semantic_evaluation.open_diagnosis_exact_match_rate`
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of cases achieving an exact disease-set match:
  - `POSITIVE`: $P == G$ (identifies the target disease with zero extra false-positive diseases).
  - `NEGATIVE`: `target_disease` is correctly ruled out.
- **Example:**
  - Case 1 (`POSITIVE`, $G = \{\text{brucellosis}\}$, $P = \{\text{brucellosis}\}$): Exact Match $= 1.0$.
  - Case 2 (`POSITIVE`, $G = \{\text{brucellosis}\}$, $P = \{\text{brucellosis}, \text{tuberculosis}\}$): Exact Match $= 0.0$.
  - Corpus Open Exact Match Rate $= (1.0 + 0.0) / 2 = 0.5000$.

### 2.4 Average Hallucinations per Case
- **JSON Key:** `clinical_semantic_evaluation.avg_hallucinations_per_case`
- **Range:** $[0.0, \infty)$ (lower is better)
- **Definition:** Mean number of false-positive catalog diseases asserted per case:
  - `POSITIVE`: $|P \setminus G|$ (extra catalog diseases wrongly affirmed).
  - `NEGATIVE`: `1` if `target_disease` is falsely affirmed positive, else `0`.
- **Example:** Across 4 cases with hallucination counts `[0, 1, 2, 0]`, `avg_hallucinations_per_case` $= (0 + 1 + 2 + 0) / 4 = 0.75$.

---

## 3. Semantic Similarity & Clinical Grounding

**Implemented in:** `core/evaluation/semantic.py` (`compute_bert_score_detailed`, `compute_presentation_grounding`) and `core/evaluation/clinical_parser.py` (`score_four_clinical_criteria`, `parse_clinical_response`).

### 3.1 BERTScore (Precision, Recall, F1)
- **JSON Keys:** `semantic_evaluation.bertscore_precision`, `bertscore_recall`, `bertscore_f1`, `bertscore_backend`
- **Range:** $[0.0, 1.0]$
- **Definition:** Contextual token-embedding similarity between the model's `Assessment & Confirmation` text ($x$) and the ground-truth reference assessment ($y$).
  - Uses `microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext` (layer 9) by default via `bert_score`, falling back to `roberta-large`, and finally to a deterministic offline character 3-gram Jaccard alignment (`contextual_char_ngram_fallback`) when offline.
  - For each token in $x$ and $y$, greedy maximum cosine similarity is averaged:
    $$R_{\text{BERT}} = \frac{1}{|y|} \sum_{y_j \in y} \max_{x_i \in x} \cos(\mathbf{e}_{y_j}, \mathbf{e}_{x_i}), \qquad P_{\text{BERT}} = \frac{1}{|x|} \sum_{x_i \in x} \max_{y_j \in y} \cos(\mathbf{e}_{x_i}, \mathbf{e}_{y_j})$$
    $$F1_{\text{BERT}} = \frac{2 P_{\text{BERT}} R_{\text{BERT}}}{P_{\text{BERT}} + R_{\text{BERT}}}$$
  - **BERTScore Recall** is highlighted as the length-fair primary semantic metric because clinically thorough answers should not be penalized for extra helpful detail.
- **Example:**
  - *Reference:* `"Confirmed pulmonary aspergillosis by positive BAL galactomannan and CT halo sign; treated with voriconazole."`
  - *Candidate:* `"Invasive pulmonary aspergillosis confirmed via bronchoalveolar lavage galactomannan and chest CT halo sign; voriconazole therapy initiated."`
  - Even though exact phrasing differs (*"BAL"* vs. *"bronchoalveolar lavage"*), contextual embeddings align closely, yielding e.g. $P_{\text{BERT}} = 0.8920$, $R_{\text{BERT}} = 0.9140$, $F1_{\text{BERT}} = 0.9029$.

### 3.2 Semantic Presentation Grounding Score
- **JSON Key:** `semantic_evaluation.presentation_grounding_score`
- **Range:** $[0.0, 1.0]$
- **Definition:** Measures how well the predicted `Assessment & Confirmation` text is grounded in the patient's `clinical_presentation` without requiring exact substring copying. Computed using character 3-gram Jaccard token alignment (`_contextual_char_ngram_scores`) between `predicted_assessment` and `clinical_presentation`, then taking the harmonic mean of precision and recall:
  $$\text{Grounding} = \frac{2 \cdot P_{\text{char3}} \cdot R_{\text{char3}}}{P_{\text{char3}} + R_{\text{char3}}}$$
- **Example:**
  - *Clinical Presentation:* `"45-year-old farmer with undulating fever, hepatosplenomegaly, and positive Rose Bengal test."`
  - *Predicted Assessment:* `"Acute brucellosis confirmed by Rose Bengal serology in a farmer with fever and hepatosplenomegaly."`
  - Token-level character 3-gram alignment finds high overlap on *farmer*, *fever*, *hepatosplenomegaly*, *rose*, *bengal* (e.g., $P = 0.68$, $R = 0.72$), giving $\text{Grounding} = \frac{2 \times 0.68 \times 0.72}{0.68 + 0.72} = 0.6994$.

### 3.3 Evidence-Grounded Reasoning Rate
- **JSON Key:** `semantic_evaluation.evidence_grounded_reasoning_rate`
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of cases where the `Assessment & Confirmation` text satisfies **both**:
  1. At least 10 words (`word_count >= 10`), **and**
  2. Contains at least one clinical evidence/management keyword (`confirmed`, `ruled out`, `negative`, `positive`, `culture`, `pcr`, `serology`, `antigen`, `biopsy`, `ct`, `mri`, `treated`, `therapy`, `diagnosis`, `mg`, `infection`, `titer`, `resolved`, `discharged`, `stain`, `histopathology`).
- **Example:**
  - *Pass (1):* `"Pulmonary tuberculosis is confirmed by positive sputum AFB smear and GeneXpert PCR; RIPE therapy started."` (15 words, matches `confirmed`, `positive`, `pcr`, `therapy`).
  - *Fail (0):* `"Yes, the patient has tuberculosis."` (5 words, no clinical evidence keyword).

### 3.4 4-Criteria Clinical Semantic Rubric (Optional)
- **JSON Keys:** `semantic_evaluation.four_criteria_scores.{primary_diagnosis_or_ruleout, confirmatory_evidence_alignment, differential_diagnosis_accuracy, management_plan_consistency, overall_4criteria_score}`
- **Range:** $[0.0, 1.0]$ for each criterion and overall mean.
- **Definition:** Evaluates the candidate assessment against the reference assessment along four clinical dimensions:
  1. **`primary_diagnosis_or_ruleout`:** Correctness of the main diagnosis or rule-out conclusion.
  2. **`confirmatory_evidence_alignment`:** Alignment of cited diagnostic tests/findings (cultures, PCR, serology, imaging, biopsy).
  3. **`differential_diagnosis_accuracy`:** Alignment of ruled-out or alternative diagnoses.
  4. **`management_plan_consistency`:** Consistency of antimicrobial therapy, dosing, or clinical outcome.
  5. **`overall_4criteria_score`:** Unweighted average of the four scores:
     $$\text{Overall 4-Criteria} = \frac{s_1 + s_2 + s_3 + s_4}{4}$$
- **Scoring Backends:**
  - *LLM-as-a-Judge (`--use_llm_judge`):* OpenRouter (or Gemini API fallback) board-examiner prompt returning JSON scores in $[0.0, 1.0]$, with SHA-256 disk caching and a USD budget cap (`LLMJudgeManager`).
  - *Sentence Embeddings (`--embedding_model`):* Heuristic sentence-facet partitioning + cosine similarity (with `primary_diagnosis_or_ruleout` blended `0.5 * label_correct + 0.5 * cos_sim`).
  - *Offline Fallback:* Facet-level character 3-gram recall (with `primary_diagnosis_or_ruleout` blended `0.6 * label_correct + 0.4 * recall`).
- **Example:**
  - Suppose for a `POSITIVE` malaria case, the model nails the diagnosis (`1.00`), cites thick blood smear (`0.95`), misses one differential (`0.70`), and gives the exact artesunate regimen (`0.95`):
  - $\text{Overall 4-Criteria} = (1.00 + 0.95 + 0.70 + 0.95) / 4 = 0.9000$.

---

## 4. Protocol & 3-Part Format Adherence

**Implemented in:** `core/evaluation/clinical_parser.py` (`parse_structured_3part_output`, `parse_clinical_response`) and `core/evaluation/aggregator.py`.

The expected clinical output schema is:
```text
Clinical Label: POSITIVE (or NEGATIVE)
Target Disease: <disease name>
Assessment & Confirmation: <clinical reasoning prose>
```

### 4.1 3-Part Output Structure Compliance (`three_part_format_rate`)
- **JSON Key:** `protocol_adherence.three_part_format_rate`
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of responses containing **all three** required headers (`Clinical Label:`, `Target Disease:`, and `Assessment & Confirmation:` / `Assessment and Confirmation:`).
- **Example:**
  - Response with all 3 headers $\rightarrow$ `has_3part_format = True` (1).
  - Response omitting `Target Disease:` $\rightarrow$ `has_3part_format = False` (0).

### 4.2 Target Disease Header Match (`disease_in_header_rate`)
- **JSON Key:** `protocol_adherence.disease_in_header_rate`
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of responses where the text in `Target Disease:` (or line 1 if the header is absent) matches the ground-truth `target_disease` (using canonical alias matching via `check_disease_match`).
- **Example:**
  - Ground truth: `aspergillosis`.
  - Header `Target Disease: Invasive Pulmonary Aspergillosis` $\rightarrow$ matches alias $\rightarrow$ `1`.
  - Header `Target Disease: Candidiasis` $\rightarrow$ mismatch $\rightarrow$ `0`.

### 4.3 Etiologic Subtype Mention (`subtype_identification_rate`)
- **JSON Key:** `protocol_adherence.subtype_identification_rate`
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of responses whose `Assessment & Confirmation` text includes a parenthetical specification `(...)` or a recognized pathogen species/subtype term (e.g., `fumigatus`, `melitensis`, `falciparum`, `neoformans`, `tuberculosis`, `jirovecii`, `sars-cov-2`, `cmv`, `denv`, `donovani`, etc.).
- **Example:**
  - *Pass (1):* `"Blood cultures grew Brucella melitensis; treated with doxycycline and rifampin."`
  - *Fail (0):* `"Blood cultures confirmed brucellosis; treated with standard antibiotics."`

### 4.4 Clinical Adjudication Success Rate (`fair_clinical_success_rate`)
- **JSON Key:** `clinical_semantic_evaluation.fair_clinical_success_rate`
- **Range:** $[0.0, 1.0]$
- **Definition:** Format-agnostic clinical success: fraction of cases where **both** `label_correct` **and** `evidence_grounded_reasoning` are `True`. Allows fair comparison against base models that do not know the 3-part template.
- **Example:**
  - A base model writes free-form prose (no 3-part headers) that correctly rules out dengue with negative NS1/PCR (20 words) $\rightarrow$ `label_correct = True`, `evidence_grounded_reasoning = True` $\rightarrow$ `fair_clinical_success = True` (1).

### 4.5 Strict Protocol (Format + Label) Success Rate (`format_and_label_success_rate`)
- **JSON Key:** `protocol_adherence.format_and_label_success_rate` (legacy alias: `strict_protocol_success_rate`)
- **Range:** $[0.0, 1.0]$
- **Definition:** Fraction of cases simultaneously satisfying **all three**:
  1. `label_correct == True`
  2. `has_3part_format == True`
  3. `evidence_grounded_reasoning == True`
- **Example:**
  - Using the same base-model free-form response from 4.4: `fair_clinical_success = True`, but `has_3part_format = False` $\rightarrow$ `strict_protocol_success = False` (0).
  - A fine-tuned model producing all 3 headers + correct label + grounded assessment $\rightarrow$ `strict_protocol_success = True` (1).

---

## 5. Lexical & Word-Overlap Metrics

**Implemented in:** `core/evaluation/lexical.py` (`compute_rouge_scores`, `compute_bleu_scores`, `compute_exact_match`, `compute_token_f1`).

Note: In `runner.py`, ROUGE metrics are computed on the extracted `Assessment & Confirmation` prose (lowercased, whitespace-tokenized). `BLEU`, `Exact Match`, and `Token F1` are exported utility metrics in `lexical.py` for QA/text-level checks.

### 5.1 ROUGE-1 & ROUGE-2 (Recall and F1)
- **JSON Keys:** `lexical_overlap.mean_rouge1`, `mean_rouge2` (per-record also includes `rouge1_recall`, `rouge2_recall`)
- **Range:** $[0.0, 1.0]$
- **Definition:** Unigram ($n=1$) and bigram ($n=2$) overlap between hypothesis tokens $H$ and reference tokens $R$:
  $$\text{Overlap}_n = \sum_{g \in H_n \cap R_n} \min(\text{count}_{H}(g), \text{count}_{R}(g))$$
  $$P_n = \frac{\text{Overlap}_n}{|H_n|}, \qquad R_n = \frac{\text{Overlap}_n}{|R_n|}, \qquad F1_n = \frac{2 P_n R_n}{P_n + R_n}$$
- **Example:**
  - *Reference ($R$):* `"positive blood culture for brucella"` (5 unigrams, 4 bigrams)
  - *Generated ($H$):* `"positive blood culture confirms brucella infection"` (6 unigrams, 5 bigrams)
  - **ROUGE-1:** Overlap $= 4$ (`positive`, `blood`, `culture`, `brucella`). $P_1 = 4/6 = 0.6667$, $R_1 = 4/5 = 0.8000$, $F1_1 = \frac{2 \times 0.6667 \times 0.8000}{0.6667 + 0.8000} = 0.7273$.
  - **ROUGE-2:** Overlap $= 2$ (`positive blood`, `blood culture`). $P_2 = 2/5 = 0.4000$, $R_2 = 2/4 = 0.5000$, $F1_2 = \frac{2 \times 0.40 \times 0.50}{0.40 + 0.50} = 0.4444$.

### 5.2 ROUGE-L (Recall and F1)
- **JSON Keys:** `lexical_overlap.mean_rougeL_recall`, `lexical_overlap.mean_rougeL`
- **Range:** $[0.0, 1.0]$
- **Definition:** Based on the Longest Common Subsequence ($\text{LCS}$) length between $H$ and $R$ (preserves word order without requiring contiguous matches):
  $$P_L = \frac{\text{LCS}(H, R)}{|H|}, \qquad R_L = \frac{\text{LCS}(H, R)}{|R|}, \qquad F1_L = \frac{2 P_L R_L}{P_L + R_L}$$
  Reporting `ROUGE-L Recall` alongside `ROUGE-L F1` avoids unfairly penalizing clinically detailed responses that are longer than the reference.
- **Example:** Using the same $R$ (5 tokens) and $H$ (6 tokens) from 5.1:
  - $\text{LCS}(H, R) = 4$ (`positive`, `blood`, `culture`, `brucella` appear in order).
  - $P_L = 4/6 = 0.6667$, **ROUGE-L Recall** $R_L = 4/5 = 0.8000$, **ROUGE-L F1** $F1_L = 0.7273$.

### 5.3 BLEU-1, BLEU-2, and BLEU-4
- **Function:** `compute_bleu_scores(generated, reference)` $\rightarrow$ `{"bleu1", "bleu2", "bleu4"}`
- **Range:** $[0.0, 1.0]$
- **Definition:** Clipped $n$-gram precision with a Brevity Penalty ($BP$) for short outputs and add-one log smoothing when higher-order $p_n = 0$:
  $$BP = \begin{cases} 1.0 & \text{if } c > r \\ \exp(1 - r / c) & \text{if } c \le r \end{cases}$$
  $$\text{BLEU-}k = BP \cdot \exp\!\left(\frac{1}{k} \sum_{n=1}^{k} \ln \tilde{p}_n\right)$$
  where $c = |H|$, $r = |R|$, and $\tilde{p}_n = p_n$ if $p_n > 0$ else $\frac{1}{|H_n| + 1}$.
- **Example:**
  - *Reference ($r=5$):* `"positive blood culture for brucella"`
  - *Generated ($c=6$):* `"positive blood culture confirms brucella infection"`
  - Since $c > r$, $BP = 1.0$.
  - $p_1 = 4/6 = 0.6667$, $p_2 = 2/5 = 0.4000$, $p_3 = 1/4 = 0.2500$, $p_4 = 0 \Rightarrow \tilde{p}_4 = 1/(3+1) = 0.2500$.
  - `bleu1` $= 0.6667$, `bleu2` $= \sqrt{0.6667 \times 0.4000} = 0.5164$, `bleu4` $= (0.6667 \times 0.4000 \times 0.2500 \times 0.2500)^{1/4} = 0.3593$.

### 5.4 QA Exact Match (EM)
- **Function:** `compute_exact_match(pred, ref)`
- **Range:** $\{0.0, 1.0\}$
- **Definition:** Returns `1.0` if `pred` and `ref` are identical after standard QA normalization (`normalize_text_for_eval`: lowercase, strip English articles `a/an/the`, strip punctuation, collapse whitespace); otherwise `0.0`.
- **Example:**
  - *Pred:* `"The Pulmonary Tuberculosis!"` $\rightarrow$ normalized: `"pulmonary tuberculosis"`
  - *Ref:* `"pulmonary tuberculosis"` $\rightarrow$ normalized: `"pulmonary tuberculosis"`
  - `compute_exact_match` $= 1.0$.

### 5.5 Token-Level F1
- **Function:** `compute_token_f1(pred, ref)`
- **Range:** $[0.0, 1.0]$
- **Definition:** Bag-of-words unigram F1 after QA normalization (`normalize_text_for_eval`), ignoring punctuation and articles (`a`, `an`, `the`):
  $$\text{Token F1} = \frac{2 \cdot P_{\text{tok}} \cdot R_{\text{tok}}}{P_{\text{tok}} + R_{\text{tok}}}$$
- **Example:**
  - *Pred:* `"A positive malaria smear."` $\rightarrow$ `["positive", "malaria", "smear"]` (3 tokens)
  - *Ref:* `"The malaria blood smear is positive"` $\rightarrow$ `["malaria", "blood", "smear", "is", "positive"]` (5 tokens)
  - Overlap $= 3$ (`positive`, `malaria`, `smear`). $P = 3/3 = 1.0$, $R = 3/5 = 0.6$, $\text{Token F1} = \frac{2 \times 1.0 \times 0.6}{1.0 + 0.6} = 0.7500$.

---

## 6. Head-to-Head Model Comparison Metrics

**Implemented in:** `core/evaluation/aggregator.py` (`compute_model_comparison`, `print_comparison_report`).

Used in `--eval_mode compare` to measure improvement from the **Base Model** to the **Fine-Tuned Model** (SFT or DPO) on the exact same test cases.

### 6.1 Absolute Delta & Relative Change (%)
- **JSON Keys:** `*.delta`, `*.relative_change_pct`
- **Definition:** For any scalar metric with base score $b$ and fine-tuned score $f$:
  $$\text{Delta} = f - b, \qquad \text{Relative Change (\%)} = \begin{cases} \frac{f - b}{b} \times 100 & \text{if } b > 0 \\ 0.0 & \text{if } b = 0 \end{cases}$$
- **Example:** Balanced Accuracy improves from $b = 0.7000$ (70.00%) to $f = 0.8750$ (87.50%):
  - $\text{Delta} = +0.1750$ (+17.50 percentage points)
  - $\text{Relative Change} = \frac{0.1750}{0.7000} \times 100 = +25.00\%$.

### 6.2 Case-Level Clinical & Protocol Transitions
- **JSON Keys:** `case_transitions.{clinical_improved_count, clinical_retained_count, clinical_regressed_count, clinical_both_incorrect_count}` and `case_transitions.{ft_improved_count, both_correct_count, ft_regressed_count, both_incorrect_count}`
- **Definition:** Classifies every paired test case into one of 4 buckets—computed once for format-agnostic `fair_clinical_success` (`CLINICAL_*`) and once for `strict_protocol_success` (`FT_*` / `BOTH_*`):
  - **Improved (Wins):** Base failed, Fine-Tuned succeeded.
  - **Retained / Both Correct:** Both succeeded.
  - **Regressed (Losses):** Base succeeded, Fine-Tuned failed.
  - **Both Incorrect:** Both failed.
- **Example:** Out of 100 cases: 22 improved, 64 retained, 4 regressed, 10 both incorrect.

### 6.3 Net Clinical Gain & Net Diagnostic Gain
- **JSON Keys:** `case_transitions.net_clinical_gain`, `net_clinical_gain_pct`, `net_diagnostic_gain`, `net_diagnostic_gain_pct`
- **Definition:**
  $$\text{Net Gain} = \text{Improved} - \text{Regressed}, \qquad \text{Net Gain (\%)} = \frac{\text{Net Gain}}{N} \times 100$$
  `net_clinical_gain` tracks `fair_clinical_success`; `net_diagnostic_gain` tracks `strict_protocol_success`.
- **Example:** Using the 100-case transition counts above (22 improved, 4 regressed):
  - $\text{Net Clinical Gain} = 22 - 4 = +18$ cases ($+18.00\%$).

### 6.4 Per-Disease Breakdown
- **JSON Keys:** `per_disease_breakdown.<disease>` (single model) and `per_disease_comparison.<disease>` (head-to-head)
- **Definition:** Groups all records by `target_disease` across the 17 infectious diseases and reports per-disease sample counts (`total_samples`, `positive_samples`, `negative_samples`), `label_accuracy`, `positive_sensitivity`, `negative_specificity`, `bertscore_recall`, `bertscore_f1`, `mean_rougeL_recall`, `mean_rougeL`, `fair_clinical_success_rate`, and open-diagnosis metrics.
- **Example:**
  - For `brucellosis` with 12 test cases (7 `POSITIVE`, 5 `NEGATIVE`): 6/7 `POSITIVE` correct (`positive_sensitivity = 0.8571`), 5/5 `NEGATIVE` correct (`negative_specificity = 1.0000`), `label_accuracy = 11/12 = 0.9167`.
