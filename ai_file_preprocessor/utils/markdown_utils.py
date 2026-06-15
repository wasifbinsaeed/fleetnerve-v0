"""Markdown cleaning and manipulation utilities."""

from __future__ import annotations

import re
from collections import Counter


def remove_page_numbers(text: str) -> str:
    """Remove common page number line patterns."""
    patterns = [
        r"^\s*[-–—]\s*\d+\s*[-–—]\s*$",
        r"^\s*Page\s+\d+\s+of\s+\d+\s*$",
        r"^\s*\d+\s*$",
        r"^\s*\[\s*\d+\s*\]\s*$",
        r"^\s*-\s*\d+\s*-\s*$",
    ]
    lines = text.split("\n")
    cleaned = []
    for line in lines:
        if not any(re.match(p, line, re.IGNORECASE) for p in patterns):
            cleaned.append(line)
    return "\n".join(cleaned)


def detect_repetitive_blocks(text: str, threshold: int = 3) -> list[str]:
    """Return lines that appear >= threshold times (likely headers/footers)."""
    lines = [ln.strip() for ln in text.split("\n") if len(ln.strip()) > 5]
    counts = Counter(lines)
    return [line for line, count in counts.items() if count >= threshold]


def remove_repetitive_content(text: str, repetitive: list[str]) -> str:
    """Remove all but the first occurrence of each known repetitive line."""
    if not repetitive:
        return text
    rep_set = set(repetitive)
    seen: set[str] = set()
    result = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped in rep_set:
            if stripped not in seen:
                seen.add(stripped)
                result.append(line)
        else:
            result.append(line)
    return "\n".join(result)


def compress_whitespace(text: str) -> str:
    """Collapse 3+ consecutive blank lines into 2."""
    return re.sub(r"\n{3,}", "\n\n", text)


def remove_blank_sections(text: str) -> str:
    """Remove lines that are purely decorative (long dash/equals sequences)."""
    lines = text.split("\n")
    return "\n".join(
        line for line in lines if not re.match(r"^\s*[-=_*]{4,}\s*$", line)
    )


def extract_headings(text: str) -> list[str]:
    """Return all markdown heading lines."""
    return [
        line.strip()
        for line in text.split("\n")
        if re.match(r"^#{1,6}\s+", line)
    ]


def search_in_markdown(text: str, query: str) -> list[tuple[int, str]]:
    """Return (line_number, line) pairs matching query (case-insensitive)."""
    return [
        (i, line)
        for i, line in enumerate(text.split("\n"), 1)
        if query.lower() in line.lower()
    ]


def highlight_search(line: str, query: str) -> str:
    """Wrap query matches with ** bold markers."""
    return re.compile(re.escape(query), re.IGNORECASE).sub(
        lambda m: f"**{m.group()}**", line
    )
