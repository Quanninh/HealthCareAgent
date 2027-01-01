"""Clinical JSONL/directory dataset loaders (4-field & legacy SOAP), leakage guards, and context caches."""

import glob
import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Set

from core.config import DEFAULT_SOAP_DIR, DEFAULT_TEST_FILE, DEFAULT_TRAIN_FILE
from core.prompts import (
    DEFAULT_SYSTEM_PROMPT,
    build_clinical_messages,
    extract_claims_from_presentation,
    format_clinical_prompt,
    format_soap_presentation,
    format_target_output,
    serialize_clinical_output,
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


def read_jsonl(path: str) -> List[Dict[str, Any]]:
    """Reads all valid JSON objects from a JSONL file."""
    records: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            records.append(json.loads(line))
    return records


def write_jsonl(path: str, records: Iterable[Dict[str, Any]]) -> int:
    """Writes an iterable of dicts to a JSONL file (creating parent directories)."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    count = 0
    with open(path, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            count += 1
    return count


def load_context_cache(cache_path: str) -> Dict[str, str]:
    """Loads a JSONL retrieval cache mapping `case_id` / `pair_id` -> `retrieved_context`."""
    mapping: Dict[str, str] = {}
    if not cache_path or not os.path.isfile(cache_path):
        return mapping
    for rec in read_jsonl(cache_path):
        if not isinstance(rec, dict):
            continue
        ctx = rec.get("retrieved_context")
        if ctx is None:
            ctx = rec.get("context", "")
        ctx_str = str(ctx or "")
        for key_field in ("case_id", "pair_id"):
            cid = str(rec.get(key_field) or "").strip()
            if cid:
                mapping[cid] = ctx_str
    return mapping


def load_case_ids(jsonl_path: str) -> Set[str]:
    """Loads the set of non-empty `case_id` values from a JSONL file."""
    ids: Set[str] = set()
    if not jsonl_path or not os.path.isfile(jsonl_path):
        return ids
    for rec in read_jsonl(jsonl_path):
        if isinstance(rec, dict):
            cid = str(rec.get("case_id") or "").strip()
            if cid:
                ids.add(cid)
    return ids


def assert_zero_leakage(train_ids: Set[str], test_ids: Set[str], context: str = "") -> None:
    """Raises ValueError if any `case_id` appears in both train and test sets."""
    overlap = train_ids.intersection(test_ids)
    if overlap:
        sample = sorted(overlap)[:10]
        prefix = f"[{context}] " if context else ""
        raise ValueError(
            f"{prefix}Patient leakage detected: {len(overlap)} case_id(s) overlap with test set "
            f"(sample: {sample})"
        )


def assert_not_test_file(input_path: str, test_path: Optional[str] = None) -> None:
    """Raises ValueError if `input_path` points to a held-out test file (`test.jsonl` or `test_benchmark`)."""
    norm_in = os.path.abspath(input_path)
    base_in = os.path.basename(norm_in).lower()
    if "test_benchmark" in base_in or base_in == "test.jsonl":
        raise ValueError(
            f"Refusing to run training/generation pipeline on held-out test file: {input_path}"
        )
    if test_path:
        norm_test = os.path.abspath(test_path)
        if norm_in == norm_test:
            raise ValueError(
                f"Input file ({input_path}) matches held-out test file ({test_path})."
            )


def _extract_patient_record_from_user_msg(user_content: str) -> str:
    """Extracts the raw `[PATIENT_RECORD]` body from a formatted user prompt."""
    text = str(user_content or "")
    m = re.search(
        r"\[PATIENT_RECORD\]\s*\n(.*?)(?:\n\n\[RETRIEVED_REFERENCE_CONTEXT\]|\n\nRespond strictly with one JSON object|\Z)",
        text,
        flags=re.DOTALL,
    )
    if m:
        return m.group(1).strip()
    return text.strip()


def load_4field_record(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Parses a 4-field clinical case record (`case_id`, `split`, `input`, `output`)
    or a pre-formatted `train_raft.jsonl` row carrying `messages` + `retrieved_context`.
    Returns None if required fields are missing or invalid.
    """
    if not isinstance(record, dict):
        return None

    case_id = str(record.get("case_id") or record.get("pair_id") or "").strip()
    if not case_id:
        return None

    # Extract clinical input
    raw_input = record.get("input") or record.get("clinical_presentation")
    if not raw_input and isinstance(record.get("messages"), list):
        for msg in record["messages"]:
            if isinstance(msg, dict) and msg.get("role") == "user":
                raw_input = _extract_patient_record_from_user_msg(msg.get("content", ""))
                break
    clinical_presentation = str(raw_input or "").strip()
    if not clinical_presentation:
        return None

    # Extract structured 5-section output object
    output_obj = record.get("output")
    if not isinstance(output_obj, dict):
        candidate_str = record.get("target_output") or record.get("chosen")
        if not candidate_str and isinstance(record.get("messages"), list):
            for msg in reversed(record["messages"]):
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    candidate_str = msg.get("content")
                    break
        if isinstance(candidate_str, dict):
            output_obj = candidate_str
        elif isinstance(candidate_str, str) and candidate_str.strip().startswith("{"):
            try:
                loaded = json.loads(candidate_str.strip())
                if isinstance(loaded, dict):
                    output_obj = loaded
            except json.JSONDecodeError:
                output_obj = None

    if not isinstance(output_obj, dict):
        return None

    decision = output_obj.get("decision")
    if not isinstance(decision, dict):
        return None

    working_diagnoses = [
        str(d).strip()
        for d in (decision.get("working_diagnoses") or [])
        if str(d).strip()
    ]
    data_sufficiency = str(decision.get("data_sufficiency") or "").strip()
    uncertainty = str(decision.get("uncertainty") or "").strip()
    target_output = serialize_clinical_output(output_obj)

    return {
        "case_id": case_id,
        "pair_id": case_id,
        "split": record.get("split"),
        "input": clinical_presentation,
        "clinical_presentation": clinical_presentation,
        "output": output_obj,
        "target_output": target_output,
        "working_diagnoses": working_diagnoses,
        "primary_diagnosis": working_diagnoses[0] if working_diagnoses else "",
        "data_sufficiency": data_sufficiency,
        "uncertainty": uncertainty,
        "raft_bucket": record.get("raft_bucket"),
        "raft_context_source": record.get("raft_context_source"),
        "retrieved_context": record.get("retrieved_context"),
        "claims": extract_claims_from_presentation(clinical_presentation),
        "schema_format": "4field",
    }


def load_soap_record(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Parses a single clinical case record from `dataset/*.jsonl`.
    Routes 4-field records (`input` + `output` dict, or 4-field RAFT rows) to
    `load_4field_record()`, while retaining legacy `dataset_ver1` SOAP parsing as fallback.
    """
    if not isinstance(record, dict):
        return None

    # Route new 4-field records (and pre-built 4-field RAFT rows) to load_4field_record
    if isinstance(record.get("output"), dict) and "input" in record:
        return load_4field_record(record)
    if (
        isinstance(record.get("messages"), list)
        and "soap_note" not in record
        and "clinical_label" not in record
    ):
        parsed_4f = load_4field_record(record)
        if parsed_4f is not None:
            return parsed_4f

    # Legacy SOAP / dataset_ver1 fallback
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
        clinical_label,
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
        "schema_format": "legacy_soap",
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
    split_filter: Optional[str] = None,
    sufficiency_filter: Optional[str] = None,
    max_samples: Optional[int] = None,
) -> Dataset:
    """
    Loads clinical records from `dataset/` (or a custom file/directory path)
    and constructs SFT/RAFT training or evaluation samples.
    Supports 4-field JSONL records (`finetune.jsonl`, `test.jsonl`, `rag.jsonl`),
    pre-formatted RAFT `messages` JSONL rows, and legacy SOAP records.
    """
    _ = (question_text, include_candidate_hint)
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

    norm_label_filter = None
    if label_filter and str(label_filter).strip().lower() != "all":
        norm_label_filter = str(label_filter).strip().upper()

    norm_split_filter = None
    if split_filter and str(split_filter).strip().lower() != "all":
        norm_split_filter = str(split_filter).strip()

    norm_suff_filter = None
    if sufficiency_filter and str(sufficiency_filter).strip().lower() != "all":
        norm_suff_filter = str(sufficiency_filter).strip()

    raw_records = _read_raw_records(data_path)
    samples: List[Dict[str, Any]] = []
    skipped_unpopulated = 0

    for rec in raw_records:
        # Fast-path for pre-formatted RAFT JSONL rows that already carry `messages`
        if format_type == "chatml" and isinstance(rec, dict) and isinstance(rec.get("messages"), list):
            if norm_split_filter and rec.get("split") != norm_split_filter:
                continue
            if norm_suff_filter:
                rec_suff = rec.get("data_sufficiency")
                if not rec_suff:
                    parsed_meta = load_4field_record(rec)
                    rec_suff = parsed_meta["data_sufficiency"] if parsed_meta else None
                if rec_suff != norm_suff_filter:
                    continue
            if norm_label_filter:
                rec_lbl = rec.get("clinical_label") or rec.get("dataset_label")
                if rec_lbl is None or str(rec_lbl).strip().upper() != norm_label_filter:
                    continue
            samples.append(dict(rec))
            if max_samples is not None and len(samples) >= max_samples:
                break
            continue

        parsed = load_soap_record(rec)
        if parsed is None:
            skipped_unpopulated += 1
            continue

        if norm_split_filter and parsed.get("split") != norm_split_filter:
            continue

        if parsed.get("schema_format") == "4field":
            if norm_suff_filter and parsed.get("data_sufficiency") != norm_suff_filter:
                continue
            user_prompt = format_clinical_prompt(
                clinical_findings=parsed["clinical_presentation"],
                retrieved_context=parsed.get("retrieved_context"),
            )
            target_output = parsed["target_output"]

            base_fields: Dict[str, Any] = {
                "case_id": parsed["case_id"],
                "pair_id": parsed["pair_id"],
                "split": parsed["split"],
                "working_diagnoses": parsed["working_diagnoses"],
                "primary_diagnosis": parsed["primary_diagnosis"],
                "data_sufficiency": parsed["data_sufficiency"],
                "uncertainty": parsed["uncertainty"],
                "clinical_presentation": parsed["clinical_presentation"],
                "target_output": target_output,
                "retrieved_context": parsed.get("retrieved_context"),
            }
            if parsed.get("raft_bucket") is not None:
                base_fields["raft_bucket"] = parsed["raft_bucket"]

            if format_type == "chatml":
                samples.append({
                    **base_fields,
                    "messages": build_clinical_messages(
                        clinical_findings=parsed["clinical_presentation"],
                        retrieved_context=parsed.get("retrieved_context"),
                        system_prompt=system_prompt,
                        target_output=target_output,
                    ),
                })
            elif format_type == "alpaca":
                samples.append({
                    **base_fields,
                    "instruction": system_prompt,
                    "input": user_prompt,
                    "output": target_output,
                })
            else:
                raise ValueError(f"Unknown format_type: {format_type}. Must be 'chatml' or 'alpaca'.")
        else:
            # Legacy SOAP record path
            clinical_label = parsed["clinical_label"]
            if norm_label_filter and clinical_label != norm_label_filter:
                continue
            target_disease = parsed["target_disease"]
            user_prompt = format_clinical_prompt(
                clinical_findings=parsed["clinical_presentation"],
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
                samples.append({
                    **base_fields,
                    "instruction": system_prompt,
                    "input": user_prompt,
                    "output": target_output,
                })
            else:
                raise ValueError(f"Unknown format_type: {format_type}. Must be 'chatml' or 'alpaca'.")

        if max_samples is not None and len(samples) >= max_samples:
            break

    print(
        f"Successfully loaded {len(samples)} clinical cases from '{data_path}' "
        f"in '{format_type}' format (Skipped {skipped_unpopulated} unpopulated templates)."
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
