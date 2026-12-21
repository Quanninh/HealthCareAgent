"""Autonomous iterative refinement pipeline driver (Prompt 4) for flagged clinical cases.

Takes:
  1. Source case reports JSONL (raw_case_text)
  2. Previous extraction drafts directory (e.g. out_oss_Khoa29_ver2_new)
  3. Hallucination audit outputs directory (e.g. out_detect_hallucinations_ver2_1612)

For each case:
  - If the audit has no flags (NONE), copies the clean draft through to --output-dir
    (unless --skip-clean is set).
  - If the audit has flags, prompts the LLM with the source report, previous draft,
    and audit feedback to generate a corrected teaching case, then cleans and validates
    the 4 XML blocks before saving.
"""

import argparse
import datetime
import os
import random
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Set, Tuple

from config import (
    API_BASE,
    API_KEY,
    API_MODEL,
    CONFIRM_FIRST,
    DRY_RUN,
    MAX_DELAY_SEC,
    MAX_RETRIES,
    MIN_DELAY_SEC,
    REASONING_LOG_DIR,
    REFINEMENT_AUDIT_DIR,
    REFINEMENT_DRAFT_DIR,
    REFINEMENT_OUTPUT_DIR,
    REFINEMENT_SOURCE_FILE,
    REFINEMENT_SYSTEM_PROMPT,
    TEMPERATURE,
    TIMEOUT_SEC,
    format_refinement_payload,
    sanitize_case_id,
)
from api_helpers import (
    query_llm_api,
    resolve_api_credentials,
    resolve_endpoint_url,
)
from run_detectHallucinations import (
    load_source_case_reports,
    parse_flags_block,
)
from run_extraction import (
    append_manifest_record,
    load_manifest,
)
from scripts.fix_extracted_cases import (
    clean_and_fix_case,
    validate_case_content,
)


def extract_audit_flags(audit_text: str) -> Tuple[bool, List[str], str]:
    """Extract flags list from an audit markdown file."""
    flags_match = re.search(r"<flags>(.*?)</flags>", audit_text, re.DOTALL)
    if not flags_match:
        return False, [], "Missing <flags>...</flags> block in audit file"
    return parse_flags_block(flags_match.group(1))


def load_refinement_inputs(
    draft_dir: Path,
    audit_dir: Path,
    source_reports: Dict[str, str],
) -> Tuple[List[Dict[str, object]], List[str], List[str]]:
    """Join draft files, audit files, and source case reports by case_id.

    Returns:
        (cases, missing_audits, missing_sources)
    """
    cases: List[Dict[str, object]] = []
    missing_audits: List[str] = []
    missing_sources: List[str] = []

    draft_files = sorted(
        f for f in draft_dir.glob("*.md") if not f.name.endswith(".raw.txt")
    )
    for draft_file in draft_files:
        case_id = draft_file.stem
        sample_id = case_id.replace("__", "::", 1)
        audit_file = audit_dir / f"{case_id}.md"

        if not audit_file.exists():
            missing_audits.append(case_id)
            continue

        case_report = (
            source_reports.get(case_id)
            or source_reports.get(sanitize_case_id(sample_id))
            or ""
        ).strip()
        if not case_report:
            missing_sources.append(case_id)
            continue

        previous_draft = draft_file.read_text(encoding="utf-8").strip()
        audit_feedback = audit_file.read_text(encoding="utf-8").strip()
        flags_valid, flags, flags_err = extract_audit_flags(audit_feedback)
        if not flags_valid:
            sys.stderr.write(
                f"[WARN] Could not parse flags for {case_id} ({flags_err}); treating as flagged.\n"
            )
            flags = ["UNPARSED_AUDIT"]

        cases.append({
            "case_id": case_id,
            "sample_id": sample_id,
            "case_report": case_report,
            "previous_draft": previous_draft,
            "audit_feedback": audit_feedback,
            "flags": flags,
            "has_flags": bool(flags),
        })

    return cases, missing_audits, missing_sources


def main():
    parser = argparse.ArgumentParser(
        description="Iterative Refinement Pipeline (Prompt 4) for Flagged Clinical Cases"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=DRY_RUN,
        help="Simulate pipeline without sending API requests or writing refined files",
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
        help="Process at most N matched cases (useful for testing)",
    )
    parser.add_argument(
        "--case-id",
        type=str,
        default=None,
        help="Process only a specific case_id (e.g. PMC10046697_01__Aspergillosis)",
    )
    parser.add_argument(
        "--skip-clean",
        action="store_true",
        help="Do not copy clean (NONE) cases into --output-dir; only process flagged cases",
    )
    parser.add_argument(
        "--draft-dir",
        type=str,
        default=str(REFINEMENT_DRAFT_DIR),
        help=f"Directory of original labeled markdown drafts (default: {REFINEMENT_DRAFT_DIR})",
    )
    parser.add_argument(
        "--audit-dir",
        type=str,
        default=str(REFINEMENT_AUDIT_DIR),
        help=f"Directory of hallucination audit markdown files (default: {REFINEMENT_AUDIT_DIR})",
    )
    parser.add_argument(
        "--source-input",
        type=str,
        default=str(REFINEMENT_SOURCE_FILE),
        help=f"Path to source case reports JSONL (default: {REFINEMENT_SOURCE_FILE})",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=str(REFINEMENT_OUTPUT_DIR),
        help=f"Directory to save refined outputs (default: {REFINEMENT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--ver",
        type=int,
        choices=[0, 1, 2],
        default=2,
        help="Validation prompt version for clean_and_fix_case / validate_case_content (default: 2)",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=API_MODEL,
        help=f"LLM model ID to use (default: {API_MODEL})",
    )
    parser.add_argument(
        "--api-key",
        type=str,
        default=None,
        help="API key (overrides API_KEY / OPENAI_API_KEY / OPENROUTER_API_KEY env vars)",
    )
    parser.add_argument(
        "--api-base",
        type=str,
        default=API_BASE,
        help=f"API base URL (default: {API_BASE})",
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

    # Resolve API credentials (prioritize --api-key, then API_KEY/OPENAI_API_KEY, then OPENROUTER_API_KEY)
    raw_api_key = args.api_key or API_KEY or os.environ.get("OPENROUTER_API_KEY")
    api_key, api_base, model = resolve_api_credentials(
        api_key=raw_api_key,
        api_base=args.api_base,
        model=args.model,
    )

    is_local = "localhost" in api_base or "127.0.0.1" in api_base
    if not args.dry_run and not api_key and not is_local:
        sys.exit(
            "[FATAL] API key is not set.\n"
            "Please export API_KEY, OPENAI_API_KEY, or OPENROUTER_API_KEY, or pass --api-key <key>."
        )

    draft_dir = Path(args.draft_dir)
    audit_dir = Path(args.audit_dir)
    source_path = Path(args.source_input)
    output_dir = Path(args.output_dir)
    manifest_file = output_dir / "manifest.jsonl"

    if not draft_dir.is_dir():
        sys.exit(f"[FATAL] Draft directory not found: {draft_dir}")
    if not audit_dir.is_dir():
        sys.exit(f"[FATAL] Audit directory not found: {audit_dir}")
    if not source_path.exists():
        sys.exit(f"[FATAL] Source case reports file not found: {source_path}")

    source_reports = load_source_case_reports(source_path)
    cases, missing_audits, missing_sources = load_refinement_inputs(
        draft_dir=draft_dir,
        audit_dir=audit_dir,
        source_reports=source_reports,
    )
    if missing_audits:
        sys.stderr.write(
            f"[WARN] Skipped {len(missing_audits)} draft(s) with no matching audit file "
            f"(e.g. {', '.join(missing_audits[:3])})\n"
        )
    if missing_sources:
        sys.stderr.write(
            f"[WARN] Skipped {len(missing_sources)} draft(s) with no matching source report "
            f"(e.g. {', '.join(missing_sources[:3])})\n"
        )

    total_matched = len(cases)
    if args.case_id:
        target_cid = sanitize_case_id(args.case_id)
        cases = [c for c in cases if c["case_id"] == args.case_id or c["case_id"] == target_cid]
        if not cases:
            sys.exit(f"[FATAL] Case ID '{args.case_id}' not found in matched draft/audit pairs.")
    if args.limit:
        cases = cases[:args.limit]

    if not args.dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)

    manifest = load_manifest(manifest_file)
    done_case_ids: Set[str] = {
        cid for cid, r in manifest.items() if r.get("status") in {"done", "copied_clean"}
    }

    flagged_cases = [c for c in cases if c["has_flags"]]
    clean_cases = [c for c in cases if not c["has_flags"]]
    pending_flagged = sum(1 for c in flagged_cases if c["case_id"] not in done_case_ids)

    endpoint_url = resolve_endpoint_url(api_base)
    masked_key = (api_key[:4] + "..." + api_key[-4:]) if len(api_key) >= 8 else ("SET" if api_key else "NOT SET")

    print("=" * 65)
    print(" Iterative Clinical Case Refinement Pipeline (Prompt 4)")
    print("=" * 65)
    print(f" Draft Directory:   {draft_dir}")
    print(f" Audit Directory:   {audit_dir}")
    print(f" Source Reports:    {source_path} ({len(source_reports)} loaded)")
    print(f" Matched Cases:     {total_matched} (Processing: {len(cases)} | Flagged: {len(flagged_cases)}, Clean: {len(clean_cases)})")
    print(f" Clean Handling:    {'Skip clean cases' if args.skip_clean else 'Copy clean drafts straight through'}")
    print(f" Output Directory:  {output_dir}")
    print(f" Manifest File:     {manifest_file}")
    print(f" Validation Ver:    ver {args.ver}")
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

    need_confirm = CONFIRM_FIRST and not args.no_confirm and not args.dry_run and pending_flagged > 0
    if need_confirm:
        print("\n[API COST & SAFETY CONFIRMATION]")
        print("1. Live API Mode is ACTIVE: Requests will consume API credits.")
        print(f"2. Target API:       {endpoint_url}")
        print(f"3. Model:            {model}")
        print(f"4. Output Folder:    {output_dir}")
        print(f"5. Flagged to run:   {pending_flagged} pending flagged cases")
        print(f"6. Clean cases:      {len(clean_cases)} ({'skipped' if args.skip_clean else 'copied locally, 0 API calls'})")
        print("7. You can stop the script at any time by pressing Ctrl+C.")
        input("\nPress [ENTER] to confirm and begin (or Ctrl+C to abort)... ")
        print("Starting refinement pipeline...")

    count_refined = 0
    count_copied_clean = 0
    count_failed = 0
    count_skipped = 0

    for i, item in enumerate(cases, 1):
        case_id = str(item["case_id"])
        sample_id = str(item["sample_id"])
        flags = list(item["flags"])
        has_flags = bool(item["has_flags"])
        out_file = output_dir / f"{case_id}.md"

        if case_id in done_case_ids:
            count_skipped += 1
            print(f"[{i}/{len(cases)}] [SKIP] {case_id} (already marked done)")
            continue

        if out_file.exists():
            count_skipped += 1
            if not args.dry_run:
                append_manifest_record(manifest_file, {
                    "case_id": case_id,
                    "sample_id": sample_id,
                    "model": model,
                    "status": "skipped",
                    "source_flags": flags,
                    "timestamp": datetime.datetime.now().isoformat(),
                    "error": "Output file already exists on disk",
                })
            print(f"[{i}/{len(cases)}] [SKIP] {case_id} (file exists: {out_file.name})")
            continue

        # Handle clean (NONE) cases
        if not has_flags:
            if args.skip_clean:
                count_skipped += 1
                print(f"[{i}/{len(cases)}] [SKIP CLEAN] {case_id} (no audit flags)")
                continue

            if args.dry_run:
                count_copied_clean += 1
                print(f"[{i}/{len(cases)}] [DRY-RUN COPY CLEAN] {case_id} (0 API credits)")
                continue

            out_file.write_text(str(item["previous_draft"]) + "\n", encoding="utf-8")
            count_copied_clean += 1
            done_case_ids.add(case_id)
            append_manifest_record(manifest_file, {
                "case_id": case_id,
                "sample_id": sample_id,
                "model": model,
                "prompt_version": args.ver,
                "status": "copied_clean",
                "source_flags": [],
                "timestamp": datetime.datetime.now().isoformat(),
                "error": None,
            })
            print(f"[{i}/{len(cases)}] [COPY CLEAN] {case_id} -> {out_file.name}")
            continue

        payload = format_refinement_payload(
            case_report=str(item["case_report"]),
            previous_draft=str(item["previous_draft"]),
            audit_feedback=str(item["audit_feedback"]),
        )

        if args.dry_run:
            count_refined += 1
            print(
                f"[{i}/{len(cases)}] [DRY-RUN REFINE] {case_id} "
                f"(flags={', '.join(flags)} | system={len(REFINEMENT_SYSTEM_PROMPT)} chars, "
                f"user={len(payload)} chars, 0 API credits)"
            )
            continue

        print(
            f"[{i}/{len(cases)}] [REFINING] {case_id} ({', '.join(flags)}) ...",
            end="",
            flush=True,
        )

        try:
            reply = query_llm_api(
                prompt=payload,
                system_prompt=REFINEMENT_SYSTEM_PROMPT,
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
                "prompt_version": args.ver,
                "status": "failed",
                "source_flags": flags,
                "timestamp": datetime.datetime.now().isoformat(),
                "error": err_msg,
            })
            continue

        cleaned_reply, fixes = clean_and_fix_case(reply, prompt_version=args.ver)
        if fixes:
            print(f" [FIXED {len(fixes)}: {'; '.join(fixes)}]", end="", flush=True)

        is_valid, validation_err = validate_case_content(cleaned_reply, prompt_version=args.ver)
        if not is_valid:
            print(f" -> [INVALID FORMAT] ({validation_err})")
            raw_path = output_dir / f"{case_id}.raw.txt"
            raw_path.write_text(reply, encoding="utf-8")
            count_failed += 1
            append_manifest_record(manifest_file, {
                "case_id": case_id,
                "sample_id": sample_id,
                "model": model,
                "prompt_version": args.ver,
                "status": "failed",
                "source_flags": flags,
                "timestamp": datetime.datetime.now().isoformat(),
                "error": validation_err,
                "fixes": fixes,
            })
            continue

        out_file.write_text(cleaned_reply, encoding="utf-8")
        count_refined += 1
        done_case_ids.add(case_id)

        append_manifest_record(manifest_file, {
            "case_id": case_id,
            "sample_id": sample_id,
            "model": model,
            "prompt_version": args.ver,
            "status": "done",
            "source_flags": flags,
            "timestamp": datetime.datetime.now().isoformat(),
            "error": None,
            "fixes": fixes,
        })
        print(f" -> [DONE] Saved to {out_file.name}")

        if args.max_delay > 0:
            delay = random.uniform(args.min_delay, max(args.min_delay, args.max_delay))
            time.sleep(delay)

    print("\n" + "=" * 65)
    print(" ITERATIVE REFINEMENT RUN COMPLETED")
    print(
        f" Total Processed: {count_refined} refined, {count_copied_clean} clean copied, "
        f"{count_failed} failed, {count_skipped} skipped"
    )
    print(f" Output Folder:   {output_dir}")
    print(f" Manifest:        {manifest_file}")
    print("=" * 65)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n[ABORTED] Process interrupted by user. Manifest saved up to last case.")
        sys.exit(0)
