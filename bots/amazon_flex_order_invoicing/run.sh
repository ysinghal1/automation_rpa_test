#!/bin/bash
set -Eeuo pipefail

# -------------------------------------------------
# Base Directory
# -------------------------------------------------
BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
LOCK_FILE="$BASE_DIR/.run.lock"

cd "$BASE_DIR" || exit 1

# -------------------------------------------------
# Create required directories
# -------------------------------------------------
mkdir -p "$BASE_DIR/downloads"
mkdir -p "$BASE_DIR/logs"
mkdir -p "$BASE_DIR/data"
mkdir -p "$BASE_DIR/session_data"

# -------------------------------------------------
# Cleanup old files (>10 days) from logs/downloads
# -------------------------------------------------
if [ -f "$BASE_DIR/cleanup.sh" ]; then
  bash "$BASE_DIR/cleanup.sh" || true
fi

# -------------------------------------------------
# Prevent overlapping runs
# -------------------------------------------------
if [ -f "$LOCK_FILE" ]; then
  echo "Another run is already in progress. Exiting."
  exit 1
fi

touch "$LOCK_FILE"
trap 'rm -f "$LOCK_FILE"' EXIT

# -------------------------------------------------
# Virtual Environment Setup
# -------------------------------------------------
if [ ! -d ".venv" ]; then
  echo "Creating virtual environment..."
  python3 -m venv .venv
fi

echo "Activating virtual environment..."
source .venv/bin/activate

# -------------------------------------------------
# Install dependencies if requirements exist
# -------------------------------------------------
if [ -f requirements.txt ]; then
  echo "Installing dependencies..."
  pip install -r requirements.txt --quiet
fi

# -------------------------------------------------
# Install playwright browsers if project needs it
# -------------------------------------------------
if grep -q playwright requirements.txt 2>/dev/null; then
  echo "Ensuring Playwright browsers are installed..."
  python3 -m playwright install chromium 2>/dev/null || true
fi

# -------------------------------------------------
# Run main pipeline
# -------------------------------------------------
echo "======================================"
echo " AMAZON FLEX PIPELINE STARTED AT $(date)"
echo " PYTHON ENV : $VIRTUAL_ENV"
echo " DISPLAY    : ${DISPLAY:-not set}"
echo "======================================"

python -u main.py "$@"

echo "Script Executed."