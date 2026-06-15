"""Token counting utilities using tiktoken (cl100k_base = GPT-4 / Claude compatible)."""

from __future__ import annotations

import tiktoken

_ENCODING_CACHE: dict[str, tiktoken.Encoding] = {}


def get_encoding(model: str = "cl100k_base") -> tiktoken.Encoding:
    if model not in _ENCODING_CACHE:
        try:
            _ENCODING_CACHE[model] = tiktoken.get_encoding(model)
        except Exception:
            _ENCODING_CACHE[model] = tiktoken.get_encoding("cl100k_base")
    return _ENCODING_CACHE[model]


def count_tokens(text: str, model: str = "cl100k_base") -> int:
    """Count tokens in text using tiktoken."""
    if not text:
        return 0
    enc = get_encoding(model)
    return len(enc.encode(text, disallowed_special=()))


def estimate_tokens_from_bytes(size_bytes: int) -> int:
    """Rough estimate: ~4 bytes per token for English prose."""
    return max(0, size_bytes // 4)


def format_token_count(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}K"
    return str(count)


def reduction_percentage(before: int, after: int) -> float:
    if before == 0:
        return 0.0
    return round((1 - after / before) * 100, 1)
