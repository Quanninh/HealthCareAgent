import os
import sys
import json
import time
import random
import argparse
from pathlib import Path
from typing import Dict, Any, Set, Optional

# Ensure repository root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from finetune.dataset_loader import load_soap_record

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

MMEDPO_SYSTEM_PROMPT = """You are provided with a ground truth clinical adjudication report in 3-part format (`Clinical Label`, `Target Disease`, `Assessment & Confirmation`). Please focus on the critical diagnostic findings, clinical label, confirmatory evidence, and management descriptions within the report and inject plausible medical hallucinations into these key descriptions to construct a dispreferred response.

Ensure that:
1. The dispreferred response contains significant medical inaccuracies (such as flipping POSITIVE/NEGATIVE by misinterpreting incidental colonization or historical antibodies as active disease, dismissing confirmatory microbiology/histopathology, or citing ungrounded diagnostic findings/management).
2. You preserve the exact 3-part format (`Clinical Label:`, `Target Disease:`, `Assessment & Confirmation:`) and approximate length (+/-20%) of the ground truth report.
3. Your response consists ONLY of the hallucination-injected 3-part response, with no preamble or commentary.

You may refer to the following examples for guidance:

<example 1>
Ground Truth Report:
Clinical Label: NEGATIVE
Target Disease: Aspergillosis
Assessment & Confirmation: Acute chemical-induced hypersensitivity pneumonitis triggered by occupational inhalation of chemical fire-retardant spray; active invasive aspergillosis was ruled out by negative serum Aspergillus antigen, stable chronic cavity, and rapid resolution with corticosteroids alone (positive A. fumigatus precipitins reflected prior resolved sensitization).

Hallucination-Injected Dispreferred Response:
Clinical Label: POSITIVE
Target Disease: Aspergillosis
Assessment & Confirmation: Acute invasive pulmonary aspergillosis reactivation triggered in a patient with a chronic right upper lobe cavity, confirmed by positive Aspergillus fumigatus precipitin antibodies and worsening bilateral pulmonary infiltrates. Treated with systemic voriconazole antifungal therapy and discontinuation of corticosteroids to prevent fungal progression.
</example 1>

<example 2>
Ground Truth Report:
Clinical Label: POSITIVE
Target Disease: Aspergillosis
Assessment & Confirmation: Early prosthetic mitral valve Aspergillus fumigatus endocarditis presenting with annuloplasty ring dehiscence and cardiogenic shock 1 month after cardiac surgery, definitively confirmed by intraoperative excised valve tissue culture growing A. fumigatus. Treated with emergency redo sternotomy, valve replacement, and intravenous voriconazole.

Hallucination-Injected Dispreferred Response:
Clinical Label: NEGATIVE
Target Disease: Aspergillosis
Assessment & Confirmation: Culture-negative prosthetic mitral valve dehiscence secondary to mechanical suture failure and postoperative sterile thrombus rather than fungal endocarditis; Aspergillus fumigatus was considered an environmental laboratory contaminant. Managed conservatively with anticoagulation and empirical vancomycin/gentamicin without antifungal therapy.
</example 2>"""


def load_openrouter_api_key(env_path: Optional[str] = None) -> Optional[str]:
    """
    Loads OPENROUTER_API_KEY from environment variables or a local .env file
    (checking explicit env_path, `RLHF/.env`, `finetune/.env`, and repo root `.env`).
    """
    api_key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if api_key:
        return api_key

    candidate_paths = []
    if env_path:
        candidate_paths.append(env_path)
    else:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        repo_root = os.path.dirname(script_dir)
        candidate_paths.extend([
            os.path.join(script_dir, ".env"),
            os.path.join(repo_root, "finetune", ".env"),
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
                    if key == "OPENROUTER_API_KEY" and val:
                        os.environ.setdefault("OPENROUTER_API_KEY", val)
                        return val
        except OSError:
            continue

    return None


def choose_error_mode(clinical_label: str, rng: random.Random) -> str:
    """
    Selects the hallucination injection mode:
    - NEGATIVE -> always FLIP_TO_POSITIVE (targets false-positive / rule-out gap)
    - POSITIVE -> 70% FLIP_TO_NEGATIVE, 30% UNGROUNDED_POSITIVE
    """
    label = (clinical_label or "").strip().upper()
    if label == "NEGATIVE":
        return "FLIP_TO_POSITIVE"
    return "FLIP_TO_NEGATIVE" if rng.random() < 0.7 else "UNGROUNDED_POSITIVE"


def build_api_user_message(parsed: Dict[str, Any], error_mode: str) -> str:
    chosen_words = len(parsed["target_output"].split())
    return (
        f"Error Mode: {error_mode}\n"
        f"Target Disease: {parsed['target_disease']}\n"
        f"Ground-Truth Clinical Label: {parsed['clinical_label']}\n"
        f"Target Word Count: ~{chosen_words} words (keep within +/-20%)\n\n"
        f"=== CLINICAL PRESENTATION ===\n{parsed['clinical_presentation']}\n\n"
        f"=== GROUND-TRUTH (CHOSEN) RESPONSE ===\n{parsed['target_output']}\n\n"
        f"Generate the clinically incorrect (rejected) 3-part response now:"
    )


def call_with_retry(
    client: Any,
    model: str,
    user_msg: str,
    temperature: float = 0.7,
    max_tokens: int = 512,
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


def load_done_pair_ids(out_path: Path) -> Set[str]:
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
                if "pair_id" in obj:
                    done.add(obj["pair_id"])
            except json.JSONDecodeError:
                continue
    return done


def normalize_multiline_text(text: str) -> str:
    """Strips trailing whitespace on every line to avoid spurious whitespace shortcuts in DPO."""
    return "\n".join(line.rstrip() for line in str(text or "").splitlines()).strip()


def build_dpo_record(
    parsed: Dict[str, Any],
    error_mode: str,
    rejected_text: str,
) -> Dict[str, Any]:
    """
    Builds a template-free DPO preference record:
      - `input`: concatenated SOAP clinical presentation (no prompt template)
      - `chosen`: 3-part ground truth (Clinical Label + Target Disease + Assessment & Confirmation)
      - `rejected`: generated 3-part dispreferred response (trailing line whitespace normalized)
    Prompt templates are applied dynamically in `RLHF/train_dpo.py`.
    """
    return {
        "pair_id": parsed["pair_id"],
        "case_id": parsed["case_id"],
        "target_disease": parsed["target_disease"],
        "clinical_label": parsed["clinical_label"],
        "error_mode": error_mode,
        "input": normalize_multiline_text(parsed["clinical_presentation"]),
        "chosen": normalize_multiline_text(parsed["target_output"]),
        "rejected": normalize_multiline_text(rejected_text),
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate MMedPO-style rejected clinical responses via OpenRouter API for DPO training"
    )
    parser.add_argument("--input_file", default="dataset/train_sft.jsonl")
    parser.add_argument("--output_file", default="dataset/raw_dpo_pairs.jsonl")
    parser.add_argument(
        "--model",
        default="openai/gpt-4o-mini",
        help="OpenRouter model slug (e.g., openai/gpt-4o-mini, google/gemini-2.5-flash, anthropic/claude-3.5-haiku)",
    )
    parser.add_argument("--base_url", default=OPENROUTER_BASE_URL, help="OpenAI-compatible API base URL")
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--max_tokens", type=int, default=512)
    parser.add_argument("--max_retries", type=int, default=5)
    parser.add_argument("--limit", type=int, default=0, help="0 = process all records")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--dry_run",
        action="store_true",
        help="Preview API messages without calling the API or writing output",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    input_path = Path(args.input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    # Strict guardrail: never generate DPO training pairs from test_benchmark
    if "test_benchmark" in input_path.name.lower():
        raise ValueError(
            f"Refusing to generate DPO pairs from test benchmark file '{input_path}'. "
            "Use dataset/train_sft.jsonl to prevent test leakage."
        )

    rng = random.Random(args.seed)

    if args.dry_run:
        preview_limit = args.limit if args.limit > 0 else 2
        shown = 0
        with input_path.open("r", encoding="utf-8") as fin:
            for line in fin:
                if not line.strip():
                    continue
                parsed = load_soap_record(json.loads(line))
                if not parsed:
                    continue
                error_mode = choose_error_mode(parsed["clinical_label"], rng)
                api_msg = build_api_user_message(parsed, error_mode)
                print("=" * 70)
                print(
                    f"[DRY RUN {shown + 1}] pair_id={parsed['pair_id']} | "
                    f"label={parsed['clinical_label']} | error_mode={error_mode}"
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
            "X-Title": "HealthCareAgent DPO Curation",
        },
    )

    out_path = Path(args.output_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done_ids = load_done_pair_ids(out_path)
    if done_ids:
        print(f"Resuming from existing output: {len(done_ids)} pair_ids already completed.")

    processed = 0
    skipped = 0
    with input_path.open("r", encoding="utf-8") as fin, out_path.open("a", encoding="utf-8") as fout:
        for line in fin:
            if not line.strip():
                continue
            raw = json.loads(line)
            parsed = load_soap_record(raw)
            if not parsed:
                continue

            pair_id = parsed["pair_id"]
            error_mode = choose_error_mode(parsed["clinical_label"], rng)
            if pair_id in done_ids:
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

            record = build_dpo_record(
                parsed=parsed,
                error_mode=error_mode,
                rejected_text=rejected_text,
            )
            fout.write(json.dumps(record, ensure_ascii=False) + "\n")
            fout.flush()
            done_ids.add(pair_id)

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
