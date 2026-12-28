import os
import re
import glob
import json
from typing import Optional, List, Dict, Any

try:
    from datasets import Dataset
except ImportError:
    class Dataset(list):
        @classmethod
        def from_list(cls, data_list):
            return cls(data_list)

        def map(self, function, batched=False, **kwargs):
            if not batched:
                return Dataset([function(item) for item in self])
            else:
                batch = {}
                keys = self[0].keys() if len(self) > 0 else []
                for k in keys:
                    batch[k] = [item[k] for item in self]
                mapped_batch = function(batch)
                res = []
                num_items = len(self)
                for i in range(num_items):
                    item = {k: mapped_batch[k][i] for k in mapped_batch}
                    res.append(item)
                return Dataset(res)


DEFAULT_SOAP_DIR = "sandbox_soap/workspace/core_positive_1500"
DEFAULT_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "dataset")
DEFAULT_TRAIN_FILE = os.path.join(DEFAULT_DATA_DIR, "train_sft.jsonl")
DEFAULT_TEST_FILE = os.path.join(DEFAULT_DATA_DIR, "test_benchmark.jsonl")
DEFAULT_MANIFEST_FILE = os.path.join(DEFAULT_DATA_DIR, "split_summary.json")

DEFAULT_QUESTION_OPEN = "Which diseases is the patient positive?"


def load_hf_token(env_path: Optional[str] = None, login_hub: bool = False) -> Optional[str]:
    """
    Loads HF_TOKEN from environment variables or a local .env file (checking
    `finetune/.env` and repo `.env`), sets `os.environ["HF_TOKEN"]` if found,
    and optionally authenticates with `huggingface_hub.login`.
    """
    token = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or "").strip()

    if not token:
        candidate_paths = []
        if env_path:
            candidate_paths.append(env_path)
        else:
            finetune_dir = os.path.dirname(os.path.abspath(__file__))
            repo_root = os.path.dirname(finetune_dir)
            candidate_paths.extend([
                os.path.join(finetune_dir, ".env"),
                os.path.join(repo_root, ".env"),
            ])

        for path in candidate_paths:
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    for raw_line in f:
                        line = raw_line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        if line.startswith("export "):
                            line = line[len("export "):].strip()
                        key, val = line.split("=", 1)
                        key = key.strip()
                        val = val.strip().strip('"').strip("'")
                        if key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN") and val:
                            token = val
                            break
            except OSError:
                continue
            if token:
                break

    if token:
        os.environ.setdefault("HF_TOKEN", token)
        if login_hub:
            try:
                from huggingface_hub import login
                login(token=token, add_to_git_credential=False)
            except Exception:
                pass
        return token

    return None

DEFAULT_SYSTEM_PROMPT = (
    "You are an expert infectious disease clinician and diagnostic adjudicator. "
    "Evaluate the patient's clinical presentation (history, physical examination, "
    "and diagnostic workup) to determine whether the target disease is confirmed "
    "(POSITIVE) or ruled out (NEGATIVE), establish the definitive diagnosis, cite "
    "confirmatory microbiological or clinical evidence, explain differential diagnoses "
    "ruled out, and summarize the management plan and clinical outcome.\n"
    "Respond strictly using this 3-part format:\n"
    "Clinical Label: <POSITIVE or NEGATIVE>\n"
    "Target Disease: <Confirmed or ruled-out disease>\n"
    "Assessment & Confirmation: <Definitive diagnosis, confirmatory evidence, differentials ruled out, and management/outcome>"
)

SUBJECTIVE_KEYS = (
    "chief_complaint",
    "history_of_present_illness",
    "past_medical_history",
    "review_of_systems",
)

OBJECTIVE_KEYS = (
    "physical_examination",
    "routine_investigations",
    "advanced_workup",
)


def format_soap_presentation(soap_note: Dict[str, Any]) -> str:
    """
    Concatenates Subjective and Objective clinical fields in clinical order
    into clean prose WITHOUT section headers ([SUBJECTIVE], [OBJECTIVE]) or
    field prefixes (- Chief Complaint:, - Physical Examination:, etc.).
    """
    if not isinstance(soap_note, dict):
        return ""

    subj = soap_note.get("subjective") or {}
    obj = soap_note.get("objective") or {}

    parts: List[str] = []

    if isinstance(subj, dict):
        for key in SUBJECTIVE_KEYS:
            val = subj.get(key)
            if val is not None and str(val).strip():
                parts.append(str(val).strip())

    if isinstance(obj, dict):
        for key in OBJECTIVE_KEYS:
            val = obj.get(key)
            if val is not None and str(val).strip():
                parts.append(str(val).strip())

    return "\n\n".join(parts)


def format_positive_diseases_prompt(
    clinical_findings: str,
    question_text: Optional[str] = None,
    target_disease: Optional[str] = None,
    include_candidate_hint: bool = True,
    retrieved_context: Optional[str] = None,
) -> str:
    """
    Constructs the clinical evaluation user prompt for the concatenated presentation
    and instructs the model to produce the 3-part output format.

    Args:
        clinical_findings: Concatenated clinical presentation prose (without SOAP headers).
        question_text: Optional custom question string. If None, uses candidate verification
                       question when `include_candidate_hint=True` and `target_disease` is set,
                       otherwise uses open-ended diagnosis question.
        target_disease: Target infectious disease being evaluated.
        include_candidate_hint: Defaults to True (candidate verification for POSITIVE/NEGATIVE
                                pairs). Set False for un-hinted open-ended diagnosis.
        retrieved_context: Optional LightRAG retrieved reference context inserted before
                           the current patient presentation.
    """
    use_hint = bool(include_candidate_hint and target_disease)
    if question_text is None:
        if use_hint:
            question_text = f"Is the patient POSITIVE or NEGATIVE for {target_disease}?"
        else:
            question_text = DEFAULT_QUESTION_OPEN

    hint_line = f"Candidate Target Disease: {target_disease}\n\n" if use_hint else ""
    context_block = ""
    if retrieved_context and str(retrieved_context).strip():
        context_block = (
            "Retrieved Reference Context (from Clinical Knowledge Base):\n"
            "Use the following retrieved reference knowledge only as supporting clinical background. "
            "Prioritize the current patient's objective findings and confirm a disease only when "
            "the patient's own presentation and workup support it (rule out if contradicted or unsupported).\n"
            f"{str(retrieved_context).strip()}\n\n"
        )

    return (
        f"Instruction: Evaluate the clinical presentation below and answer the question: {question_text}\n"
        f"Provide your response in the exact 3-part format:\n"
        f"Clinical Label: POSITIVE or NEGATIVE\n"
        f"Target Disease: <Confirmed or Evaluated Disease>\n"
        f"Assessment & Confirmation: Definitive diagnosis, confirmatory evidence, differential diagnoses ruled out, and management/outcome.\n\n"
        f"{hint_line}"
        f"{context_block}"
        f"Clinical Presentation:\n{clinical_findings}\n\n"
        f"Question: {question_text}"
    )


def extract_claims_from_presentation(clinical_presentation: str) -> List[Dict[str, str]]:
    """
    Extracts atomic clinical sentences/statements from the concatenated clinical
    presentation prose (splitting by newlines and sentence boundaries).
    """
    claims: List[Dict[str, str]] = []
    if not clinical_presentation or not str(clinical_presentation).strip():
        return claims

    # Split into paragraphs first, then sentences
    for paragraph in str(clinical_presentation).splitlines():
        paragraph = paragraph.strip()
        if not paragraph or paragraph in ("[SUBJECTIVE]", "[OBJECTIVE]"):
            continue
        if paragraph.startswith("- "):
            paragraph = paragraph[2:].strip()
            if ":" in paragraph:
                paragraph = paragraph.split(":", 1)[1].strip()
        sentences = re.split(r'(?<=[.!?])\s+(?=[A-Z0-9])', paragraph)
        for sent in sentences:
            cleaned = sent.strip()
            if len(cleaned) > 3:
                claims.append({"text": cleaned, "source": "soap"})
    return claims


def format_target_output(clinical_label: str, target_disease: str, assessment: str) -> str:
    """Formats the standardized 3-part ground truth target completion."""
    return (
        f"Clinical Label: {clinical_label}\n"
        f"Target Disease: {target_disease}\n"
        f"Assessment & Confirmation: {assessment}"
    )


def load_soap_record(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Parses a single clinical case record from `dataset/*.jsonl`.
    Extracts:
      - clinical_presentation (concatenated Subjective + Objective without field names)
      - target_output (3-part: Clinical Label + Target Disease + Assessment & Confirmation)
      - assessment_and_confirmation (raw clinical prose)
      - clinical_label, target_disease, pair_id, case_id, quality_ranking_score, split
    Returns None if unpopulated or missing required clinical sections.
    """
    if not isinstance(record, dict):
        return None

    clinical_label = str(record.get("clinical_label") or "POSITIVE").strip().upper()
    target_disease = str(record.get("target_disease") or "Infectious Disease").strip()
    soap = record.get("soap_note") or record.get("clinical_soap")

    # 1. Extract raw assessment_and_confirmation prose
    assessment: Optional[str] = None
    if isinstance(soap, dict):
        ap = soap.get("assessment_and_plan", {})
        if isinstance(ap, dict):
            ac = ap.get("assessment_and_confirmation")
            if ac is not None and str(ac).strip():
                assessment = str(ac).strip()

    if not assessment:
        fallback = (
            record.get("assessment_and_confirmation")
            or record.get("target_output")
            or record.get("gt_reasoning")
            or record.get("ground_truth_reasoning")
        )
        if fallback is not None and str(fallback).strip():
            fallback_str = str(fallback).strip()
            # Avoid duplicating headers if record already holds a 3-part formatted target_output
            m_assess = re.search(
                r"Assessment\s*(?:&|and)\s*Confirmation\s*:\s*(.+)$",
                fallback_str,
                flags=re.IGNORECASE | re.DOTALL,
            )
            if m_assess:
                assessment = m_assess.group(1).strip()
                m_lbl = re.search(r"Clinical\s+Label\s*:\s*(\w+)", fallback_str, flags=re.IGNORECASE)
                if m_lbl and "clinical_label" not in record:
                    clinical_label = m_lbl.group(1).strip().upper()
                m_dis = re.search(r"Target\s+Disease\s*:\s*(.+)", fallback_str, flags=re.IGNORECASE)
                if m_dis and "target_disease" not in record:
                    target_disease = m_dis.group(1).splitlines()[0].strip()
            else:
                assessment = fallback_str

    if not assessment:
        return None

    target_output = format_target_output(
        clinical_label=clinical_label,
        target_disease=target_disease,
        assessment=assessment,
    )

    # 2. Extract concatenated clinical_presentation (Subjective + Objective without headers)
    clinical_presentation = record.get("clinical_presentation")
    if not clinical_presentation and isinstance(soap, dict):
        clinical_presentation = format_soap_presentation(soap)

    if not clinical_presentation or not str(clinical_presentation).strip():
        return None
    clinical_presentation = str(clinical_presentation).strip()

    pair_id = record.get("pair_id", record.get("case_id", ""))

    return {
        "pair_id": pair_id,
        "case_id": record.get("case_id", ""),
        "target_disease": target_disease,
        "clinical_label": clinical_label,
        "quality_ranking_score": record.get("quality_ranking_score"),
        "split": record.get("split"),
        "clinical_presentation": clinical_presentation,
        "assessment_and_confirmation": assessment,
        "target_output": target_output,
        "raw_case_text": record.get("raw_case_text", ""),
        "soap_note": soap if isinstance(soap, dict) else None,
        "claims": extract_claims_from_presentation(clinical_presentation),
    }


def load_dataset_from_path(
    data_path: Optional[str] = None,
    format_type: str = "chatml",
    system_prompt: Optional[str] = None,
    question_text: Optional[str] = None,
    include_candidate_hint: bool = True,
    split: Optional[str] = None,
    label_filter: Optional[str] = None,
    max_samples: Optional[int] = None,
) -> Dataset:
    """
    Loads clinical records from `dataset/` (or a custom file/directory path)
    and constructs SFT training/evaluation samples with 3-part ground truth outputs.

    Args:
        data_path: Path to JSONL/JSON file or directory. Defaults to `DEFAULT_TRAIN_FILE`
                   (or `DEFAULT_TEST_FILE` when `split='test'`).
        format_type: 'chatml' for conversational models or 'alpaca' for instruction models.
        system_prompt: Custom system prompt (defaults to DEFAULT_SYSTEM_PROMPT).
        question_text: Optional custom question text.
        include_candidate_hint: Whether to include `Candidate Target Disease` in prompt (default True).
        split: Optional split selector ('train' -> train_sft.jsonl, 'test' -> test_benchmark.jsonl)
               used when `data_path` is not explicitly provided.
        label_filter: Optional filter on `clinical_label` ('all', 'POSITIVE', 'NEGATIVE').
        max_samples: Optional limit on number of loaded samples.

    Returns:
        Hugging Face Dataset.
    """
    if data_path is None:
        if split in ["test", "blind_test", "eval", "evaluation"] and os.path.exists(DEFAULT_TEST_FILE):
            data_path = DEFAULT_TEST_FILE
        elif os.path.exists(DEFAULT_TRAIN_FILE):
            data_path = DEFAULT_TRAIN_FILE
        else:
            data_path = DEFAULT_SOAP_DIR

    if not os.path.exists(data_path):
        raise FileNotFoundError(f"Dataset path not found at: {data_path}")

    if system_prompt is None:
        system_prompt = DEFAULT_SYSTEM_PROMPT

    norm_filter = None
    if label_filter and str(label_filter).strip().lower() != "all":
        norm_filter = str(label_filter).strip().upper()

    raw_records: List[Dict[str, Any]] = []

    if os.path.isdir(data_path):
        json_pattern = os.path.join(data_path, "**", "*.json")
        all_json_files = sorted(glob.glob(json_pattern, recursive=True))
        case_files = [
            f for f in all_json_files
            if not os.path.basename(f).startswith(("manifest", "split_summary"))
        ]
        for fpath in case_files:
            try:
                with open(fpath, "r", encoding="utf-8") as fp:
                    raw_records.append(json.load(fp))
            except Exception as e:
                print(f"[WARNING] Skipping unparseable file {fpath}: {e}")

    elif data_path.endswith(".json"):
        with open(data_path, "r", encoding="utf-8") as f:
            content = json.load(f)
            if isinstance(content, list):
                raw_records.extend(content)
            else:
                raw_records.append(content)
    elif data_path.endswith(".jsonl"):
        with open(data_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        raw_records.append(json.loads(line))
                    except Exception:
                        pass
    else:
        raise ValueError(f"Unsupported data source type for path: {data_path}")

    samples: List[Dict[str, Any]] = []
    skipped_unpopulated = 0

    for rec in raw_records:
        parsed = load_soap_record(rec)
        if parsed is None:
            skipped_unpopulated += 1
            continue

        clinical_label = parsed["clinical_label"]
        if norm_filter and clinical_label != norm_filter:
            continue

        target_disease = parsed["target_disease"]
        user_prompt = format_positive_diseases_prompt(
            clinical_findings=parsed["clinical_presentation"],
            question_text=question_text,
            target_disease=target_disease,
            include_candidate_hint=include_candidate_hint,
        )
        target_output = parsed["target_output"]

        base_fields = {
            "pair_id": parsed["pair_id"],
            "case_id": parsed["case_id"],
            "target_disease": target_disease,
            "clinical_label": clinical_label,
            "dataset_label": clinical_label,
            "quality_ranking_score": parsed["quality_ranking_score"],
            "split": parsed["split"],
            "assessment_and_confirmation": parsed["assessment_and_confirmation"],
            "target_output": target_output,
            "clinical_presentation": parsed["clinical_presentation"],
        }

        if format_type == "chatml":
            samples.append({
                **base_fields,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                    {"role": "assistant", "content": target_output},
                ],
            })
        elif format_type == "alpaca":
            use_hint = bool(include_candidate_hint and target_disease)
            eff_q = question_text or (
                f"Is the patient POSITIVE or NEGATIVE for {target_disease}?"
                if use_hint else DEFAULT_QUESTION_OPEN
            )
            hint_str = f"Candidate Target Disease: {target_disease}\n\n" if use_hint else ""
            samples.append({
                **base_fields,
                "instruction": (
                    f"Evaluate the clinical presentation and answer: {eff_q} "
                    f"Output Clinical Label (POSITIVE or NEGATIVE), Target Disease, and Assessment & Confirmation."
                ),
                "input": f"{hint_str}Clinical Presentation:\n{parsed['clinical_presentation']}",
                "output": target_output,
            })
        else:
            raise ValueError(f"Unknown format_type: {format_type}. Must be 'chatml' or 'alpaca'.")

        if max_samples is not None and len(samples) >= max_samples:
            break

    mode_desc = "Candidate Verification" if include_candidate_hint else "Open-Ended Diagnosis"
    print(
        f"Successfully loaded {len(samples)} clinical cases from '{data_path}' "
        f"in '{format_type}' format ({mode_desc}, Skipped {skipped_unpopulated} unpopulated templates)."
    )
    return Dataset.from_list(samples)


# Aliases
load_clinical_soap_dataset = load_dataset_from_path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Test clinical dataset loader")
    parser.add_argument("--data_path", default=DEFAULT_TRAIN_FILE, help="Path to JSONL dataset or SOAP directory")
    parser.add_argument("--format", default="chatml", choices=["chatml", "alpaca"])
    parser.add_argument("--no_candidate_hint", action="store_true", help="Omit candidate target disease hint")
    parser.add_argument("--label_filter", default="all", choices=["all", "POSITIVE", "NEGATIVE"])
    parser.add_argument("--limit", type=int, default=2)
    args = parser.parse_args()

    ds = load_clinical_soap_dataset(
        data_path=args.data_path,
        format_type=args.format,
        include_candidate_hint=not args.no_candidate_hint,
        label_filter=args.label_filter,
        max_samples=args.limit,
    )
    print(f"\nLoaded {len(ds)} samples.")
    for idx in range(len(ds)):
        print("\n" + "=" * 60)
        print(f"SAMPLE {idx + 1} PREVIEW (Label={ds[idx]['dataset_label']}, Disease={ds[idx]['target_disease']})")
        print("=" * 60)
        if args.format == "chatml":
            for m in ds[idx]["messages"]:
                print(f"[{m['role'].upper()}]:\n{m['content']}\n")
        else:
            print(
                f"Instruction:\n{ds[idx]['instruction']}\n\n"
                f"Input:\n{ds[idx]['input']}\n\n"
                f"Output:\n{ds[idx]['output']}"
            )
