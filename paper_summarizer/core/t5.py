"""T5-small, run locally with Hugging Face transformers."""

from __future__ import annotations

import importlib.util
import re
import threading
from functools import lru_cache
from typing import Any

MODEL_NAME = "google-t5/t5-small"
PREFIX = "summarize: "
_BATCH_SIZE = 8

_load_lock = threading.Lock()
# One generation at a time: torch already uses every core for a single one.
_generate_lock = threading.Lock()


def is_installed() -> bool:
    """True when the optional `local` dependencies are present."""
    return all(importlib.util.find_spec(name) for name in ("torch", "transformers"))


class T5:
    """A T5 summarization model and its tokenizer."""

    def __init__(self, name: str) -> None:
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

        self._tokenizer: Any = AutoTokenizer.from_pretrained(name)
        self._model: Any = AutoModelForSeq2SeqLM.from_pretrained(name).eval()
        # T5 was trained on inputs of up to 512 tokens.
        self.max_input_tokens: int = min(self._tokenizer.model_max_length, 512)

    @property
    def text_limit(self) -> int:
        """Tokens left for the text once the prefix and the end marker are in."""
        return self.max_input_tokens - self.count(PREFIX) - 1

    def count(self, text: str) -> int:
        """Number of tokens the model sees for `text`."""
        # verbose=False: counting a whole paper is fine, only feeding it in is not.
        encoded = self._tokenizer(text, add_special_tokens=False, verbose=False)
        return len(encoded["input_ids"])

    def generate(self, texts: list[str], max_tokens: int) -> list[str]:
        """Summarize each text in at most `max_tokens` tokens."""
        import torch

        summaries: list[str] = []
        for start in range(0, len(texts), _BATCH_SIZE):
            batch = texts[start : start + _BATCH_SIZE]
            encoded = self._tokenizer(
                [PREFIX + text for text in batch], return_tensors="pt", padding=True
            )
            longest = encoded["input_ids"].shape[1]
            if longest > self.max_input_tokens:
                raise ValueError(
                    f"T5 takes {self.max_input_tokens} tokens but got {longest}"
                )
            shortest_text = int(encoded["attention_mask"].sum(dim=1).min())
            with _generate_lock, torch.inference_mode():
                output = self._model.generate(
                    **encoded,
                    max_new_tokens=max_tokens,
                    # Never ask for more words than half the text has.
                    min_new_tokens=min(max_tokens // 3, shortest_text // 2),
                    # The settings T5's authors ship for summarization.
                    num_beams=4,
                    no_repeat_ngram_size=3,
                    length_penalty=2.0,
                    early_stopping=True,
                    do_sample=False,
                )
            decoded = self._tokenizer.batch_decode(output, skip_special_tokens=True)
            summaries.extend(tidy(text) for text in decoded)
        return summaries


@lru_cache(maxsize=1)
def _load(name: str) -> T5:
    return T5(name)


def load() -> T5:
    """Return the model, loading it (and downloading it once) on first use."""
    if not is_installed():
        raise ValueError("Local models are not installed. Run: uv sync --extra local")
    with _load_lock:
        try:
            return _load(MODEL_NAME)
        except (ImportError, OSError, RuntimeError) as exc:
            raise ValueError(f"Failed to load {MODEL_NAME}: {exc}") from exc


def tidy(text: str) -> str:
    """Fix T5's spacing and lower-case sentence starts: "a . b" -> "A. B"."""
    text = re.sub(r"\s+([.,;:!?%)])", r"\1", text.strip())
    return re.sub(
        r"(^|[.!?]\s+)([a-z])", lambda match: match[1] + match[2].upper(), text
    )
