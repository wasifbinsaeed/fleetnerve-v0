"""AI File Preprocessor — Streamlit application.

Run:
    streamlit run app.py
"""

from __future__ import annotations

import io
import json
import traceback
from pathlib import Path

import streamlit as st

from processors.csv_processor import CSVProcessor
from processors.pdf_processor import PDFProcessor
from processors.token_optimizer import TokenOptimizer
from utils.file_utils import (
    build_metadata,
    create_zip_buffer,
    human_size,
    setup_directories,
)
from utils.markdown_utils import highlight_search, search_in_markdown
from utils.token_utils import (
    count_tokens,
    estimate_tokens_from_bytes,
    format_token_count,
    reduction_percentage,
)

# ── page config ───────────────────────────────────────────────────────────
st.set_page_config(
    page_title="AI File Preprocessor",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── CSS (dark-mode compatible) ────────────────────────────────────────────
st.markdown(
    """
<style>
/* ── metric cards ── */
[data-testid="metric-container"] {
    background: var(--secondary-background-color);
    border: 1px solid var(--secondary-background-color);
    border-radius: 8px;
    padding: 12px 16px;
}

/* ── section dividers ── */
.section-header {
    font-size: 0.75rem;
    font-weight: 600;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: #888;
    margin-top: 1.2rem;
    margin-bottom: 0.3rem;
}

/* ── file card ── */
.file-card {
    background: var(--secondary-background-color);
    border-radius: 10px;
    padding: 1rem 1.2rem;
    margin-bottom: 1rem;
    border-left: 3px solid #4CAF50;
}

/* ── status badges ── */
.badge-success { color: #4CAF50; font-weight: 700; }
.badge-warning { color: #FF9800; font-weight: 700; }
.badge-info    { color: #2196F3; font-weight: 700; }
</style>
""",
    unsafe_allow_html=True,
)

# ── session state initialisation ─────────────────────────────────────────
if "results" not in st.session_state:
    st.session_state.results: dict = {}   # filename → result dict


# ── sidebar ───────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("🤖 AI File Preprocessor")
    st.caption("Convert PDF & CSV → optimised Markdown for LLMs")

    st.markdown("---")
    st.markdown('<p class="section-header">🎚 Token Optimisation</p>', unsafe_allow_html=True)

    opt_level = st.select_slider(
        "Optimisation Level",
        options=["Low", "Medium", "Aggressive"],
        value="Medium",
        help=(
            "**Low** — preserve most content\n\n"
            "**Medium** — remove repetition, compress whitespace\n\n"
            "**Aggressive** — keep only summaries, schema, key stats, samples"
        ),
    )

    st.markdown("---")
    st.markdown('<p class="section-header">📊 CSV Processing Mode</p>', unsafe_allow_html=True)

    csv_mode_label = st.radio(
        "Mode",
        options=[
            "Mode 1 — Full Export",
            "Mode 2 — Schema + Sample",
            "Mode 3 — AI Summary",
            "Mode 4 — Chunked Export",
            "Mode 5 — FleetNerve AI",
        ],
        index=2,
        help=(
            "**Mode 1** — Entire CSV as Markdown table\n\n"
            "**Mode 2** — Schema, data types, null counts + first 50 rows\n\n"
            "**Mode 3** — Statistics, distinct values, top categories, samples\n\n"
            "**Mode 4** — Split into configurable chunks\n\n"
            "**Mode 5** — Work-order optimised: executive summary, Pareto, "
            "reliability, data-quality, delay impact (90–99% token reduction)"
        ),
    )

    chunk_size = 1_000
    if "Mode 4" in csv_mode_label:
        chunk_size = st.number_input(
            "Chunk Size (rows)", min_value=100, max_value=100_000, value=1_000, step=100
        )

    st.markdown("---")
    st.markdown('<p class="section-header">📂 Output Directory</p>', unsafe_allow_html=True)
    dirs = setup_directories()
    st.code(str(dirs["output"]), language=None)
    st.caption("Files are also available for download below.")

    st.markdown("---")
    st.markdown('<p class="section-header">ℹ️ Info</p>', unsafe_allow_html=True)
    st.caption(
        "Tokens estimated with **tiktoken** (cl100k\_base, GPT-4/Claude compatible).\n\n"
        "Large CSVs (>500 MB) are processed via **DuckDB** streaming."
    )

# ── mode key mapping ──────────────────────────────────────────────────────
_CSV_MODE_MAP = {
    "Mode 1 — Full Export":      "full_export",
    "Mode 2 — Schema + Sample":  "schema_sample",
    "Mode 3 — AI Summary":       "ai_summary",
    "Mode 4 — Chunked Export":   "chunked",
    "Mode 5 — FleetNerve AI":    "fleetnerve",
}
csv_mode_key = _CSV_MODE_MAP[csv_mode_label]


# ── main area ─────────────────────────────────────────────────────────────
st.title("🤖 AI File Preprocessor")
st.caption(
    "Convert PDF and CSV files into optimised Markdown (.md) for LLM / AI-agent consumption. "
    "Minimises token usage while preserving essential information."
)

tab_upload, tab_search, tab_batch = st.tabs(
    ["📁 Upload & Process", "🔍 Search & Preview", "📦 Batch Download"]
)

# ═══════════════════════════════════════════════════════════════════════════
# TAB 1 — UPLOAD & PROCESS
# ═══════════════════════════════════════════════════════════════════════════
with tab_upload:
    uploaded_files = st.file_uploader(
        "Drop PDF or CSV files here, or click to browse",
        type=["pdf", "csv"],
        accept_multiple_files=True,
        help="Multiple files supported. Large files handled with Polars + DuckDB.",
    )

    if not uploaded_files:
        st.info("⬆️  Upload one or more PDF or CSV files to get started.")
        st.markdown(
            """
**Supported formats:**
- **PDF** — reports, manuals, research papers, contracts
- **CSV** — datasets, exports, work-order logs, maintenance records
"""
        )
    else:
        # ── pre-processing summary table ──────────────────────────────────
        st.markdown("### Files Queued")
        cols_hdr = st.columns([3, 1, 1, 1])
        cols_hdr[0].markdown("**File**")
        cols_hdr[1].markdown("**Size**")
        cols_hdr[2].markdown("**Type**")
        cols_hdr[3].markdown("**Est. Tokens (raw)**")

        for uf in uploaded_files:
            ext          = Path(uf.name).suffix.lower()
            est_tokens   = estimate_tokens_from_bytes(uf.size)
            c0, c1, c2, c3 = st.columns([3, 1, 1, 1])
            c0.markdown(f"📄 `{uf.name}`")
            c1.markdown(human_size(uf.size))
            c2.markdown(ext.upper().lstrip("."))
            c3.markdown(f"~{format_token_count(est_tokens)}")

        st.markdown("---")

        # ── process button ────────────────────────────────────────────────
        if st.button("🚀 Process All Files", type="primary", use_container_width=True):
            progress_bar = st.progress(0, text="Starting…")
            status_box   = st.empty()

            n = len(uploaded_files)
            for idx, uf in enumerate(uploaded_files):
                progress_bar.progress((idx) / n, text=f"Processing {uf.name}…")
                status_box.info(f"⏳ Processing `{uf.name}`…")

                file_bytes = uf.read()
                ext        = Path(uf.name).suffix.lower()

                try:
                    if ext == ".pdf":
                        processor = PDFProcessor(optimization_level=opt_level)
                        result    = processor.process(file_bytes, uf.name)
                        mode_used = "pdf_extraction"
                    else:
                        processor = CSVProcessor(
                            mode=csv_mode_key,
                            optimization_level=opt_level,
                            chunk_size=chunk_size,
                        )
                        result = processor.process(file_bytes, uf.name)
                        mode_used = csv_mode_key

                    # Apply token optimiser to final markdown
                    optimiser = TokenOptimizer(level=opt_level)
                    if result.get("markdown"):
                        result["markdown"] = optimiser.optimize(result["markdown"])
                    if result.get("summary") and result.get("summary") != result.get("markdown"):
                        result["summary"] = optimiser.optimize(result["summary"])

                    token_before = result.get("token_before", 0)
                    token_after  = result.get("token_after",  0)

                    # Build metadata
                    output_files_created = []
                    if result.get("markdown"):
                        output_files_created.append(f"{Path(uf.name).stem}.md")
                    if result.get("summary") and result.get("summary") != result.get("markdown"):
                        output_files_created.append(f"{Path(uf.name).stem}_summary.md")
                    for i in range(len(result.get("chunks") or [])):
                        output_files_created.append(f"{Path(uf.name).stem}_chunk_{i + 1:04d}.md")
                    output_files_created.append(f"{Path(uf.name).stem}_metadata.json")

                    meta = build_metadata(
                        source_filename    = uf.name,
                        file_type          = ext.lstrip(".").upper(),
                        file_size          = uf.size,
                        token_before       = token_before,
                        token_after        = token_after,
                        mode               = mode_used,
                        optimization_level = opt_level,
                        output_files       = output_files_created,
                        rows               = result.get("rows"),
                        columns            = result.get("cols"),
                    )
                    result["metadata"] = meta

                    st.session_state.results[uf.name] = result

                except Exception:
                    st.session_state.results[uf.name] = {
                        "error": traceback.format_exc(),
                        "markdown": "",
                        "summary": "",
                        "chunks": [],
                        "metadata": {},
                        "token_before": 0,
                        "token_after": 0,
                    }

                progress_bar.progress((idx + 1) / n, text=f"Done: {uf.name}")

            status_box.success(f"✅ Processed {n} file(s).")
            progress_bar.progress(1.0, text="All files processed.")

        # ── results ───────────────────────────────────────────────────────
        if st.session_state.results:
            st.markdown("---")
            st.markdown("### Results")

            for filename, res in st.session_state.results.items():
                ext = Path(filename).suffix.lower()

                with st.expander(f"📄 {filename}", expanded=True):
                    if res.get("error"):
                        st.error(f"Processing failed:\n```\n{res['error']}\n```")
                        continue

                    tb = res.get("token_before", 0)
                    ta = res.get("token_after",  0)
                    red = reduction_percentage(tb, ta)

                    # Metrics row
                    m1, m2, m3, m4 = st.columns(4)
                    m1.metric("Tokens (before)", format_token_count(tb))
                    m2.metric(
                        "Tokens (after)",
                        format_token_count(ta),
                        delta=f"-{format_token_count(tb - ta)}" if tb > ta else None,
                        delta_color="inverse",
                    )
                    m3.metric("Reduction", f"{red}%")
                    if ext == ".pdf":
                        m4.metric("Pages", res.get("page_count", "–"))
                    else:
                        rows = res.get("rows")
                        cols = res.get("cols")
                        m4.metric("Rows × Cols", f"{rows:,} × {cols}" if rows else "–")

                    # Download buttons
                    st.markdown("**Downloads:**")
                    dl_cols = st.columns(4)
                    col_idx = 0

                    if res.get("markdown"):
                        dl_cols[col_idx % 4].download_button(
                            label="⬇️ Main .md",
                            data=res["markdown"].encode("utf-8"),
                            file_name=f"{Path(filename).stem}.md",
                            mime="text/markdown",
                            key=f"dl_main_{filename}",
                        )
                        col_idx += 1

                    if res.get("summary") and res.get("summary") != res.get("markdown"):
                        dl_cols[col_idx % 4].download_button(
                            label="⬇️ Summary .md",
                            data=res["summary"].encode("utf-8"),
                            file_name=f"{Path(filename).stem}_summary.md",
                            mime="text/markdown",
                            key=f"dl_summary_{filename}",
                        )
                        col_idx += 1

                    for i, chunk in enumerate(res.get("chunks") or [], 1):
                        if col_idx < 4:
                            dl_cols[col_idx % 4].download_button(
                                label=f"⬇️ Chunk {i}",
                                data=chunk.encode("utf-8"),
                                file_name=f"{Path(filename).stem}_chunk_{i:04d}.md",
                                mime="text/markdown",
                                key=f"dl_chunk_{filename}_{i}",
                            )
                            col_idx += 1

                    if res.get("metadata"):
                        dl_cols[col_idx % 4].download_button(
                            label="⬇️ metadata.json",
                            data=json.dumps(res["metadata"], indent=2, default=str).encode("utf-8"),
                            file_name=f"{Path(filename).stem}_metadata.json",
                            mime="application/json",
                            key=f"dl_meta_{filename}",
                        )

                    # Markdown preview (collapsible)
                    preview_md = res.get("markdown") or res.get("summary") or (
                        res["chunks"][0] if res.get("chunks") else ""
                    )
                    if preview_md:
                        with st.expander("👁 Preview Markdown", expanded=False):
                            st.markdown(preview_md[:15_000])   # cap preview at 15 K chars
                            if len(preview_md) > 15_000:
                                st.caption(
                                    f"*Preview truncated — full file is {len(preview_md):,} chars. "
                                    "Download to see everything.*"
                                )


# ═══════════════════════════════════════════════════════════════════════════
# TAB 2 — SEARCH & PREVIEW
# ═══════════════════════════════════════════════════════════════════════════
with tab_search:
    if not st.session_state.results:
        st.info("Process files in the **Upload & Process** tab first.")
    else:
        query = st.text_input(
            "🔍 Search within all extracted content",
            placeholder="e.g. pump failure, column name, section heading …",
        )

        file_filter = st.multiselect(
            "Filter by file",
            options=list(st.session_state.results.keys()),
            default=list(st.session_state.results.keys()),
        )

        if query:
            found_any = False
            for filename in file_filter:
                res = st.session_state.results.get(filename, {})

                # Collect all text bodies for this file
                bodies: dict[str, str] = {}
                if res.get("markdown"):
                    bodies["Main"] = res["markdown"]
                if res.get("summary") and res.get("summary") != res.get("markdown"):
                    bodies["Summary"] = res["summary"]
                for i, chunk in enumerate(res.get("chunks") or [], 1):
                    bodies[f"Chunk {i}"] = chunk

                for body_name, body in bodies.items():
                    hits = search_in_markdown(body, query)
                    if hits:
                        found_any = True
                        st.markdown(
                            f"**{filename}** › {body_name} — "
                            f"**{len(hits)} match(es)**"
                        )
                        for line_no, line in hits[:30]:
                            highlighted = highlight_search(line, query)
                            st.markdown(
                                f"<small>Line {line_no}:</small> {highlighted}",
                                unsafe_allow_html=True,
                            )
                        if len(hits) > 30:
                            st.caption(f"…and {len(hits) - 30} more matches.")
                        st.markdown("---")

            if not found_any:
                st.warning(f"No matches for **{query}** in the selected files.")

        else:
            # Browse mode — select a file and body section to preview
            sel_file = st.selectbox("Select file to preview", options=file_filter)
            if sel_file:
                res = st.session_state.results[sel_file]
                bodies = {}
                if res.get("markdown"):
                    bodies["Main Markdown"] = res["markdown"]
                if res.get("summary") and res.get("summary") != res.get("markdown"):
                    bodies["Summary"] = res["summary"]
                for i, chunk in enumerate(res.get("chunks") or [], 1):
                    bodies[f"Chunk {i}"] = chunk

                if bodies:
                    sel_body = st.selectbox("Select section", options=list(bodies.keys()))
                    content  = bodies[sel_body]
                    st.markdown(content[:20_000])
                    if len(content) > 20_000:
                        st.caption("*Preview truncated — download the file for full content.*")
                else:
                    st.info("No content available for this file.")


# ═══════════════════════════════════════════════════════════════════════════
# TAB 3 — BATCH DOWNLOAD
# ═══════════════════════════════════════════════════════════════════════════
with tab_batch:
    if not st.session_state.results:
        st.info("Process files in the **Upload & Process** tab first.")
    else:
        st.markdown("### Batch Summary")

        processed = {k: v for k, v in st.session_state.results.items() if not v.get("error")}
        failed    = {k: v for k, v in st.session_state.results.items() if v.get("error")}

        c1, c2, c3 = st.columns(3)
        c1.metric("Files Processed", len(processed))
        c2.metric("Files Failed",    len(failed))
        total_before = sum(v.get("token_before", 0) for v in processed.values())
        total_after  = sum(v.get("token_after",  0) for v in processed.values())
        c3.metric(
            "Total Token Reduction",
            f"{reduction_percentage(total_before, total_after)}%",
            delta=f"-{format_token_count(total_before - total_after)} tokens",
            delta_color="inverse",
        )

        st.markdown("---")

        # Per-file summary table
        st.markdown("### Per-File Summary")
        rows_data = []
        for filename, res in processed.items():
            tb  = res.get("token_before", 0)
            ta  = res.get("token_after",  0)
            red = reduction_percentage(tb, ta)
            meta = res.get("metadata", {})
            rows_data.append({
                "File":            filename,
                "Size":            human_size(meta.get("file_size_bytes", 0)),
                "Mode":            meta.get("processing_mode", "–"),
                "Tokens Before":   format_token_count(tb),
                "Tokens After":    format_token_count(ta),
                "Reduction":       f"{red}%",
                "Rows":            f"{meta.get('rows', '–'):,}" if isinstance(meta.get("rows"), int) else "–",
            })

        st.dataframe(rows_data, use_container_width=True)

        st.markdown("---")
        st.markdown("### Download All")

        zip_bytes = create_zip_buffer(processed)
        st.download_button(
            label="📦 Download all_outputs.zip",
            data=zip_bytes,
            file_name="all_outputs.zip",
            mime="application/zip",
            use_container_width=True,
            type="primary",
        )
        st.caption(
            f"ZIP contains all `.md` files, chunk files, and `_metadata.json` files "
            f"for {len(processed)} processed file(s)."
        )

        if failed:
            st.markdown("---")
            st.markdown("### Failed Files")
            for filename, res in failed.items():
                with st.expander(f"❌ {filename}"):
                    st.error(res.get("error", "Unknown error"))

        # Clear session button
        st.markdown("---")
        if st.button("🗑 Clear All Results", help="Remove all processed results from memory"):
            st.session_state.results = {}
            st.rerun()
