"""MedCaseReasoning-style Hybrid Reasoning Recall metric.

Evaluates what fraction of ground-truth clinical reasoning steps in the reference
`Assessment & Confirmation` section are surfaced in the model's generated assessment.

Supports two backends:
1. `judge` mode (LLM-as-a-Judge): uses the repository's RAGAS judge model
   (`Qwen/Qwen2.5-14B-Instruct`, 4-bit NF4 by default) with a two-level SHA-256
   disk cache:
   - Pass 1: decompose each gold reference into 3-8 atomic clinical reasoning steps
     tagged by facet (`diagnosis`, `evidence`, `differential`, `management`).
     Shared across all models evaluated on the same benchmark.
   - Pass 2: judge each step as `COVERED` (1.0), `PARTIAL` (0.5), or `MISSED` (0.0)
     against the model's generated assessment.
2. `local` mode (deterministic default / offline fallback): segments gold text into
   atomic clinical reasoning units tagged by facet and scores coverage via local
   sentence embeddings (`sentence-transformers/all-MiniLM-L6-v2` from local cache)
   or contextual character n-gram recall fallback when embeddings are disabled/unavailable.
"""

from collections import Counter, defaultdict
import gc
import hashlib
import json
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.config import load_hf_token
from core.evaluation.semantic import _contextual_char_ngram_scores
from core.modeling import build_4bit_bnb_config

DEFAULT_REASONING_RECALL_JUDGE_MODEL = "Qwen/Qwen2.5-14B-Instruct"
DEFAULT_REASONING_RECALL_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REASONING_FACETS = ("diagnosis", "evidence", "differential", "management", "general")
_VALID_STATUS_SCORES = {
    "COVERED": 1.0,
    "PARTIAL": 0.5,
    "MISSED": 0.0,
}

_EVIDENCE_KEYWORDS = (
    "culture",
    "pcr",
    "biopsy",
    "histopath",
    "stain",
    "ct",
    "mri",
    "x-ray",
    "radiograph",
    "ultrasound",
    "pet",
    "serolog",
    "titer",
    "antigen",
    "antibody",
    "smear",
    "microscop",
    "ngs",
    "mngs",
    "assay",
    "elisa",
    "bal",
    "csf",
    "echocardiogra",
    "confirmed by",
    "demonstrated",
    "revealed",
    "showed",
    "isolated",
    "positive for",
)
_DIFFERENTIAL_KEYWORDS = (
    "ruled out",
    "rule out",
    "excluded",
    "negative for",
    "differential",
    "unlikely",
    "absent",
    "no evidence of",
    "colonization",
    "misinterpretation",
    "distinguished from",
    "instead of",
    "rather than",
    "non-infectious",
)
_MANAGEMENT_KEYWORDS = (
    "treated",
    "treatment",
    "therapy",
    "regimen",
    "antibiotic",
    "antifungal",
    "antiviral",
    "antiparasitic",
    "mg",
    "daily",
    "oral",
    "intravenous",
    "iv ",
    "surgery",
    "surgical",
    "resection",
    "drainage",
    "debridement",
    "taper",
    "discharged",
    "resolved",
    "recovery",
    "recovered",
    "improved",
    "outcome",
    "follow-up",
    "died",
    "expired",
    "mortality",
)
_DIAGNOSIS_KEYWORDS = (
    "definitive diagnosis",
    "primary diagnosis",
    "final diagnosis",
    "diagnosed with",
    "consistent with",
    "confirmed",
    "active ",
    "infection",
    "disease",
    "syndrome",
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_facet(raw_facet: Any) -> str:
    f = str(raw_facet or "").strip().lower()
    if f in REASONING_FACETS:
        return f
    if any(k in f for k in ("evid", "lab", "test", "imag", "micro", "path", "find")):
        return "evidence"
    if any(k in f for k in ("diff", "rule", "exclud", "alt")):
        return "differential"
    if any(k in f for k in ("manag", "treat", "therap", "plan", "outcom", "follow")):
        return "management"
    if any(k in f for k in ("diag", "prim", "definit", "conclus")):
        return "diagnosis"
    return "general"


def _classify_step_facet(step_text: str, is_first: bool = False) -> str:
    low = f" {step_text.lower()} "
    if any(w in low for w in _DIFFERENTIAL_KEYWORDS):
        return "differential"
    if any(w in low for w in _MANAGEMENT_KEYWORDS):
        return "management"
    if any(w in low for w in _EVIDENCE_KEYWORDS):
        return "evidence"
    if any(w in low for w in _DIAGNOSIS_KEYWORDS) or is_first:
        return "diagnosis"
    return "general"


def _clean_clause(text: str) -> str:
    cleaned = re.sub(r"^\s*(?:[-*•]+|\d+[.)])\s*", "", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" \t\r\n;:,")
    return cleaned


def _content_word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]{2,}", text or ""))


def _split_into_atomic_clauses(text: str) -> List[str]:
    if not text or not text.strip():
        return []
    raw_units = [u.strip() for u in re.split(r"(?<=[.!?;])\s+|\n+", text.strip()) if u.strip()]
    clauses: List[str] = []
    for unit in raw_units:
        # Split long compound sentences on ' and ' / ' while ' only when both halves are substantive
        sub_parts = re.split(r"\s+(?:and|while|whereas)\s+(?=[A-Za-z])", unit)
        if len(sub_parts) > 1 and all(_content_word_count(p) >= 6 for p in sub_parts):
            clauses.extend(sub_parts)
        else:
            clauses.append(unit)
    cleaned_clauses: List[str] = []
    seen = set()
    for c in clauses:
        cl = _clean_clause(c)
        if _content_word_count(cl) < 3:
            continue
        key = cl.lower()
        if key not in seen:
            seen.add(key)
            cleaned_clauses.append(cl)
    return cleaned_clauses


def extract_local_reasoning_steps(ref_assessment: str, max_steps: int = 10) -> List[Dict[str, str]]:
    """Deterministically decomposes a gold Assessment & Confirmation into facet-tagged steps."""
    text = (ref_assessment or "").strip()
    if not text:
        return []
    clauses = _split_into_atomic_clauses(text)
    if not clauses:
        clauses = [_clean_clause(text) or text]
    steps: List[Dict[str, str]] = []
    for idx, cl in enumerate(clauses[:max_steps]):
        steps.append({
            "step": cl,
            "facet": _classify_step_facet(cl, is_first=(idx == 0)),
        })
    return steps


def _strip_json_fences(text: str) -> str:
    stripped = (text or "").strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped, flags=re.IGNORECASE)
        stripped = re.sub(r"\s*```$", "", stripped)
    return stripped.strip()


def _parse_json_response(raw_text: str) -> Optional[Any]:
    """Parses strict or slightly malformed JSON emitted by the judge LLM."""
    cleaned = _strip_json_fences(raw_text)
    if not cleaned:
        return None
    for candidate in (cleaned,):
        try:
            return json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            pass

    try:
        import json_repair

        repaired = json_repair.loads(cleaned)
        if isinstance(repaired, (dict, list)) and repaired:
            return repaired
    except Exception:
        pass

    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = cleaned.find(open_ch)
        end = cleaned.rfind(close_ch)
        if start != -1 and end > start:
            snippet = cleaned[start : end + 1]
            try:
                return json.loads(snippet)
            except (json.JSONDecodeError, ValueError):
                continue
    return None


def _build_decomposition_prompt(
    ref_assessment: str,
    target_disease: str = "",
    clinical_label: str = "",
) -> List[Dict[str, str]]:
    sys_msg = (
        "You are an expert infectious disease clinician creating a diagnostic reasoning rubric. "
        "Decompose the reference clinical assessment into 3 to 8 concise, atomic clinical reasoning steps. "
        "Tag each step with exactly one facet from: diagnosis, evidence, differential, management. "
        "Output ONLY a valid raw JSON object with no markdown or extra commentary:\n"
        '{"steps": [{"step": "<concise atomic clinical fact>", "facet": "diagnosis|evidence|differential|management"}]}'
    )
    meta = []
    if target_disease:
        meta.append(f"Target Disease: {target_disease}")
    if clinical_label:
        meta.append(f"Ground Truth Label: {clinical_label}")
    header = ("\n".join(meta) + "\n\n") if meta else ""
    user_msg = (
        f"{header}Reference Assessment & Confirmation:\n{ref_assessment.strip()}\n\n"
        "Extract the essential clinical reasoning steps required to support this conclusion as JSON."
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}]


def _build_verdict_prompt(
    gold_steps: Sequence[Dict[str, str]],
    pred_assessment: str,
    target_disease: str = "",
    clinical_label: str = "",
) -> List[Dict[str, str]]:
    sys_msg = (
        "You are a strict medical evaluation judge measuring clinical reasoning recall. "
        "For EACH numbered ground-truth reasoning step, determine whether the model's clinical assessment "
        "covers it:\n"
        '- "COVERED": clearly stated or clinically equivalent (credit 1.0)\n'
        '- "PARTIAL": partially mentioned, vague, or incomplete (credit 0.5)\n'
        '- "MISSED": omitted, unsupported, or contradicted (credit 0.0)\n'
        "Output ONLY a valid raw JSON object with no markdown or extra commentary:\n"
        '{"verdicts": [{"index": 1, "status": "COVERED|PARTIAL|MISSED", "reason": "<brief note>"}]}'
    )
    numbered = "\n".join(
        f"{i}. [{s.get('facet', 'general')}] {s['step']}"
        for i, s in enumerate(gold_steps, 1)
    )
    meta = []
    if target_disease:
        meta.append(f"Target Disease: {target_disease}")
    if clinical_label:
        meta.append(f"Ground Truth Label: {clinical_label}")
    header = ("\n".join(meta) + "\n\n") if meta else ""
    user_msg = (
        f"{header}Ground-Truth Reasoning Steps:\n{numbered}\n\n"
        f"Model Generated Assessment & Confirmation:\n{pred_assessment.strip()}\n\n"
        "Return a verdict for every numbered step as JSON."
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}]


def _compute_case_result(
    step_records: List[Dict[str, Any]],
    backend: str,
) -> Dict[str, Any]:
    total = len(step_records)
    if total == 0:
        return {
            "reasoning_recall": 0.0,
            "strict_reasoning_recall": 0.0,
            "num_gold_steps": 0,
            "num_covered": 0,
            "num_partial": 0,
            "num_missed": 0,
            "facet_recall": {},
            "steps": [],
            "backend": backend,
        }

    num_covered = sum(1 for s in step_records if s["status"] == "COVERED")
    num_partial = sum(1 for s in step_records if s["status"] == "PARTIAL")
    num_missed = total - num_covered - num_partial
    weighted_sum = sum(float(s["score"]) for s in step_records)

    facet_scores: Dict[str, List[float]] = defaultdict(list)
    for s in step_records:
        facet_scores[s["facet"]].append(float(s["score"]))
    facet_recall = {
        facet: round(sum(vals) / len(vals), 4)
        for facet, vals in facet_scores.items()
        if vals
    }

    return {
        "reasoning_recall": round(weighted_sum / total, 4),
        "strict_reasoning_recall": round(num_covered / total, 4),
        "num_gold_steps": total,
        "num_covered": num_covered,
        "num_partial": num_partial,
        "num_missed": num_missed,
        "facet_recall": facet_recall,
        "steps": step_records,
        "backend": backend,
    }


def summarize_reasoning_recall(
    per_sample_results: Sequence[Dict[str, Any]],
    judge_stats: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Aggregates per-case Reasoning Recall dicts into a corpus summary."""
    n = len(per_sample_results)
    if n == 0:
        out: Dict[str, Any] = {
            "mean_reasoning_recall": 0.0,
            "mean_strict_reasoning_recall": 0.0,
            "avg_gold_steps": 0.0,
            "total_gold_steps": 0,
            "total_covered": 0,
            "total_partial": 0,
            "total_missed": 0,
            "facet_recall": {},
            "backend": "empty",
        }
        if judge_stats is not None:
            out["judge_stats"] = judge_stats
        return out

    total_steps = sum(int(r.get("num_gold_steps", 0)) for r in per_sample_results)
    total_cov = sum(int(r.get("num_covered", 0)) for r in per_sample_results)
    total_part = sum(int(r.get("num_partial", 0)) for r in per_sample_results)
    total_miss = sum(int(r.get("num_missed", 0)) for r in per_sample_results)

    facet_vals: Dict[str, List[float]] = defaultdict(list)
    backends: Counter = Counter()
    for r in per_sample_results:
        backends[str(r.get("backend") or "unknown")] += 1
        for facet, val in (r.get("facet_recall") or {}).items():
            facet_vals[facet].append(float(val))

    facet_summary = {
        facet: round(sum(facet_vals[facet]) / len(facet_vals[facet]), 4)
        for facet in REASONING_FACETS
        if facet in facet_vals and facet_vals[facet]
    }
    dominant_backend = backends.most_common(1)[0][0] if backends else "unknown"

    summary: Dict[str, Any] = {
        "mean_reasoning_recall": round(
            sum(float(r.get("reasoning_recall", 0.0)) for r in per_sample_results) / n, 4
        ),
        "mean_strict_reasoning_recall": round(
            sum(float(r.get("strict_reasoning_recall", 0.0)) for r in per_sample_results) / n, 4
        ),
        "avg_gold_steps": round(total_steps / n, 2),
        "total_gold_steps": total_steps,
        "total_covered": total_cov,
        "total_partial": total_part,
        "total_missed": total_miss,
        "facet_recall": facet_summary,
        "backend": dominant_backend,
    }
    if judge_stats is not None:
        summary["judge_stats"] = judge_stats
    return summary


class ReasoningRecallScorer:
    """Hybrid Reasoning Recall scorer (Qwen RAGAS judge or deterministic local matcher)."""

    def __init__(
        self,
        mode: str = "local",
        judge_model: str = DEFAULT_REASONING_RECALL_JUDGE_MODEL,
        cache_path: Optional[str] = None,
        use_4bit: bool = True,
        device: Optional[str] = None,
        allow_embeddings: bool = True,
        embedding_model: str = DEFAULT_REASONING_RECALL_EMBEDDING_MODEL,
        emb_covered_threshold: float = 0.65,
        emb_partial_threshold: float = 0.48,
        lex_covered_threshold: float = 0.55,
        lex_partial_threshold: float = 0.35,
    ) -> None:
        if mode not in ("local", "judge"):
            raise ValueError(f"Unsupported ReasoningRecallScorer mode: {mode!r} (expected 'local' or 'judge')")
        self.mode = mode
        self.judge_model = (judge_model or DEFAULT_REASONING_RECALL_JUDGE_MODEL).strip()
        self.cache_path = cache_path
        self.use_4bit = bool(use_4bit)
        self.device = device
        self.allow_embeddings = bool(allow_embeddings)
        self.embedding_model_name = embedding_model
        self.emb_covered_threshold = float(emb_covered_threshold)
        self.emb_partial_threshold = float(emb_partial_threshold)
        self.lex_covered_threshold = float(lex_covered_threshold)
        self.lex_partial_threshold = float(lex_partial_threshold)

        self._judge_hf_model: Any = None
        self._judge_tokenizer: Any = None
        self._embed_model: Any = None
        self._embed_load_attempted: bool = False

        self._gold_cache: Dict[str, List[Dict[str, str]]] = {}
        self._verdict_cache: Dict[str, List[Dict[str, Any]]] = {}

        self.gold_cache_hits = 0
        self.gold_judge_calls = 0
        self.verdict_cache_hits = 0
        self.verdict_judge_calls = 0
        self.fallback_count = 0

        self._load_disk_cache()

    def _load_disk_cache(self) -> None:
        if not self.cache_path or not os.path.isfile(self.cache_path):
            return
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    rec_type = rec.get("type")
                    key = rec.get("cache_key")
                    if not isinstance(key, str):
                        continue
                    if rec_type == "gold_steps" and isinstance(rec.get("steps"), list):
                        self._gold_cache[key] = rec["steps"]
                    elif rec_type == "verdict" and isinstance(rec.get("verdicts"), list):
                        self._verdict_cache[key] = rec["verdicts"]
        except OSError:
            pass

    def _append_disk_cache(self, payload: Dict[str, Any]) -> None:
        if not self.cache_path:
            return
        try:
            parent = os.path.dirname(os.path.abspath(self.cache_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(self.cache_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _get_embedder(self) -> Any:
        if not self.allow_embeddings:
            return None
        if self._embed_load_attempted:
            return self._embed_model
        self._embed_load_attempted = True
        try:
            from sentence_transformers import SentenceTransformer

            # Try local cache first so offline runs never hang on network lookups
            try:
                self._embed_model = SentenceTransformer(
                    self.embedding_model_name,
                    device="cpu",
                    local_files_only=True,
                )
            except TypeError:
                self._embed_model = SentenceTransformer(self.embedding_model_name, device="cpu")
        except Exception:
            self._embed_model = None
        return self._embed_model

    def _load_judge(self) -> Tuple[Any, Any]:
        if self._judge_hf_model is not None and self._judge_tokenizer is not None:
            return self._judge_hf_model, self._judge_tokenizer

        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        hf_token = load_hf_token(login_hub=False)
        resolved_device = self.device or ("cuda" if torch.cuda.is_available() else "cpu")
        use_quant = self.use_4bit and resolved_device == "cuda"
        mode_str = "4-bit NF4" if use_quant else ("bfloat16" if resolved_device == "cuda" else "float32")
        print(f">>> Loading Reasoning Recall Judge: {self.judge_model} ({mode_str})...", flush=True)

        tokenizer = AutoTokenizer.from_pretrained(self.judge_model, token=hf_token)
        if tokenizer.pad_token_id is None:
            tokenizer.pad_token_id = tokenizer.eos_token_id

        load_kwargs: Dict[str, Any] = {
            "token": hf_token,
            "device_map": {"": 0} if resolved_device == "cuda" else "cpu",
        }
        if use_quant:
            load_kwargs["quantization_config"] = build_4bit_bnb_config()
        else:
            load_kwargs["torch_dtype"] = torch.bfloat16 if resolved_device == "cuda" else torch.float32

        model = AutoModelForCausalLM.from_pretrained(self.judge_model, **load_kwargs)
        model.eval()
        self._judge_hf_model = model
        self._judge_tokenizer = tokenizer
        print(f"    Judge {self.judge_model} loaded successfully.", flush=True)
        return model, tokenizer

    def unload(self) -> None:
        """Releases judge and embedding models from memory/VRAM."""
        if self._judge_hf_model is not None or self._judge_tokenizer is not None:
            del self._judge_hf_model
            del self._judge_tokenizer
            self._judge_hf_model = None
            self._judge_tokenizer = None
        if self._embed_model is not None:
            del self._embed_model
            self._embed_model = None
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def _generate_judge_text(self, messages: List[Dict[str, str]], max_new_tokens: int = 768) -> str:
        """Runs deterministic greedy generation on the loaded judge LLM."""
        import torch

        model, tokenizer = self._load_judge()
        formatted = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        dev = model.device if hasattr(model, "device") else "cpu"
        inputs = tokenizer(formatted, return_tensors="pt").to(dev)
        with torch.no_grad():
            outputs = model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                do_sample=False,
                repetition_penalty=1.05,
                pad_token_id=tokenizer.eos_token_id,
            )
        return tokenizer.decode(
            outputs[0][inputs["input_ids"].shape[1] :], skip_special_tokens=True
        ).strip()

    def _decompose_gold_with_judge(
        self,
        ref_assessment: str,
        target_disease: str = "",
        clinical_label: str = "",
    ) -> Optional[List[Dict[str, str]]]:
        ref_clean = (ref_assessment or "").strip()
        if not ref_clean:
            return []
        cache_key = _sha256(f"gold_steps|{self.judge_model}|{ref_clean}")
        if cache_key in self._gold_cache:
            self.gold_cache_hits += 1
            return self._gold_cache[cache_key]

        msgs = _build_decomposition_prompt(ref_clean, target_disease, clinical_label)
        self.gold_judge_calls += 1
        try:
            raw = self._generate_judge_text(msgs, max_new_tokens=768)
        except Exception:
            return None

        parsed = _parse_json_response(raw)
        raw_steps = None
        if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
            raw_steps = parsed["steps"]
        elif isinstance(parsed, list):
            raw_steps = parsed
        if not raw_steps:
            return None

        clean_steps: List[Dict[str, str]] = []
        for idx, item in enumerate(raw_steps[:10]):
            if isinstance(item, dict):
                txt = str(item.get("step") or item.get("claim") or "").strip()
                facet = _normalize_facet(item.get("facet"))
                if txt and facet == "general":
                    facet = _classify_step_facet(txt, is_first=(idx == 0))
            elif isinstance(item, str):
                txt = item.strip()
                facet = _classify_step_facet(txt, is_first=(idx == 0))
            else:
                continue
            if _content_word_count(txt) >= 2:
                clean_steps.append({"step": txt, "facet": facet})

        if not clean_steps:
            return None

        self._gold_cache[cache_key] = clean_steps
        self._append_disk_cache({
            "type": "gold_steps",
            "cache_key": cache_key,
            "judge_model": self.judge_model,
            "steps": clean_steps,
        })
        return clean_steps

    def _judge_verdicts(
        self,
        gold_steps: List[Dict[str, str]],
        pred_assessment: str,
        target_disease: str = "",
        clinical_label: str = "",
    ) -> Optional[List[Dict[str, Any]]]:
        if not gold_steps:
            return []
        pred_clean = (pred_assessment or "").strip()
        if not pred_clean:
            return [
                {
                    "step": s["step"],
                    "facet": s["facet"],
                    "status": "MISSED",
                    "score": 0.0,
                    "reason": "Empty generated assessment",
                }
                for s in gold_steps
            ]

        steps_sig = json.dumps(gold_steps, sort_keys=True, ensure_ascii=False)
        cache_key = _sha256(f"verdict|{self.judge_model}|{steps_sig}|{pred_clean}")
        if cache_key in self._verdict_cache:
            self.verdict_cache_hits += 1
            return self._verdict_cache[cache_key]

        msgs = _build_verdict_prompt(gold_steps, pred_clean, target_disease, clinical_label)
        self.verdict_judge_calls += 1
        try:
            raw = self._generate_judge_text(msgs, max_new_tokens=1024)
        except Exception:
            return None

        parsed = _parse_json_response(raw)
        raw_verdicts = None
        if isinstance(parsed, dict) and isinstance(parsed.get("verdicts"), list):
            raw_verdicts = parsed["verdicts"]
        elif isinstance(parsed, list):
            raw_verdicts = parsed
        if not raw_verdicts:
            return None

        by_idx: Dict[int, Dict[str, Any]] = {}
        for pos, item in enumerate(raw_verdicts, 1):
            if not isinstance(item, dict):
                continue
            raw_idx = item.get("index", pos)
            try:
                idx_int = int(raw_idx)
            except (TypeError, ValueError):
                idx_int = pos
            status_raw = str(item.get("status") or item.get("verdict") or "").strip().upper()
            if status_raw in _VALID_STATUS_SCORES:
                status = status_raw
            elif status_raw in ("1", "TRUE", "YES", "ENTAILED", "FULL"):
                status = "COVERED"
            elif status_raw in ("0.5", "PARTIALLY"):
                status = "PARTIAL"
            else:
                status = "MISSED"
            by_idx[idx_int] = {
                "status": status,
                "score": _VALID_STATUS_SCORES[status],
                "reason": str(item.get("reason") or "").strip(),
            }

        if not by_idx:
            return None

        verdicts: List[Dict[str, Any]] = []
        for idx, step_obj in enumerate(gold_steps, 1):
            v = by_idx.get(idx, {"status": "MISSED", "score": 0.0, "reason": "No verdict returned"})
            verdicts.append({
                "step": step_obj["step"],
                "facet": step_obj["facet"],
                "status": v["status"],
                "score": v["score"],
                "reason": v["reason"],
            })

        self._verdict_cache[cache_key] = verdicts
        self._append_disk_cache({
            "type": "verdict",
            "cache_key": cache_key,
            "judge_model": self.judge_model,
            "verdicts": verdicts,
        })
        return verdicts

    def _score_case_local(
        self,
        pred_assessment: str,
        ref_assessment: str,
        gold_steps_override: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        gold_steps = gold_steps_override if gold_steps_override is not None else extract_local_reasoning_steps(ref_assessment)
        if not gold_steps:
            backend = f"local_embedding:{self.embedding_model_name}" if self._get_embedder() is not None else "local_lexical_fallback"
            return _compute_case_result([], backend=backend)

        pred_clean = (pred_assessment or "").strip()
        if not pred_clean:
            step_records = [
                {"step": s["step"], "facet": s["facet"], "status": "MISSED", "score": 0.0}
                for s in gold_steps
            ]
            backend = f"local_embedding:{self.embedding_model_name}" if self._get_embedder() is not None else "local_lexical_fallback"
            return _compute_case_result(step_records, backend=backend)

        pred_spans = _split_into_atomic_clauses(pred_clean)
        if pred_clean not in pred_spans:
            pred_spans.append(pred_clean)

        embedder = self._get_embedder()
        if embedder is not None:
            import numpy as np

            g_texts = [s["step"] for s in gold_steps]
            g_emb = np.asarray(embedder.encode(g_texts, normalize_embeddings=True, show_progress_bar=False))
            p_emb = np.asarray(embedder.encode(pred_spans, normalize_embeddings=True, show_progress_bar=False))
            sim_matrix = np.matmul(g_emb, p_emb.T)

            step_records: List[Dict[str, Any]] = []
            for idx, s in enumerate(gold_steps):
                best_sim = float(np.max(sim_matrix[idx]))
                if best_sim >= self.emb_covered_threshold:
                    status, score = "COVERED", 1.0
                elif best_sim >= self.emb_partial_threshold:
                    status, score = "PARTIAL", 0.5
                else:
                    status, score = "MISSED", 0.0
                step_records.append({
                    "step": s["step"],
                    "facet": s["facet"],
                    "status": status,
                    "score": score,
                    "similarity": round(best_sim, 4),
                })
            return _compute_case_result(step_records, backend=f"local_embedding:{self.embedding_model_name}")

        # Deterministic offline contextual character n-gram recall fallback
        step_records = []
        for s in gold_steps:
            best_rec = 0.0
            for span in pred_spans:
                _, r_list, _ = _contextual_char_ngram_scores([span], [s["step"]])
                if r_list[0] > best_rec:
                    best_rec = r_list[0]
            if best_rec >= self.lex_covered_threshold:
                status, score = "COVERED", 1.0
            elif best_rec >= self.lex_partial_threshold:
                status, score = "PARTIAL", 0.5
            else:
                status, score = "MISSED", 0.0
            step_records.append({
                "step": s["step"],
                "facet": s["facet"],
                "status": status,
                "score": score,
                "similarity": round(best_rec, 4),
            })
        return _compute_case_result(step_records, backend="local_lexical_fallback")

    def score_case(
        self,
        pred_assessment: str,
        ref_assessment: str,
        target_disease: str = "",
        clinical_label: str = "",
    ) -> Dict[str, Any]:
        """Scores a single case and returns step-level verdicts plus recall metrics."""
        if self.mode == "judge":
            gold_steps = self._decompose_gold_with_judge(
                ref_assessment,
                target_disease=target_disease,
                clinical_label=clinical_label,
            )
            if gold_steps is not None:
                verdicts = self._judge_verdicts(
                    gold_steps,
                    pred_assessment,
                    target_disease=target_disease,
                    clinical_label=clinical_label,
                )
                if verdicts is not None:
                    return _compute_case_result(verdicts, backend=f"judge:{self.judge_model}")
            self.fallback_count += 1
            res = self._score_case_local(pred_assessment, ref_assessment, gold_steps_override=gold_steps)
            res["backend"] = f"fallback:{res['backend']}"
            return res

        return self._score_case_local(pred_assessment, ref_assessment)

    def judge_stats(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "judge_model": self.judge_model if self.mode == "judge" else None,
            "gold_cache_hits": self.gold_cache_hits,
            "gold_judge_calls": self.gold_judge_calls,
            "verdict_cache_hits": self.verdict_cache_hits,
            "verdict_judge_calls": self.verdict_judge_calls,
            "fallback_count": self.fallback_count,
        }

    def score_batch(
        self,
        pred_assessments: Sequence[str],
        ref_assessments: Sequence[str],
        target_diseases: Optional[Sequence[str]] = None,
        clinical_labels: Optional[Sequence[str]] = None,
        progress_tag: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """Scores a batch of assessments and returns `(per_sample_list, aggregate_summary)`."""
        n = len(ref_assessments)
        t_diseases = list(target_diseases) if target_diseases is not None else [""] * n
        c_labels = list(clinical_labels) if clinical_labels is not None else [""] * n

        results: List[Dict[str, Any]] = []
        for idx, (pred, ref, dis, lbl) in enumerate(
            zip(pred_assessments, ref_assessments, t_diseases, c_labels), 1
        ):
            results.append(self.score_case(pred, ref, target_disease=dis, clinical_label=lbl))
            if self.mode == "judge" and (idx % 25 == 0 or idx == n):
                tag = f" [{progress_tag}]" if progress_tag else ""
                print(
                    f"    [Reasoning Recall Judge]{tag} {idx}/{n} | "
                    f"gold_calls={self.gold_judge_calls} gold_hits={self.gold_cache_hits} | "
                    f"verdict_calls={self.verdict_judge_calls} verdict_hits={self.verdict_cache_hits} | "
                    f"fallbacks={self.fallback_count}",
                    flush=True,
                )

        summary = summarize_reasoning_recall(results, judge_stats=self.judge_stats())
        return results, summary
