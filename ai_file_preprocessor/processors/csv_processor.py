"""CSV processing — 5 modes including FleetNerve AI Mode.

Backends:
  • Polars  — primary (fast, memory-efficient columnar)
  • DuckDB  — for very large files (streaming SQL over raw CSV)
  • Pandas  — fallback when Polars parse fails
"""

from __future__ import annotations

import io
import math
import re
import tempfile
from pathlib import Path
from typing import Optional

import duckdb
import pandas as pd
import polars as pl

from utils.token_utils import count_tokens
from utils.markdown_utils import compress_whitespace

# ── thresholds ────────────────────────────────────────────────────────────
LARGE_FILE_BYTES = 500 * 1024 * 1024   # 500 MB → use DuckDB backend
WARN_FULL_ROWS   = 10_000              # warn user before full export

# ── FleetNerve column-name patterns (regex, case-insensitive) ─────────────
_FN_PATTERNS: dict[str, str] = {
    "wo_number":           r"(wo[_\s-]?num|work[_\s-]?order([_\s-]?(num|no|id|number))?|wonum|wo[_\s-]?id)",
    "asset":               r"(asset([_\s-]?(num|no|id|number))?|equipment([_\s-]?(id|no))?|equip[_\s-]?id|tag[_\s-]?no)",
    "failure_description": r"(failure[_\s-]?desc|problem[_\s-]?desc?|fault[_\s-]?desc?|fail[_\s-]?desc|description)",
    "failure_type":        r"(failure[_\s-]?type|failuretype|fail[_\s-]?type|failure[_\s-]?code|fail[_\s-]?code)",
    "status":              r"^(status|wo[_\s-]?status|workorder[_\s-]?status|wo[_\s-]?state)$",
    "date":                r"(report[_\s-]?date|complet[_\s-]?date|start[_\s-]?date|end[_\s-]?date|created[_\s-]?date|close[_\s-]?date|open[_\s-]?date|date[_\s-]?created|date[_\s-]?closed|date[_\s-]?reported)",
    "location":            r"^(location|loc|site|plant|facility|area)$",
    "priority":            r"^(priority|priority[_\s-]?code|urgency|severity)$",
    "classification":      r"(classif|class[_\s-]?(code|type)?|^category$|^cat$)",
    "mtbf":                r"(mtbf|mean[_\s-]?time[_\s-]?between)",
    "mttr":                r"(mttr|mean[_\s-]?time[_\s-]?to[_\s-]?repair)",
    "delay":               r"(^delay$|downtime|outage[_\s-]?duration|time[_\s-]?down|delay[_\s-]?hours)",
    "system":              r"^(system|sys)$",
    "subsystem":           r"(sub[_\s-]?system|subsys)",
}

_NUMERIC_DTYPES = (
    pl.Int8, pl.Int16, pl.Int32, pl.Int64,
    pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64,
    pl.Float32, pl.Float64,
)
_STRING_DTYPES = (pl.Utf8, pl.String, pl.Categorical)


class CSVProcessor:
    def __init__(
        self,
        mode: str = "schema_sample",
        optimization_level: str = "Medium",
        chunk_size: int = 1_000,
    ):
        self.mode               = mode
        self.optimization_level = optimization_level
        self.chunk_size         = chunk_size

    # ── public ────────────────────────────────────────────────────────────

    def process(self, file_bytes: bytes, filename: str) -> dict:
        """Entry point — returns unified result dict."""
        file_size = len(file_bytes)

        # Token estimate from raw CSV bytes
        raw_text     = file_bytes.decode("utf-8", errors="replace")
        token_before = count_tokens(raw_text[:500_000])  # sample first 500 KB for speed
        if file_size > 500_000:
            token_before = int(token_before * (file_size / 500_000))

        if file_size >= LARGE_FILE_BYTES:
            result = self._process_large(file_bytes, filename)
        else:
            result = self._process_normal(file_bytes, filename)

        result["token_before"] = token_before
        return result

    # ── normal path (Polars) ──────────────────────────────────────────────

    def _process_normal(self, file_bytes: bytes, filename: str) -> dict:
        df = self._read_polars(file_bytes)
        rows, cols = df.shape
        markdown, summary, chunks = self._dispatch(df, filename)
        content_for_tokens = markdown or (chunks[0] if chunks else "")
        return {
            "markdown":    markdown,
            "summary":     summary,
            "chunks":      chunks,
            "token_before": 0,
            "token_after": count_tokens(content_for_tokens),
            "rows":        rows,
            "cols":        cols,
        }

    def _read_polars(self, file_bytes: bytes) -> pl.DataFrame:
        try:
            return pl.read_csv(
                io.BytesIO(file_bytes),
                infer_schema_length=10_000,
                ignore_errors=True,
            )
        except Exception:
            pdf = pd.read_csv(io.BytesIO(file_bytes), low_memory=False)
            return pl.from_pandas(pdf)

    def _dispatch(self, df: pl.DataFrame, filename: str) -> tuple[str, str, list[str]]:
        rows, _ = df.shape
        if self.mode == "full_export":
            warn = (
                f"> ⚠️ **Warning:** Full export of {rows:,} rows will produce a very large file.\n\n"
                if rows > WARN_FULL_ROWS
                else ""
            )
            md = warn + self._full_export(df)
            return md, md, []

        if self.mode == "schema_sample":
            md = self._schema_sample(df, filename)
            return md, md, []

        if self.mode == "ai_summary":
            md = self._ai_summary(df, filename)
            return md, md, []

        if self.mode == "chunked":
            chunks  = self._chunked_export(df)
            summary = (
                f"# Chunked Export: {filename}\n"
                f"- Total Rows: {rows:,}\n"
                f"- Chunk Size: {self.chunk_size:,}\n"
                f"- Total Chunks: {len(chunks)}\n"
            )
            return "", summary, chunks

        if self.mode == "fleetnerve":
            md = self._fleetnerve_mode(df, filename)
            return md, md, []

        md = self._schema_sample(df, filename)
        return md, md, []

    # ── large-file path (DuckDB) ──────────────────────────────────────────

    def _process_large(self, file_bytes: bytes, filename: str) -> dict:
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name

        try:
            conn      = duckdb.connect()
            table_ref = f"read_csv_auto('{tmp_path}', IGNORE_ERRORS=true)"

            rows = conn.execute(f"SELECT COUNT(*) FROM {table_ref}").fetchone()[0]
            cols = len(conn.execute(f"DESCRIBE SELECT * FROM {table_ref}").fetchall())
            sample_df = pl.read_csv(tmp_path, n_rows=50, ignore_errors=True)

            if self.mode == "full_export":
                warn = (
                    f"> ⚠️ **Warning:** Full export of {rows:,} rows — using schema+sample instead "
                    f"to protect token budget.\n\n"
                )
                md      = warn + self._schema_sample_duckdb(conn, table_ref, sample_df, rows, cols)
                summary = md
                chunks  = []
            elif self.mode == "schema_sample":
                md      = self._schema_sample_duckdb(conn, table_ref, sample_df, rows, cols)
                summary = md
                chunks  = []
            elif self.mode == "ai_summary":
                md      = self._ai_summary_duckdb(conn, table_ref, sample_df, rows, cols, filename)
                summary = md
                chunks  = []
            elif self.mode == "chunked":
                chunks  = self._chunked_duckdb(conn, table_ref, rows)
                summary = (
                    f"# Chunked Export: {filename}\n"
                    f"- Total Rows: {rows:,}\n"
                    f"- Chunk Size: {self.chunk_size:,}\n"
                    f"- Total Chunks: {len(chunks)}\n"
                )
                md      = ""
            elif self.mode == "fleetnerve":
                md      = self._fleetnerve_duckdb(conn, table_ref, sample_df, rows, filename)
                summary = md
                chunks  = []
            else:
                md      = self._schema_sample_duckdb(conn, table_ref, sample_df, rows, cols)
                summary = md
                chunks  = []
        finally:
            Path(tmp_path).unlink(missing_ok=True)

        content_for_tokens = md or (chunks[0] if chunks else "")
        return {
            "markdown":    md,
            "summary":     summary,
            "chunks":      chunks,
            "token_before": 0,
            "token_after": count_tokens(content_for_tokens),
            "rows":        rows,
            "cols":        cols,
        }

    # ── Mode 1: Full Export ───────────────────────────────────────────────

    def _full_export(self, df: pl.DataFrame) -> str:
        headers = df.columns
        lines   = [
            "| " + " | ".join(str(h) for h in headers) + " |",
            "| " + " | ".join("---" for _ in headers) + " |",
        ]
        for row in df.iter_rows():
            cells = [_cell(v) for v in row]
            lines.append("| " + " | ".join(cells) + " |")
        return "\n".join(lines)

    # ── Mode 2: Schema + Sample ───────────────────────────────────────────

    def _schema_sample(self, df: pl.DataFrame, filename: str) -> str:
        rows, cols = df.shape
        lines = [
            f"# Dataset: {Path(filename).stem}",
            "",
            "## Overview",
            f"- **Rows:** {rows:,}",
            f"- **Columns:** {cols}",
            "",
            "## Schema",
            "",
            "| Column | Data Type | Null Count | Null % |",
            "| --- | --- | --- | --- |",
        ]
        for col in df.columns:
            dtype      = str(df[col].dtype)
            null_count = df[col].null_count()
            null_pct   = f"{null_count / rows * 100:.1f}%" if rows > 0 else "0%"
            lines.append(f"| {col} | {dtype} | {null_count:,} | {null_pct} |")

        lines += ["", "## Sample Data (First 50 Rows)", ""]
        sample = df.head(50)
        lines += _df_to_md_table(sample)
        return "\n".join(lines)

    # ── Mode 3: AI Summary ────────────────────────────────────────────────

    def _ai_summary(self, df: pl.DataFrame, filename: str) -> str:
        rows, cols = df.shape
        lines = [
            f"# AI Summary: {Path(filename).stem}",
            "",
            "## Dataset Overview",
            f"- **Total Rows:** {rows:,}",
            f"- **Total Columns:** {cols}",
            "",
        ]

        # Missing values
        missing = [(c, df[c].null_count()) for c in df.columns if df[c].null_count() > 0]
        if missing:
            lines += ["## Missing Values", "", "| Column | Missing | % Missing |", "| --- | --- | --- |"]
            for col, nc in sorted(missing, key=lambda x: -x[1]):
                lines.append(f"| {col} | {nc:,} | {nc / rows * 100:.1f}% |")
            lines.append("")

        # Numeric statistics
        num_cols = [c for c in df.columns if df[c].dtype in _NUMERIC_DTYPES]
        if num_cols:
            lines += [
                "## Statistical Summary (Numeric)",
                "",
                "| Column | Min | Max | Mean | Std | Median |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
            for col in num_cols[:20]:
                s = df[col].drop_nulls()
                if len(s) == 0:
                    continue
                try:
                    lines.append(
                        f"| {col} | {s.min():.3g} | {s.max():.3g} | "
                        f"{s.mean():.3g} | {s.std():.3g} | {s.median():.3g} |"
                    )
                except Exception:
                    pass
            lines.append("")

        # Categorical top-values
        str_cols = [c for c in df.columns if df[c].dtype in _STRING_DTYPES]
        if str_cols:
            lines.append("## Top Categories")
            for col in str_cols[:10]:
                lines += ["", f"### {col}", "", "| Value | Count |", "| --- | --- |"]
                vc = df[col].value_counts(sort=True).head(10)
                for r in vc.iter_rows():
                    lines.append(f"| {str(r[0])[:60] if r[0] is not None else 'null'} | {r[1]:,} |")
            lines.append("")

        # Sample rows
        lines += ["## Sample Rows (First 10)", ""]
        lines += _df_to_md_table(df.head(10), max_cell=60)
        return "\n".join(lines)

    # ── Mode 4: Chunked Export ────────────────────────────────────────────

    def _chunked_export(self, df: pl.DataFrame) -> list[str]:
        total    = len(df)
        n_chunks = math.ceil(total / self.chunk_size)
        headers  = df.columns
        chunks   = []

        for i in range(n_chunks):
            start    = i * self.chunk_size
            end      = min(start + self.chunk_size, total)
            chunk_df = df.slice(start, end - start)

            lines = [
                f"# Data Chunk {i + 1} of {n_chunks}",
                f"*Rows {start + 1}–{end} of {total:,}*",
                "",
            ]
            lines += _df_to_md_table(chunk_df)
            chunks.append("\n".join(lines))

        return chunks

    # ── Mode 5: FleetNerve AI Mode ────────────────────────────────────────

    def _fleetnerve_mode(self, df: pl.DataFrame, filename: str) -> str:
        cols_map      = self._detect_fn_columns(df)
        detected_cnt  = sum(1 for v in cols_map.values() if v)
        rows, ncols   = df.shape

        lines = [
            "# FleetNerve AI Analysis Report",
            f"**Source:** {filename}",
            f"**Records Analyzed:** {rows:,}",
            f"**Columns:** {ncols} total — {detected_cnt} FleetNerve-relevant fields detected",
            "",
            "---",
            "",
        ]

        lines += self._fn_executive_summary(df, cols_map, rows)
        lines += self._fn_reliability_summary(df, cols_map)
        lines += self._fn_failure_pareto(df, cols_map)
        lines += self._fn_data_quality(df, cols_map, rows)
        lines += self._fn_classification_summary(df, cols_map)
        if cols_map.get("delay"):
            lines += self._fn_delay_summary(df, cols_map)
        lines += self._fn_ai_sample(df, cols_map)

        return "\n".join(lines)

    def _detect_fn_columns(self, df: pl.DataFrame) -> dict[str, Optional[str]]:
        col_lower = {c.lower(): c for c in df.columns}
        result: dict[str, Optional[str]] = {}
        for field, pattern in _FN_PATTERNS.items():
            result[field] = None
            for lower, orig in col_lower.items():
                if re.search(pattern, lower, re.IGNORECASE):
                    result[field] = orig
                    break
        return result

    def _fn_executive_summary(self, df: pl.DataFrame, c: dict, rows: int) -> list[str]:
        lines = ["## Executive Summary", ""]

        if c.get("wo_number"):
            lines.append(f"- **Total Work Orders:** {df[c['wo_number']].n_unique():,}")
        else:
            lines.append(f"- **Total Records:** {rows:,}")

        if c.get("asset"):
            lines.append(f"- **Unique Assets:** {df[c['asset']].n_unique():,}")

        if c.get("status"):
            vc = df[c["status"]].value_counts(sort=True)
            lines.append("- **Status Breakdown:**")
            for r in vc.iter_rows():
                val   = str(r[0]) if r[0] is not None else "Unknown"
                count = r[1]
                lines.append(f"  - {val}: {count:,} ({count / rows * 100:.1f}%)")

        if c.get("priority"):
            hi = df.filter(
                pl.col(c["priority"]).cast(pl.Utf8, strict=False)
                .str.to_uppercase()
                .is_in(["HIGH", "CRITICAL", "URGENT", "1", "P1", "EMERGENCY"])
            ).height
            lines.append(f"- **High-Priority WOs:** {hi:,}")

        if c.get("date"):
            date_col = df[c["date"]].cast(pl.Utf8, strict=False).drop_nulls()
            if len(date_col) > 0:
                lines.append(f"- **Date Column:** {c['date']} ({len(date_col):,} non-null)")

        lines.append("")
        return lines

    def _fn_reliability_summary(self, df: pl.DataFrame, c: dict) -> list[str]:
        lines = ["## Reliability Summary", ""]
        has_content = False

        for field, label in (("mtbf", "MTBF"), ("mttr", "MTTR")):
            col = c.get(field)
            if not col:
                continue
            try:
                s = df[col].cast(pl.Float64, strict=False).drop_nulls()
                if len(s):
                    lines += [
                        f"**{label} ({col}):**",
                        f"- Mean: {s.mean():.2f}",
                        f"- Min: {s.min():.2f}",
                        f"- Max: {s.max():.2f}",
                        "",
                    ]
                    has_content = True
            except Exception:
                pass

        if c.get("asset"):
            lines += [
                "**Top Assets by WO Count:**",
                "",
                f"| {c['asset']} | WO Count |",
                "| --- | --- |",
            ]
            vc = df[c["asset"]].value_counts(sort=True).head(10)
            for r in vc.iter_rows():
                lines.append(f"| {str(r[0])[:50] if r[0] else 'Unknown'} | {r[1]:,} |")
            lines.append("")
            has_content = True

        if not has_content:
            lines.append("*No MTBF, MTTR, or Asset columns detected.*")
            lines.append("")

        return lines

    def _fn_failure_pareto(self, df: pl.DataFrame, c: dict) -> list[str]:
        lines = ["## Failure Pareto Summary", ""]

        pareto_col = c.get("failure_type") or c.get("failure_description") or c.get("classification")
        if not pareto_col:
            lines += ["*No failure type or classification column detected.*", ""]
            return lines

        total = df.height
        vc    = df[pareto_col].value_counts(sort=True).head(20)

        lines += [
            f"**Column analysed: `{pareto_col}`**",
            "",
            "| Rank | Failure Type | Count | % | Cumulative % |",
            "| --- | --- | --- | --- | --- |",
        ]
        cumulative = 0.0
        for i, r in enumerate(vc.iter_rows(), 1):
            val        = str(r[0])[:80] if r[0] is not None else "Unknown"
            count      = r[1]
            pct        = count / total * 100
            cumulative += pct
            lines.append(f"| {i} | {val} | {count:,} | {pct:.1f}% | {cumulative:.1f}% |")

        lines.append("")
        return lines

    def _fn_data_quality(self, df: pl.DataFrame, c: dict, rows: int) -> list[str]:
        lines = ["## Data Quality Summary", ""]

        total_cells  = rows * df.width
        null_cells   = sum(df[col].null_count() for col in df.columns)
        completeness = (1 - null_cells / total_cells) * 100 if total_cells else 100

        lines += [
            f"- **Total Records:** {rows:,}",
            f"- **Total Columns:** {df.width}",
            f"- **Data Completeness:** {completeness:.1f}%",
            "",
        ]

        missing_cols = [(col, df[col].null_count()) for col in df.columns if df[col].null_count() > 0]
        if missing_cols:
            lines += ["**Columns with Missing Data:**", "", "| Column | Missing Count | % Missing |", "| --- | --- | --- |"]
            for col, nc in sorted(missing_cols, key=lambda x: -x[1]):
                lines.append(f"| {col} | {nc:,} | {nc / rows * 100:.1f}% |")
        else:
            lines.append("✅ No missing values detected across all columns.")

        lines.append("")
        return lines

    def _fn_classification_summary(self, df: pl.DataFrame, c: dict) -> list[str]:
        lines = ["## Classification Summary", ""]
        col   = c.get("classification")
        if not col:
            lines += ["*No classification column detected.*", ""]
            return lines

        total = df.height
        vc    = df[col].value_counts(sort=True).head(25)
        lines += ["| Classification | Count | % |", "| --- | --- | --- |"]
        for r in vc.iter_rows():
            val   = str(r[0])[:70] if r[0] is not None else "Unclassified"
            count = r[1]
            lines.append(f"| {val} | {count:,} | {count / total * 100:.1f}% |")

        lines.append("")
        return lines

    def _fn_delay_summary(self, df: pl.DataFrame, c: dict) -> list[str]:
        lines  = ["## Delay / Operational Impact Summary", ""]
        col    = c.get("delay")
        if not col:
            return lines

        try:
            s = df[col].cast(pl.Float64, strict=False).drop_nulls()
            if len(s) == 0:
                lines += ["*No delay data available.*", ""]
                return lines

            lines += [
                f"**Delay column:** `{col}`",
                f"- Total Downtime: {s.sum():.2f}",
                f"- Average Delay: {s.mean():.2f}",
                f"- Max Delay: {s.max():.2f}",
                f"- Median Delay: {s.median():.2f}",
                f"- Records with Delay > 0: {(s > 0).sum():,}",
                "",
            ]

            if c.get("asset"):
                agg = (
                    df.filter(pl.col(col).is_not_null())
                    .group_by(c["asset"])
                    .agg([
                        pl.col(col).cast(pl.Float64, strict=False).sum().alias("total"),
                        pl.col(col).cast(pl.Float64, strict=False).mean().alias("avg"),
                    ])
                    .sort("total", descending=True)
                    .head(10)
                )
                lines += [
                    "**Top Assets by Total Downtime:**",
                    "",
                    f"| {c['asset']} | Total Downtime | Avg Delay |",
                    "| --- | --- | --- |",
                ]
                for r in agg.iter_rows():
                    asset = str(r[0])[:50] if r[0] is not None else "Unknown"
                    tot   = r[1]
                    avg   = r[2]
                    if tot is not None and avg is not None:
                        lines.append(f"| {asset} | {tot:.2f} | {avg:.2f} |")
        except Exception as exc:
            lines += [f"*Could not analyse delay column: {exc}*", ""]

        lines.append("")
        return lines

    def _fn_ai_sample(self, df: pl.DataFrame, c: dict) -> list[str]:
        lines = ["## AI-Ready Data Sample", "*(Key columns — first 10 rows)*", ""]

        key_cols = [
            v for v in [
                c.get("wo_number"), c.get("asset"),   c.get("status"),
                c.get("failure_type"), c.get("priority"), c.get("location"),
                c.get("classification"), c.get("date"),
            ] if v
        ] or df.columns[:8]

        sample = df.select(key_cols).head(10)
        lines += _df_to_md_table(sample, max_cell=60)
        return lines

    # ── DuckDB-backed helpers (large files) ───────────────────────────────

    def _schema_sample_duckdb(
        self, conn, tref: str, sample: pl.DataFrame, rows: int, cols: int
    ) -> str:
        schema = conn.execute(f"DESCRIBE SELECT * FROM {tref}").fetchall()
        lines  = [
            "# Large Dataset: Schema + Sample",
            f"- **Total Rows:** {rows:,}",
            f"- **Total Columns:** {cols}",
            "",
            "## Schema",
            "",
            "| Column | Type |",
            "| --- | --- |",
        ]
        for r in schema:
            lines.append(f"| {r[0]} | {r[1]} |")
        lines += ["", "## Sample (First 50 Rows)", ""]
        lines += _df_to_md_table(sample)
        return "\n".join(lines)

    def _ai_summary_duckdb(
        self, conn, tref: str, sample: pl.DataFrame, rows: int, cols: int, filename: str
    ) -> str:
        schema = conn.execute(f"DESCRIBE SELECT * FROM {tref}").fetchall()
        lines  = [
            f"# AI Summary (Large File): {Path(filename).stem}",
            f"- **Total Rows:** {rows:,}",
            f"- **Total Columns:** {cols}",
            "",
            "## Schema",
            "",
            "| Column | Type |",
            "| --- | --- |",
        ]
        for r in schema:
            lines.append(f"| {r[0]} | {r[1]} |")
        lines += ["", "## Sample Rows", ""]
        lines += _df_to_md_table(sample.head(10), max_cell=60)
        return "\n".join(lines)

    def _chunked_duckdb(self, conn, tref: str, total_rows: int) -> list[str]:
        n_chunks = math.ceil(total_rows / self.chunk_size)
        chunks   = []
        for i in range(n_chunks):
            offset   = i * self.chunk_size
            end      = min(offset + self.chunk_size, total_rows)
            chunk_df = conn.execute(
                f"SELECT * FROM {tref} LIMIT {self.chunk_size} OFFSET {offset}"
            ).pl()
            lines = [
                f"# Data Chunk {i + 1} of {n_chunks}",
                f"*Rows {offset + 1}–{end} of {total_rows:,}*",
                "",
            ]
            lines += _df_to_md_table(chunk_df)
            chunks.append("\n".join(lines))
        return chunks

    def _fleetnerve_duckdb(
        self, conn, tref: str, sample: pl.DataFrame, rows: int, filename: str
    ) -> str:
        detected = self._detect_fn_columns(sample)
        dcnt     = sum(1 for v in detected.values() if v)
        ncols    = len(sample.columns)

        lines = [
            "# FleetNerve AI Analysis Report (Large File)",
            f"**Source:** {filename}",
            f"**Records Analyzed:** {rows:,}",
            f"**Columns:** {ncols} total — {dcnt} FleetNerve-relevant fields detected",
            "",
            "---",
            "",
            "## Executive Summary",
            f"- Total Records: {rows:,}",
            "",
        ]

        for field, col in detected.items():
            if not col or field not in ("status", "failure_type", "classification", "priority"):
                continue
            try:
                result = conn.execute(
                    f'SELECT "{col}", COUNT(*) as cnt FROM {tref} '
                    f'GROUP BY "{col}" ORDER BY cnt DESC LIMIT 10'
                ).fetchall()
                lines += [
                    f"## {field.replace('_', ' ').title()} Breakdown",
                    "",
                    f"| {col} | Count |",
                    "| --- | --- |",
                ]
                for r in result:
                    val = str(r[0])[:70] if r[0] is not None else "Unknown"
                    lines.append(f"| {val} | {r[1]:,} |")
                lines.append("")
            except Exception:
                pass

        lines += ["## AI-Ready Sample", ""]
        lines += _df_to_md_table(sample.head(10), max_cell=60)
        return "\n".join(lines)


# ── helpers ───────────────────────────────────────────────────────────────

def _cell(v, max_len: int = 120) -> str:
    s = str(v) if v is not None else ""
    s = s.replace("|", "\\|").replace("\n", " ").replace("\r", "")
    return s[:max_len]


def _df_to_md_table(df: pl.DataFrame, max_cell: int = 120) -> list[str]:
    if df.is_empty():
        return ["*No data.*"]
    headers = df.columns
    lines   = [
        "| " + " | ".join(str(h)[:60] for h in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in df.iter_rows():
        lines.append("| " + " | ".join(_cell(v, max_cell) for v in row) + " |")
    return lines
