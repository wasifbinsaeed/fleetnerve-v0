"""PDF processing using pymupdf4llm with header/footer removal and optimization."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from utils.markdown_utils import (
    compress_whitespace,
    detect_repetitive_blocks,
    extract_headings,
    remove_page_numbers,
    remove_repetitive_content,
)
from utils.token_utils import count_tokens

try:
    import pymupdf4llm
    import fitz as _fitz
    _HAS_PYMUPDF4LLM = True
except ImportError:
    try:
        import fitz as _fitz          # type: ignore
        _HAS_PYMUPDF4LLM = False
    except ImportError as exc:
        raise ImportError(
            "PyMuPDF is required. Install with:\n"
            "  pip install pymupdf pymupdf4llm"
        ) from exc


class PDFProcessor:
    def __init__(self, optimization_level: str = "Medium"):
        self.optimization_level = optimization_level

    # ── public ────────────────────────────────────────────────────────────

    def process(self, file_bytes: bytes, filename: str) -> dict:
        """
        Process a PDF file.

        Returns:
          markdown      – cleaned, optimized markdown
          summary       – short table-of-contents + stats
          chunks        – always empty list (PDFs are not chunked)
          token_before  – token count of raw extracted text
          token_after   – token count of final markdown
          page_count    – number of pages in the document
        """
        raw_text   = self._extract_raw_text(file_bytes)
        token_before = count_tokens(raw_text)

        markdown = self._extract_markdown(file_bytes, filename)
        markdown = self._clean(markdown)
        markdown = self._optimize(markdown)

        token_after = count_tokens(markdown)
        headings    = extract_headings(markdown)
        summary     = self._build_summary(filename, headings, token_before, token_after, raw_text)
        page_count  = self._page_count(file_bytes)

        return {
            "markdown":     markdown,
            "summary":      summary,
            "chunks":       [],
            "token_before": token_before,
            "token_after":  token_after,
            "page_count":   page_count,
        }

    # ── extraction ────────────────────────────────────────────────────────

    def _extract_raw_text(self, file_bytes: bytes) -> str:
        doc = _fitz.open(stream=file_bytes, filetype="pdf")
        return "\n".join(page.get_text() for page in doc)

    def _page_count(self, file_bytes: bytes) -> int:
        doc = _fitz.open(stream=file_bytes, filetype="pdf")
        return doc.page_count

    def _extract_markdown(self, file_bytes: bytes, filename: str) -> str:
        if _HAS_PYMUPDF4LLM:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                tmp.write(file_bytes)
                tmp_path = tmp.name
            try:
                return pymupdf4llm.to_markdown(tmp_path)
            finally:
                Path(tmp_path).unlink(missing_ok=True)

        # Fallback: plain text extraction via fitz
        doc   = _fitz.open(stream=file_bytes, filetype="pdf")
        pages = [page.get_text("text") for page in doc if page.get_text("text").strip()]
        return "\n\n---\n\n".join(pages)

    # ── cleaning ──────────────────────────────────────────────────────────

    def _clean(self, text: str) -> str:
        # Detect likely headers/footers (lines repeated ≥ 3 times)
        repetitive = detect_repetitive_blocks(text, threshold=3)

        text = remove_page_numbers(text)
        text = remove_repetitive_content(text, repetitive)

        # Collapse blank-page separators left by pymupdf4llm
        text = re.sub(r"\n{2,}---\n{2,}---\n{2,}", "\n\n---\n\n", text)

        # Remove trailing whitespace on each line
        text = "\n".join(line.rstrip() for line in text.split("\n"))

        text = compress_whitespace(text)
        return text.strip()

    # ── optimization ──────────────────────────────────────────────────────

    def _optimize(self, text: str) -> str:
        if self.optimization_level == "Low":
            return text

        if self.optimization_level == "Medium":
            text = compress_whitespace(text)
            # Remove pure decorative horizontal rules (not semantic ---)
            text = re.sub(r"\n[-=_]{6,}\n", "\n", text)
            # Normalise bullets
            text = re.sub(r"^\s*[•·▪▸◆]\s+", "- ", text, flags=re.MULTILINE)
            return text

        # Aggressive
        text = compress_whitespace(text)
        text = re.sub(r"\n[-=_]{6,}\n", "\n", text)
        text = re.sub(r"^\s*[•·▪▸◆]\s+", "- ", text, flags=re.MULTILINE)
        text = self._truncate_tables(text, max_data_rows=5)
        return text

    def _truncate_tables(self, text: str, max_data_rows: int) -> str:
        lines       = text.split("\n")
        result      = []
        in_table    = False
        data_rows   = 0
        truncated   = False

        for line in lines:
            if line.startswith("|"):
                is_sep = bool(re.match(r"^\|[\s\-:|]+\|", line))
                if not in_table:
                    in_table, data_rows, truncated = True, 0, False

                if is_sep:
                    result.append(line)
                    data_rows = 0
                elif data_rows == 0:
                    # header row
                    result.append(line)
                    data_rows = 0  # separator not yet seen
                else:
                    data_rows += 1
                    if data_rows <= max_data_rows:
                        result.append(line)
                    elif not truncated:
                        result.append("| *...* | *table truncated (aggressive mode)* |")
                        truncated = True
            else:
                in_table = in_table and False
                data_rows, truncated = 0, False
                result.append(line)

        return "\n".join(result)

    # ── summary ───────────────────────────────────────────────────────────

    def _build_summary(
        self,
        filename: str,
        headings: list[str],
        token_before: int,
        token_after: int,
        raw_text: str,
    ) -> str:
        word_count = len(raw_text.split())
        reduction  = 0.0
        if token_before > 0:
            reduction = round((1 - token_after / token_before) * 100, 1)

        lines = [
            f"# Summary: {Path(filename).stem}",
            "",
            "## Document Overview",
            f"- **Source file:** {filename}",
            f"- **Approximate word count:** {word_count:,}",
            f"- **Tokens before processing:** {token_before:,}",
            f"- **Tokens after processing:** {token_after:,}",
            f"- **Token reduction:** {reduction}%",
            "",
        ]

        if headings:
            lines += ["## Table of Contents", ""]
            for h in headings[:60]:
                level  = len(h) - len(h.lstrip("#"))
                indent = "  " * (level - 1)
                title  = h.lstrip("#").strip()
                lines.append(f"{indent}- {title}")
            lines.append("")

        return "\n".join(lines)
