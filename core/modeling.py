"""Shared QLoRA quantization config, tokenizer/adapter helpers, and completion-only collator."""

import json
import os
import shutil
from typing import Any, List, Optional


class FallbackCompletionOnlyCollator:
    """
    Compatible fallback for `trl.DataCollatorForCompletionOnlyLM` when running
    on TRL >= 1.x or environments where TRL does not export it directly.
    Masks all prompt/context tokens with -100 so loss is computed strictly on
    the assistant completion.
    """

    def __init__(self, response_template: str, tokenizer: Any, **kwargs: Any):
        self.tokenizer = tokenizer
        self.response_template = response_template
        self.response_token_ids = tokenizer.encode(response_template, add_special_tokens=False)

    def __call__(self, examples: List[dict]) -> dict:
        pad_inputs = [
            {k: v for k, v in ex.items() if k != "labels"}
            for ex in examples
        ]
        batch = self.tokenizer.pad(pad_inputs, return_tensors="pt")
        labels = batch["input_ids"].clone()
        if "attention_mask" in batch:
            labels[batch["attention_mask"] == 0] = -100
        k = len(self.response_token_ids)
        for i in range(len(labels)):
            seq = batch["input_ids"][i].tolist()
            match_idx = -1
            for j in range(len(seq) - k + 1):
                if seq[j : j + k] == self.response_token_ids:
                    match_idx = j + k
                    break
            if match_idx != -1:
                labels[i, :match_idx] = -100
            else:
                labels[i, :] = -100
        batch["labels"] = labels
        return batch


def build_4bit_bnb_config() -> Any:
    """Constructs the canonical 4-bit NF4 BitsAndBytesConfig for QLoRA."""
    import torch
    from transformers import BitsAndBytesConfig

    compute_dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    return BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=compute_dtype,
        bnb_4bit_use_double_quant=True,
    )


def configure_pad_token(tokenizer: Any, model: Any = None, padding_side: str = "right") -> Any:
    """
    Configures `tokenizer.pad_token` safely without aliasing `eos_token` when a
    dedicated pad token exists in Llama-3 / MedGemma / Qwen vocabularies.
    """
    if getattr(tokenizer, "pad_token", None) is None:
        vocab = tokenizer.get_vocab() if hasattr(tokenizer, "get_vocab") else {}
        dedicated_candidates = (
            "<|finetune_right_pad_id|>",
            "<|reserved_special_token_0|>",
            "<pad>",
        )
        chosen = None
        for cand in dedicated_candidates:
            if cand in vocab:
                chosen = cand
                break
        if chosen is not None:
            tokenizer.pad_token = chosen
        else:
            tokenizer.pad_token = tokenizer.eos_token

    tokenizer.padding_side = padding_side
    if model is not None and hasattr(model, "config"):
        model.config.pad_token_id = tokenizer.pad_token_id
    return tokenizer


def get_eos_token_ids(tokenizer: Any) -> List[int]:
    """Returns EOS token IDs including `<|eot_id|>` when present in the tokenizer vocabulary."""
    eos_ids: List[int] = []
    base_eos = getattr(tokenizer, "eos_token_id", None)
    if isinstance(base_eos, int):
        eos_ids.append(base_eos)
    elif isinstance(base_eos, (list, tuple)):
        eos_ids.extend(int(x) for x in base_eos if x is not None)

    for special in ("<|eot_id|>", "<end_of_turn>"):
        try:
            tok_id = tokenizer.convert_tokens_to_ids(special)
            if isinstance(tok_id, int) and tok_id >= 0 and tok_id != getattr(tokenizer, "unk_token_id", None):
                if tok_id not in eos_ids:
                    eos_ids.append(tok_id)
        except Exception:
            pass
    return eos_ids


def resolve_base_model_name(
    adapter_path: Optional[str],
    explicit_base_model: Optional[str] = None,
    default_model: str = "meta-llama/Meta-Llama-3-8B-Instruct",
) -> str:
    """Resolves the base model ID from an explicit override or `adapter_config.json`."""
    if explicit_base_model and str(explicit_base_model).strip():
        return str(explicit_base_model).strip()
    if adapter_path:
        cfg_path = os.path.join(adapter_path, "adapter_config.json")
        if os.path.isfile(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                base_name = cfg.get("base_model_name_or_path")
                if base_name and str(base_name).strip():
                    return str(base_name).strip()
            except Exception:
                pass
    return default_model


def flatten_saved_adapter_dir(adapter_dir: str, preferred_names: tuple = ("default", "train", "policy")) -> None:
    """
    If PEFT saved adapter weights inside a named subdirectory (e.g. `final_adapter/default/`),
    moves `adapter_config.json` and `adapter_model.*` up into `adapter_dir` so standard
    `PeftModel.from_pretrained(base, adapter_dir)` works cleanly.
    """
    if not adapter_dir or not os.path.isdir(adapter_dir):
        return
    if os.path.isfile(os.path.join(adapter_dir, "adapter_config.json")):
        return

    for sub_name in preferred_names:
        sub_dir = os.path.join(adapter_dir, sub_name)
        if os.path.isfile(os.path.join(sub_dir, "adapter_config.json")):
            for fname in os.listdir(sub_dir):
                src = os.path.join(sub_dir, fname)
                dst = os.path.join(adapter_dir, fname)
                if os.path.exists(dst):
                    if os.path.isdir(dst):
                        shutil.rmtree(dst)
                    else:
                        os.remove(dst)
                shutil.move(src, dst)
            try:
                os.rmdir(sub_dir)
            except OSError:
                pass
            return
