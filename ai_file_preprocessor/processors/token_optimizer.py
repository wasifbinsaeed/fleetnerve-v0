"""Token optimization — Low / Medium / Aggressive levels."""

from __future__ import annotations

import re

from utils.markdown_utils import compress_whitespace, remove_blank_sections
from utils.token_utils import count_tokens


class TokenOptimizer:
    def __init__(self, level: str = "Medium"):
        if level not in ("Low", "Medium", "Aggressive"):
            level = "Medium"
        self.level = level

    def optimize(self, text: str) -> str:
        if self.level == "Low":
            return self._low(text)
        if self.level == "Medium":
            return self._medium(text)
        return self._aggressive(text)

    # ── levels ────────────────────────────────────────────────────────────

    def _low(self, text: str) -> str:
        return compress_whitespace(text).strip()

    def _medium(self, text: str) -> str:
        text = compress_whitespace(text)
        text = remove_blank_sections(text)
        # Remove decorative horizontal rules (keep semantic ---)
        text = re.sub(r"\n[-*_]{4,}\n", "\n\n", text)
        # Normalise fancy bullets
        text = re.sub(r"^\s*[•·▪▸◆]\s+", "- ", text, flags=re.MULTILINE)
        return text.strip()

    def _aggressive(self, text: str) -> str:
        text = self._medium(text)
        text = self._truncate_tables(text,       max_rows=10)
        text = self._truncate_code_blocks(text,  max_lines=20)
        text = self._truncate_lists(text,        max_items=20)
        return compress_whitespace(text).strip()

    # ── helpers ───────────────────────────────────────────────────────────

    def _truncate_tables(self, text: str, max_rows: int) -> str:
        lines     = text.split("\n")
        result    = []
        in_table  = False
        data_rows = 0
        truncated = False

        for line in lines:
            if line.startswith("|"):
                is_sep = bool(re.match(r"^\|[\s\-:|]+\|", line))
                if not in_table:
                    in_table, data_rows, truncated = True, 0, False
                if is_sep:
                    result.append(line)
                    data_rows = 0
                elif data_rows == 0:
                    result.append(line)         # header row
                else:
                    data_rows += 1
                    if data_rows <= max_rows:
                        result.append(line)
                    elif not truncated:
                        result.append("| *...* | *table truncated for token efficiency* |")
                        truncated = True
            else:
                in_table, data_rows, truncated = False, 0, False
                result.append(line)

        return "\n".join(result)

    def _truncate_code_blocks(self, text: str, max_lines: int) -> str:
        lines     = text.split("\n")
        result    = []
        in_code   = False
        code_lns  = 0
        truncated = False

        for line in lines:
            if line.startswith("```"):
                in_code = not in_code
                if in_code:
                    code_lns, truncated = 0, False
                result.append(line)
            elif in_code:
                code_lns += 1
                if code_lns <= max_lines:
                    result.append(line)
                elif not truncated:
                    result.append("# ... code block truncated ...")
                    truncated = True
            else:
                result.append(line)

        return "\n".join(result)

    def _truncate_lists(self, text: str, max_items: int) -> str:
        lines     = text.split("\n")
        result    = []
        in_list   = False
        list_cnt  = 0
        truncated = False

        for line in lines:
            is_item = bool(re.match(r"^\s*[-*+]\s+|^\s*\d+\.\s+", line))
            if is_item:
                if not in_list:
                    in_list, list_cnt, truncated = True, 0, False
                list_cnt += 1
                if list_cnt <= max_items:
                    result.append(line)
                elif not truncated:
                    result.append("- *... list truncated ...*")
                    truncated = True
            else:
                in_list, list_cnt, truncated = False, 0, False
                result.append(line)

        return "\n".join(result)
