# AI File Preprocessor

Convert PDF and CSV files into optimised Markdown (`.md`) for LLM / AI-agent consumption.  
Minimises token usage while preserving essential structure and meaning.

---

## Features

| Feature | Detail |
|---|---|
| **PDF extraction** | pymupdf4llm — preserves headings, tables, lists |
| **CSV processing** | 5 modes including FleetNerve AI work-order mode |
| **Token counting** | tiktoken (cl100k\_base, GPT-4 / Claude compatible) |
| **Large files** | Polars + DuckDB handle files > 500 MB |
| **Optimisation levels** | Low / Medium / Aggressive token reduction |
| **Batch download** | ZIP of all output files |
| **In-app search** | Full-text search across extracted content |
| **macOS native** | POSIX paths, Apple Silicon compatible |

---

## Requirements

- macOS (Apple Silicon M1/M2/M3/M4 or Intel)
- Python 3.12 or later
- Internet access **only** during installation (`pip install`)

---

## Installation

Open **Terminal** and run:

```bash
# 1. Create the project folder
cd ~/Documents
mkdir -p AI_File_Preprocessor
cd AI_File_Preprocessor

# 2. Copy the ai_file_preprocessor/ folder here, then:
cd ai_file_preprocessor

# 3. Create virtual environment
python3 -m venv .venv

# 4. Activate it
source .venv/bin/activate

# 5. Upgrade pip
pip install --upgrade pip

# 6. Install dependencies
pip install -r requirements.txt
```

> **Apple Silicon note:** All packages in `requirements.txt` have native ARM wheels.  
> If you hit a build error, ensure your Command Line Tools are up to date:  
> `xcode-select --install`

---

## Running the App

```bash
# From the ai_file_preprocessor/ directory with .venv active:
streamlit run app.py
```

Then open **http://localhost:8501** in your browser.

---

## Double-Click Launcher (macOS)

Make the launcher executable once:

```bash
chmod +x launch_ai_file_preprocessor.command
```

After that, **double-click** `launch_ai_file_preprocessor.command` in Finder.  
It will open a Terminal window, activate the virtual environment, and start Streamlit automatically.

---

## Output Structure

Files are saved to `~/Documents/AI_File_Preprocessor/`:

```
~/Documents/AI_File_Preprocessor/
├── input/           ← place source files here (optional)
├── output/          ← generated .md and .json files
│   ├── report.md
│   ├── report_summary.md
│   ├── report_metadata.json
│   ├── data_chunk_0001.md
│   └── …
├── logs/            ← daily log files
└── app/             ← reserved
```

### metadata.json schema

```json
{
  "source_filename":       "data.csv",
  "source_file_type":      "CSV",
  "file_size_bytes":       1048576,
  "file_size_human":       "1.0 MB",
  "rows":                  50000,
  "columns":               18,
  "token_estimate_before": 250000,
  "token_estimate_after":  4800,
  "reduction_percentage":  98.1,
  "processing_mode":       "fleetnerve",
  "optimization_level":    "Medium",
  "processing_timestamp":  "2025-01-15T14:32:01.123456",
  "output_files":          ["data.md", "data_metadata.json"]
}
```

---

## CSV Processing Modes

### Mode 1 — Full Export
Entire CSV converted to a Markdown table.  
⚠️ Not recommended for files > 10 000 rows.

### Mode 2 — Schema + Sample
- Column names, data types, null counts
- First 50 rows as a Markdown table

### Mode 3 — AI Summary
- Row / column count
- Statistical summary (min, max, mean, std, median) for numeric columns
- Top categories for string columns
- Missing value report
- 10 sample rows

### Mode 4 — Chunked Export
- Splits CSV into N Markdown files of configurable row count
- Each chunk is independently downloadable

### Mode 5 — FleetNerve AI Mode ⭐
Purpose-built for **work-order / CMMS data**.

**Auto-detected columns:**

| Field | Column patterns detected |
|---|---|
| WO Number | `wo`, `wonum`, `work_order`, `wo_id` |
| Asset | `asset`, `equipment`, `tag_no` |
| Failure Description | `failure_desc`, `description`, `fault_desc` |
| Failure Type | `failure_type`, `fail_code` |
| Status | `status`, `wo_status` |
| Dates | `report_date`, `close_date`, `start_date` … |
| Location | `location`, `site`, `plant` |
| Priority | `priority`, `urgency`, `severity` |
| Classification | `classification`, `category` |
| MTBF / MTTR | `mtbf`, `mttr` |
| Delay / Downtime | `delay`, `downtime`, `outage_duration` |
| System / Subsystem | `system`, `subsystem` |

**Generated sections:**

1. **Executive Summary** — WO count, asset count, status breakdown, priority split
2. **Reliability Summary** — MTBF/MTTR stats, top assets by failure count
3. **Failure Pareto Summary** — Top 20 failure types with % and cumulative %
4. **Data Quality Summary** — Completeness %, missing values per column
5. **Classification Summary** — Breakdown by classification / category
6. **Delay / Operational Impact** — Total downtime, averages, top delayed assets
7. **AI-Ready Sample** — 10 rows with key columns only

**Typical token reduction: 90–99%** compared to sending the raw CSV.

---

## Token Optimisation Levels

| Level | What it does |
|---|---|
| **Low** | Whitespace compression only |
| **Medium** | Remove repetitive content, decorative rules, normalise bullets |
| **Aggressive** | Truncate long tables (>10 rows), long code blocks (>20 lines), long lists (>20 items) |

---

## Troubleshooting

### `python3: command not found`
Install Python 3.12+ from [python.org](https://www.python.org/downloads/) or via Homebrew:
```bash
brew install python@3.12
```

### `pip: command not found`
```bash
python3 -m pip install --upgrade pip
```

### Permission denied on `.command` file
```bash
chmod +x launch_ai_file_preprocessor.command
```
Then right-click → Open in Finder if macOS Gatekeeper blocks it.

### `streamlit: command not found`
Your virtual environment may not be active:
```bash
source .venv/bin/activate
streamlit run app.py
```

### Apple Silicon build errors (`pip install` fails)
```bash
# Update Xcode Command Line Tools
xcode-select --install

# Then retry
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
```

### PyMuPDF / pymupdf4llm import error
```bash
pip install --upgrade pymupdf pymupdf4llm
```

### DuckDB crash on very large file
DuckDB is used automatically for files > 500 MB.  
If it crashes, try increasing macOS swap space or process the file in Mode 2 (Schema + Sample) or Mode 4 (Chunked Export).

### Port 8501 already in use
```bash
streamlit run app.py --server.port 8502
```

---

## Project Structure

```
ai_file_preprocessor/
│
├── app.py                                ← Streamlit entry point
│
├── processors/
│   ├── __init__.py
│   ├── pdf_processor.py                  ← PDF → Markdown (pymupdf4llm)
│   ├── csv_processor.py                  ← CSV → Markdown (5 modes)
│   └── token_optimizer.py                ← Low / Medium / Aggressive
│
├── utils/
│   ├── __init__.py
│   ├── token_utils.py                    ← tiktoken counting
│   ├── markdown_utils.py                 ← cleaning helpers
│   └── file_utils.py                     ← I/O, ZIP, metadata
│
├── output/                               ← generated files (git-ignored)
│
├── requirements.txt
├── README.md
└── launch_ai_file_preprocessor.command   ← macOS double-click launcher
```

---

## Technology Stack

| Library | Purpose |
|---|---|
| `streamlit` | Web UI |
| `pymupdf` + `pymupdf4llm` | PDF extraction → Markdown |
| `polars` | Fast columnar CSV processing |
| `duckdb` | Streaming SQL on large CSVs |
| `pandas` | Fallback CSV parsing |
| `tiktoken` | Token counting (cl100k\_base) |
| `pathlib` | POSIX path handling |
| `zipfile` | In-memory ZIP creation |

---

## Licence

MIT
