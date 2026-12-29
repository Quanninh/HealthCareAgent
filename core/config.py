"""Canonical repository paths, model defaults, and environment token helpers."""

import os
from typing import Optional

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_SOAP_DIR = "sandbox_soap/workspace/core_positive_1500"
DEFAULT_DATA_DIR = os.path.join(REPO_ROOT, "dataset")
DEFAULT_TRAIN_FILE = os.path.join(DEFAULT_DATA_DIR, "train_sft.jsonl")
DEFAULT_TEST_FILE = os.path.join(DEFAULT_DATA_DIR, "test_benchmark.jsonl")
DEFAULT_KB_FILE = os.path.join(DEFAULT_DATA_DIR, "rag_knowledge_base.jsonl")
DEFAULT_MANIFEST_FILE = os.path.join(DEFAULT_DATA_DIR, "split_summary.json")

DEFAULT_BERTSCORE_MODEL = "microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext"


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
            candidate_paths.extend([
                os.path.join(REPO_ROOT, "finetune", ".env"),
                os.path.join(REPO_ROOT, ".env"),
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
