#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# AI File Preprocessor — macOS double-click launcher
#
# Place this file in the same folder as app.py.
# Make it executable:   chmod +x launch_ai_file_preprocessor.command
# Then double-click it in Finder to launch the app.
# ─────────────────────────────────────────────────────────────────────────────

set -euo pipefail

# Resolve the directory this .command file lives in
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "────────────────────────────────────────"
echo "  AI File Preprocessor"
echo "  $(date)"
echo "  Working directory: $SCRIPT_DIR"
echo "────────────────────────────────────────"

# ── activate virtual environment ─────────────────────────────────────────────
VENV_PATH="$SCRIPT_DIR/.venv"
if [ ! -d "$VENV_PATH" ]; then
    echo ""
    echo "❌  Virtual environment not found at: $VENV_PATH"
    echo ""
    echo "Please run the installation steps first:"
    echo ""
    echo "  cd \"$SCRIPT_DIR\""
    echo "  python3 -m venv .venv"
    echo "  source .venv/bin/activate"
    echo "  pip install --upgrade pip"
    echo "  pip install -r requirements.txt"
    echo ""
    echo "Press any key to close …"
    read -n 1
    exit 1
fi

source "$VENV_PATH/bin/activate"

# ── check Streamlit is installed ─────────────────────────────────────────────
if ! command -v streamlit &>/dev/null; then
    echo ""
    echo "❌  Streamlit not found in the virtual environment."
    echo "    Run:  pip install -r requirements.txt"
    echo ""
    echo "Press any key to close …"
    read -n 1
    exit 1
fi

# ── launch ───────────────────────────────────────────────────────────────────
echo ""
echo "✅  Starting AI File Preprocessor …"
echo "   Open your browser at: http://localhost:8501"
echo "   Press Ctrl+C in this window to stop the server."
echo ""

streamlit run "$SCRIPT_DIR/app.py" \
    --server.headless false \
    --browser.gatherUsageStats false

# ── keep window open on error ────────────────────────────────────────────────
EXIT_CODE=$?
if [ "$EXIT_CODE" -ne 0 ]; then
    echo ""
    echo "⚠️  Streamlit exited with code $EXIT_CODE."
    echo "Press any key to close this window …"
    read -n 1
fi
