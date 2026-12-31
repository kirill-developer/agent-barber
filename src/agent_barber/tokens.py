"""Deterministic token counting with optional tiktoken support."""
from __future__ import annotations

import re
from typing import Tuple

_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")

try:
    import tiktoken  # type: ignore

    _ENCODER = tiktoken.get_encoding("cl100k_base")
except Exception:
    _ENCODER = None


def is_exact_tokenizer() -> bool:
    """Return True when tiktoken cl100k_base is available."""
    return _ENCODER is not None


def count_tokens(text: str) -> Tuple[int, str]:
    """Count tokens using tiktoken if installed, else a deterministic calibrated heuristic."""
    if not text:
        return 0, "tiktoken" if _ENCODER is not None else "estimated"
    if _ENCODER is not None:
        return len(_ENCODER.encode(text)), "tiktoken"
    chunks = _TOKEN_PATTERN.findall(text)
    char_floor = max(1, round(len(text) / 3.8))
    # Words/symbols overestimate slightly on prose and underestimate dense JSON;
    # blending chunks with the char-length floor stays close to cl100k_base.
    heuristic = max(1, round((len(chunks) * 0.65) + (char_floor * 0.35)))
    return heuristic, "estimated"
