"""Canonical repository paths, model defaults, and environment token helpers."""

import os
from typing import Optional

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_SOAP_DIR = "sandbox_soap/workspace/core_positive_1500"
DEFAULT_DATA_DIR = os.path.join(REPO_ROOT, "dataset")
DEFAULT_TRAIN_FILE = os.path.join(DEFAULT_DATA_DIR, "finetune.jsonl")
DEFAULT_TEST_FILE = os.path.join(DEFAULT_DATA_DIR, "test.jsonl")
DEFAULT_KB_FILE = os.path.join(DEFAULT_DATA_DIR, "rag.jsonl")
DEFAULT_PROMPT_SCHEMA_FILE = os.path.join(
    DEFAULT_DATA_DIR, "original_dataset", "student_prompt_and_schema.json"
)
DEFAULT_MANIFEST_FILE = os.path.join(DEFAULT_DATA_DIR, "split_summary.json")

DEFAULT_BERTSCORE_MODEL = "microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_LLM_JUDGE_MODEL = "openai/gpt-4.1-mini"
DEFAULT_JUDGE_MAX_USD = 3.0


def _read_env_var_from_files(var_names: tuple, candidate_paths: list) -> Optional[str]:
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
                    if key in var_names and val:
                        return val
        except OSError:
            continue
    return None


def load_openrouter_api_key(env_path: Optional[str] = None) -> Optional[str]:
    """
    Loads OPENROUTER_API_KEY from environment variables or a local .env file
    (checking explicit env_path, repo `.env`, `RLHF/.env`, and `finetune/.env`),
    and sets `os.environ["OPENROUTER_API_KEY"]` if found.
    """
    api_key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if api_key:
        return api_key

    candidate_paths = (
        [env_path]
        if env_path
        else [
            os.path.join(REPO_ROOT, ".env"),
            os.path.join(REPO_ROOT, "RLHF", ".env"),
            os.path.join(REPO_ROOT, "finetune", ".env"),
        ]
    )
    api_key = _read_env_var_from_files(("OPENROUTER_API_KEY",), candidate_paths)
    if api_key:
        os.environ.setdefault("OPENROUTER_API_KEY", api_key)
        return api_key
    return None


def load_hf_token(env_path: Optional[str] = None, login_hub: bool = False) -> Optional[str]:
    """
    Loads HF_TOKEN from environment variables or a local .env file (checking
    `finetune/.env` and repo `.env`), sets `os.environ["HF_TOKEN"]` if found,
    and optionally authenticates with `huggingface_hub.login`.
    """
    token = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or "").strip()

    if not token:
        candidate_paths = (
            [env_path]
            if env_path
            else [
                os.path.join(REPO_ROOT, "finetune", ".env"),
                os.path.join(REPO_ROOT, ".env"),
            ]
        )
        token = _read_env_var_from_files(("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"), candidate_paths) or ""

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
