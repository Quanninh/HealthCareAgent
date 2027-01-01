"""Optional off-policy DPO rejected-response generator for 5-section clinical JSON (OpenRouter API)."""

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Set

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import DEFAULT_TRAIN_FILE, OPENROUTER_BASE_URL, load_openrouter_api_key
from core.dataset import assert_not_test_file, load_4field_record, load_soap_record
from core.prompts import serialize_clinical_output

MMEDPO_SYSTEM_PROMPT = """You are given a pre-confirmatory [PATIENT_RECORD] and a ground-truth 5-section clinical assessment JSON object (`cpa_slr`, `problem_representation`, `differential`, `unexplained_check`, `decision`).

Construct a plausible but clinically flawed (dispreferred) 5-section JSON object matching the exact same JSON schema and approximate length (+/-20%) by injecting the requested error mode:
- `EPISTEMIC_VIOLATION`: Inject fabricated lab/confirmatory results or non-verbatim `quote` strings in `evidence_matrix`, or treat missing (`?`) findings as negative (`-`) with invented quotes.
- `DIAGNOSIS_OR_SUFFICIENCY_MISMATCH`: Replace `decision.working_diagnoses` with an unsupported/wrong diagnosis or flip `data_sufficiency` / overconfident `uncertainty` ("low") without confirmatory evidence.
- `REASONING_QUALITY`: Keep the JSON schema valid, but omit critical `must_not_miss` differentials, leave major abnormal findings unaccounted for, or write a clinically weak rationale.

Return ONLY one strictly valid JSON object (no markdown fences, no commentary)."""


def choose_error_mode(data_sufficiency: str, rng: random.Random) -> str:
    """Selects an off-policy error injection mode for 5-section clinical JSON."""
    if str(data_sufficiency or "").strip() == "insufficient_data":
        return "DIAGNOSIS_OR_SUFFICIENCY_MISMATCH"
    roll = rng.random()
    if roll < 0.45:
        return "EPISTEMIC_VIOLATION"
    if roll < 0.80:
        return "DIAGNOSIS_OR_SUFFICIENCY_MISMATCH"
    return "REASONING_QUALITY"


def build_api_user_message(parsed: Dict[str, Any], error_mode: str) -> str:
    chosen_str = (
        serialize_clinical_output(parsed["output"])
        if isinstance(parsed.get("output"), dict)
        else str(parsed.get("target_output") or "")
    )
    return (
        f"Error Mode: {error_mode}\n"
        f"Target Character Count: ~{len(chosen_str)} chars (keep within +/-20%)\n\n"
        f"=== [PATIENT_RECORD] ===\n{parsed['clinical_presentation']}\n\n"
        f"=== GROUND-TRUTH (CHOSEN) JSON ===\n{chosen_str}\n\n"
        f"Generate the clinically flawed (rejected) 5-section JSON object now:"
    )


def call_with_retry(
    client: Any,
    model: str,
    user_msg: str,
    temperature: float = 0.7,
    max_tokens: int = 2560,
    max_retries: int = 5,
) -> str:
    for attempt in range(max_retries):
        try:
            resp = client.chat.completions.create(
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": MMEDPO_SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            if attempt == max_retries - 1:
                raise
            wait = (2 ** attempt) + random.uniform(0, 1)
            print(f"[Retry {attempt + 1}/{max_retries}] {e} — sleeping {wait:.1f}s")
            time.sleep(wait)
    return ""


def load_done_case_ids(out_path: Path) -> Set[str]:
    done: Set[str] = set()
    if not out_path.exists():
        return done
    with out_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                cid = obj.get("case_id") or obj.get("pair_id")
                if cid:
                    done.add(str(cid))
            except json.JSONDecodeError:
                continue
    return done


def normalize_multiline_text(text: str) -> str:
    """Strips trailing whitespace on every line."""
    return "\n".join(line.rstrip() for line in str(text or "").splitlines()).strip()


def build_dpo_record(
    parsed: Dict[str, Any],
    error_mode: str,
    rejected_text: str,
) -> Dict[str, Any]:
    """Builds a 4-field off-policy DPO preference record."""
    chosen_str = (
        serialize_clinical_output(parsed["output"])
        if isinstance(parsed.get("output"), dict)
        else normalize_multiline_text(parsed.get("target_output", ""))
    )
    return {
        "case_id": parsed["case_id"],
        "split": parsed.get("split") or "train_rag",
        "raft_bucket": parsed.get("raft_bucket") or "C_no_rag",
        "error_mode": error_mode,
        "selection_source": "offpolicy_llm_corrupted",
        "input": normalize_multiline_text(parsed["clinical_presentation"]),
        "retrieved_context": str(parsed.get("retrieved_context") or ""),
        "chosen": chosen_str,
        "rejected": normalize_multiline_text(rejected_text),
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate off-policy rejected 5-section clinical JSON responses via OpenRouter API"
    )
    parser.add_argument("--input_file", default=DEFAULT_TRAIN_FILE)
    parser.add_argument("--output_file", default="dataset/dpo_dataset/raw_dpo_offpolicy.jsonl")
    parser.add_argument("--model", default="openai/gpt-4.1-mini")
    parser.add_argument("--base_url", default=OPENROUTER_BASE_URL)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--max_tokens", type=int, default=2560)
    parser.add_argument("--max_retries", type=int, default=5)
    parser.add_argument("--limit", type=int, default=0, help="0 = process all records")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--dry_run", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    input_path = Path(args.input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    assert_not_test_file(str(input_path))
    rng = random.Random(args.seed)

    if args.dry_run:
        preview_limit = args.limit if args.limit > 0 else 2
        shown = 0
        with input_path.open("r", encoding="utf-8") as fin:
            for line in fin:
                if not line.strip():
                    continue
                raw = json.loads(line)
                parsed = load_4field_record(raw) or load_soap_record(raw)
                if not parsed:
                    continue
                error_mode = choose_error_mode(parsed.get("data_sufficiency", ""), rng)
                api_msg = build_api_user_message(parsed, error_mode)
                print("=" * 70)
                print(
                    f"[DRY RUN {shown + 1}] case_id={parsed['case_id']} | "
                    f"split={parsed.get('split')} | error_mode={error_mode}"
                )
                print("=" * 70)
                print(api_msg[:1200] + ("\n...[truncated]" if len(api_msg) > 1200 else ""))
                shown += 1
                if shown >= preview_limit:
                    break
        print(f"\n[SUCCESS] Dry run previewed {shown} record(s). No API calls made.")
        return

    api_key = load_openrouter_api_key()
    if not api_key:
        raise ValueError(
            "Missing OPENROUTER_API_KEY. Export it in your shell or add it to `.env`, `RLHF/.env`, or `finetune/.env`."
        )

    from openai import OpenAI

    client = OpenAI(
        api_key=api_key,
        base_url=args.base_url,
        default_headers={
            "HTTP-Referer": "https://github.com/HealthCareAgent",
            "X-Title": "HealthCareAgent Off-Policy DPO Curation",
        },
    )

    out_path = Path(args.output_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done_ids = load_done_case_ids(out_path)
    if done_ids:
        print(f"Resuming from existing output: {len(done_ids)} case_ids already completed.")

    processed = 0
    skipped = 0
    with input_path.open("r", encoding="utf-8") as fin, out_path.open("a", encoding="utf-8") as fout:
        for line in fin:
            if not line.strip():
                continue
            raw = json.loads(line)
            parsed = load_4field_record(raw) or load_soap_record(raw)
            if not parsed:
                continue

            cid = parsed["case_id"]
            error_mode = choose_error_mode(parsed.get("data_sufficiency", ""), rng)
            if cid in done_ids:
                skipped += 1
                continue

            api_user_msg = build_api_user_message(parsed, error_mode)
            rejected_text = call_with_retry(
                client=client,
                model=args.model,
                user_msg=api_user_msg,
                temperature=args.temperature,
                max_tokens=args.max_tokens,
                max_retries=args.max_retries,
            )

            record = build_dpo_record(parsed=parsed, error_mode=error_mode, rejected_text=rejected_text)
            fout.write(json.dumps(record, ensure_ascii=False) + "\n")
            fout.flush()
            done_ids.add(cid)

            processed += 1
            if processed % 25 == 0:
                print(f"Generated {processed} DPO pairs (total saved: {len(done_ids)})...")
            if args.limit and processed >= args.limit:
                break

    print(
        f"Done. Newly generated pairs: {processed} | "
        f"Skipped existing: {skipped} | Total in {out_path}: {len(done_ids)}"
    )


if __name__ == "__main__":
    main()
