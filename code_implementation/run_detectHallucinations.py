"""Autonomous hallucination and inconsistency detection pipeline driver (Prompt 3) via OpenRouter API."""

import argparse
import datetime
import json
import os
import random
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from config import (
    API_KEY,
    CONFIRM_FIRST,
    DRY_RUN,
    EXTRACTION_PROMPT_LABELS,
    HALLUCINATION_API_BASE,
    HALLUCINATION_INPUT_DIR,
    HALLUCINATION_INPUT_JSONL,
    HALLUCINATION_OUTPUT_DIR,
    HALLUCINATION_REQUIRED_XML_TAGS,
    HALLUCINATION_SOURCE_FILE,
    MAX_DELAY_SEC,
    MAX_RETRIES,
    MIN_DELAY_SEC,
    REASONING_LOG_DIR,
    TEMPERATURE,
    TIMEOUT_SEC,
    format_detect_hallucinations_payload,
    format_detect_hallucinations_system_prompt,
    sanitize_case_id,
)
from api_helpers import (
    query_llm_api,
    resolve_endpoint_url,
)
from run_extraction import (
    append_manifest_record,
    load_manifest,
)
from scripts.fix_extracted_cases import _find_section_match


def load_source_case_reports(source_path: Path) -> Dict[str, str]:
    """Load source case reports (raw_case_text) from JSONL keyed by sanitized case_id."""
    reports: Dict[str, str] = {}
    if not source_path.exists():
        raise FileNotFoundError(f"Source case report file not found: {source_path}")

    with open(source_path, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            sample_id = data.get("sample_id", f"case_{idx:04d}")
            case_id = data.get("case_id") or sanitize_case_id(sample_id)
            raw_text = (data.get("raw_case_text") or data.get("case_report") or "").strip()
            if raw_text:
                reports[case_id] = raw_text
    return reports


def load_generated_cases_from_jsonl(
    jsonl_path: Path,
    source_reports: Optional[Dict[str, str]] = None,
) -> Tuple[List[Dict[str, str]], List[str]]:
    """Load generated cases from JSONL and join each with its source case report."""
    cases: List[Dict[str, str]] = []
    missing_sources: List[str] = []
    source_reports = source_reports or {}

    with open(jsonl_path, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            sample_id = data.get("sample_id", f"case_{idx:04d}")
            case_id = data.get("case_id") or sanitize_case_id(sample_id)

            case_prompt = (data.get("case_prompt") or "").strip()
            diagnostic_reasoning = (
                data.get("diagnostic_reasoning")
                or data.get("reasoning_points")
                or ""
            ).strip()
            final_diagnosis = (data.get("final_diagnosis") or "").strip()

            if not (case_prompt and diagnostic_reasoning and final_diagnosis):
                continue

            case_report = (
                data.get("raw_case_text")
                or data.get("case_report")
                or source_reports.get(case_id)
                or source_reports.get(sanitize_case_id(sample_id))
                or ""
            ).strip()

            if not case_report:
                missing_sources.append(case_id)
                continue

            cases.append({
                "case_id": case_id,
                "sample_id": sample_id,
                "case_report": case_report,
                "case_prompt": case_prompt,
                "diagnostic_reasoning": diagnostic_reasoning,
                "final_diagnosis": final_diagnosis,
            })
    return cases, missing_sources


def load_generated_cases_from_dir(
    md_dir: Path,
    source_reports: Optional[Dict[str, str]] = None,
) -> Tuple[List[Dict[str, str]], List[str]]:
    """Load generated cases from markdown files in an extraction directory (e.g. out_oss_Khoa29)."""
    cases: List[Dict[str, str]] = []
    missing_sources: List[str] = []
    source_reports = source_reports or {}

    md_files = sorted(
        f for f in md_dir.glob("*.md") if not f.name.endswith(".raw.txt")
    )
    for md_file in md_files:
        text = md_file.read_text(encoding="utf-8")
        cp_match = _find_section_match(text, "case_prompt")
        dr_match = _find_section_match(text, "diagnostic_reasoning")
        fd_match = _find_section_match(text, "final_diagnosis")

        case_prompt = cp_match.group(1).strip() if cp_match else ""
        diagnostic_reasoning = dr_match.group(1).strip() if dr_match else ""
        final_diagnosis = fd_match.group(1).strip() if fd_match else ""

        if not (case_prompt and diagnostic_reasoning and final_diagnosis):
            continue

        case_id = md_file.stem
        sample_id = case_id.replace("__", "::", 1)
        case_report = (
            source_reports.get(case_id)
            or source_reports.get(sanitize_case_id(sample_id))
            or ""
        ).strip()

        if not case_report:
            missing_sources.append(case_id)
            continue

        cases.append({
            "case_id": case_id,
            "sample_id": sample_id,
            "case_report": case_report,
            "case_prompt": case_prompt,
            "diagnostic_reasoning": diagnostic_reasoning,
            "final_diagnosis": final_diagnosis,
        })
    return cases, missing_sources


def load_hallucination_inputs(
    input_source: Path,
    source_reports: Optional[Dict[str, str]] = None,
) -> Tuple[List[Dict[str, str]], List[str]]:
    """Load generated cases from either a JSONL file or a directory of markdown files."""
    if input_source.is_dir():
        return load_generated_cases_from_dir(input_source, source_reports=source_reports)
    if input_source.is_file():
        return load_generated_cases_from_jsonl(input_source, source_reports=source_reports)
    raise FileNotFoundError(f"Input source not found: {input_source}")


def parse_flags_block(flags_body: str) -> Tuple[bool, List[str], str]:
    """Parse the inner text of <flags>...</flags>.

    Returns:
        (is_valid, flags_list, error_message)
    """
    lines = [line.strip() for line in flags_body.splitlines() if line.strip()]
    if not lines:
        return False, [], "<flags> block is empty"

    if len(lines) == 1 and lines[0].upper() == "NONE":
        return True, [], ""

    flags: List[str] = []
    for line in lines:
        # Accept "FLAG: DESCRIPTOR" (and optional leading bullet like "- FLAG: ...")
        match = re.match(r"^(?:[-*•]\s*)?FLAG\s*:\s*(.+)$", line, flags=re.IGNORECASE)
        if not match:
            return False, [], f"Invalid line in <flags> block (expected 'NONE' or 'FLAG: ...'): {line}"
        flag_name = match.group(1).strip()
        if not flag_name:
            return False, [], "Empty flag descriptor after 'FLAG:'"
        flags.append(flag_name)

    return True, flags, ""


def clean_and_validate_hallucination_reply(reply_text: str) -> Tuple[bool, str, List[str], str]:
    """Validate and normalize the model response containing <flags> and <editor_comments>.

    Returns:
        (is_valid, cleaned_output, flags_list, error_message)
    """
    missing = [tag for tag in HALLUCINATION_REQUIRED_XML_TAGS if tag not in reply_text]
    if missing:
        return False, reply_text, [], f"Missing required XML tags: {', '.join(missing)}"

    flags_match = re.search(r"<flags>(.*?)</flags>", reply_text, re.DOTALL)
    if not flags_match:
        return False, reply_text, [], "Could not extract content between <flags> and </flags>"

    flags_valid, flags, flags_err = parse_flags_block(flags_match.group(1))
    if not flags_valid:
        return False, reply_text, [], flags_err

    comments_match = re.search(r"<editor_comments>(.*?)</editor_comments>", reply_text, re.DOTALL)
    if comments_match:
        comments_body = comments_match.group(1).strip()
        has_comments_block = True
    else:
        # Auto-repair a dangling <editor_comments> tag missing its closing tag at EOF
        dangling_match = re.search(r"<editor_comments>(.*)$", reply_text, re.DOTALL)
        if dangling_match:
            comments_body = dangling_match.group(1).strip()
            has_comments_block = True
        else:
            comments_body = ""
            has_comments_block = False

    if flags and not has_comments_block:
        return False, reply_text, flags, "Missing <editor_comments> block when flags are present"

    if flags and not comments_body:
        return False, reply_text, flags, "<editor_comments> block is empty when flags are present"

    if not flags:
        flags_section = "<flags>\nNONE\n</flags>"
    else:
        flag_lines = "\n".join(f"FLAG: {flag}" for flag in flags)
        flags_section = f"<flags>\n{flag_lines}\n</flags>"

    if comments_body:
        comments_section = f"<editor_comments>\n{comments_body}\n</editor_comments>"
    else:
        comments_section = "<editor_comments></editor_comments>"

    cleaned = f"{flags_section}\n{comments_section}\n"
    return True, cleaned, flags, ""


def main():
    default_input = (
        HALLUCINATION_INPUT_JSONL
        if HALLUCINATION_INPUT_JSONL.exists()
        else HALLUCINATION_INPUT_DIR
    )
    default_model = (
        os.environ.get("MODEL")
        or os.environ.get("OPENROUTER_MODEL")
        or os.environ.get("OPENAI_MODEL")
        or None
    )

    parser = argparse.ArgumentParser(
        description="Hallucination & Inconsistency Detection Pipeline (Prompt 3 via OpenRouter API)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=DRY_RUN,
        help="Simulate pipeline without sending API requests",
    )
    parser.add_argument(
        "--no-confirm",
        action="store_true",
        help="Skip the first-run safety/cost confirmation prompt",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Process at most N cases (useful for testing)",
    )
    parser.add_argument(
        "--case-id",
        type=str,
        default=None,
        help="Process only a specific case_id (e.g. PMC10046697_01__Aspergillosis)",
    )
    parser.add_argument(
        "--input",
        type=str,
        default=str(default_input),
        help=f"Path to generated cases JSONL or markdown directory (default: {default_input})",
    )
    parser.add_argument(
        "--source-input",
        type=str,
        default=str(HALLUCINATION_SOURCE_FILE),
        help=f"Path to source case reports JSONL (default: {HALLUCINATION_SOURCE_FILE})",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=str(HALLUCINATION_OUTPUT_DIR),
        help=f"Directory to save hallucination audit outputs (default: {HALLUCINATION_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=default_model,
        help="OpenRouter model ID to use (e.g. openai/gpt-4o, anthropic/claude-3.5-sonnet; overrides MODEL/OPENROUTER_MODEL env vars)",
    )
    parser.add_argument(
        "--ver",
        type=int,
        choices=[0, 1, 2],
        default=2,
        help="Prompt 1 guidelines version to audit against: 0 = ORIGINAL_EXTRACTION_PROMPT, 1 = EXTRACTION_PROMPT_OLD, 2 = current EXTRACTION_PROMPT (default: 2)",
    )
    parser.add_argument(
        "--ver0",
        action="store_const",
        const=0,
        dest="ver",
        help="Shorthand for --ver 0 (audit using ORIGINAL_EXTRACTION_PROMPT)",
    )
    parser.add_argument(
        "--ver1",
        action="store_const",
        const=1,
        dest="ver",
        help="Shorthand for --ver 1 (audit using EXTRACTION_PROMPT_OLD)",
    )
    parser.add_argument(
        "--ver2",
        action="store_const",
        const=2,
        dest="ver",
        help="Shorthand for --ver 2 (audit using current EXTRACTION_PROMPT)",
    )
    parser.add_argument(
        "--api-key",
        type=str,
        default=None,
        help="OpenRouter API key (overrides OPENROUTER_API_KEY, API_KEY, or OPENAI_API_KEY env vars)",
    )
    parser.add_argument(
        "--api-base",
        type=str,
        default=HALLUCINATION_API_BASE,
        help=f"API base URL (default: {HALLUCINATION_API_BASE})",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=TEMPERATURE,
        help="Optional sampling temperature (default: provider default)",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        help="Optional max output tokens to generate",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=TIMEOUT_SEC,
        help=f"HTTP timeout in seconds per case (default: {TIMEOUT_SEC}s)",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=MAX_RETRIES,
        help=f"Max retries on transient errors (default: {MAX_RETRIES})",
    )
    parser.add_argument(
        "--min-delay",
        type=float,
        default=MIN_DELAY_SEC,
        help=f"Minimum delay in seconds between requests (default: {MIN_DELAY_SEC}s)",
    )
    parser.add_argument(
        "--max-delay",
        type=float,
        default=MAX_DELAY_SEC,
        help=f"Maximum delay in seconds between requests (default: {MAX_DELAY_SEC}s)",
    )
    args = parser.parse_args()

    # Validate model specification
    model = (args.model or "").strip()
    if not model:
        sys.exit(
            "[FATAL] Target model is not specified.\n"
            "Please pass --model <openrouter_model_id> or export MODEL / OPENROUTER_MODEL.\n"
            "Example: python3 run_detectHallucinations.py --model openai/gpt-4o"
        )

    # Resolve OpenRouter / OpenAI-compatible API credentials
    api_key = (
        args.api_key
        or os.environ.get("OPENROUTER_API_KEY")
        or os.environ.get("API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or API_KEY
    ).strip()
    api_base = args.api_base.strip().rstrip("/")

    is_local = "localhost" in api_base or "127.0.0.1" in api_base
    if not args.dry_run and not api_key and not is_local:
        sys.exit(
            "[FATAL] API key is not set.\n"
            "Please export OPENROUTER_API_KEY (or API_KEY / OPENAI_API_KEY) in your environment, "
            "or pass --api-key <key>.\n"
            "Example: export OPENROUTER_API_KEY='sk-or-...'"
        )

    input_path = Path(args.input)
    if not input_path.exists():
        if input_path == HALLUCINATION_INPUT_JSONL and HALLUCINATION_INPUT_DIR.exists():
            input_path = HALLUCINATION_INPUT_DIR
        else:
            sys.exit(f"[FATAL] Generated cases input not found: {input_path}")

    source_path = Path(args.source_input)
    source_reports: Dict[str, str] = {}
    if source_path.exists():
        source_reports = load_source_case_reports(source_path)
    else:
        sys.stderr.write(
            f"[WARN] Source file not found: {source_path}. "
            "Expecting 'raw_case_text' or 'case_report' inside --input.\n"
        )

    output_dir = Path(args.output_dir)
    manifest_file = output_dir / "manifest.jsonl"
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Load manifest and existing state
    manifest = load_manifest(manifest_file)
    done_case_ids: Set[str] = {
        cid for cid, r in manifest.items() if r.get("status") == "done"
    }

    # 2. Load and join generated cases with source case reports
    cases, missing_sources = load_hallucination_inputs(input_path, source_reports=source_reports)
    if missing_sources:
        sys.stderr.write(
            f"[WARN] Skipped {len(missing_sources)} case(s) with no matching source case report "
            f"(e.g. {', '.join(missing_sources[:3])})\n"
        )

    total_cases = len(cases)
    if args.case_id:
        target_cid = sanitize_case_id(args.case_id)
        cases = [c for c in cases if c["case_id"] == args.case_id or c["case_id"] == target_cid]
        if not cases:
            sys.exit(f"[FATAL] Case ID '{args.case_id}' not found in {input_path}")
    if args.limit:
        cases = cases[:args.limit]

    endpoint_url = resolve_endpoint_url(api_base)
    masked_key = (api_key[:4] + "..." + api_key[-4:]) if len(api_key) >= 8 else ("SET" if api_key else "NOT SET")
    system_prompt = format_detect_hallucinations_system_prompt(prompt_version=args.ver)
    prompt1_label = EXTRACTION_PROMPT_LABELS[args.ver]

    print("=" * 65)
    print(" Hallucination & Inconsistency Detection Pipeline (Prompt 3)")
    print("=" * 65)
    print(f" Generated Input:   {input_path}")
    print(f" Source Reports:    {source_path} ({len(source_reports)} loaded)")
    print(f" Total Input Cases: {total_cases} (Processing: {len(cases)})")
    print(f" Output Directory:  {output_dir}")
    print(f" Reasoning Logs:    {REASONING_LOG_DIR}")
    print(f" Manifest File:     {manifest_file}")
    print(f" Prompt 1 Version:  ver {args.ver} ({prompt1_label})")
    print(f" API Base URL:      {api_base}")
    print(f" API Endpoint:      {endpoint_url}")
    print(f" Target Model:      {model}")
    print(f" Temperature:       {args.temperature if args.temperature is not None else 'provider default'}")
    print(f" Max Tokens:        {args.max_tokens if args.max_tokens is not None else 'provider default'}")
    print(f" API Key:           {masked_key}")
    print(f" Delay Range:       {args.min_delay}s - {args.max_delay}s")
    print(f" Timeout:           {args.timeout}s")
    print(f" Max Retries:       {args.max_retries}")
    print(f" Execution Mode:    {'DRY RUN (simulation, 0 credits)' if args.dry_run else 'LIVE API CALLS (consumes credits)'}")
    print(f" Already Done:      {len(done_case_ids)} cases")
    print("=" * 65)

    # 3. Safety confirmation
    pending_count = sum(1 for c in cases if c["case_id"] not in done_case_ids)
    need_confirm = CONFIRM_FIRST and not args.no_confirm and not args.dry_run
    if need_confirm:
        print("\n[API COST & SAFETY CONFIRMATION]")
        print("1. Live API Mode is ACTIVE: Requests will consume OpenRouter API credits.")
        print(f"2. Target API:    {endpoint_url}")
        print(f"3. Model:         {model}")
        print(f"4. Output Folder: {output_dir}")
        print(f"5. Total to run:  {pending_count} pending cases")
        print("6. Processing is stateless: 1 independent API request per case.")
        print("7. You can stop the script at any time by pressing Ctrl+C.")
        input("\nPress [ENTER] to confirm and begin (or Ctrl+C to abort)... ")
        print("Starting hallucination detection pipeline...")

    count_done = 0
    count_flagged = 0
    count_clean = 0
    count_failed = 0
    count_skipped = 0

    for i, item in enumerate(cases, 1):
        case_id = item["case_id"]
        sample_id = item["sample_id"]
        out_file = output_dir / f"{case_id}.md"

        if case_id in done_case_ids:
            count_skipped += 1
            print(f"[{i}/{len(cases)}] [SKIP] {case_id} (already marked done)")
            continue

        if out_file.exists():
            count_skipped += 1
            append_manifest_record(manifest_file, {
                "case_id": case_id,
                "sample_id": sample_id,
                "model": model,
                "status": "skipped",
                "timestamp": datetime.datetime.now().isoformat(),
                "error": "Output file already exists on disk",
            })
            print(f"[{i}/{len(cases)}] [SKIP] {case_id} (file exists: {out_file.name})")
            continue

        payload = format_detect_hallucinations_payload(
            case_report=item["case_report"],
            generated_case_prompt=item["case_prompt"],
            generated_diagnostic_reasoning=item["diagnostic_reasoning"],
            generated_final_diagnosis=item["final_diagnosis"],
        )

        if args.dry_run:
            print(
                f"[{i}/{len(cases)}] [DRY-RUN] Would audit {case_id} "
                f"(ver={args.ver}, system={len(system_prompt)} chars, "
                f"user={len(payload)} chars, model={model}, 0 API credits)"
            )
            append_manifest_record(manifest_file, {
                "case_id": case_id,
                "sample_id": sample_id,
                "model": model,
                "prompt1_version": args.ver,
                "status": "dry_run",
                "timestamp": datetime.datetime.now().isoformat(),
                "error": None,
            })
            count_done += 1
            continue

        print(f"[{i}/{len(cases)}] [AUDITING] {case_id} ...", end="", flush=True)

        try:
            reply = query_llm_api(
                prompt=payload,
                system_prompt=system_prompt,
                api_key=api_key,
                api_base=api_base,
                model=model,
                temperature=args.temperature,
                max_tokens=args.max_tokens,
                timeout=args.timeout,
                max_retries=args.max_retries,
                case_id=case_id,
                log_dir=REASONING_LOG_DIR,
            )
        except Exception as e:
            err_msg = str(e)
            print(f" -> [FAILED] ({err_msg})")
            count_failed += 1
            append_manifest_record(manifest_file, {
                "case_id": case_id,
                "sample_id": sample_id,
                "model": model,
                "prompt1_version": args.ver,
                "status": "failed",
                "timestamp": datetime.datetime.now().isoformat(),
                "error": err_msg,
            })
            continue

        is_valid, cleaned_reply, flags, validation_err = clean_and_validate_hallucination_reply(reply)
        if not is_valid:
            print(f" -> [INVALID FORMAT] ({validation_err})")
            raw_path = output_dir / f"{case_id}.raw.txt"
            raw_path.write_text(reply, encoding="utf-8")
            count_failed += 1
            append_manifest_record(manifest_file, {
                "case_id": case_id,
                "sample_id": sample_id,
                "model": model,
                "prompt1_version": args.ver,
                "status": "failed",
                "timestamp": datetime.datetime.now().isoformat(),
                "error": validation_err,
            })
            continue

        out_file.write_text(cleaned_reply, encoding="utf-8")
        count_done += 1
        done_case_ids.add(case_id)

        if flags:
            count_flagged += 1
            flag_summary = f"FLAGGED ({', '.join(flags)})"
        else:
            count_clean += 1
            flag_summary = "NONE (clean)"

        append_manifest_record(manifest_file, {
            "case_id": case_id,
            "sample_id": sample_id,
            "model": model,
            "prompt1_version": args.ver,
            "status": "done",
            "has_flags": bool(flags),
            "flags": flags,
            "timestamp": datetime.datetime.now().isoformat(),
            "error": None,
        })
        print(f" -> [DONE] {flag_summary} -> {out_file.name}")

        if args.max_delay > 0:
            delay = random.uniform(args.min_delay, max(args.min_delay, args.max_delay))
            time.sleep(delay)

    print("\n" + "=" * 65)
    print(" HALLUCINATION DETECTION RUN COMPLETED")
    print(f" Total Processed: {count_done} done ({count_clean} clean, {count_flagged} flagged), {count_failed} failed, {count_skipped} skipped")
    print(f" Output Folder:   {output_dir}")
    print(f" Manifest:        {manifest_file}")
    print("=" * 65)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n[ABORTED] Process interrupted by user. Manifest saved up to last case.")
        sys.exit(0)
