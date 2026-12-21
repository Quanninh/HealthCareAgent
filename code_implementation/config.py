"""Configuration and tunables for the Clinical Diagnostic Case Extraction Pipeline."""

from pathlib import Path
from typing import Optional
import os
import re

# ==========================================
# PATHS
# ==========================================
BASE_DIR = Path(__file__).resolve().parent
INPUT_FILE = BASE_DIR / os.environ.get("INPUT_FILE", "model_inputs_soap_21.jsonl")
OUTPUT_DIR = BASE_DIR / os.environ.get("OUTPUT_DIR", "out_oss_Khoa29")
MANIFEST_FILE = OUTPUT_DIR / "manifest.jsonl"
REASONING_LOG_DIR = BASE_DIR / os.environ.get("REASONING_LOG_DIR", "logs_internal_reasoning")

# ==========================================
# LLM API CONFIGURATION
# ==========================================
# API key resolved from environment variables
API_KEY = (os.environ.get("API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()

# Base URL for API calls (OpenAI-compatible)
API_BASE = (os.environ.get("API_BASE") or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")

# Target Model identifier (e.g. "gpt-4o", "llama-3.3-70b", "claude-3-5-sonnet")
API_MODEL = (os.environ.get("MODEL") or os.environ.get("OPENAI_MODEL") or "gpt-4o").strip()

# Request temperature (None uses provider default)
TEMPERATURE = None

# Max retries on transient errors (HTTP 429, 5xx, timeouts)
MAX_RETRIES = int(os.environ.get("MAX_RETRIES", "3"))

# Exponential backoff base factor (seconds)
RETRY_BACKOFF_SEC = float(os.environ.get("RETRY_BACKOFF_SEC", "2.0"))

# ==========================================
# SAFETY & PACING TUNABLES
# ==========================================
# If True, simulate actions without sending API requests.
DRY_RUN = False

# If True, pause and wait for the user to confirm before sending the first live request.
CONFIRM_FIRST = True

# Pacing delay range between API requests (in seconds) to avoid rate limit spikes.
MIN_DELAY_SEC = 3.0
MAX_DELAY_SEC = 8.0

# Timeout waiting for LLM API response (in seconds).
TIMEOUT_SEC = 120.0

# ==========================================
# SELECTED DISEASES LIST
# ==========================================
SELECTED_DISEASES = [
    "aspergillosis",
    "brucellosis",
    "cholera",
    "covid_19",
    "cryptococcosis",
    "cytomegalovirus",
    "dengue",
    "ebola_filovirus",
    "echinococcosis",
    "histoplasmosis",
    "hiv_aids",
    "leishmaniasis",
    "leprosy",
    "malaria",
    "neurocysticercosis",
    "nocardiosis",
    "pneumocystis",
    "rabies",
    "syphilis",
    "tuberculosis",
    "yellow_fever",
]

# ==========================================
# VALIDATION TAGS
# ==========================================
REQUIRED_XML_TAGS = [
    "<case_prompt>",
    "</case_prompt>",
    "<diagnostic_reasoning>",
    "</diagnostic_reasoning>",
    "<final_diagnosis>",
    "</final_diagnosis>",
]

# ==========================================
# EXTRACTION PROMPT TEMPLATE
# ==========================================
EXTRACTION_PROMPT = """You are an expert clinician-educator.
Your job is to transform a published case report into a teaching diagnostic case that medical students can work through step-by-step.
In terms of style, think of NEJM's Clinicopathologic Conferences ("Case Records of the Mass General Hospital") as a template.

RULES (Read Carefully—No Exceptions)

1. Source Fidelity - Extract facts *only* from the supplied case report.
- Do NOT invent, embellish, or "smooth out" missing data.
- Paraphrase narrative prose into concise bullets where helpful, but never add new facts.

2. Structure the Output in Four Visible XML Blocks
   <case_analysis> -> <case_prompt> -> <diagnostic_reasoning> -> <final_diagnosis>
   IMPORTANT: Even after completing your internal chain-of-thought reasoning, you MUST explicitly output all four XML tags in your final response.

3. Use the XML Tags Exactly as Shown
- <case_analysis>...</case_analysis> - your visible analytic notes and breakpoint planning (not shown to students).
- <case_prompt>...</case_prompt> - the clinical presentation (symptoms, vitals, exam, labs/imaging) given *before* the target diagnosis is revealed.
- <diagnostic_reasoning>...</diagnostic_reasoning> - numbered bullet reasons, each built as a full sentence followed by a direct quote.
- <final_diagnosis>...</final_diagnosis> - must strictly follow the classification rules in Rule 7.

4. What Goes Inside <case_analysis>
   1. Key points: What makes this case non-trivial or pedagogically interesting? This should guide where the breakpoint should be.
   2. Ideal Breakpoint: Choose the exact cutoff point in the case presentation so that the reader has enough symptoms, exam findings, and initial labs/imaging to deduce the Target Diagnosis, with ZERO spoilers (never state the Target Diagnosis inside <case_prompt>).
   3. Author's Analytic Distinctions: How did the authors support the Target Diagnosis and rule out competing differentials?

5. What Goes Inside <case_prompt>
- Present *only* the facts known *before* the Target Diagnosis was confirmed: chief complaint, HPI, vitals, physical exam, and initial lab/imaging investigations up to your chosen breakpoint.
- Do not include references to Figure 1, Table 1, etc. directly. Summarize any imaging findings from what is given in the text.
- Present the case in the chronological order presented in the case report.
- CRITICAL: Omit any wording, serology result, or clinical statement that directly names or gives away the <final_diagnosis>.
- Present this as closely as possible to the style in which the case report is written.

6. What Goes Inside <diagnostic_reasoning>
- Numbered list (1, 2, 3, ...).
- Include every alternative diagnosis mentioned in the article, along with reasons why it was considered and excluded, plus the key clinical/lab reasoning that led to the <final_diagnosis>.
- Each entry: *concise summary of reason* | "direct quote from article".
- You can use ellipses (...) to shorten the quote if there are irrelevant details.
- Quotes must justify why one possibility rose or fell in likelihood.

7. What Goes Inside <final_diagnosis>
   Write the paper's final diagnosis in plain language first, then normalize
   its disease name(s) against the following 21 SELECTED diseases list:
   [aspergillosis, brucellosis, cholera, covid_19, cryptococcosis, cytomegalovirus, dengue, ebola_filovirus, echinococcosis, histoplasmosis, hiv_aids, leishmaniasis, leprosy, malaria, neurocysticercosis, nocardiosis, pneumocystis, rabies, syphilis, tuberculosis, yellow_fever]

   Follow these strict rules to format the output:

- Rule 7.1 (normalization — applies to Rules 7.2 and 7.3 below): If a
  SELECTED disease appears in the paper under a synonym (e.g., SARS-CoV-2
  → covid_19, PJP/PCP → pneumocystis, Hansen's disease → leprosy, visceral
  leishmaniasis → leishmaniasis), replace it with the exact list name.
  OUT_OF_SCOPE disease names are NOT synonym-mapped; keep them as written
  in the paper.

- Rule 7.2: If the diagnosis is ONLY from the SELECTED diseases list,
  output the normalized name(s) from the list (e.g., brucellosis).

- Rule 7.3: If the diagnosis includes BOTH SELECTED and OUT_OF_SCOPE
  diseases, output the normalized SELECTED name(s) first, then the
  OUT_OF_SCOPE name(s) as written, comma-separated. Do NOT append
  "-> OUT_OF_SCOPE" (e.g., "pneumocystis, ANCA-associated vasculitis" —
  note "PCP" in the paper became "pneumocystis," while the vasculitis
  name is untouched).

- Rule 7.4: If the diagnosis includes NO disease from the SELECTED list,
  format it exactly as: [Exact disease name(s)] -> OUT_OF_SCOPE
  (e.g., ANCA-associated vasculitis -> OUT_OF_SCOPE).

- Rule 7.5: No adjectives or explanatory text outside of the allowed
  formats. Commas are permitted only to separate disease names.
OUTPUT TEMPLATE (copy exactly)

<case_analysis>
1. [Target Diagnosis & Scope Check (21 SELECTED vs OUT_OF_SCOPE)]
2. [Best breakpoint of case report, what to include and what to exclude so <final_diagnosis> is not spoiled]
3. [Key analytic distinctions between competing diagnoses (taken from case report)]
</case_analysis>

<case_prompt>
[Your case presentation text, faithful to the report and stopping strictly at the breakpoint]
</case_prompt>

<diagnostic_reasoning>
1. Summarized reasoning | "Direct quote from article..."
2. Summarized reasoning | "Direct quote from article..."
</diagnostic_reasoning>

<final_diagnosis>
[Follow Rule 7 exactly here. E.g., "brucellosis" OR "ANCA-associated vasculitis -> OUT_OF_SCOPE"]
</final_diagnosis>"""

EXTRACTION_PROMPT_OLD = """You are an expert clinician-educator.
Your job is to transform a published case report into a teaching diagnostic case that medical students can work through step-by-step.
In terms of style, think of NEJM's Clinicopathologic Conferences ("Case Records of the Mass General Hospital") as a template.

RULES (Read Carefully—No Exceptions)

1. Source Fidelity - Extract facts *only* from the supplied case report.
- Do NOT invent, embellish, or "smooth out" missing data.
- Paraphrase narrative prose into concise bullets where helpful, but never add new facts.

2. Structure the Output in Four Visible XML Blocks
   <case_analysis> -> <case_prompt> -> <diagnostic_reasoning> -> <final_diagnosis>
   IMPORTANT: Even after completing your internal chain-of-thought reasoning, you MUST explicitly output all four XML tags in your final response.

3. Use the XML Tags Exactly as Shown
- <case_analysis>...</case_analysis> - your visible analytic notes and breakpoint planning (not shown to students).
- <case_prompt>...</case_prompt> - the clinical presentation (symptoms, vitals, exam, labs/imaging) given *before* the target diagnosis is revealed.
- <diagnostic_reasoning>...</diagnostic_reasoning> - numbered bullet reasons, each built as a full sentence followed by a direct quote.
- <final_diagnosis>...</final_diagnosis> - must strictly follow the classification rules in Rule 7.

4. What Goes Inside <case_analysis>
   1. Target Diagnosis Identification: Check if the patient has any disease from the 21 SELECTED diseases list (Rule 7).
      - If YES, and the paper has sufficient clinical/lab details to deduce that SELECTED disease, make that SELECTED disease (plus any simultaneous SELECTED co-infections) the primary target diagnosis.
      - If the SELECTED disease is only mentioned as already-diagnosed past medical history without a diagnostic workup, OR if the patient has NO diseases from the 21 SELECTED list, the target diagnosis is the paper's main OUT_OF_SCOPE diagnosis.
   2. Ideal Breakpoint: Choose the exact cutoff point in the case presentation so that the reader has enough symptoms, exam findings, and initial labs/imaging to deduce the Target Diagnosis, with ZERO spoilers (never state the Target Diagnosis inside <case_prompt>).
   3. Author's Analytic Distinctions: How did the authors support the Target Diagnosis and rule out competing differentials?

5. What Goes Inside <case_prompt>
- Present *only* the facts known *before* the Target Diagnosis was confirmed: chief complaint, HPI, vitals, physical exam, and initial lab/imaging investigations up to your chosen breakpoint.
- Do not include references to Figure 1, Table 1, etc. directly. Summarize any imaging findings from what is given in the text.
- Present the case in the chronological order presented in the case report.
- CRITICAL: Omit any wording, serology result, or clinical statement that directly names or gives away the <final_diagnosis>.
- Present this as closely as possible to the style in which the case report is written.

6. What Goes Inside <diagnostic_reasoning>
- Numbered list (1, 2, 3, ...).
- Include every alternative diagnosis mentioned in the article, along with reasons why it was considered and excluded, plus the key clinical/lab reasoning that led to the <final_diagnosis>.
- Each entry: *concise summary of reason* | "direct quote from article".
- You can use ellipses (...) to shorten the quote if there are irrelevant details.
- Quotes must justify why one possibility rose or fell in likelihood.

7. What Goes Inside <final_diagnosis>
   You must classify the target diagnosis being solved by <case_prompt> using the following 21 SELECTED diseases list:
   [aspergillosis, brucellosis, cholera, covid_19, cryptococcosis, cytomegalovirus, dengue, ebola_filovirus, echinococcosis, histoplasmosis, hiv_aids, leishmaniasis, leprosy, malaria, neurocysticercosis, nocardiosis, pneumocystis, rabies, syphilis, tuberculosis, yellow_fever]

   Follow these strict rules to format the output:
- Rule 7.1: If the diagnosis being solved is ONLY from the SELECTED diseases list, output the exact name(s) from the list (e.g., brucellosis).
- Rule 7.2: If the patient has BOTH a SELECTED disease and an OUT_OF_SCOPE disease (and your <case_prompt> breakpoint is set before the SELECTED disease is revealed so it can be diagnosed), output ONLY the SELECTED disease(s). Do not mention the OUT_OF_SCOPE disease here.
- Rule 7.3: If the patient has ONLY OUT_OF_SCOPE diseases (or if a SELECTED disease was already given away in the past medical history and cannot be cut out), format the active mystery diagnosis exactly as: [Exact disease name(s)] -> OUT_OF_SCOPE (e.g., ANCA-associated vasculitis -> OUT_OF_SCOPE).
- Rule 7.4: No adjectives, punctuation, or explanatory text outside of the allowed formats.
- Rule 7.5: If a disease on the list appears in the text under a synonym (e.g., SARS-CoV-2 for covid_19, PJP/PCP for pneumocystis, Hansen's disease for leprosy, visceral leishmaniasis for leishmaniasis), output the exact name from the list (e.g., covid_19, pneumocystis, leprosy, leishmaniasis).

OUTPUT TEMPLATE (copy exactly)

<case_analysis>
1. [Target Diagnosis & Scope Check (21 SELECTED vs OUT_OF_SCOPE)]
2. [Best breakpoint of case report, what to include and what to exclude so <final_diagnosis> is not spoiled]
3. [Key analytic distinctions between competing diagnoses (taken from case report)]
</case_analysis>

<case_prompt>
[Your case presentation text, faithful to the report and stopping strictly at the breakpoint]
</case_prompt>

<diagnostic_reasoning>
1. Summarized reasoning | "Direct quote from article..."
2. Summarized reasoning | "Direct quote from article..."
</diagnostic_reasoning>

<final_diagnosis>
[Follow Rule 7 exactly here. E.g., "brucellosis" OR "ANCA-associated vasculitis -> OUT_OF_SCOPE"]
</final_diagnosis>"""

ORIGINAL_EXTRACTION_PROMPT = """You are an expert clinician–educator.
Your job is to transform a published case report into a teaching diagnostic case that medical students can work through step-by-step.
In terms of style, think of NEJM's Clinicopathologic Conferences ("Case Records of the Mass General Hospital") as a template.

RULES (Read Carefully—No Exceptions)

1. Source Fidelity – Extract facts only from the supplied case report.
   • Do NOT invent, embellish, or "smooth out" missing data.
   • Paraphrase narrative prose into concise bullets where helpful, but never add new facts.

2. Structure the Teaching Case in Three Phases
   Case Presentation → Diagnostic Reasoning → Final Diagnosis

3. Use the XML Tags Exactly as Shown
   • <case_analysis> ... </case_analysis> – your hidden analytic notes (not visible to students).
   • <case_prompt> ... </case_prompt> – the information given to students before they generate a differential.
   • <diagnostic_reasoning> ... </diagnostic_reasoning> – numbered bullet reasons, each built as a full sentence followed by a direct quote.
   • <final_diagnosis> ... </final_diagnosis> – single disease/entity name only, nothing more.

4. What Goes Inside <case_analysis>
   1. Key points – What makes this case non-trivial or pedagogically interesting? This should guide where the breakpoint should be.
   2. Ideal breakpoint – What details of the case presentation should you include and exclude so that students have enough data to reason, but no spoilers?
   3. Author's analytic distinctions – How did they separate the final diagnosis from look-alikes and other conditions?

5. What Goes Inside <case_prompt>
   • Present only the facts known before a working differential was made: chief complaint, HPI, vitals, physical exam, and early investigations.
   • Do not include references to Figure 1, Table 1, etc. directly. Summarize any imaging findings from what is given in the text.
   • Present the case in the order presented in the case report (e.g., physical labs before imaging, etc.)
   • Omit any wording that directly states or hints at the final diagnosis.
   • Present this as closely as possible to the style in which the case report is written.

6. What Goes Inside <diagnostic_reasoning>
   • Numbered list (1., 2., 3., ...).
   • Include every alternative diagnosis mentioned in the article, along with reasons why it was considered and excluded, if provided.
   • Each entry: concise summary of reason | "direct quote from article".
   • You can use ellipses (...) to shorten the quote if there are irrelevant details.
   • Quotes must justify why one possibility rose or fell in likelihood.

7. What Goes Inside <final_diagnosis>
   • Single disease/entity name (e.g., sarcoidosis).
   • No adjectives, punctuation, or explanatory text.

OUTPUT TEMPLATE (copy exactly)

<case_analysis>
1. [Core tension]
2. [Best breakpoint of case report, what to include and what to exclude]
3. [Key analytic distinctions between competing diagnoses (taken from case report)]
</case_analysis>

<case_prompt>
[Your case presentation text, faithful to the report and stopping at the breakpoint]
</case_prompt>

<diagnostic_reasoning>
1. Summarized reasoning | "Direct quote from article..."
2. Summarized reasoning | "Direct quote from article..."
3. ...
</diagnostic_reasoning>

<final_diagnosis>
DiseaseName
</final_diagnosis>"""


EXTRACTION_PROMPT_LABELS = {
    0: "ORIGINAL_EXTRACTION_PROMPT",
    1: "EXTRACTION_PROMPT_OLD",
    2: "EXTRACTION_PROMPT",
}


def get_extraction_prompt(prompt_version: int = 2) -> str:
    """Return the system extraction prompt for the requested version (0, 1, or 2)."""
    if prompt_version == 0:
        return ORIGINAL_EXTRACTION_PROMPT
    if prompt_version == 1:
        return EXTRACTION_PROMPT_OLD
    if prompt_version == 2:
        return EXTRACTION_PROMPT
    raise ValueError(f"Unsupported prompt_version: {prompt_version}. Expected 0, 1, or 2.")


# to generate the full general prompt 1
def build_full_extraction_prompt(prompt_version: int = 2) -> str:
    """Concatenate the selected extraction prompt (ver 0, 1, or 2) with the general case report block."""
    base_prompt = get_extraction_prompt(prompt_version=prompt_version)

    return (
        f"{base_prompt.strip()}\n\n"
        "SUPPLIED CASE REPORT\n\n"
        "<case_report>\n"
        "{case_report}\n"
        "</case_report>"
    )


def format_payload(raw_case_text: str) -> str:
    """Format the clinical case report as the user prompt message."""
    clean_text = raw_case_text.strip()
    return f"<case_report>\n{clean_text}\n</case_report>"


# ==========================================
# STITCHING PIPELINE CONFIGURATION
# ==========================================
STITCH_INPUT_JSONL = BASE_DIR / os.environ.get("STITCH_INPUT_JSONL", "oss_extracted_cases.jsonl")
STITCH_INPUT_DIR = BASE_DIR / os.environ.get("STITCH_INPUT_DIR", "out_oss_Khoa29")
STITCH_OUTPUT_DIR = BASE_DIR / os.environ.get("STITCH_OUTPUT_DIR", "out_oss_Khoa29_stitch")
STITCH_MANIFEST_FILE = STITCH_OUTPUT_DIR / "manifest.jsonl"
STITCH_API_BASE = (os.environ.get("STITCH_API_BASE") or os.environ.get("OLLAMA_API_BASE") or "http://localhost:11434/api/chat").rstrip("/")
STITCH_MODEL = (os.environ.get("STITCH_MODEL") or "llama3.1:latest").strip()

# Low temperature (0.2) prevents hallucinating new reasoning while allowing smooth narrative transitions
STITCH_TEMPERATURE = float(os.environ.get("STITCH_TEMPERATURE", "0.2"))

# Context window and generation cap:
# Ollama's default num_ctx is 2048 tokens, which silently truncates ~23% of cases (max case is ~3,350 in+out tokens).
# Setting num_ctx=4096 and max_tokens=2048 via native /api/chat options guarantees 0% truncation across all 2,949 cases.
STITCH_NUM_CTX = int(os.environ.get("STITCH_NUM_CTX", "4096"))
STITCH_MAX_TOKENS = int(os.environ.get("STITCH_MAX_TOKENS", "2048"))
STITCH_TIMEOUT_SEC = float(os.environ.get("STITCH_TIMEOUT_SEC", "600.0"))

STITCH_REQUIRED_XML_TAGS = [
    "<stitched_reasoning>",
    "</stitched_reasoning>",
]

STITCH_PROMPT_TEMPLATE = """Your job is to convert a list of diagnostic reasoning points into a cohesive diagnostic reasoning narrative.

INPUTS
* CASE_PROMPT:
{case_prompt}

* REASONING_POINTS (in the order they were generated):
{reasoning_points}

* FINAL_DIAGNOSIS:
{final_diagnosis}

TASK
Write a single, cohesive reasoning trace by stitching together all the REASONING_POINTS.
The REASONING_POINTS are given as an enumerated list, where each point is a brief summary of a particular reasoning point, followed by a quote from the full case report that supports the reasoning point.
This should be written from the perspective of a reasoning trace that an LLM chatbot would write in response to a case presentation.
Do not use the past-tense nature of REASONING_POINTS, instead make them present-tense and third-person as you are considering each potential diagnosis.

OUTPUT
Only use the reasoning from the REASONING_POINTS to come up with the final diagnosis.
Use ALL of the REASONING_POINTS in producing the reasoning trace.
Do not include your own reasoning over the case, only use the reasoning points provided.
Try to incorporate as much of the quotes as possible into the reasoning trace, using word-for-word copies when possible (don't actually put quotation marks in the reasoning trace).
You may rephrase the reasoning points, but only for style and tone, not for substance.
No headings, no bullets, no numbered lists - just a continuous explanatory narrative.

Place this between the tags <stitched_reasoning> and </stitched_reasoning>"""


def format_stitch_prompt(case_prompt: str, reasoning_points: str, final_diagnosis: str) -> str:
    """Format the stitching prompt with the extracted case components."""
    return STITCH_PROMPT_TEMPLATE.format(
        case_prompt=case_prompt.strip(),
        reasoning_points=reasoning_points.strip(),
        final_diagnosis=final_diagnosis.strip(),
    )


# ==========================================
# HALLUCINATION DETECTION PIPELINE CONFIGURATION (PROMPT 3)
# ==========================================
HALLUCINATION_INPUT_JSONL = BASE_DIR / os.environ.get("HALLUCINATION_INPUT_JSONL", "oss_extracted_cases.jsonl")
HALLUCINATION_INPUT_DIR = BASE_DIR / os.environ.get("HALLUCINATION_INPUT_DIR", "out_oss_Khoa29")
HALLUCINATION_SOURCE_FILE = BASE_DIR / os.environ.get("HALLUCINATION_SOURCE_FILE", INPUT_FILE.name)
HALLUCINATION_OUTPUT_DIR = BASE_DIR / os.environ.get("HALLUCINATION_OUTPUT_DIR", "out_detect_hallucinations")
HALLUCINATION_MANIFEST_FILE = HALLUCINATION_OUTPUT_DIR / "manifest.jsonl"
HALLUCINATION_API_BASE = (
    os.environ.get("HALLUCINATION_API_BASE")
    or os.environ.get("OPENROUTER_API_BASE")
    or "https://openrouter.ai/api/v1"
).rstrip("/")

HALLUCINATION_REQUIRED_XML_TAGS = [
    "<flags>",
    "</flags>",
]

HALLUCINATION_CONTROLLED_FLAGS = [
    "CASE_PROMPT_HALLUCINATION",
    "FINAL_DIAGNOSIS_IN_CASE_PROMPT",
    "INSUFFICIENT_INFO_FOR_DIAGNOSIS",
    "DIAGNOSTIC_REASONING_HALLUCINATION",
    "OTHER",
]

DETECT_HALLUCINATIONS_SYSTEM_PROMPT_TEMPLATE = r"""You are the Editor.
Your job is to audit a draft teaching case that was produced from a published case report.
You must confirm strict compliance with all instructions, detect hallucinations, and ensure pedagogic quality.

YOUR INPUTS

1. The original draft you must audit appears between
   <generated_case> ... </generated_case>.
   (Note: <case_analysis> is intentionally excluded from the input blocks; do NOT flag it as missing.)
2. The source article appears between
   <case_report> ... </case_report>.

Here is the original guidelines the draft was produced in accordance with:
{convert_case_report_prompt}

CHECKLIST — FAIL ANY ITEM → RAISE A FLAG

A. Source Fidelity       ☐ Every fact in each section is traceable to the source article.
                         ☐ No invented details or embellishments.
B. Case Presentation Quality   ☐ All facts from the case prompt are present in the source article.
                         ☐ Contains only information known before the clinicians formed a differential.
                         ☐ Does not reveal the final diagnosis (there should be room for at least some inference).
                         ☐ Provides sufficient data (HPI, vitals, exam ± initial tests) for clinicians to formulate a reasonable differential and get the correct final diagnosis.
C. Diagnostic Reasoning Section  ☐ Each numbered entry starts with a summary of the reasoning plus a direct quote from the article.
                         ☐ Quotes are verbatim or use ellipses (...) without changing meaning.
                         ☐ Paraphrased quotes are okay, as long as they retain the original meaning.
                         ☐ Rationales reference only information that already appears in <case_prompt> (not based on new findings, confirmatory tests, or data withheld from students).
D. Final Diagnosis Tag   ☐ Final diagnosis is reasonably deducible from the case-presentation facts.
                         — i.e., the final diagnosis should not depend entirely on some test, imaging, or lab result not given in the case presentation.
E. No Hallucinations Anywhere    ☐ Every datum, quote, or diagnosis is found in the case report.

HOW TO REPORT YOUR FINDINGS

Output only the two XML blocks below.

1. <flags> ... </flags>
   • If an item fails, add a line FLAG: [short descriptor].
   • Use one line per failed item, drawn from this controlled vocabulary:
     CASE_PROMPT_HALLUCINATION, FINAL_DIAGNOSIS_IN_CASE_PROMPT,
     INSUFFICIENT_INFO_FOR_DIAGNOSIS, DIAGNOSTIC_REASONING_HALLUCINATION, OTHER.
   • If no issues, write NONE.

2. <editor_comments> ... </editor_comments>
   • Briefly justify each flag (one sentence each).
   • If no flags, you may omit or leave empty.

Example when problems exist:

<flags>
FLAG: SOURCE_FIDELITY
FLAG: REASONING_EXTRA_INFO
</flags>
<editor_comments>
{ SOURCE_FIDELITY: Mentions \family history of SLE," not present in article.
{ REASONING_EXTRA_INFO: Rationale cites a biopsy result that is not included in the case_prompt.
</editor_comments>

Example when everything passes:

<flags>
NONE
</flags>
<editor_comments></editor_comments>"""

DETECT_HALLUCINATIONS_USER_PROMPT_TEMPLATE = r"""INPUT BLOCKS TO REVIEW

Here is the reference case report:

<case_report>
{case_report}
</case_report>

Here is the diagnostic case generated by the model:

<generated_case>
<case_prompt>
{generated_case_prompt}
</case_prompt>
<diagnostic_reasoning>
{generated_diagnostic_reasoning}
</diagnostic_reasoning>
<final_diagnosis>
{generated_final_diagnosis}
</final_diagnosis>
</generated_case>"""


def format_detect_hallucinations_system_prompt(
    convert_case_report_prompt: Optional[str] = None,
    prompt_version: int = 2,
) -> str:
    """Build the reusable Prompt 3 system prompt containing the Editor rubric and full general Prompt 1."""
    guidelines = (
        convert_case_report_prompt
        if convert_case_report_prompt is not None
        else build_full_extraction_prompt(prompt_version=prompt_version)
    )
    return DETECT_HALLUCINATIONS_SYSTEM_PROMPT_TEMPLATE.replace(
        "{convert_case_report_prompt}",
        guidelines.strip(),
    )


DETECT_HALLUCINATIONS_SYSTEM_PROMPT = format_detect_hallucinations_system_prompt(prompt_version=2)


def format_detect_hallucinations_payload(
    case_report: str,
    generated_case_prompt: str,
    generated_diagnostic_reasoning: str,
    generated_final_diagnosis: str,
) -> str:
    """Format the per-case user message (INPUT BLOCKS TO REVIEW) for Prompt 3.

    Uses single-pass placeholder substitution so literal braces in source texts
    never trigger str.format() KeyError/ValueError.
    """
    replacements = {
        "{case_report}": case_report.strip(),
        "{generated_case_prompt}": generated_case_prompt.strip(),
        "{generated_diagnostic_reasoning}": generated_diagnostic_reasoning.strip(),
        "{generated_final_diagnosis}": generated_final_diagnosis.strip(),
    }
    pattern = re.compile("|".join(re.escape(k) for k in replacements))
    return pattern.sub(lambda m: replacements[m.group(0)], DETECT_HALLUCINATIONS_USER_PROMPT_TEMPLATE)


# ==========================================
# ITERATIVE REFINEMENT PIPELINE CONFIGURATION (PROMPT 4)
# ==========================================
REFINEMENT_DRAFT_DIR = BASE_DIR / os.environ.get("REFINEMENT_DRAFT_DIR", "out_oss_Khoa29_ver2_new")
REFINEMENT_AUDIT_DIR = BASE_DIR / os.environ.get("REFINEMENT_AUDIT_DIR", "out_detect_hallucinations_ver2_1612")
REFINEMENT_SOURCE_FILE = BASE_DIR / os.environ.get("REFINEMENT_SOURCE_FILE", INPUT_FILE.name)
REFINEMENT_OUTPUT_DIR = BASE_DIR / os.environ.get("REFINEMENT_OUTPUT_DIR", "out_oss_Khoa29_ver2_refined")
REFINEMENT_MANIFEST_FILE = REFINEMENT_OUTPUT_DIR / "manifest.jsonl"

REFINEMENT_SYSTEM_PROMPT = """You are an expert clinician-educator revising a draft teaching diagnostic case based on an Editor's quality audit.
Your goal is to produce a corrected, publication-grade version of the teaching case that resolves every valid audit flag while strictly obeying all original extraction rules.

INPUTS YOU WILL RECEIVE
1. <case_report> ... </case_report>: The ground-truth published case report.
2. <previous_draft> ... </previous_draft>: The prior extraction attempt.
3. <audit_feedback> ... </audit_feedback>: The Editor's <flags> and <editor_comments> identifying defects in the previous draft.

GROUND-TRUTH & AUDIT VERIFICATION RULE (CRITICAL)
- <case_report> and the RULES below (especially the exact 21 SELECTED diseases list) are the ultimate authority.
- Address EVERY valid flag raised in <audit_feedback>.
- However, verify each audit comment against <case_report> and the RULES before acting. If an audit comment is clearly a false positive (for example, claiming a disease in the 21 SELECTED list is out of scope, claiming an out-of-scope disease is in the list, or claiming <case_analysis> was missing from the audit input), ignore that mistaken comment and follow the RULES strictly.

TARGETED REPAIR PLAYBOOK (Apply for each valid flag)
1. CASE_PROMPT_HALLUCINATION / SOURCE_FIDELITY:
   - Cross-check every fact, drug name, dosage, lab value, unit, and timeline detail against <case_report>.
   - Preserve exact drug names, units, and wording from <case_report>; never substitute drug equivalents (e.g., brand vs. generic) or "correct" units.
2. FINAL_DIAGNOSIS_IN_CASE_PROMPT:
   - Remove any wording, organism/disease name, serology, PCR, pathology, or clinical statement in <case_prompt> that directly names or gives away <final_diagnosis>.
   - Move the breakpoint earlier if needed, and remove any raw references to "Figure X" or "Table X".
3. INSUFFICIENT_INFO_FOR_DIAGNOSIS:
   - Move the breakpoint forward (or restore omitted pre-breakpoint facts from <case_report>) so <case_prompt> includes all relevant non-spoiler clues: host risk factors, exam findings, imaging descriptions, negative bacterial/routine cultures, failure of empiric therapy, and indirect biomarkers/stains that point toward the diagnosis without naming it.
   - Balance rule: Find the tightest non-spoiler breakpoint—include every suggestive clue available before definitive confirmation, and stop immediately before the confirmatory test or statement that explicitly names <final_diagnosis>.
4. DIAGNOSTIC_REASONING_HALLUCINATION:
   - Strict Breakpoint Alignment: Every clinical finding, lab, or imaging result cited as evidence in <diagnostic_reasoning> MUST already appear in your revised <case_prompt>. Do NOT cite post-breakpoint cultures, biopsies, PCR/mNGS, pathology, or treatment responses withheld from <case_prompt>.
   - Zero Invented Differentials: Include ONLY alternative diagnoses and exclusion rationales that are actually mentioned or directly supported in <case_report>. Do NOT invent textbook differentials (e.g., malignancy, bacterial cellulitis, Mucor, Candida) if the article does not discuss them.
   - Strict Quote Grounding: Every numbered item must cover one reasoning point in the format: concise summary | "direct quote from <case_report>". Quotes must be verbatim (ellipses "..." permitted without altering meaning) and must directly support the claim in that item.
5. OTHER (Formatting & Rule 7):
   - Output all four required XML blocks in exact order.
   - Verify <final_diagnosis> strictly against Rule 7 below (no brackets, no extra adjectives/words, no duplicate subtype + normalized name, correct SELECTED-first ordering, and "-> OUT_OF_SCOPE" ONLY when no disease is in the 21 SELECTED list).

EXTRACTION RULES (No Exceptions)

1. Source Fidelity
- Extract facts *only* from <case_report>. Do NOT invent, embellish, or "smooth out" missing data.

2. Structure the Output in Four Visible XML Blocks
   <case_analysis> -> <case_prompt> -> <diagnostic_reasoning> -> <final_diagnosis>
   Output ONLY these four XML blocks in your final response (no preamble or postscript).

3. What Goes Inside <case_analysis>
   1. Target Diagnosis & Scope Check (21 SELECTED vs OUT_OF_SCOPE).
   2. Audit Resolution: Briefly note each flag from <audit_feedback> and how you fixed it (or why a specific comment was rejected as a false positive).
   3. Ideal Breakpoint: Exact cutoff in <case_report>—what is included to make the diagnosis deducible and what is excluded to prevent spoilers.
   4. Author's Analytic Distinctions: How the authors supported the Target Diagnosis and ruled out competing differentials using pre-breakpoint evidence.

4. What Goes Inside <case_prompt>
- Present *only* facts from <case_report> known up to your chosen breakpoint, in chronological order and faithful to the report's style.
- Do not include direct references to Figure 1, Table 1, etc.; summarize imaging/lab findings from the text.
- CRITICAL: Omit any wording, serology, culture, PCR, pathology, or statement that directly names or gives away <final_diagnosis>.

5. What Goes Inside <diagnostic_reasoning>
- Numbered list (1., 2., 3., ...).
- Include every alternative diagnosis mentioned in <case_report> (with why it was considered/excluded if stated) plus the key clinical/lab/imaging reasoning supporting <final_diagnosis>.
- Every rationale MUST rely ONLY on facts already present in your revised <case_prompt>.
- Each entry: concise summary of reason | "direct quote from <case_report>".

6. What Goes Inside <final_diagnosis> (Rule 7)
   Normalize disease name(s) against the exact 21 SELECTED diseases list:
   [aspergillosis, brucellosis, cholera, covid_19, cryptococcosis, cytomegalovirus, dengue, ebola_filovirus, echinococcosis, histoplasmosis, hiv_aids, leishmaniasis, leprosy, malaria, neurocysticercosis, nocardiosis, pneumocystis, rabies, syphilis, tuberculosis, yellow_fever]

- Rule 7.1 (normalization): If a SELECTED disease appears under a synonym or subtype (e.g., SARS-CoV-2 → covid_19, PJP/PCP → pneumocystis, invasive pulmonary aspergillosis → aspergillosis, visceral leishmaniasis → leishmaniasis), replace it with the exact list name. Do NOT keep both the subtype and the normalized name. OUT_OF_SCOPE disease names are NOT synonym-mapped; keep them as written in the paper.
- Rule 7.2: If the diagnosis is ONLY from the SELECTED list, output the normalized name(s) from the list (e.g., aspergillosis).
- Rule 7.3: If the diagnosis includes BOTH SELECTED and OUT_OF_SCOPE diseases, output the normalized SELECTED name(s) first, then the OUT_OF_SCOPE name(s) as written, comma-separated. Do NOT append "-> OUT_OF_SCOPE" (e.g., pneumocystis, ANCA-associated vasculitis).
- Rule 7.4: If the diagnosis includes NO disease from the SELECTED list, format it exactly as: [Exact disease name(s)] -> OUT_OF_SCOPE (without literal brackets, e.g., ANCA-associated vasculitis -> OUT_OF_SCOPE).
- Rule 7.5: No adjectives, brackets, or explanatory text outside the allowed formats. Commas are permitted only to separate disease names.

OUTPUT TEMPLATE (copy exactly)

<case_analysis>
1. [Target Diagnosis & Scope Check]
2. [Audit Resolution: flags addressed / any false positives rejected]
3. [Revised breakpoint: what is included and excluded]
4. [Key analytic distinctions from the case report]
</case_analysis>

<case_prompt>
[Revised case presentation text, faithful to <case_report> and stopping strictly at the breakpoint]
</case_prompt>

<diagnostic_reasoning>
1. Summarized reasoning grounded in <case_prompt> | "Direct quote from <case_report>..."
2. Summarized reasoning grounded in <case_prompt> | "Direct quote from <case_report>..."
</diagnostic_reasoning>

<final_diagnosis>
[Follow Rule 7 exactly here]
</final_diagnosis>"""

REFINEMENT_USER_PROMPT_TEMPLATE = """Please revise the draft teaching case below using the source case report and the Editor's audit feedback.

<case_report>
{case_report}
</case_report>

<previous_draft>
{previous_draft}
</previous_draft>

<audit_feedback>
{audit_feedback}
</audit_feedback>"""


def format_refinement_payload(
    case_report: str,
    previous_draft: str,
    audit_feedback: str,
) -> str:
    """Format the per-case user message for the iterative refinement pipeline.

    Uses single-pass placeholder substitution so literal braces in source texts
    never trigger str.format() KeyError/ValueError.
    """
    replacements = {
        "{case_report}": case_report.strip(),
        "{previous_draft}": previous_draft.strip(),
        "{audit_feedback}": audit_feedback.strip(),
    }
    pattern = re.compile("|".join(re.escape(k) for k in replacements))
    return pattern.sub(lambda m: replacements[m.group(0)], REFINEMENT_USER_PROMPT_TEMPLATE)


def sanitize_case_id(sample_id: str) -> str:
    """Convert sample_id (e.g. 'PMC8639279_01::Brucellosis') into a safe filename stem."""
    # Replace ::, /, \, and whitespace with double underscores or underscores
    clean = re.sub(r"::", "__", sample_id)
    clean = re.sub(r'[\\/*?:"<>| \t\n\r]+', "_", clean)
    return clean.strip("._")

