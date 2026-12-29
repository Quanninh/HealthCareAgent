"""Clinical SOAP JSONL/directory dataset loaders with optional RAG/RAFT context injection."""

import glob
import json
import os
import re
from typing import Any, Dict, List, Optional

from core.config import DEFAULT_SOAP_DIR, DEFAULT_TEST_FILE, DEFAULT_TRAIN_FILE
from core.prompts import (
    DEFAULT_QUESTION_OPEN,
    DEFAULT_SYSTEM_PROMPT,
    extract_claims_from_presentation,
    format_positive_diseases_prompt,
    format_soap_presentation,
    format_target_output,
)

try:
    from datasets import Dataset
except ImportError:
    class Dataset(list):  # type: ignore[no-redef]
        @classmethod
        def from_list(cls, data_list):
            return cls(data_list)

        def map(self, function, batched=False, **kwargs):
            if not batched:
                return Dataset([function(item) for item in self])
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


def load_soap_record(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Parses a single clinical case record from `dataset/*.jsonl`.
    Returns None if unpopulated or missing required clinical sections.
    """
    if not isinstance(record, dict):
        return None

    clinical_label = str(record.get("clinical_label") or "POSITIVE").strip().upper()
    target_disease = str(record.get("target_disease") or "Infectious Disease").strip()
    soap = record.get("soap_note") or record.get("clinical_soap")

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
        "retrieved_context": record.get("retrieved_context"),
    }


def _read_raw_records(data_path: str) -> List[Dict[str, Any]]:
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
    return raw_records


def load_dataset_from_path(
    data_path: Optional[str] = None,
    format_type: str = "chatml",
    system_prompt: Optional[str] = None,
    question_text: Optional[str] = None,
    include_candidate_hint: bool = False,
    split: Optional[str] = None,
    label_filter: Optional[str] = None,
    max_samples: Optional[int] = None,
) -> Dataset:
    """
    Loads clinical records from `dataset/` (or a custom file/directory path)
    and constructs SFT/RAFT training or evaluation samples with 3-part ground truth outputs.
    Supports pre-attached `retrieved_context` fields on JSONL records for RAFT training.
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

    raw_records = _read_raw_records(data_path)
    samples: List[Dict[str, Any]] = []
    skipped_unpopulated = 0

    for rec in raw_records:
        # Support pre-formatted RAFT JSONL rows that already carry `messages`
        if format_type == "chatml" and isinstance(rec, dict) and isinstance(rec.get("messages"), list):
            clinical_label = str(rec.get("clinical_label") or rec.get("dataset_label") or "POSITIVE").strip().upper()
            if norm_filter and clinical_label != norm_filter:
                continue
            samples.append({**rec, "clinical_label": clinical_label, "dataset_label": clinical_label})
            if max_samples is not None and len(samples) >= max_samples:
                break
            continue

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
            retrieved_context=parsed.get("retrieved_context"),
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


def load_cases_from_source(data_path: str) -> List[Dict[str, Any]]:
    """Loads structured clinical evaluation records from a directory, JSON, or JSONL file."""
    raw_records = _read_raw_records(data_path)
    cases: List[Dict[str, Any]] = []
    for rec in raw_records:
        parsed = load_soap_record(rec)
        if parsed is not None:
            cases.append(parsed)
    return cases
