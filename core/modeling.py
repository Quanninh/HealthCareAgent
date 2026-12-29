"""Shared QLoRA quantization config and completion-only data collator."""

from typing import Any, List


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
