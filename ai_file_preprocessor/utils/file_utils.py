"""File I/O utilities for AI File Preprocessor — macOS/POSIX only."""

from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional

# ── macOS default directories ──────────────────────────────────────────────
APP_BASE_DIR = Path.home() / "Documents" / "AI_File_Preprocessor"
INPUT_DIR    = APP_BASE_DIR / "input"
OUTPUT_DIR   = APP_BASE_DIR / "output"
LOGS_DIR     = APP_BASE_DIR / "logs"
APP_DIR      = APP_BASE_DIR / "app"


def setup_directories() -> dict[str, Path]:
    """Create ~/Documents/AI_File_Preprocessor/{input,output,logs,app}."""
    dirs = {
        "base":   APP_BASE_DIR,
        "input":  INPUT_DIR,
        "output": OUTPUT_DIR,
        "logs":   LOGS_DIR,
        "app":    APP_DIR,
    }
    for p in dirs.values():
        p.mkdir(parents=True, exist_ok=True)
    return dirs


def get_output_path(source_filename: str, suffix: str = "") -> Path:
    stem = Path(source_filename).stem
    name = f"{stem}{suffix}.md"
    return OUTPUT_DIR / name


def save_markdown(content: str, source_filename: str, suffix: str = "") -> Path:
    setup_directories()
    out = get_output_path(source_filename, suffix)
    out.write_text(content, encoding="utf-8")
    return out


def save_metadata(metadata: dict, source_filename: str) -> Path:
    setup_directories()
    stem = Path(source_filename).stem
    out = OUTPUT_DIR / f"{stem}_metadata.json"
    out.write_text(json.dumps(metadata, indent=2, default=str), encoding="utf-8")
    return out


def build_metadata(
    source_filename: str,
    file_type: str,
    file_size: int,
    token_before: int,
    token_after: int,
    mode: str,
    optimization_level: str,
    output_files: list[str],
    rows: Optional[int] = None,
    columns: Optional[int] = None,
) -> dict:
    reduction = 0.0
    if token_before > 0:
        reduction = round((1 - token_after / token_before) * 100, 1)

    meta: dict = {
        "source_filename":      source_filename,
        "source_file_type":     file_type,
        "file_size_bytes":      file_size,
        "file_size_human":      human_size(file_size),
        "token_estimate_before": token_before,
        "token_estimate_after":  token_after,
        "reduction_percentage":  reduction,
        "processing_mode":      mode,
        "optimization_level":   optimization_level,
        "processing_timestamp": datetime.now().isoformat(),
        "output_files":         output_files,
    }
    if rows is not None:
        meta["rows"] = rows
    if columns is not None:
        meta["columns"] = columns
    return meta


def create_zip_buffer(results: dict) -> bytes:
    """
    Pack all processed results into an in-memory ZIP.

    results schema:
      {source_filename: {markdown, summary, chunks, metadata}}
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for filename, data in results.items():
            stem = Path(filename).stem

            if data.get("markdown"):
                zf.writestr(f"{stem}.md", data["markdown"])

            if data.get("summary") and data.get("summary") != data.get("markdown"):
                zf.writestr(f"{stem}_summary.md", data["summary"])

            for i, chunk in enumerate(data.get("chunks") or [], 1):
                zf.writestr(f"{stem}_chunk_{i:04d}.md", chunk)

            if data.get("metadata"):
                zf.writestr(
                    f"{stem}_metadata.json",
                    json.dumps(data["metadata"], indent=2, default=str),
                )
    return buf.getvalue()


def human_size(size_bytes: int) -> str:
    value = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024:
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} PB"


def setup_logging() -> logging.Logger:
    setup_directories()
    log_path = LOGS_DIR / f"app_{datetime.now():%Y%m%d}.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_path, encoding="utf-8"),
            logging.StreamHandler(),
        ],
        force=True,
    )
    return logging.getLogger("ai_file_preprocessor")
